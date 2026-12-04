const el = id => document.getElementById(id);

async function request(path, body) {
  const response = await fetch('/api/admin/' + path, body === undefined ? {} :
    {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(data.error);
    error.status = response.status;
    throw error;
  }
  return data;
}

const label = text => {
  const node = document.createElement('p');
  node.textContent = text;
  return node;
};

async function refresh() {
  const filter = el('filter').value;
  const result = await request('registrations?status=' + encodeURIComponent(filter));
  el('login').hidden = true;
  el('workspace').hidden = false;
  const duration = el('duration');
  if (!duration.options.length) for (const [id, [name]] of Object.entries(result.plans)) {
    duration.add(new Option(id === 'trial' ? '1 hour' : name, id));
  }
  const list = el('requests');
  list.replaceChildren();
  for (const r of result.items) {
    const section = document.createElement('section');
    section.className = 'panel';
    const title = document.createElement('h3');
    title.textContent = r.name;
    section.append(title, label(r.email + ' · ' + r.mobile),
      label((r.paid ? 'Verified payment' : 'Owner-issued key') + ' · ' + result.plans[r.plan][0]),
      label('Request ' + r.id + ' · ' + new Date(r.submitted * 1000).toLocaleString()));
    if (filter === 'pending') {
      for (const [action, text] of [['approved', 'Approve'], ['rejected', 'Reject']]) {
        const button = document.createElement('button');
        button.textContent = text;
        button.addEventListener('click', () => run(async () => {
          for (const control of section.querySelectorAll('button')) control.disabled = true;
          try { await request('review', {id: r.id, action}); await refresh(); }
          finally { for (const control of section.querySelectorAll('button')) control.disabled = false; }
        }));
        section.append(button, ' ');
      }
    }
    list.append(section);
  }
  if (!result.items.length) list.append(label('No ' + filter + ' requests.'));
}

async function run(action) {
  el('status').textContent = '';
  try { await action(); }
  catch (error) {
    if (error.status === 403) {
      el('login').hidden = false;
      el('workspace').hidden = true;
    }
    el('status').textContent = error.message;
  }
}

el('login').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    await request('login', {password: el('password').value});
    el('password').value = '';
    await refresh();
  });
};
el('issue').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const result = await request('issue-key', {plan: el('duration').value});
    el('key').textContent = result.code + ' · Reference ' + result.reference;
  });
};
el('filter').onchange = () => run(refresh);
el('refresh').onclick = () => run(refresh);
el('logout').onclick = () => run(async () => { await request('logout', {}); location.reload(); });
run(refresh);
