// Pakman's floating mini-bar: state, live caption, a text box and a stop button. Same server, same token as the main window.
const $ = id => document.getElementById(id);
async function call(path, body){
  const r = await fetch(path, body===undefined ? {} : {method:'POST', headers:{'X-PacMan':'1','Content-Type':'application/json'}, body:JSON.stringify(body)});
  if(!r.ok) throw new Error((await r.json().catch(()=>({}))).error || r.status);
  return r.json();
}
const LINE = {stopped:'emergency stop', speaking:'speaking', busy:'thinking…', listening:'listening', idle:'standing by', off:'voice off'};
async function tick(){
  let S; try{ S = await call('/api/app/state') }catch(e){ $('mstate').textContent='disconnected'; return }
  const v = S.voice||{};
  const st = S.estop ? 'stopped' : v.speaking ? 'speaking' : S.busy ? 'busy' : (v.running ? (v.listening ? 'listening' : 'idle') : 'off');
  $('mstate').textContent = LINE[st];
  $('morb').className = 'miniorb ' + (st==='speaking'||st==='busy'||st==='off' ? st : '');
  const last = (S.transcript||[]).filter(m=>m.who==='pacman').slice(-1)[0];
  $('mcap').textContent = v.speaking && v.saying ? v.saying : (st==='busy' && v.heard ? '“'+v.heard+'”' : (last ? last.text : 'Say “Hey Pakman” or type.'));
  $('mstop').classList.toggle('show', st==='speaking'||st==='busy');
}
$('mtext').addEventListener('keydown', async e => {
  if(e.key==='Enter' && e.target.value.trim()){ const t=e.target.value.trim(); e.target.value=''; $('mcap').textContent='…'; try{ await call('/api/app/send',{text:t}) }catch(err){ $('mcap').textContent=String(err.message||err) } }
  if(e.key==='Escape') window.close();
});
$('mstop').onclick = () => call('/api/app/voice',{action:'interrupt'}).catch(()=>{});
setInterval(tick, 600); tick();
