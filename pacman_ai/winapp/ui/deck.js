// Pakman deck: the top rail's page drawers and the live column. Same rules as app.js: no inline code, textContent only.
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const sets = [...document.querySelectorAll('nav .navset')];

  // ---- drawers: a group opens a wide panel of its pages, each with one line on what it is for
  function close(except){
    for(const s of sets){ if(s === except) continue; s.classList.remove('open'); const h = s.querySelector('.navhead'); if(h) h.setAttribute('aria-expanded','false') }
  }
  function open(s, focusFirst){
    close(s); s.classList.add('open'); s.querySelector('.navhead').setAttribute('aria-expanded','true');
    if(focusFirst){ const t = s.querySelector('.drawer .tab'); if(t) t.focus() }
  }
  for(const s of sets){
    const head = s.querySelector('.navhead');
    head.addEventListener('click', e => { e.stopPropagation(); s.classList.contains('open') ? close() : open(s, false) });
    head.addEventListener('keydown', e => { if(e.key === 'ArrowDown'){ e.preventDefault(); open(s, true) } });
    const items = [...s.querySelectorAll('.drawer .tab')];
    items.forEach((t, i) => {
      t.addEventListener('click', () => close());
      t.addEventListener('keydown', e => {
        if(e.key === 'ArrowDown' || e.key === 'ArrowRight'){ e.preventDefault(); items[(i + 1) % items.length].focus() }
        else if(e.key === 'ArrowUp' || e.key === 'ArrowLeft'){ e.preventDefault(); items[(i - 1 + items.length) % items.length].focus() }
        else if(e.key === 'Escape'){ e.preventDefault(); close(); head.focus() }
      });
    });
  }
  document.addEventListener('click', e => { if(!e.target.closest('nav .navset')) close() });
  document.addEventListener('keydown', e => { if(e.key === 'Escape') close() });

  // the group of the page you're on is lit, so you can see where you are with the drawers shut
  function markGroup(){
    for(const s of sets) s.classList.toggle('here', !!s.querySelector('.tab.on'));
    const on = document.querySelector('nav .tab.on');
    const title = on ? (on.querySelector('.tabname') || on).textContent : '';
    document.body.dataset.page = on ? on.dataset.tab : '';
    if(title) document.title = 'Pakman - ' + title;
  }
  new MutationObserver(markGroup).observe(document.querySelector('nav'), {subtree: true, attributes: true, attributeFilter: ['class']});
  markGroup();

  // ---- live column: real numbers from /api/app/system and /api/app/live, nothing invented
  const pct = v => (typeof v === 'number' && isFinite(v)) ? Math.max(0, Math.min(100, v)) : null;
  function gauge(id, v, text){
    const bar = $(id + '-bar'), n = $(id); if(!bar || !n) return;
    const p = pct(v);
    bar.style.width = p === null ? '0%' : p + '%';
    bar.parentElement.classList.toggle('hot', p !== null && p >= 90);
    n.textContent = p === null ? 'not available' : (text || Math.round(p) + '%');
  }
  function clock(){
    const d = new Date();
    $('lv-time').textContent = d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
    $('lv-date').textContent = d.toLocaleDateString([], {weekday: 'long', day: 'numeric', month: 'long'});
  }
  const visible = () => !document.hidden && !document.body.classList.contains('jvbody');
  async function system(){
    if(!visible()) return;
    try{
      const r = await fetch('/api/app/system'); if(!r.ok) return; const d = await r.json();
      gauge('lv-cpu', d.cpu); gauge('lv-mem', d.mem_pct, d.mem_pct != null ? Math.round(d.mem_pct) + '%' + (d.mem ? ' - ' + d.mem : '') : '');
      gauge('lv-disk', d.disk_pct, d.disk_pct != null ? Math.round(d.disk_pct) + '% full' + (d.disk_free ? ', ' + d.disk_free + ' free' : '') : '');
      const ai = d.ai || {};
      $('lv-brain').textContent = ai.model ? ai.model + (ai.running ? '' : ' (Ollama not running)') : 'no local model set';
      $('lv-brain').classList.toggle('warn', !!ai.model && !ai.running);
      $('lv-voice').textContent = d.voice && d.voice.running ? 'Listening' : 'Off';
      $('lv-net').textContent = d.online === true ? 'Online' : d.online === false ? 'Offline' : 'Checking';
      $('lv-net').classList.toggle('warn', d.online === false);
    }catch(e){}
  }
  async function live(){
    if(!visible()) return;
    try{
      const r = await fetch('/api/app/live'); if(!r.ok) return; const d = await r.json();
      const st = $('lv-status');
      st.textContent = d.busy ? (String(d.live || '').trim().slice(-90) || 'Working') : 'Ready';
      st.classList.toggle('busy', !!d.busy);
    }catch(e){}
  }
  if($('deck-live')){
    clock(); setInterval(clock, 15000); system(); setInterval(system, 4000); live(); setInterval(live, 1500);
    // leaving the Pakman screen: fill the column straight away instead of at the next tick
    new MutationObserver(() => { if(visible()){ system(); live() } }).observe(document.body, {attributes: true, attributeFilter: ['class']});
  }
})();
