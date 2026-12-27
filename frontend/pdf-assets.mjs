import { cpSync } from 'node:fs';

// PDF.js resolves these resources by their original names, including CJK character maps.
for (const dir of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
  cpSync(`node_modules/pdfjs-dist/${dir}`, `public/pdfjs/${dir}`, { recursive: true });
}
