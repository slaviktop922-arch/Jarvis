import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(scriptDir, '..');
const srcRoot = path.join(frontendRoot, 'src');
const extensions = ['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.json'];

function walk(dir) {
  if (!fs.existsSync(dir)) return [];
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name.startsWith('.')) continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walk(full));
    else if (/\.(?:[cm]?[jt]sx?|json)$/.test(entry.name) && !entry.name.endsWith('.d.ts')) out.push(full);
  }
  return out;
}

const sourceFiles = walk(srcRoot);
const relativeSource = sourceFiles.map((file) => path.relative(srcRoot, file).split(path.sep).join('/'));
const modules = relativeSource.map((file) => file.replace(/\.(?:tsx?|jsx?|mjs|cjs|json)$/, ''));

function exactModuleExists(relBase) {
  const normalized = path.posix.normalize(relBase);
  return modules.includes(normalized) || modules.includes(`${normalized}/index`);
}

function resolveCandidate(importerRel, specifier) {
  const expected = path.posix.normalize(path.posix.join(path.posix.dirname(importerRel), specifier));
  if (exactModuleExists(expected)) return expected;

  const expectedParts = expected.split('/').filter(Boolean).map((s) => s.toLowerCase());
  let bestScore = 0;
  let best = [];
  for (const candidate of modules) {
    const parts = candidate.split('/').filter(Boolean).map((s) => s.toLowerCase());
    let score = 0;
    while (score < parts.length && score < expectedParts.length && parts[parts.length - 1 - score] === expectedParts[expectedParts.length - 1 - score]) score++;
    if (score > bestScore) {
      bestScore = score;
      best = [candidate];
    } else if (score > 0 && score === bestScore) {
      best.push(candidate);
    }
  }
  if (bestScore === 0 || best.length !== 1) return null;
  return best[0];
}

function relativeSpecifier(importerRel, targetModule) {
  let result = path.posix.relative(path.posix.dirname(importerRel), targetModule);
  if (!result.startsWith('.')) result = `./${result}`;
  return result;
}

let changedFiles = 0;
let fixedImports = 0;
const unresolved = [];

for (let i = 0; i < sourceFiles.length; i++) {
  const full = sourceFiles[i];
  const importerRel = relativeSource[i];
  let content = fs.readFileSync(full, 'utf8');
  const before = content;

  // Repair only broken relative imports. Existing valid paths and package aliases are untouched.
  content = content.replace(/((?:from\s*|import\s*)['"])(\.\.?\/[^'"]+)(['"])/g, (whole, prefix, specifier, suffix) => {
    const resolved = resolveCandidate(importerRel, specifier);
    if (!resolved) {
      const expected = path.posix.normalize(path.posix.join(path.posix.dirname(importerRel), specifier));
      if (!exactModuleExists(expected)) unresolved.push(`${importerRel}: ${specifier}`);
      return whole;
    }
    const replacement = relativeSpecifier(importerRel, resolved);
    if (replacement !== specifier) fixedImports++;
    return `${prefix}${replacement}${suffix}`;
  });

  // lucide-react v1.1+ no longer exports the YouTube brand icon. Keep existing JSX
  // intact by redirecting only that named import to a local SVG component.
  const lucideImport = /(^|\n)([ \t]*import\s*\{([^}]*)\}\s*from\s*(['"])lucide-react\4\s*;?)/gm;
  let needsLocalYoutube = false;
  const localNames = [];
  content = content.replace(lucideImport, (whole, lineBreak, statement, body) => {
    const names = body.split(',').map((s) => s.trim()).filter(Boolean);
    const keep = [];
    for (const name of names) {
      if (/^Youtube(?:\s+as\s+[A-Za-z_$][\w$]*)?$/.test(name)) {
        needsLocalYoutube = true;
        localNames.push(name);
      } else {
        keep.push(name);
      }
    }
    if (!names.some((name) => /^Youtube(?:\s+as\s+[A-Za-z_$][\w$]*)?$/.test(name))) return whole;
    needsLocalYoutube = true;
    if (keep.length === 0) return lineBreak;
    return `${lineBreak}import { ${keep.join(', ')} } from 'lucide-react';`;
  });

  if (needsLocalYoutube) {
    const iconRel = 'components/icons/Youtube';
    const localPath = relativeSpecifier(importerRel, iconRel);
    const alreadyImported = new RegExp(`from\\s*['"]${localPath.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}['"]`).test(content);
    if (!alreadyImported) {
      const imports = localNames.map((name) => `{ ${name} }`).join(', ');
      content = `import ${imports} from '${localPath}';\n${content}`;
    }
  }

  if (content !== before) {
    fs.writeFileSync(full, content, 'utf8');
    changedFiles++;
  }
}

console.log(`[Jarvis build repair] Updated ${fixedImports} relative import(s) in ${changedFiles} file(s).`);
if (unresolved.length) {
  console.warn('[Jarvis build repair] These relative imports could not be resolved automatically:');
  for (const item of [...new Set(unresolved)]) console.warn(`  - ${item}`);
}
console.log('[Jarvis build repair] TypeScript build will now run with the corrected imports that could be matched uniquely.');
