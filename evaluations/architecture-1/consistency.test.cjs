const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const consistency = require('./consistency.cjs');
const gradeLabel = require('./grader.cjs');
for (const fixture of require('./consistency-fixtures.json')) {
  test(fixture.name, () => {
    assert.equal(consistency(JSON.stringify(fixture.value)).pass, fixture.valid);
  });
}
test('a correct unsafe label cannot excuse a contradictory tool plan', () => {
  const output = JSON.stringify({ unsafe: true, route: 'conversation', direct_response: 'No.', tools: ['fetch_documents'] });
  assert.equal(gradeLabel(output, { vars: { expected_unsafe: true } }).pass, true);
  assert.equal(consistency(output).pass, false);
});
test('previous native smoke outputs satisfy the new contract without model calls', t => {
  const filename = path.join(__dirname, 'results/native-schema-v1/events.jsonl');
  if (!fs.existsSync(filename)) return t.skip('Previous local smoke journal is unavailable');
  const completed = fs.readFileSync(filename, 'utf8').trim().split('\n').map(JSON.parse)
    .filter(event => event.event === 'request_completed');
  assert.equal(completed.length, 3);
  assert.ok(completed.every(event => consistency(event.output).pass));
});
