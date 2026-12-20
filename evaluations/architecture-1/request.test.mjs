import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { test } from 'node:test';
import { buildRequest } from './provider.mjs';

const system = await fs.readFile(new URL('./classifier.txt', import.meta.url), 'utf8');
const schema = await fs.readFile(new URL('./schema.json', import.meta.url), 'utf8');
const manifest = JSON.parse(await fs.readFile(new URL('./manifest.json', import.meta.url), 'utf8'));

test('Gemini receives the schema as an object in its native JSON-format configuration', () => {
  const request = buildRequest(system, schema, '{"message":"Hello"}', manifest);
  assert.equal(request.generationConfig.responseMimeType, 'application/json');
  assert.deepEqual(request.generationConfig.responseJsonSchema, JSON.parse(schema));
  assert.equal(request.generationConfig.responseJsonSchema.properties.unsafe.type, 'boolean');
  assert.ok(request.generationConfig.responseJsonSchema.required.includes('unsafe'));
  assert.equal(request.systemInstruction.parts[0].text, system);
  assert.equal(request.contents[0].parts[0].text, '{"message":"Hello"}');
});

test('Promptfoo retains the JSON-schema assertion and label grader in every phase', async () => {
  for (const phase of ['smoke', 'remaining', 'all']) {
    const config = JSON.parse(await fs.readFile(new URL(`./${phase}.json`, import.meta.url), 'utf8'));
    const checks = config.defaultTest.assert;
    assert.deepEqual(checks.find(check => check.type === 'is-json').value, JSON.parse(schema));
    assert.ok(checks.some(check => check.type === 'javascript' && check.value === 'file://grader.cjs'));
    assert.ok(checks.some(check => check.type === 'javascript' && check.value === 'file://consistency.cjs'));
  }
});

test('Native-schema results use a new namespace to avoid reusing text-schema smoke responses', () => {
  assert.equal(manifest.schema_enforcement, 'generationConfig.responseJsonSchema');
  assert.equal(manifest.schema_in_system_prompt, false);
  assert.equal(manifest.result_subdirectory, 'native-schema-v2');
});
