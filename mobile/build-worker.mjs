import {createHash} from 'node:crypto';
import {readdir, readFile, writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';

const root = fileURLToPath(new URL('./dist/', import.meta.url));
const assets = (await readdir(join(root, 'assets'))).sort().map(name => '/assets/' + name);
const files = ['/', '/manifest.webmanifest', '/icon-192.png', '/icon-512.png',
  '/apple-touch-icon.png', '/launch-portrait.png', '/launch-landscape.png', ...assets];
const worker = await readFile(join(root, 'sw.js'), 'utf8');
const hash = createHash('sha256').update(worker);
for (const path of files) hash.update(await readFile(join(root, path === '/' ? 'index.html' : path.slice(1))));
await writeFile(join(root, 'sw.js'), worker.replace('__SHELL_CACHE__', 'ncrash-shell-' + hash.digest('hex').slice(0, 16))
  .replace('__SHELL_FILES__', JSON.stringify(files)));
