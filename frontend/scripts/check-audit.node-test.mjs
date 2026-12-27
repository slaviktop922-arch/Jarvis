import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkAudit } from './check-audit.mjs';

test('accepts a clean npm audit report', () => {
  assert.equal(checkAudit({ auditReportVersion: 2, vulnerabilities: {} }), 0);
});

test('rejects every advisory, including low severity and dev-only findings', () => {
  for (const severity of ['low', 'moderate', 'high', 'critical']) {
    const report = {
      auditReportVersion: 2,
      vulnerabilities: { package: { severity, via: [], nodes: ['node_modules/package'] } },
    };
    assert.throws(() => checkAudit(report), /Unaccepted audit findings/);
  }
});

test('rejects malformed and incomplete audit reports', () => {
  for (const report of [null, {}, { error: { code: 'ENETUNREACH' } },
    { auditReportVersion: 2, vulnerabilities: [] }]) {
    assert.throws(() => checkAudit(report), /valid vulnerability report/);
  }
});
