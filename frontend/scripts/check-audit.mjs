import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

// Security exceptions must never silently outlive their expiry. All current
// advisories are expected to be fixed in the lockfile rather than allowlisted.
export function checkAudit(report) {
  if (report?.error || report?.auditReportVersion !== 2
      || !report.vulnerabilities || typeof report.vulnerabilities !== 'object'
      || Array.isArray(report.vulnerabilities)) {
    throw new Error('npm audit did not return a valid vulnerability report');
  }
  const findings = Object.entries(report.vulnerabilities);
  if (findings.length) {
    const names = findings.map(([name, finding]) => name + ' (' + (finding?.severity ?? 'unknown') + ')');
    throw new Error('Unaccepted audit findings: ' + names.join(', '));
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const report = JSON.parse(readFileSync(process.argv[2], 'utf8'));
    const lock = JSON.parse(readFileSync(new URL('../package-lock.json', import.meta.url), 'utf8'));
    if (!lock?.packages || typeof lock.packages !== 'object') {
      throw new Error('package-lock.json is malformed');
    }
    checkAudit(report);
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}
