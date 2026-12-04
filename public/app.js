import {Sha256} from './sha.js';
import {PART_SIZE, slug, displayName, oplName, record, partName, maybeHandle, scan, saveConfig, ulConfig, removeGames} from './opl.js';

const el = id => document.getElementById(id);
const pauseFor = ms => new Promise(resolve => setTimeout(resolve, ms));
const fmt = bytes => bytes < 1024 ** 3 ? (bytes / 1024 ** 2).toFixed(1) + ' MiB' : (bytes / 1024 ** 3).toFixed(2) + ' GiB';
const windows = /Windows/i.test(navigator.userAgent);
const chosen = new Set();
const usbChosen = new Set();
let token = localStorage.getItem('gp-device') || '';
let pending = localStorage.getItem('gp-payment') || '';
let checkoutUrl = localStorage.getItem('gp-checkout') || '';
let drive, installed = [], catalog = [], library = {}, paired = null;
let audio, paused = false, running = false, usbBusy = false, cancellation, toastTimer, active = false, expires = 0, demo = false;
let refreshed = 0;
let signedIn = false, configureAccount = false, showPlans = false;
let registrationState = 'new';

async function api(path, options = {}) {
  const headers = {...options.headers};
  if (demo && token) headers.Authorization = 'Bearer ' + token;
  const request = {method: options.body === undefined ? 'GET' : 'POST', headers, signal: options.signal, cache: 'no-store'};
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    request.body = JSON.stringify(options.body);
  }
  const response = await fetch('/api/' + path, request);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const error = new Error(data.error || 'Request failed (' + response.status + ')');
    error.kind = response.status;
    if (response.status === 402) setAccess(false, 0);
    throw error;
  }
  return options.raw ? response : response.json();
}

function toast(message) {
  el('message').textContent = message;
  el('message').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el('message').hidden = true; }, 8500);
}

function note(message) {
  const item = document.createElement('li');
  item.textContent = message;
  el('log').prepend(item);
}

function setAccess(status, until) {
  active = status;
  expires = until;
  el('access').hidden = active && !showPlans;
  el('manage').hidden = !active || demo;
  el('sign-in').hidden = signedIn || demo || !configureAccount;
  el('sign-out').hidden = !signedIn || demo;
  el('redeem-form').hidden = !signedIn || demo || registrationState === 'pending';
  el('workspace').hidden = !active && !running;
  el('pass').textContent = active ?
    (demo ? 'Local test' : 'Access until ' + new Date(until * 1000).toLocaleString()) : 'Access locked';
  if (active && !(library.primary instanceof Set)) refresh().catch(e => toast(e.message));
}

function paymentLinks() {
  el('verify').hidden = !pending;
  el('checkout').hidden = !checkoutUrl;
  if (checkoutUrl) el('checkout').href = checkoutUrl;
}

async function checkAccess(initial = false) {
  if (demo && (!token || initial && !/^[\w-]{43}$/.test(token))) {
    token = (await api('register', {body: {}})).token;
    localStorage.setItem('gp-device', token);
  }
  let status;
  try { status = await api('status'); }
  catch (error) {
    if (error.kind !== 403) throw error;
    if (!demo) {
      signedIn = false;
      setAccess(false, 0);
      el('plans').querySelectorAll('button').forEach(button => { button.disabled = true; });
      el('pay-note').textContent = configureAccount ? 'Sign in to register, request a key or choose a paid pass.' : 'Google sign-in is awaiting store setup.';
      return;
    }
    if (!initial) throw error;
    token = (await api('register', {body: {}})).token;
    localStorage.setItem('gp-device', token);
    status = await api('status');
  }
  signedIn = true;
  registrationState = status.registration || 'new';
  if (!demo) {
    if (status.email) {
      el('registration-email').value = status.email;
      el('registration-email').readOnly = true;
    }
    el('registration-status').textContent = registrationState === 'pending'
      ? 'Registration awaiting owner approval · ' + status.requestId
      : registrationState === 'rejected' ? 'The last request was declined. Contact GamesPlanet or submit another key.'
      : registrationState === 'approved' ? 'Registration approved.' : '';
    const input = el('access-key');
    if (status.paymentKey && !input.value) input.value = status.paymentKey;
  }
  setAccess(status.active || demo, status.expires);
  el('plans').querySelectorAll('button').forEach(button => {
    button.disabled = !status.configured || button.dataset.plan === 'trial' && (status.trialUsed || status.active);
  });
  if (!status.configured && !active) el('pay-note').textContent = 'Payment checkout is awaiting store setup.';
}

async function beginCheckout(plan) {
  el('pay-note').textContent = 'Opening a secure payment link…';
  const order = await api('checkout', {body: {plan}});
  if (order.paid) {
    await checkAccess();
    el('pay-note').textContent = 'Payment verified. Submit the registration form with your key.';
    return;
  }
  pending = order.id;
  checkoutUrl = order.url;
  localStorage.setItem('gp-payment', pending);
  localStorage.setItem('gp-checkout', checkoutUrl);
  paymentLinks();
  el('pay-note').textContent = 'Open checkout, pay, then return here and select Check payment.';
}

async function verify() {
  if (!pending) return;
  const result = await api('confirm', {body: {id: pending}});
  if (result.state !== 'pending') {
    pending = '';
    checkoutUrl = '';
    localStorage.removeItem('gp-payment');
    localStorage.removeItem('gp-checkout');
    paymentLinks();
  }
  if (result.state === 'paid') {
    await checkAccess();
    el('pay-note').textContent = 'Payment verified. Your key is ready in the registration form.';
    toast('Payment verified. Submit registration for owner approval.');
  } else {
    el('pay-note').textContent = result.state === 'pending'
      ? 'Payment is pending. Check again after checkout.' : 'Payment link ' + result.state + '. Select a plan to try again.';
  }
}

function renderConfig(config) {
  demo = config.demo;
  configureAccount = config.accountConfigured;
  if (config.whatsapp && !demo) {
    const link = el('whatsapp-key');
    link.href = 'https://wa.me/' + config.whatsapp + '?text=' +
      encodeURIComponent('Sat Sri Akal, I would like a GamesPlanet PS2 USB registration key.');
    link.hidden = false;
  }
  for (const [id, [label, price]] of Object.entries(config.plans)) {
    const button = document.createElement('button');
    button.dataset.plan = id;
    button.disabled = true;
    const title = document.createElement('b');
    title.textContent = '₹' + price.toLocaleString('en-IN');
    button.append(title, label);
    button.addEventListener('click', () => {
      button.disabled = true;
      beginCheckout(id).catch(error => { el('pay-note').textContent = error.message; }).finally(() => { button.disabled = false; });
    });
    el('plans').append(button);
  }
  config.channels.forEach((url, index) => {
    const link = document.createElement('a');
    link.href = url;
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = new URL(url).pathname.startsWith('/@') ? new URL(url).pathname.slice(1) : 'YouTube channel ' + (index + 1);
    el('channels').append(link);
  });
}

function sourceFor(name) {
  const k = slug(name);
  const preferred = el('library').value;
  if (preferred !== 'archive' && library.primary?.has(k)) return 'primary';
  if (preferred !== 'primary' && library.archive?.has(k)) return 'archive';
  return '';
}

function row(name, subtext, bytes, selected, disabled, callback) {
  const item = el('row').content.firstElementChild.cloneNode(true);
  const checkbox = item.querySelector('input');
  checkbox.checked = selected;
  checkbox.disabled = disabled;
  checkbox.addEventListener('change', () => callback(checkbox.checked));
  item.querySelector('strong').textContent = name;
  item.querySelector('small').textContent = subtext;
  item.querySelector('.size').textContent = bytes;
  return item;
}

function filtered() {
  const query = el('search').value.trim().toLowerCase();
  return catalog.filter(g => (!query || g.name.toLowerCase().includes(query) || g.gameID.toLowerCase().includes(query))
    && (!el('available').checked || sourceFor(g.name)));
}

function controls() {
  const queue = catalog.filter(game => chosen.has(game.name) && sourceFor(game.name));
  el('start').disabled = running || usbBusy || !drive || !queue.length;
  el('pause').disabled = !running;
  el('stop').disabled = !running || cancellation?.signal.aborted;
  el('pause').textContent = paused ? 'Resume' : 'Pause';
  el('choose').disabled = running || usbBusy;
  el('rescan').disabled = running || usbBusy || !drive;
  el('covers').disabled = running || usbBusy || !drive || !installed.length;
  el('verify-games').disabled = running || usbBusy || !drive || !usbChosen.size;
  el('remove-usb').disabled = running || usbBusy || !drive || !usbChosen.size;
  el('selected').textContent = queue.length + ' selected · ' +
    queue.reduce((sum, game) => sum + game.size, 0).toFixed(2) + ' GB estimated';
}

function renderCatalog() {
  const list = document.createDocumentFragment();
  for (const game of filtered()) {
    const source = sourceFor(game.name);
    list.append(row(displayName(game.name), source === 'primary' ? 'Store PC' : source === 'archive' ? 'Archive' : 'Unavailable',
      game.sizeLabel, chosen.has(game.name) && !!source, !source, checked => {
        if (checked) chosen.add(game.name); else chosen.delete(game.name);
        controls();
      }));
  }
  if (!list.childNodes.length) {
    const message = document.createElement('p');
    message.className = 'empty';
    message.textContent = 'No games match this filter.';
    list.append(message);
  }
  el('games').replaceChildren(list);
  el('catalog-info').textContent = catalog.length + ' titles · Primary PC ' +
    (library.primaryOnline ? 'online' : 'offline') + ' · ' + (library.archive?.size ?? 0) + ' archive titles' +
    (refreshed ? ' · Synced ' + new Date(refreshed * 1000).toLocaleDateString() : ' · Saved catalog');
  controls();
}

async function refresh(force = false) {
  const snapshot = await api(force ? 'sync' : 'catalog', force ? {body: {}} : {});
  catalog = snapshot.games;
  refreshed = snapshot.updated;
  const availability = await api('libraries');
  library = {...availability, primary: new Set(availability.primary), archive: new Set(availability.archive)};
  renderCatalog();
  if (force) {
    const snapshotLater = await api('catalog');
    if (snapshotLater.updated !== refreshed) {
      catalog = snapshotLater.games;
      refreshed = snapshotLater.updated;
      renderCatalog();
    }
  }
}

async function helper(path, payload) {
  const options = payload === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'text/plain'}, body: JSON.stringify(payload),
  };
  const result = await fetch('http://127.0.0.1:8741/' + path, {...options, signal: AbortSignal.timeout(12000)});
  if (!result.ok) throw new Error('Windows USB tools could not check this drive');
  return result.json();
}

async function metrics() {
  if (!drive) return;
  paired = null;
  try {
    const handle = windows ? await maybeHandle(drive, 'GPUSB.PAIR') : null;
    if (handle) {
      const file = await handle.getFile();
      if (file.size === 32) paired = (await file.text()).trim();
    }
    if (paired) {
      const info = await helper('metrics?pair=' + encodeURIComponent(paired));
      el('total').textContent = fmt(info.total);
      el('used').textContent = fmt(info.total - info.free);
      el('free').textContent = fmt(info.free);
      el('drive').textContent = drive.name + ' · ' + info.fs;
      return info;
    }
  } catch { paired = null; }
  el('total').textContent = '–';
  el('free').textContent = '–';
  el('used').textContent = fmt(installed.reduce((sum, game) => sum + game.size, 0)) + ' games';
  return null;
}

function renderUSB() {
  usbChosen.clear();
  el('installed').textContent = installed.length;
  const list = document.createDocumentFragment();
  for (const game of installed) {
    list.append(row(game.name, [game.serial, game.health].filter(Boolean).join(' · '), fmt(game.size), false, false, checked => {
      if (checked) usbChosen.add(game.id); else usbChosen.delete(game.id);
      controls();
    }));
  }
  el('usb-list').replaceChildren(list);
  controls();
}

async function rescan() {
  if (!drive) return;
  const data = await scan(drive);
  installed = data.games;
  renderUSB();
  await metrics();
  controls();
}

async function verifyGames() {
  const refs = await api('references');
  const games = installed.filter(game => usbChosen.has(game.id));
  for (const game of games) {
    if (!game.serial || !game.health.startsWith('PS2 structure')) continue;
    const matches = refs.filter(ref => ref.serial === game.serial || (!ref.serial && slug(ref.name) === slug(game.name)));
    if (!matches.length) {
      game.health = 'PS2 structure OK · No trusted hash';
      continue;
    }
    el('drive').textContent = 'Verifying ' + game.name + '…';
    const sha = new Sha256();
    for (const handle of game.handles) {
      const file = await handle.getFile();
      for (let offset = 0; offset < file.size; offset += 4 * 1024 ** 2) {
        sha.update(new Uint8Array(await file.slice(offset, offset + 4 * 1024 ** 2).arrayBuffer()));
      }
    }
    const digest = sha.hex();
    game.health = matches.some(ref => ref.sha256 === digest) ? 'Matches trusted SHA-256' : 'Modified or corrupted · Hash differs';
  }
  renderUSB();
  el('drive').textContent = drive.name;
  await metrics();
  toast('Verification completed for ' + games.length + ' checked games.');
}

async function choose() {
  if (!window.showDirectoryPicker) throw new Error('Open this app in a current version of Chrome or Edge with USB folder access.');
  const selected = await window.showDirectoryPicker({mode: 'readwrite', id: 'gp-usb'});
  usbBusy = true;
  controls();
  drive = selected;
  installed = [];
  usbChosen.clear();
  el('usb-list').replaceChildren();
  el('drive').textContent = drive.name;
  el('installed').textContent = '–';
  try { await rescan(); } finally { usbBusy = false; controls(); }
}

async function syncArt(signal) {
  if (!drive || !installed.length) return 0;
  const art = await drive.getDirectoryHandle('ART', {create: true});
  const existing = new Set();
  for await (const entry of art.values()) {
    if (entry.kind === 'file') existing.add(entry.name.toUpperCase());
  }
  const serials = new Set(installed.map(game => game.serial).filter(Boolean));
  let copied = 0;
  for (const id of serials) {
    signal?.throwIfAborted();
    if (existing.has(id + '_COV.JPG') || existing.has(id + '_COV.PNG')) continue;
    let response;
    try { response = await api('cover/' + id, {raw: true, signal}); }
    catch (error) {
      if (signal?.aborted || error.kind === 402) throw error;
      note(id + ' · ' + (error.kind === 404 ? 'Cover unavailable' : 'Cover download failed'));
      continue;
    }
    const blob = await response.blob();
    const ext = response.headers.get('X-Cover-Extension');
    if (!['png', 'jpg'].includes(ext) || blob.size > 3 * 1024 ** 2) continue;
    const target = id + '_COV.' + ext;
    const file = await art.getFileHandle(target, {create: true});
    let output;
    try {
      output = await file.createWritable();
      await output.write(blob);
      await output.close();
      copied++;
    } catch (error) {
      if (output) await output.abort().catch(() => {});
      await art.removeEntry(target).catch(() => {});
      note(id + ' · Could not save cover: ' + error.message);
    }
  }
  return copied;
}

async function allowProgress(signal) {
  while (paused) { signal.throwIfAborted(); await pauseFor(150); }
  signal.throwIfAborted();
}

async function install(game, source, signal) {
  const name = displayName(game.name);
  el('progress').value = 0;
  el('progress-label').textContent = 'Preparing and checking ' + name + '…';
  const job = await api('prepare', {body: {name: game.name, source}, signal});
  let data;
  for (;;) {
    await allowProgress(signal);
    data = await api('job/' + job.id, {signal});
    if (data.ready) break;
    await pauseFor(800);
  }
  if (installed.some(item => item.serial === data.serial)) {
    note(name + ' · Already present. A damaged duplicate can be removed from the USB list.');
    return false;
  }
  const altered = data.health === 'hash_mismatch';
  if (altered && !window.confirm(name + ' differs from your reference SHA-256. Copy this image anyway?')) {
    note(name + ' · Skipped because its SHA-256 differs');
    return false;
  }
  const info = await metrics();
  if (info && info.free < data.size) throw new Error('Insufficient USB space for ' + name);
  const parts = Math.ceil(data.size / PART_SIZE);
  const entry = record(oplName(game.name), data.serial, parts, data.media);
  const names = Array.from({length: parts}, (_, i) => partName(entry, i));
  const existingFiles = new Set();
  for await (const file of drive.values()) existingFiles.add(file.name.toLowerCase());
  if (names.some(file => existingFiles.has(file.toLowerCase())))
    throw new Error('Existing USB part would be overwritten. Remove the old parts manually first.');
  const current = await ulConfig(drive);
  const created = [];
  const fullHash = new Sha256();
  let output;
  let offset = 0;
  try {
    for (let part = 0; part < names.length; part++) {
      await allowProgress(signal);
      const file = await drive.getFileHandle(names[part], {create: true});
      created.push(names[part]);
      output = await file.createWritable();
      const end = Math.min((part + 1) * PART_SIZE, data.size);
      while (offset < end) {
        await allowProgress(signal);
        const last = Math.min(offset + 4 * 1024 ** 2, end) - 1;
        const result = await api('bytes/' + job.id, {signal, raw: true,
          headers: {Range: 'bytes=' + offset + '-' + last, ...(altered ? {'X-GP-Allow-Modified': 'yes'} : {})}});
        const block = await result.arrayBuffer();
        const checksum = [...new Uint8Array(await crypto.subtle.digest('SHA-256', block))]
          .map(byte => byte.toString(16).padStart(2, '0')).join('');
        if (result.status !== 206 || result.headers.get('Content-Range') !== 'bytes ' + offset + '-' + last + '/' + data.size ||
            block.byteLength !== last - offset + 1 || checksum !== result.headers.get('X-Chunk-SHA256')) {
          throw new Error('Transfer checksum failed');
        }
        await allowProgress(signal);
        fullHash.update(new Uint8Array(block));
        await output.write(block);
        offset += block.byteLength;
        el('progress').value = offset / data.size * 100;
        el('progress-label').textContent = name + ' · ' + fmt(offset) + ' / ' + fmt(data.size) +
          ' · Part ' + (part + 1) + ' / ' + parts;
      }
      await output.close();
      output = null;
    }
    await allowProgress(signal);
    if (fullHash.hex() !== data.sha256) throw new Error('Full ISO checksum failed');
    const latest = await ulConfig(drive);
    if (latest.length !== current.length || latest.some((r, i) => r.some((value, j) => value !== current[i][j])))
      throw new Error('ul.cfg changed during the transfer');
    await saveConfig(drive, [...latest, entry]);
    installed.push({serial: data.serial, size: data.size});
    chosen.delete(game.name);
    note(name + ' · ' + parts + ' part' + (parts === 1 ? '' : 's') +
      ' · ' + (data.health === 'verified' ? 'Reference verified' : altered ? 'Reference differs' : 'PS2 structure checked'));
    return true;
  } catch (error) {
    if (output) await output.abort().catch(() => {});
    let leftover = 0;
    for (const filename of created) {
      try { await drive.removeEntry(filename); } catch { leftover++; }
    }
    if (leftover) note(name + ' · USB unplugged or access lost. ' + leftover + ' partial file(s) may need removal.');
    throw error;
  }
}

async function soundReady() {
  if (!window.AudioContext) return;
  audio ??= new AudioContext();
  await audio.resume();
}

async function completed(message) {
  toast(message);
  if (audio?.state === 'running') {
    const start = audio.currentTime;
    for (const [index, frequency] of [660, 880, 1100].entries()) {
      const oscillator = audio.createOscillator();
      const volume = audio.createGain();
      oscillator.frequency.value = frequency;
      oscillator.connect(volume).connect(audio.destination);
      volume.gain.setValueAtTime(.11, start + index * .12);
      volume.gain.exponentialRampToValueAtTime(.001, start + index * .12 + .16);
      oscillator.start(start + index * .12);
      oscillator.stop(start + index * .12 + .17);
    }
  }
  if (window.Notification?.permission === 'granted' && 'serviceWorker' in navigator) {
    const registration = await navigator.serviceWorker.getRegistration();
    registration?.showNotification('GamesPlanet PS2 USB',
      {body: message, icon: '/icon.svg'}).catch(() => {});
  }
}

async function start() {
  if (!drive || running || usbBusy) return;
  soundReady().catch(() => {});
  const queue = catalog.filter(game => chosen.has(game.name) && sourceFor(game.name)).map(game => [game, sourceFor(game.name)]);
  if (!queue.length) return;
  const lockName = 'gp-writer-' + drive.name;
  const copy = async () => {
    running = true;
    paused = false;
    cancellation = new AbortController();
    const signal = cancellation.signal;
    let successes = 0;
    let failed = 0;
    controls();
    try {
      await rescan();
      for (const [game, source] of queue) {
        try { if (await install(game, source, signal)) successes++; }
        catch (error) {
          if (signal.aborted || error.kind === 402) throw error;
          note(displayName(game.name) + ' · ' + error.message);
          if (source === 'primary' && el('library').value === 'any' && library.archive.has(slug(game.name))) {
            note(displayName(game.name) + ' · Trying archive');
            try {
              if (await install(game, 'archive', signal)) successes++;
              continue;
            } catch (archiveError) {
              if (signal.aborted || archiveError.kind === 402) throw archiveError;
              note(displayName(game.name) + ' · Archive: ' + archiveError.message);
            }
          }
          failed++;
        }
      }
      await rescan();
      el('progress-label').textContent = 'Syncing missing OPL covers…';
      const covers = await syncArt(signal);
      if (paired) {
        try {
          const result = await helper('fragmentation', {pair: paired});
          note(result.checked + ' files checked · ' + result.fragmented + ' fragmented · ' + result.unavailable + ' unreadable');
        } catch { note('Windows fragmentation check unavailable'); }
      }
      const message = successes + ' copied · ' + covers + ' new covers' + (failed ? ' · ' + failed + ' failed' : '');
      el('progress-label').textContent = message;
      if (successes) await completed(message);
    } catch (error) {
      if (signal.aborted) { el('progress-label').textContent = 'Stopped · ' + successes + ' completed'; toast('Copy stopped.'); }
      else { el('progress-label').textContent = error.message; toast(error.message); }
      await rescan().catch(() => {});
    } finally {
      running = false;
      paused = false;
      cancellation = null;
      el('workspace').hidden = !active;
      renderCatalog();
    }
  };
  if (navigator.locks) {
    return navigator.locks.request(lockName, {ifAvailable: true}, lock => {
      if (!lock) throw new Error('This USB is already open for copying in another app tab.');
      return copy();
    });
  }
  return copy();
}

function bind(id, event, fn) {
  el(id).addEventListener(event, () => Promise.resolve().then(fn).catch(error => {
    if (error.name !== 'AbortError') toast(error.message);
  }));
}
async function exclusive(fn, writes = false) {
  if (running || usbBusy) return;
  usbBusy = true;
  controls();
  try {
    if (writes && navigator.locks && drive) {
      return await navigator.locks.request('gp-writer-' + drive.name, {ifAvailable: true}, lock => {
        if (!lock) throw new Error('This USB is already in use in another app tab.');
        return fn();
      });
    }
    return await fn();
  } finally { usbBusy = false; controls(); }
}

el('redeem-form').addEventListener('submit', async event => {
  event.preventDefault();
  const input = el('access-key');
  const button = el('redeem-key');
  const message = el('key-note');
  button.disabled = true;
  message.textContent = 'Submitting registration…';
  try {
    const result = await api('register-customer', {body: {
      name: el('registration-name').value, email: el('registration-email').value,
      mobile: el('registration-mobile').value, code: input.value,
    }});
    input.value = '';
    message.textContent = '';
    showPlans = false;
    registrationState = result.status;
    el('registration-status').textContent = 'Registration awaiting owner approval · ' + result.id;
    el('redeem-form').hidden = true;
    toast('Registration submitted. GamesPlanet will review it.');
    await checkAccess().catch(() => {});
  } catch (error) {
    message.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
bind('verify', 'click', verify);
bind('manage', 'click', () => { showPlans = !showPlans; setAccess(active, expires); });
bind('sign-out', 'click', async () => {
  if (running) throw new Error('Finish or stop copying before signing out');
  await api('logout', {body: {}});
  localStorage.removeItem('gp-payment');
  localStorage.removeItem('gp-checkout');
  location.reload();
});
el('choose').addEventListener('click', () => choose().catch(e => { if (e.name !== 'AbortError') toast(e.message); }));
bind('rescan', 'click', () => exclusive(rescan));
bind('sync', 'click', async () => { await refresh(true); toast('Libraries refreshed. Catalog sync runs in the background.'); });
bind('library', 'change', renderCatalog);
bind('search', 'input', renderCatalog);
bind('available', 'change', renderCatalog);
bind('mark', 'click', () => {
  filtered().filter(game => sourceFor(game.name)).forEach(game => chosen.add(game.name));
  renderCatalog();
});
bind('clear', 'click', () => { chosen.clear(); renderCatalog(); });
bind('remove-usb', 'click', () => exclusive(async () => {
  const games = installed.filter(game => usbChosen.has(game.id));
  if (!games.length || !confirm('Delete ' + games.length + ' checked game(s) from ' + drive.name + '?')) return;
  try { await removeGames(drive, games); toast(games.length + ' game(s) removed'); }
  finally { await rescan(); }
}, true));
bind('verify-games', 'click', () => exclusive(verifyGames));
bind('covers', 'click', () => exclusive(async () => toast(await syncArt() + ' new covers saved'), true));
el('start').addEventListener('click', () => start().catch(error => toast(error.message)));
bind('pause', 'click', () => { paused = !paused; controls(); });
bind('stop', 'click', () => { cancellation?.abort(); controls(); });
el('enable-notifications').addEventListener('click', () => {
  soundReady().catch(() => {});
  window.Notification?.requestPermission().then(p => toast(p === 'granted' ? 'Copy notifications enabled' : 'In-app alerts and bell are available'));
});
window.addEventListener('beforeunload', event => { if (running) { event.preventDefault(); event.returnValue = ''; } });
el('helper').hidden = !windows;
if (windows) el('platform').textContent =
  'Open Windows USB tools to format or pair the drive. Pairing enables capacity and automatic fragmentation checks.';
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

(async () => {
  renderConfig(await api('config'));
  paymentLinks();
  await checkAccess(true);
  if (pending && signedIn) verify().catch(() => {});
  setInterval(() => {
    if (signedIn && !demo) checkAccess().catch(() => { if (active && Date.now() / 1000 >= expires) setAccess(false, 0); });
    if (active) api('catalog').then(snapshot => {
      if (snapshot.updated !== refreshed) { catalog = snapshot.games; refreshed = snapshot.updated; renderCatalog(); }
    }).catch(() => {});
  }, 30000);
})().catch(error => { el('pay-note').textContent = error.message; setAccess(false, 0); });
