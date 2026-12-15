// check-dist.js
const fs = require('fs');
const path = require('path');

const distDir = path.resolve(__dirname, 'dist');
const requiredFiles = [
  'manifest.json',
  'main.js',
  'styles.css',
  'vendor/katex.min.js',
  'vendor/marked.min.js',
  'vendor/katex-auto-render.min.js',
  'assets/16x16_icon.png',
  'assets/32x32_icon.png'
]; 

let allGood = true;

console.log(`\nValidating extension build in: ${distDir}\n`);

for (const file of requiredFiles) {
  const filePath = path.join(distDir, file);
  if (!fs.existsSync(filePath)) {
    console.error(`Missing: ${file}`);
    allGood = false;
  } else {
    console.log(`Found: ${file}`);
  }
}

// Report whether the built bundle carries the coarse-gate key, so a silent
// KEYLESS build (which 401s against a key-gated backend) is impossible to miss.
// Informational only — a keyless dev bundle is a legitimate build, not an error.
const mainJsPath = path.join(distDir, 'main.js');
if (fs.existsSync(mainJsPath)) {
  const bundle = fs.readFileSync(mainJsPath, 'utf8');
  const baked = bundle.match(/FINGPT_API_KEY\)?\s*\|\|\s*"((?:[^"\\]|\\.)*)"/);
  const keyed = Boolean(baked && baked[1]);
  console.log(
    keyed
      ? 'Bundle auth: KEYED — sends Authorization: Bearer (ready to publish).'
      : 'Bundle auth: KEYLESS — no Authorization header (dev build; will 401 against a key-gated backend).'
  );
}

// KaTeX's script writes class names that only its own stylesheet knows, and releases
// rename them (0.16 `.sizing` became `.katex-sizing`). A mismatch still builds and
// still renders, but superscripts come out full size, so compare the versions here.
const katexJsPath = path.join(distDir, 'vendor', 'katex.min.js');
const cssPath = path.join(distDir, 'styles.css');
if (fs.existsSync(katexJsPath) && fs.existsSync(cssPath)) {
  const css = fs.readFileSync(cssPath, 'utf8');
  const jsVersion = fs.readFileSync(katexJsPath, 'utf8').match(/version:\s*"(\d+\.\d+\.\d+)"/)?.[1];
  const cssVersion = css.match(/\.katex-version:+after\s*\{\s*content:\s*"([^"]+)"/)?.[1];
  if (jsVersion && jsVersion === cssVersion) {
    console.log(`KaTeX: script and stylesheet are both ${jsVersion}`);
  } else {
    console.error(`KaTeX mismatch: script ${jsVersion}, stylesheet ${cssVersion}`);
    allGood = false;
  }

  // A content script's relative url() resolves against the host page, not the extension.
  if (/url\(["']?fonts\//.test(css)) {
    console.error('styles.css has relative font URLs; they will 404 on the host page');
    allGood = false;
  }
}

if (allGood) {
  console.log(`\nAll required files are present in dist/. Update the plugin in your browser to verify the updates!\n`);
  process.exit(0);
} else {
  console.error(`\nBuild check failed; see the messages above.\n`);
  process.exit(1);
}
