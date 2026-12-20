import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const option = (name, fallback) => {
  const index = process.argv.indexOf(name);
  return index >= 0 ? process.argv[index + 1] : fallback;
};
const runName = option('--run', 'all-policies');
if (!/^[a-zA-Z0-9][a-zA-Z0-9_-]*$/.test(runName)) throw new Error('Invalid run name');
const here = path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'runs', runName);
const destination = path.join(here, option('--output', 'golden-policies.xlsx'));
try {
  await fs.access(destination);
  if (!process.argv.includes('--overwrite')) {
    console.log('Existing review workbook preserved. Use --overwrite only to replace it intentionally.');
    process.exit(0);
  }
} catch (error) {
  if (error.code !== 'ENOENT') throw error;
}
const load = async name => JSON.parse(await fs.readFile(path.join(here, 'data', name), 'utf8'));
const [snapshot, generation, annotations, manifest] = await Promise.all([
  load('snapshot.json'), load('questions.json'), load('annotations.json'), load('manifest.json')
]);
if (new Set([snapshot.snapshot_id, generation.snapshot_id, annotations.snapshot_id]).size !== 1) {
  throw new Error('Snapshot mismatch');
}
if (annotations.annotations.length !== generation.questions.length) {
  throw new Error('Annotation incomplete; no workbook exported');
}
if (manifest.status !== 'complete_llm_labeled') throw new Error('Dataset annotation is not complete');
if (generation.question_set_sha256 !== annotations.question_set_sha256) {
  throw new Error('Question set mismatch');
}
const byChunk = new Map(snapshot.chunks.map(chunk => [chunk.chunk_id, chunk]));
const byQuestion = new Map(annotations.annotations.map(item => [item.question_id, item]));
const workbook = Workbook.create();
const questions = workbook.worksheets.add('Questions');
const evidence = workbook.worksheets.add('Evidence');
const font = 'Arial';
const colors = { ink: '#17243A', header: '#243B5A', muted: '#52647A', input: '#FFF2CC' };

function setup(sheet, lastColumn, endRow, title, subtitle, instructions) {
  sheet.showGridLines = false;
  sheet.getRange(`A1:${lastColumn}${endRow}`).format.font = { name: font, size: 10, color: colors.ink };
  sheet.getRange(`A1:${lastColumn}${endRow}`).format.verticalAlignment = 'top';
  sheet.getRange('A2').values = [[title]];
  sheet.getRange('A2').format.font = { name: font, size: 14, bold: true, color: colors.ink };
  sheet.getRange(`A2:${lastColumn}2`).format.rowHeight = 23;
  sheet.getRange('A3').values = [[subtitle]];
  sheet.getRange('A3').format.font = { name: font, size: 10, italic: true, color: colors.muted };
  sheet.getRange('A4').values = [[instructions]];
  sheet.getRange('A4').format.font = { name: font, size: 10, color: colors.muted };
  sheet.freezePanes.freezeRows(6);
}

const questionRows = generation.questions.map(question => [
  question.question_id, question.source_heading, question.source_chunk_id, question.question, question.question_type
]);
const evidenceRows = [];
for (const question of generation.questions) {
  const judgments = [...byQuestion.get(question.question_id).judgments].sort((a, b) =>
    b.relevance - a.relevance || byChunk.get(a.chunk_id).alias.localeCompare(byChunk.get(b.chunk_id).alias)
  );
  for (const judgment of judgments) {
    const chunk = byChunk.get(judgment.chunk_id);
    evidenceRows.push([
      question.question_id, judgment.chunk_id, chunk.content, judgment.relevance,
      judgment.reason + (judgment.evidence_quote ? '\n\nEvidence: “' + judgment.evidence_quote + '”' : '')
    ]);
  }
}

const qEnd = questionRows.length + 6;
const qLastColumn = 'E';
setup(questions, qLastColumn, qEnd, 'Policy question dataset',
  `${questionRows.length} questions covering ${manifest.source_chunk_count} chunks across ${manifest.policy_count} policies. Groq ${manifest.generation_model || manifest.model}.`,
  'Question types: direct, paraphrase and scenario.');
questions.getRange(`A6:${qLastColumn}${qEnd}`).values = [
  ['Question ID', 'Source section', 'Source chunk ID', 'Question', 'Question type'], ...questionRows
];
questions.tables.add(`A6:${qLastColumn}${qEnd}`, true, 'QuestionsTable').style = 'TableStyleMedium2';
const questionWidths = [['A', 13], ['B', 47], ['C', 40], ['D', 95], ['E', 19]];
for (const [column, width] of questionWidths) {
  questions.getRange(`${column}6:${column}${qEnd}`).format.columnWidth = width;
}
questions.getRange(`A7:${qLastColumn}${qEnd}`).format.wrapText = true;
for (let i = 0; i < questionRows.length; i++) {
  const row = questionRows[i];
  const lines = Math.max(Math.ceil(row[1].length / 43), Math.ceil(row[3].length / 89));
  questions.getRange(`A${i + 7}:${qLastColumn}${i + 7}`).format.rowHeight = Math.max(48, lines * 14 + 18);
}

const eEnd = evidenceRows.length + 6;
setup(evidence, 'E', eEnd, 'Candidate evidence',
  `${evidenceRows.length} pooled question–chunk pairs. LLM labels: 2 = direct support, 1 = background, 0 = irrelevant.`,
  `Labels generated by Groq ${manifest.annotation_model || annotations.model}. Filter by Question ID to inspect supporting evidence.`);
evidence.getRange(`A6:E${eEnd}`).values = [
  ['Question ID', 'Chunk ID', 'Chunk text', 'LLM relevance', 'Reason and evidence'], ...evidenceRows
];
evidence.tables.add(`A6:E${eEnd}`, true, 'EvidenceTable').style = 'TableStyleMedium2';
for (const [column, width] of [['A', 13], ['B', 40], ['C', 96], ['D', 15], ['E', 72]]) {
  evidence.getRange(`${column}6:${column}${eEnd}`).format.columnWidth = width;
}
evidence.getRange(`A7:E${eEnd}`).format.wrapText = true;
evidence.getRange(`D7:D${eEnd}`).setNumberFormat('0');
for (const [grade, fill, color] of [[2, '#DCFCE7', '#166534'], [1, '#E0F2FE', '#075985'], [0, '#F1F5F9', '#475569']]) {
  evidence.getRange(`D7:D${eEnd}`).conditionalFormats.add('cellIs', {
    operator: 'equal', formula: grade, format: { fill, font: { color, bold: true } }
  });
}
function lineCount(text, width) {
  return String(text).split('\n').reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / width)), 0);
}
for (let i = 0; i < evidenceRows.length; i++) {
  const row = evidenceRows[i];
  const lines = Math.max(lineCount(row[2], 91), lineCount(row[4], 67), 3);
  evidence.getRange(`A${i + 7}:E${i + 7}`).format.rowHeight = lines * 13 + 18;
}
for (const [sheet, lastColumn] of [[questions, qLastColumn], [evidence, 'E']]) {
  sheet.getRange(`A6:${lastColumn}6`).format = {
    fill: colors.header, font: { name: font, size: 10, bold: true, color: '#FFFFFF' },
    rowHeight: 34, wrapText: true, horizontalAlignment: 'center', verticalAlignment: 'center'
  };
}
workbook.recalculate();
const inspection = await workbook.inspect({ kind: 'workbook,sheet,table', maxChars: 3500,
  tableMaxRows: 2, tableMaxCols: 6, tableMaxCellChars: 70 });
await fs.writeFile(path.join(here, 'data', 'workbook-inspection.ndjson'), inspection.ndjson);
const xlsx = await SpreadsheetFile.exportXlsx(workbook);
await xlsx.save(destination);
for (const [sheetName, range, filename] of [
  ['Questions', `A1:${qLastColumn}${Math.min(qEnd, 13)}`, 'questions-preview.png'],
  ['Evidence', 'A1:E8', 'evidence-preview.png']
]) {
  const preview = await workbook.render({ sheetName, range, scale: 1, format: 'png' });
  await fs.writeFile(path.join(here, 'data', filename), new Uint8Array(await preview.arrayBuffer()));
}
console.log(JSON.stringify({ sheets: ['Questions', 'Evidence'], questions: questionRows.length,
  evidencePairs: evidenceRows.length, path: destination }));
