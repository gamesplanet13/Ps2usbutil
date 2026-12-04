const drive = document.getElementById('drive');
const status = document.getElementById('status');
const pair = document.getElementById('pair');
const format = document.getElementById('format');
let volumes = [];
let busy = false;
const fmt = bytes => (bytes / 1024 ** 3).toFixed(1) + ' GiB';
function controls() {
  pair.disabled = format.disabled = busy || !volumes.length;
}
async function request(path, data) {
  const response = await fetch(path, data ? {method: 'POST', headers: {'Content-Type': 'text/plain'},
    body: JSON.stringify(data)} : {});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}
async function refresh() {
  volumes = [];
  controls();
  volumes = await request('/volumes');
  drive.replaceChildren(...volumes.map((v, index) => {
    const option = document.createElement('option');
    option.value = index;
    option.textContent = [v.drive + ':', v.label || 'USB', v.fs || 'Unformatted', fmt(v.total), v.style].join(' · ');
    return option;
  }));
  status.textContent = volumes.length ? '' : 'No USB volumes with a drive letter are connected.';
  controls();
}
function run(fn) {
  return async () => {
    if (busy) return;
    busy = true;
    controls();
    try { await fn(); } catch (error) { status.textContent = error.message; }
    finally { busy = false; controls(); }
  };
}
document.getElementById('refresh').onclick = run(refresh);
pair.onclick = run(async () => {
  await request('/pair', volumes[+drive.value]);
  status.textContent = 'USB paired. Select its root folder in the GamesPlanet app.';
});
format.onclick = run(async () => {
  const volume = volumes[+drive.value];
  const required = 'ERASE ' + volume.drive + ':';
  const answer = prompt('All files on ' + volume.drive + ': ' + volume.label + ' will be erased. Type ' + required + ' to continue.');
  if (answer === null) return;
  if (answer !== required) throw new Error('Confirmation did not match.');
  status.textContent = 'Formatting ' + volume.drive + ': to FAT32…';
  await request('/format', {...volume, confirm: answer});
  await refresh();
  status.textContent = volume.drive + ': formatted to FAT32. Pair it again before selecting it in the app.';
});
run(refresh)();
