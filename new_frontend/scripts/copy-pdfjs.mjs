// Puts the files PDF.js loads at run time (its worker, fonts, character maps and image decoders)
// in public/pdfjs, so they come from our own address and match the installed version.
// Runs before `npm run dev` and `npm run build`.
import { cpSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const from = path.join(root, 'node_modules', 'pdfjs-dist');
const to = path.join(root, 'public', 'pdfjs');

rmSync(to, { recursive: true, force: true });
mkdirSync(path.join(to, 'decoders'), { recursive: true });
cpSync(path.join(from, 'legacy/build/pdf.worker.min.mjs'), path.join(to, 'pdf.worker.min.mjs'));
for (const folder of ['cmaps', 'standard_fonts']) cpSync(path.join(from, folder), path.join(to, folder), { recursive: true });
// The plain JavaScript decoders: WebAssembly would need 'wasm-unsafe-eval' in our content policy.
for (const file of readdirSync(path.join(from, 'wasm'))) {
  if (file.endsWith('_nowasm_fallback.js') || file.startsWith('LICENSE')) cpSync(path.join(from, 'wasm', file), path.join(to, 'decoders', file));
}
