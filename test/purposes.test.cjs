// PURPOSE: Fail when a source file lacks a purpose line or an active file is unreferenced, and when the repository breaks an AGENTS.md rule.
'use strict';
const assert = require('node:assert/strict');
const { spawnSync } = require('node:child_process');
const path = require('node:path');
const test = require('node:test');

const ROOT = path.resolve(__dirname, '..');

for (const script of ['file_purposes.py', 'agents_rules.py']) {
  test(`${script} --check passes`, () => {
    const result = spawnSync('python3', [path.join(ROOT, 'scripts', script), '--check', '--root', ROOT], {
      encoding: 'utf8',
      env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' },
    });
    assert.equal(result.status, 0, `${script} failed:\n${result.stdout}\n${result.stderr}`);
  });
}
