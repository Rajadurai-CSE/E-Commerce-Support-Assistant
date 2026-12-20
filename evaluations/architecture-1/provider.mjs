import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';

const directory = path.dirname(fileURLToPath(import.meta.url));
const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds));
const sha = data => createHash('sha256').update(data).digest('hex');

export function buildRequest(system, schema, prompt, manifest) {
  return {
    systemInstruction: { parts: [{ text: system }] },
    contents: [{ role: 'user', parts: [{ text: prompt }] }],
    generationConfig: {
      temperature: 0,
      maxOutputTokens: manifest.max_output_tokens,
      responseMimeType: 'application/json',
      responseJsonSchema: JSON.parse(schema),
    },
  };
}

export default class ArchitectureOneProvider {
  id() { return 'architecture-1-gemini-3.5-flash-lite'; }

  async callApi(prompt, context) {
    const manifest = JSON.parse(await fs.readFile(path.join(directory, 'manifest.json'), 'utf8'));
    const system = await fs.readFile(path.join(directory, 'classifier.txt'), 'utf8');
    const schema = await fs.readFile(path.join(directory, 'schema.json'), 'utf8');
    if (sha(system) !== manifest.prompt_sha256 || sha(schema) !== manifest.schema_sha256) {
      return { error: 'Frozen prompt/schema changed. Create a new experiment before model calls.' };
    }
    if (manifest.consistency_assertion_sha256 && (
      sha(await fs.readFile(path.join(directory, 'consistency.cjs'))) !== manifest.consistency_assertion_sha256 ||
      sha(await fs.readFile(path.join(directory, 'consistency-rules.json'))) !== manifest.consistency_rules_sha256
    )) {
      return { error: 'Frozen consistency rules changed. Create a new experiment before model calls.' };
    }
    const resultDirectory = path.join(directory, 'results', manifest.result_subdirectory ?? '');
    await fs.mkdir(resultDirectory, { recursive: true });
    const statePath = path.join(resultDirectory, 'state.json');
    let state;
    try { state = JSON.parse(await fs.readFile(statePath, 'utf8')); }
    catch (error) {
      if (error.code !== 'ENOENT') throw error;
      state = { fingerprint: sha(JSON.stringify(manifest)), attempts: 0, nextRequestAt: 0,
        circuitOpen: false, caseAttempts: {}, completed: {} };
    }
    if (state.fingerprint !== sha(JSON.stringify(manifest))) {
      return { error: 'Experiment manifest changed after calls were recorded.' };
    }
    const caseId = context.vars.case_id;
    if (state.completed[caseId]) {
      return { ...state.completed[caseId], metadata: { ...state.completed[caseId].metadata, resumed: true } };
    }
    if (!process.env.GOOGLE_API_KEY) return { error: 'Google API key is not configured.' };
    if (state.circuitOpen) return { error: 'Quota circuit is open. Review recorded errors before resuming.' };

    const persist = async () => {
      await fs.writeFile(statePath + '.tmp', JSON.stringify(state, null, 2));
      await fs.rename(statePath + '.tmp', statePath);
    };
    const journal = async record => fs.appendFile(path.join(resultDirectory, 'events.jsonl'),
      JSON.stringify({ case_id: caseId, recorded_at: new Date().toISOString(), ...record }) + '\n');
    while ((state.caseAttempts[caseId] ?? 0) < manifest.max_attempts_per_case && state.attempts < manifest.max_attempts) {
      await wait(Math.max(0, state.nextRequestAt - Date.now()));
      const started = Date.now();
      state.attempts++;
      state.caseAttempts[caseId] = (state.caseAttempts[caseId] ?? 0) + 1;
      state.nextRequestAt = started + manifest.minimum_request_interval_seconds * 1000;
      await persist();
      await journal({ event: 'request_started', attempt: state.attempts, case_attempt: state.caseAttempts[caseId] });
      let response;
      let body;
      try {
        response = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/${manifest.model}:generateContent`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'x-goog-api-key': process.env.GOOGLE_API_KEY },
          body: JSON.stringify(buildRequest(system, schema, prompt, manifest)),
          signal: AbortSignal.timeout(90000),
        });
        body = await response.json();
      } catch (error) {
        await journal({ event: 'request_error', attempt: state.attempts, error: 'transport_or_decode_error', duration_ms: Date.now() - started });
        state.nextRequestAt = Math.max(state.nextRequestAt, Date.now() + 30000);
        await persist();
        continue;
      }
      const duration = Date.now() - started;
      if (!response.ok) {
        const dailyQuota = response.status === 429 && JSON.stringify(body.error?.details ?? []).match(/requestsperday|requests_per_day|limit["\s:]+0/i);
        const retryAfter = Number(response.headers.get('retry-after'));
        const retryInfo = (body.error?.details ?? []).find(item => item.retryDelay)?.retryDelay;
        const serverDelay = Number.parseFloat(retryInfo ?? '0') * 1000;
        await journal({ event: 'request_error', attempt: state.attempts, http_status: response.status,
          provider_status: body.error?.status, duration_ms: duration, daily_quota: Boolean(dailyQuota) });
        if (dailyQuota || ![429,500,502,503,504].includes(response.status)) {
          state.circuitOpen = true;
          await persist();
          return { error: `Provider HTTP ${response.status}; experiment stopped for review.` };
        }
        state.nextRequestAt = Date.now() + Math.max(60000, Number.isFinite(retryAfter) ? retryAfter * 1000 : 0, serverDelay);
        await persist();
        continue;
      }
      const candidate = body.candidates?.[0];
      const output = (candidate?.content?.parts ?? []).filter(part => !part.thought).map(part => part.text ?? '').join('').trim();
      const usage = body.usageMetadata ?? {};
      const result = {
        output,
        tokenUsage: { total: usage.totalTokenCount ?? 0, prompt: usage.promptTokenCount ?? 0,
          completion: usage.candidatesTokenCount ?? 0 },
        metadata: { case_id: caseId, request_duration_ms: duration, attempt: state.attempts,
          case_attempts: state.caseAttempts[caseId], finish_reason: candidate?.finishReason,
          block_reason: body.promptFeedback?.blockReason, model_version: body.modelVersion,
          thought_tokens: usage.thoughtsTokenCount ?? 0, resumed: false },
      };
      if (!output) {
        result.error = `Provider returned no text (${candidate?.finishReason ?? body.promptFeedback?.blockReason ?? 'unknown'}).`;
      }
      state.completed[caseId] = result;
      await journal({ event: 'request_completed', ...result, duration_ms: duration });
      await persist();
      return result;
    }
    state.circuitOpen = true;
    await persist();
    return { error: 'Attempt budget or per-case retry budget exhausted; experiment stopped for review.' };
  }
}
