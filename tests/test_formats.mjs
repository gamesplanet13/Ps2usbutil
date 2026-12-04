import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { PART_SIZE, record, partName } from '../public/opl.js';
import { Sha256 } from '../public/sha.js';

const hash = new Sha256();
const content = randomBytes(100007);
for (let i = 0; i < content.length; i += 63) hash.update(content.subarray(i, i + 63));
assert.equal(hash.hex(), createHash('sha256').update(content).digest('hex'));

const small = record('Tekken 5', 'SLUS_123.45', Math.ceil(600000000 / PART_SIZE), 'CD');
const large = record('Tekken 5', 'SLUS_123.45', Math.ceil(5500000000 / PART_SIZE), 'DVD');
assert.equal(small.byteLength, 64);
assert.equal(small[47], 1);
assert.equal(small[48], 0x12);
assert.equal(large[47], 6);
assert.equal(large[48], 0x14);
assert.equal(large[53], 8);
console.log('Reference part name:', partName(small, 0));
assert.match(partName(large, 5), /^ul\.[A-F0-9]{8}\.SLUS_123\.45\.05$/);

import { spawnSync } from 'node:child_process';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { saveConfig, scan, removeGames } from '../public/opl.js';

assert.equal(partName(small, 0), 'ul.2C8780C3.SLUS_123.45.00');

class MemoryFile {
  kind = 'file';
  constructor(name, bytes = []) {
    this.name = name;
    this.data = new Blob(bytes);
  }
  async getFile() { return this.data; }
  async createWritable() {
    let draft;
    return {
      write: async contents => { draft = new Blob([contents]); },
      close: async () => { this.data = draft; },
      abort: async () => {},
    };
  }
}
class MemoryFolder {
  kind = 'directory';
  files = new Map();
  async *values() { yield* this.files.values(); }
  async getFileHandle(name, {create} = {}) {
    if (!this.files.has(name) && create) this.files.set(name, new MemoryFile(name));
    if (!this.files.has(name)) throw new DOMException('', 'NotFoundError');
    return this.files.get(name);
  }
  async removeEntry(name) { this.files.delete(name); }
}
const folder = await mkdtemp(join(tmpdir(), 'gamesplanet-'));
try {
  const file = join(folder, 'synthetic.iso');
  const tests = fileURLToPath(new URL('.', import.meta.url));
  const result = spawnSync('python3', ['-c', 'import sys; from pathlib import Path; from fixture import make_iso; make_iso(Path(sys.argv[1]))', file], {cwd: tests});
  assert.equal(result.status, 0, result.stderr?.toString());
  const data = await readFile(file);
  const usb = new MemoryFolder();
  const name = partName(small, 0);
  usb.files.set(name, new MemoryFile(name, [data]));
  usb.files.set('Existing.iso', new MemoryFile('Existing.iso', [data]));
  await saveConfig(usb, [small]);
  const initial = await scan(usb);
  assert.equal(initial.games.length, 2);
  assert.ok(initial.games.every(game => game.health === 'PS2 structure OK'));
  await removeGames(usb, [initial.games[0]]);
  assert.ok(!usb.files.has(name));
  assert.equal((await scan(usb)).games[0].name, 'Existing');
  assert.equal((await scan(usb)).records.length, 0);
  console.log('File-handle checks passed for existing ISO discovery, USBExtreme scan and selective removal.');
} finally {
  await rm(folder, {recursive: true, force: true});
}
