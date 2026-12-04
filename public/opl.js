export const PART_SIZE = 1024 ** 3;
export const SERIAL = /[A-Z]{4}_[0-9]{3}\.[0-9]{2}/i;
const SECTOR = 2048;
const decoder = new TextDecoder();
const ascii = new TextEncoder();

export function slug(name) {
  return name.replace(/\.(iso|zip|rar|7z)$/i, '')
    .replace(/^[a-z]{4}_[0-9]{3}\.[0-9]{2}[. _-]+/i, '')
    .toLowerCase().replaceAll('ß', 'ss').normalize('NFKD').replace(/[^\p{L}\p{N}]/gu, '');
}

export function displayName(filename) {
  return filename.replace(/\.(iso|zip|rar|7z)$/i, '')
    .replace(/^[a-z]{4}_[0-9]{3}\.[0-9]{2}[. _-]+/i, '');
}

export function oplName(filename) {
  return displayName(filename).normalize('NFKD').replace(/\p{M}/gu, '')
    .replace(/[^\x20-\x7e]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 31) || 'PS2 Game';
}

const crcTable = new Uint32Array(256);
let crcInitial = 0;
for (let value = 0; value < 256; value++) {
  let crc = value << 24;
  for (let bit = 0; bit < 8; bit++) crc = crc < 0 ? crc << 1 : (crc << 1) ^ 0x04c11db7;
  crcTable[255 - value] = crc;
  crcInitial = crc;
}

export function usbCrc(titleBytes) {
  let crc = crcInitial;
  for (const b of [...titleBytes, 0]) crc = crcTable[b ^ (crc >>> 24)] ^ (crc << 8);
  return (crc >>> 0).toString(16).padStart(8, '0').toUpperCase();
}

export function record(title, serial, parts, media = 'DVD') {
  if (!/^[A-Z]{4}_[0-9]{3}\.[0-9]{2}$/.test(serial) || !Number.isInteger(parts) || parts < 1 || parts > 255)
    throw new Error('Invalid USBExtreme entry');
  const data = new Uint8Array(64);
  data.set(ascii.encode(title), 0);
  data.set(ascii.encode('ul.' + serial), 32);
  data[47] = parts;
  data[48] = media === 'CD' ? 0x12 : 0x14;
  data[53] = 8;
  return data;
}

function beforeZero(bytes) {
  const end = bytes.indexOf(0);
  return end < 0 ? bytes : bytes.subarray(0, end);
}

export function partName(data, index) {
  const title = beforeZero(data.subarray(0, 32));
  const serial = decoder.decode(beforeZero(data.subarray(32, 47))).slice(3);
  return 'ul.' + usbCrc(title) + '.' + serial + '.' + String(index).padStart(2, '0');
}

export async function maybeHandle(directory, name) {
  try { return await directory.getFileHandle(name); }
  catch (error) { if (error.name !== 'NotFoundError') throw error; return null; }
}

export async function ulConfig(directory) {
  const handle = await maybeHandle(directory, 'ul.cfg');
  if (!handle) return [];
  const file = await handle.getFile();
  if (file.size % 64 || file.size > 2 * 1024 * 1024)
    throw new Error('ul.cfg is malformed. Existing games were left untouched.');
  const data = new Uint8Array(await file.arrayBuffer());
  return Array.from({length: data.length / 64}, (_, i) => data.slice(i * 64, i * 64 + 64));
}

export async function saveConfig(directory, entries) {
  const prior = await maybeHandle(directory, 'ul.cfg');
  const handle = prior || await directory.getFileHandle('ul.cfg', {create: true});
  let output;
  try {
    output = await handle.createWritable();
    await output.write(new Blob(entries));
    await output.close();
  } catch (error) {
    if (output) await output.abort().catch(() => {});
    if (!prior) await directory.removeEntry('ul.cfg').catch(() => {});
    throw error;
  }
}

async function inspect(read, size) {
  for (let sector = 16; sector < 32; sector++) {
    const volume = await read(sector * SECTOR, SECTOR);
    if (volume.length !== SECTOR || decoder.decode(volume.slice(1, 6)) !== 'CD001') return '';
    if (volume[0] === 255) return '';
    if (volume[0] !== 1) continue;
    const view = new DataView(volume.buffer, volume.byteOffset, volume.byteLength);
    const declared = view.getUint32(80, true) * SECTOR;
    const root = view.getUint32(158, true) * SECTOR;
    const length = view.getUint32(166, true);
    if (!declared || declared > size || length > 8 * 1024 ** 2 || root + length > size) return '';
    const entries = await read(root, length);
    const records = new DataView(entries.buffer, entries.byteOffset, entries.byteLength);
    const names = new Map();
    for (let offset = 0; offset < entries.length;) {
      const count = entries[offset];
      if (!count) { offset = (Math.floor(offset / SECTOR) + 1) * SECTOR; continue; }
      if (count < 34 || offset + count > entries.length || 33 + entries[offset + 32] > count) return '';
      const name = decoder.decode(entries.subarray(offset + 33, offset + 33 + entries[offset + 32]))
        .split(';')[0].toUpperCase();
      const position = records.getUint32(offset + 2, true) * SECTOR;
      const bytes = records.getUint32(offset + 10, true);
      if (position + bytes > size) return '';
      if (!(entries[offset + 25] & 2)) names.set(name, {position, bytes});
      offset += count;
    }
    if (!names.has('SYSTEM.CNF')) return '';
    const {position, bytes} = names.get('SYSTEM.CNF');
    const system = decoder.decode(await read(position, Math.min(bytes, 65536)));
    const serial = system.match(/^\s*BOOT2\s*=\s*cdrom0:[\\/]+([A-Z]{4}_[0-9]{3}\.[0-9]{2})(?:;\d+)?\s*$/im)?.[1].toUpperCase();
    return names.get(serial)?.bytes ? serial : '';
  }
  return '';
}

async function readJoined(files, start, count) {
  const output = new Uint8Array(count);
  let written = 0;
  let offset = start;
  for (const file of files) {
    if (offset >= file.size) { offset -= file.size; continue; }
    const block = new Uint8Array(await file.slice(offset, offset + count - written).arrayBuffer());
    output.set(block, written);
    written += block.length;
    if (written === count) break;
    offset = 0;
  }
  return output.subarray(0, written);
}

function splitSerial(data) {
  const text = decoder.decode(beforeZero(data.subarray(32, 47)));
  return /^ul\.[A-Z]{4}_[0-9]{3}\.[0-9]{2}$/.test(text) ? text.slice(3) : '';
}

export async function scan(directory) {
  const games = [];
  const directories = new Map();
  const files = {root: new Map(), CD: new Map(), DVD: new Map()};
  for await (const entry of directory.values()) {
    if (entry.kind === 'file') files.root.set(entry.name.toLowerCase(), entry);
    else if (['CD', 'DVD'].includes(entry.name.toUpperCase())) {
      const kind = entry.name.toUpperCase();
      directories.set(kind, entry.name);
      for await (const file of entry.values()) {
        if (file.kind === 'file') files[kind].set(file.name.toLowerCase(), file);
      }
    }
  }
  const records = await ulConfig(directory);
  for (const [index, data] of records.entries()) {
    const serial = splitSerial(data);
    const parts = Array.from({length: serial ? data[47] : 0}, (_, i) => files.root.get(partName(data, i).toLowerCase()));
    const sources = await Promise.all(parts.filter(Boolean).map(handle => handle.getFile()));
    const size = sources.reduce((sum, file) => sum + file.size, 0);
    const complete = parts.length && parts.length === sources.length &&
      sources.every((file, i) => file.size > 0 && file.size <= PART_SIZE && (i === sources.length - 1 || file.size === PART_SIZE));
    const detected = complete ? await inspect((offset, length) => readJoined(sources, offset, length), size) : '';
    games.push({id: 'ul/' + index, name: decoder.decode(beforeZero(data.subarray(0, 32))), serial,
      size, health: detected === serial && serial ? 'PS2 structure OK' : 'Incomplete, damaged or unsupported',
      paths: parts.filter(Boolean).map(part => part.name), handles: parts.filter(Boolean), data});
  }
  for (const [kind, entries] of Object.entries(files)) {
    for (const handle of entries.values()) {
      if (!/\.iso$/i.test(handle.name)) continue;
      const file = await handle.getFile();
      const serial = await inspect(async (start, length) => new Uint8Array(await file.slice(start, start + length).arrayBuffer()), file.size);
      games.push({id: kind + '/' + handle.name, directory: kind, file: handle.name, name: displayName(handle.name),
        serial: serial || handle.name.match(SERIAL)?.[0].toUpperCase() || '', size: file.size,
        health: serial ? 'PS2 structure OK' : 'Damaged or unsupported',
        directoryName: kind === 'root' ? null : directories.get(kind),
        handles: [handle], paths: [kind === 'root' ? handle.name : kind + '/' + handle.name]});
    }
  }
  return {games, records};
}

export async function removeGames(directory, chosen) {
  const all = await scan(directory);
  const ids = new Set(chosen.map(game => game.id));
  const selected = all.games.filter(game => ids.has(game.id));
  if (selected.length !== chosen.length || selected.some(game => !chosen.some(old =>
    old.id === game.id && old.name === game.name && old.serial === game.serial && old.size === game.size)))
    throw new Error('USB contents changed. Scan again before deleting games.');
  if (selected.some(game => game.data)) {
    const drop = new Set(selected.filter(game => game.data).map(game => +game.id.split('/')[1]));
    const keep = all.records.filter((_, index) => !drop.has(index));
    const keepPaths = new Set(keep.flatMap(data => Array.from({length: data[47]}, (_, i) => partName(data, i).toLowerCase())));
    await saveConfig(directory, keep);
    for (const game of selected.filter(game => game.data)) {
      for (const part of game.paths) if (!keepPaths.has(part.toLowerCase())) await directory.removeEntry(part);
    }
  }
  for (const game of selected.filter(game => !game.data)) {
    const parent = game.directory === 'root' ? directory : await directory.getDirectoryHandle(game.directoryName);
    await parent.removeEntry(game.file);
  }
}
