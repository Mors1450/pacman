// Pakman phone companion. Served only to your own network over HTTPS; every API call after login is signed with HMAC-SHA256
// (method, path, timestamp, nonce, body hash) using a session key that lives only in this page's memory. textContent only.
'use strict';
const $ = id => document.getElementById(id);
const enc = new TextEncoder();
let sess = null, offset = 0, since = 0, timer = null;

function b64u(s){ s = s.replace(/-/g,'+').replace(/_/g,'/'); while(s.length % 4) s += '='; return Uint8Array.from(atob(s), c => c.charCodeAt(0)) }
function hex(buf){ return Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2,'0')).join('') }
function nonce(){ const a = new Uint8Array(18); crypto.getRandomValues(a); return btoa(String.fromCharCode(...a)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'') }
function saved(){ try{ return JSON.parse(localStorage.getItem('pakman_device') || 'null') }catch(e){ return null } }
function conn(t, ok){ const c = $('conn'); c.textContent = t; c.className = 'pill ' + (ok ? 'ok' : 'bad') }

async function plain(path, body){
  const r = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body), credentials:'omit', cache:'no-store'});
  const d = await r.json().catch(() => ({}));
  if(!r.ok) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}

async function signed(method, path, body){
  if(!sess) throw new Error('not connected');
  const text = body === undefined ? '' : JSON.stringify(body);
  const ts = String(Math.floor(Date.now()/1000) + offset), n = nonce();
  const bh = hex(await crypto.subtle.digest('SHA-256', enc.encode(text)));
  const sig = hex(await crypto.subtle.sign('HMAC', sess.key, enc.encode(method + '\n' + path + '\n' + ts + '\n' + n + '\n' + bh)));
  const h = {'X-PM-Session':sess.id, 'X-PM-Ts':ts, 'X-PM-Nonce':n, 'X-PM-Sig':sig};
  if(text) h['Content-Type'] = 'application/json';
  const r = await fetch(path, {method, headers:h, body:text || undefined, credentials:'omit', cache:'no-store'});
  const d = await r.json().catch(() => ({}));
  if(r.status === 401){ sess = null; throw new Error('unauthorized') }
  if(!r.ok && !('ok' in d)) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}

async function login(){
  const dev = saved();
  if(!dev){ show(false); return }
  try{
    const d = await plain('/api/session', {device:dev.device, secret:dev.secret});
    offset = d.server_time - Math.floor(Date.now()/1000);
    const key = await crypto.subtle.importKey('raw', b64u(d.key), {name:'HMAC', hash:'SHA-256'}, false, ['sign']);
    sess = {id:d.session, key};
    conn('connected', true); show(true); poll();
  }catch(e){
    conn('not connected', false);
    if(e.message === 'unauthorized'){ localStorage.removeItem('pakman_device'); show(false); $('p-out').textContent = 'This phone is no longer paired. Pair it again.' }
    else { setTimeout(login, 5000) }
  }
}

function show(paired){ $('pair').hidden = paired; $('main').hidden = !paired; if(!paired) conn('not paired', false) }

function card(cls){ const d = document.createElement('div'); d.className = 'card ' + (cls || ''); return d }
function line(tag, text, cls){ const e = document.createElement(tag); e.textContent = text; if(cls) e.className = cls; return e }

function render(st){
  $('estop-state').textContent = st.estop ? 'Emergency Stop is ON. Resume at the PC.' : '';
  $('estop-state').className = 'msg ' + (st.estop ? 'bad' : '');
  $('me').textContent = st.device ? ('Paired as “' + st.device + '”.') : '';
  const ap = $('approvals'); ap.replaceChildren();
  if(!st.approvals.length) ap.appendChild(line('div', 'Nothing to approve.', 'dim'));
  for(const a of st.approvals){
    const c = card(a.level >= 3 ? 'lvl3' : '');
    c.appendChild(line('div', a.tool + (a.from_pc ? ' (waiting at the PC)' : ''), 'tool'));
    c.appendChild(line('pre', a.summary));
    c.appendChild(line('div', 'Why: ' + a.reason + ' · expires in ' + a.expires_in + ' s', 'dim'));
    const ok = line('button', 'Allow', 'primary'), no = line('button', 'Deny', 'danger');
    const out = line('div', '', 'msg');
    const answer = async yes => { ok.disabled = no.disabled = true; try{ const r = await signed('POST', '/api/approve', {id:a.id, approve:yes, digest:a.digest}); out.textContent = r.message || (r.ok ? 'done' : 'failed') }catch(e){ out.textContent = e.message } };
    ok.addEventListener('click', () => answer(true)); no.addEventListener('click', () => answer(false));
    c.append(ok, no, out); ap.appendChild(c);
  }
  const an = $('answers'); an.replaceChildren();
  for(const r of st.requests.slice().reverse()){ const c = card(); c.appendChild(line('div', r.text, 'tool')); c.appendChild(line('pre', r.status === 'running' ? 'working…' : r.answer)); an.appendChild(c) }
  const tk = $('tasks'); tk.replaceChildren();
  if(!st.tasks.length) tk.appendChild(line('div', 'No tasks yet.', 'dim'));
  for(const t of st.tasks) tk.appendChild(line('div', '#' + t.id + ' ' + t.title + ' — ' + t.status + ' (' + t.secs + ' s)'));
  const nt = $('notes');
  if(st.notes.length && nt.firstChild && nt.firstChild.className === 'dim') nt.replaceChildren();
  for(const n of st.notes){ since = Math.max(since, n.ts); nt.prepend(line('div', n.title + ': ' + n.text)) }
}

async function poll(){
  clearTimeout(timer);
  try{ render(await signed('GET', '/api/status?since=' + since)); conn('connected', true) }
  catch(e){ conn('reconnecting…', false); if(!sess){ login(); return } }
  timer = setTimeout(poll, document.hidden ? 15000 : 3000);
}

// Opened from the PC's QR code: https://<pc>/#pair=CODE&fp=<first 16 hex of the certificate SHA-256>. The fragment is never
// sent to any server; it's read here once and then removed from the address bar.
const fromQR = (() => { const h = new URLSearchParams(location.hash.slice(1)); const code = (h.get('pair') || '').toUpperCase().replace(/[^A-Z0-9-]/g, '');
  const fp = (h.get('fp') || '').toUpperCase().replace(/[^0-9A-F]/g, '').slice(0, 16);
  if(location.hash) history.replaceState(null, '', location.pathname + location.search);
  return {code, fp} })();
if(fromQR.code){ $('p-code').value = fromQR.code }
if(fromQR.fp){ const f = $('p-fp'); f.hidden = false; f.textContent = 'The certificate fingerprint should start with ' + fromQR.fp.match(/../g).join(':') + '. Check it in your browser\'s padlock / certificate details before pairing.' }

async function checkCode(secret){              // same 6 digits the PC lists next to this phone (blueprint 472)
  const key = await crypto.subtle.importKey('raw', b64u(secret), {name:'HMAC', hash:'SHA-256'}, false, ['sign']);
  const d = new Uint8Array(await crypto.subtle.sign('HMAC', key, enc.encode('pakman-device-check')));
  const n = ((d[0] << 24 >>> 0) + (d[1] << 16) + (d[2] << 8) + d[3]) % 1000000;
  const t = String(n).padStart(6, '0'); return t.slice(0, 3) + ' ' + t.slice(3);
}
async function showCheck(){ const s = saved(); if(!s || !s.secret) return; try{ $('me-check').textContent = 'Check code: ' + await checkCode(s.secret) + ' (the PC lists the same code next to this phone)' }catch(e){} }

$('p-go').addEventListener('click', async () => {
  const out = $('p-out'); out.textContent = 'Pairing…';
  try{
    const d = await plain('/api/pair', {code:$('p-code').value, name:$('p-name').value});
    const got = String(d.fingerprint || '').toUpperCase().replace(/[^0-9A-F]/g, '');
    if(fromQR.fp && !got.startsWith(fromQR.fp)){                // the PC we reached isn't the one whose QR code we scanned
      out.textContent = 'Not paired: this page belongs to a different certificate than the QR code. Check you are on your own Wi-Fi.';
      out.className = 'msg bad'; return;
    }
    localStorage.setItem('pakman_device', JSON.stringify({device:d.device, secret:d.secret}));
    $('p-code').value = ''; out.textContent = 'Paired. Check code: ' + await checkCode(d.secret) + ' (it should match the PC).'; login(); showCheck();
  }catch(e){ out.textContent = e.message; out.className = 'msg bad' }
});
showCheck();
$('ask-go').addEventListener('click', async () => {
  const t = $('ask').value.trim(); if(!t) return;
  try{ await signed('POST', '/api/ask', {text:t}); $('ask').value = ''; poll() }catch(e){ $('estop-state').textContent = e.message }
});
$('ask').addEventListener('keydown', e => { if(e.key === 'Enter') $('ask-go').click() });
$('estop').addEventListener('click', async () => { try{ await signed('POST', '/api/estop', {}); poll() }catch(e){ $('estop-state').textContent = e.message } });
$('unpair').addEventListener('click', async () => { try{ await signed('POST', '/api/unpair', {}) }catch(e){} localStorage.removeItem('pakman_device'); sess = null; show(false) });
$('panic').addEventListener('click', async () => { try{ await signed('POST', '/api/panic', {}) }catch(e){} localStorage.removeItem('pakman_device'); sess = null; show(false) });
document.addEventListener('visibilitychange', () => { if(!document.hidden && sess) poll() });
login();
