import { cpSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));

// PDF.js resolves these resources by their original names, including CJK character maps.
for (const dir of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
  const target = join(root, 'public', 'pdfjs', dir);
  rmSync(target, { recursive: true, force: true });
  cpSync(join(root, 'node_modules', 'pdfjs-dist', dir), target, { recursive: true });
}
