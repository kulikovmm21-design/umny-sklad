let TODAY = new Date(); TODAY.setHours(12,0,0,0); // настоящая дата; сервер присылает свою
let SEM_END = '2026-12-26';
const KEY = 'umny-sklad-ui'; // в браузере хранятся только настройки этого устройства: тема, стиль, шрифт, звук
const API = '/api';
let DEMO = false;
// ===== Google-таблица =====
// Вставьте между кавычками адрес веб-приложения из файла «Подключение Google-таблицы.txt».
// Тогда каждая заявка, выдача и возврат с любого телефона или компьютера сразу попадут в таблицу.
// Пока строка пустая, сайт никуда ничего не отправляет.
const SHEETS_URL = '';
const CATS = ['Инструмент','Электроника','Измерения','Макетирование'];
const ST_LABEL = {available:'На складе',issued:'Выдан',repair:'В ремонте',lost:'Утерян'};
// Группы ВИШ по расписанию РУТ (МИИТ), осень 2026
const GROUPS = {
  '1 курс':['ШАД-111','ШАД-112','ШАДк-111','ШЦТ-111','ШИН-171','ШМС-111','ШМС-112','ШТД-111','ШТА-171','ШТС-111'],
  '2 курс':['ШАД-211','ШЦТ-211','ШИН-271','ШМС-211','ШМС-212','ШТД-211','ШТА-271','ШТС-211','ШЭТ-211'],
  '3 курс':['ШАД-311','ШЦТ-311','ШМС-311','ШМС-312','ШТД-311','ШТС-311','ШЭТ-311'],
  '4 курс':['ШАД-411','ШЦТ-411','ШМС-411','ШМС-412','ШТД-411','ШТС-411']
};
const ALL_GROUPS = Object.values(GROUPS).flat();
// Пароли сотрудников и студентов хранятся только на сервере, в виде хеша. Здесь только имена для подписей в журнале.
let STAFF = {};
const ICONS = {
  'Инструмент':'<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  'Электроника':'<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>',
  'Измерения':'<rect x="2" y="7" width="20" height="10" rx="2"/><path d="M6 7v4M10 7v3M14 7v4M18 7v3"/>',
  'Макетирование':'<path d="M3 21l6-6M9 15l9-9 3 3-9 9-4 1z"/>'
};
const icon = cat => `<svg viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[cat]||''}</svg>`;

const esc = s => String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// YYYY-MM-DD разбираем как местную дату (new Date('2026-10-09') — это полночь UTC, в западных часовых поясах сдвигается на день)
const toDate = d => typeof d==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(d) ? new Date(d+'T00:00:00') : new Date(d);
const ymd = x => x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');
const dstr = d => { const x=toDate(d); return String(x.getDate()).padStart(2,'0')+'.'+String(x.getMonth()+1).padStart(2,'0'); };
const dtstr = d => { const x=new Date(d); return dstr(x)+' '+String(x.getHours()).padStart(2,'0')+':'+String(x.getMinutes()).padStart(2,'0'); };
const addDays = (d,n) => { const x=toDate(d); x.setDate(x.getDate()+n); return ymd(x); };
// Демо «живёт» в дне TODAY: дата из TODAY, время текущее. Иначе журнал писал реальную дату, а сроки и аналитика считались от TODAY.
const now = () => new Date();
const school = g => g.split('-')[0].replace(/к$/,'');

// Данные склада живут на сервере; здесь только копия для показа. Изменения идут запросами к серверу.
let S={items:[],students:[],log:[],requests:[],staff:[]};
const bk={handle:null,state:'off',last:null,err:'',timer:null}; // автосохранение в Excel-файл
let UI={sound:true};
try{ UI=Object.assign(UI,JSON.parse(localStorage.getItem(KEY)||'{}')); }catch(e){}
function save(){ try{ localStorage.setItem(KEY,JSON.stringify(UI)); }catch(e){} }
function sync(){}
function settings(){ return UI; }
function clearData(){ S={items:[],students:[],log:[],requests:[],staff:[]}; STAFF={}; }
let expiring=false;
async function api(path,body){
  const opt={method:body===undefined?'GET':'POST',credentials:'same-origin',headers:{'X-Requested-With':'sklad'}};
  if(body!==undefined){ opt.headers['Content-Type']='application/json'; opt.body=JSON.stringify(body); }
  let r; try{ r=await fetch(API+path,opt); }catch(e){ throw Object.assign(new Error('Нет связи с сервером. Проверьте интернет и попробуйте ещё раз.'),{status:0,data:{}}); }
  let d={}; try{ d=await r.json(); }catch(e){}
  if(r.status===401 && path!=='/login' && path!=='/logout' && (staff||me) && !expiring){ expiring=true; setTimeout(()=>{ expiring=false; },2000); sessionExpired(); }
  if(!r.ok) throw Object.assign(new Error(d.error||('Ошибка сервера ('+r.status+')')),{status:r.status,data:d});
  return d;
}
function applyState(d){
  S.items=d.items||[]; S.students=d.students||[]; S.log=d.log||[]; S.requests=d.requests||[]; S.staff=d.staff||[];
  STAFF={}; for(const x of S.staff) STAFF[x.code]={name:x.name,role:x.roleTitle};
  if(d.settings&&d.settings.semEnd) SEM_END=d.settings.semEnd;
  if(d.today){ TODAY=toDate(d.today); TODAY.setHours(12,0,0,0); }
}
async function refresh(){ const d=await api('/state'); applyState(d); if(staff) renderAll(); if(me) renderMe(); scheduleBackup(); return d; }
const darkMQ=window.matchMedia?matchMedia('(prefers-color-scheme: dark)'):null;
// data-mode — итоговый режим (light/dark) с учётом «Как в системе»: по нему выбирается светлая или тёмная палитра
function applyTheme(){ const t=settings().theme||'light', root=document.documentElement; root.setAttribute('data-ui',t);
  root.setAttribute('data-mode', t==='dark'||(t==='system'&&darkMQ&&darkMQ.matches)?'dark':'light');
  document.querySelectorAll('[data-theme-set]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.themeSet===t)); }
if(darkMQ) darkMQ.addEventListener('change',()=>applyTheme());
applyTheme();

/* ---------- заявки ---------- */
const RQ_LABEL={new:'Новая',approved:'Одобрена',rejected:'Отклонена',issued:'Выдано'};
const RQ_CLASS={new:'p-new',approved:'p-available',rejected:'p-lost',issued:'p-issued'};
const sameStudent=(r,s)=>norm(r.name)===norm(s.name)&&r.group===s.group;
function fmtPhone(v){
  let d=v.replace(/\D/g,''); if(!d) return '';
  if(d[0]==='8') d='7'+d.slice(1); if(d[0]!=='7') d='7'+d; d=d.slice(0,11);
  let r='+7'; if(d.length>1) r+=' ('+d.slice(1,4); if(d.length>4) r+=') '+d.slice(4,7); if(d.length>7) r+='-'+d.slice(7,9); if(d.length>9) r+='-'+d.slice(9,11);
  return r;
}
function openRequestForm(pre={}){
  const st=pre.student?studById(pre.student):null;
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>Заявка на предмет</h3><div class="note" style="margin:0">Сотрудник склада рассмотрит заявку и свяжется с вами по телефону.</div></div><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
  <form class="rform" id="reqForm" autocomplete="off" novalidate>
    <label>Фамилия Имя Отчество<input id="rqName" value="${esc(st?st.name:'')}" ${st?'readonly':''} placeholder="Иванов Иван Иванович"></label>
    <div class="two">
      <label>Группа<select id="rqGroup" ${st?'disabled':''}><option value="">Выберите группу</option>${groupOptions}</select></label>
      <label>Номер телефона<input id="rqPhone" type="tel" inputmode="tel" placeholder="+7 (900) 000-00-00" value="${esc(st&&st.phone?st.phone:'')}"></label>
    </div>
    <label>Предмет<select id="rqItem"><option value="">Выберите предмет</option>${products().map(p=>`<option value="${esc(p.name)}">${esc(p.name)} (свободно ${p.available} из ${p.total})</option>`).join('')}</select></label>
    <label>Для чего нужен, необязательно<textarea id="rqComment" rows="2" maxlength="500" placeholder="Например, проект «Умная теплица», на 2 недели"></textarea></label>
    ${st?'':`<label class="consent"><input type="checkbox" id="rqConsent"> <span>Согласен на обработку ФИО, группы и телефона пунктом выдачи ВИШ РУТ (МИИТ), чтобы рассмотреть заявку и выдать предмет.</span></label>`}
    <div class="err" id="rqErr"></div>
    <button class="btn primary" type="submit" style="padding:12px">Отправить заявку</button>
  </form>`;
  if(st) $('rqGroup').value=st.group;
  if(pre.item) $('rqItem').value=pre.item;
  $('modal').hidden=false;
  $('closeModal').onclick=()=>{$('modal').hidden=true};
  (st? (pre.item? $('rqPhone') : $('rqItem')) : $('rqName')).focus();
}
async function submitRequest(){
  const f={name:$('rqName').value.trim().replace(/\s+/g,' '),group:$('rqGroup').value,phone:$('rqPhone').value,item:$('rqItem').value,comment:$('rqComment').value.trim()};
  if($('rqConsent')) f.consent=$('rqConsent').checked;
  ['rqName','rqGroup','rqPhone','rqItem'].forEach(id=>$(id).classList.remove('bad'));
  const fail=(id,msg)=>{ $(id).classList.add('bad'); $(id).focus(); $('rqErr').textContent=msg; };
  if(f.name.split(' ').length<2 || /[^А-Яа-яЁёA-Za-z\s-]/.test(f.name)) return fail('rqName','Введите фамилию и имя буквами, отчество — если есть.');
  if(!f.group) return fail('rqGroup','Выберите группу.');
  if(f.phone.replace(/\D/g,'').length!==11) return fail('rqPhone','Введите номер телефона полностью: +7 и 10 цифр.');
  if(!f.item) return fail('rqItem','Выберите предмет.');
  if(f.consent===false) return fail('rqConsent','Отметьте согласие на обработку данных: без него заявку принять нельзя.');
  const btn=$('reqForm').querySelector('button[type=submit]'); btn.disabled=true;
  let r;
  try{ r=(await api('/requests',f)).request; }
  catch(e){ btn.disabled=false; return fail({name:'rqName',group:'rqGroup',phone:'rqPhone',item:'rqItem',consent:'rqConsent'}[e.data&&e.data.field]||'rqItem',e.message); }
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px"><h3>Заявка отправлена</h3><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
    <div class="done"><span class="big">${esc(r.id)}</span><p style="margin:0">${esc(r.item)} для ${esc(r.name)}, ${esc(r.group)}.</p>
    <p class="note" style="margin:0">Сотрудник склада рассмотрит заявку и позвонит по номеру ${esc(r.phone)}. Статус видно в личном кабинете, во вкладке «Мои заявки».</p>
    <button class="btn primary" id="doneOk">Понятно</button></div>`;
  $('closeModal').onclick=$('doneOk').onclick=()=>{$('modal').hidden=true};
  if(me) refresh().catch(()=>{});
}
let rqFilter='new', rejecting=null, rqVisible=[], rqFlash='';
const rqPicked=new Set();
function renderRequests(){
  const newCount=S.requests.filter(r=>r.status==='new').length;
  $('cReq').textContent=newCount||''; $('cReq').classList.toggle('hot',newCount>0);
  $('burgerDot').hidden=!newCount; $('burgerDot').textContent=newCount;
  const q=norm($('rqQ').value||''), qd=q.replace(/\D/g,''), sort=$('rqSort').value, tm=r=>new Date(r.t).getTime();
  const list=S.requests.filter(r=>rqFilter==='all'||r.status===rqFilter||(rqFilter==='approved'&&r.status==='issued'))
    .filter(r=>!q || norm([r.id,r.name,r.group,r.phone,r.item,r.comment||''].join(' ')).includes(q) || (qd.length>=3 && r.phone.replace(/\D/g,'').includes(qd)))
    .sort(sort==='old'?(a,b)=>tm(a)-tm(b) : sort==='item'?(a,b)=>a.item.localeCompare(b.item,'ru')||tm(b)-tm(a) : sort==='name'?(a,b)=>a.name.localeCompare(b.name,'ru') : (a,b)=>tm(b)-tm(a));
  rqVisible=list;
  for(const id of [...rqPicked]){ const x=S.requests.find(r=>r.id===id); if(!x||x.status!=='new') rqPicked.delete(id); }
  $('rqFound').textContent= rqFlash || (q&&list.length ? `Найдено заявок: ${list.length}` : '');
  rqFlash='';
  const keepReason=$('rjReason')?.value||'';
  const empty={new:'Новых заявок нет.',approved:'Одобренных заявок нет.',rejected:'Отклонённых заявок нет.',all:'Заявок пока нет.'}[rqFilter];
  $('reqList').innerHTML=list.map(r=>{
    const p=products().find(x=>x.name===r.item);
    let act='';
    if(r.status==='new' && rejecting===r.id) act=`<div class="row-full"><input id="rjReason" placeholder="Причина отказа, её увидит студент" aria-label="Причина отказа"></div><div class="row-full"><button class="btn danger" data-rq-reject-ok="${r.id}">Отклонить</button><button class="btn" data-rq-reject-cancel>Отмена</button></div>`;
    else if(r.status==='new') act=`<button class="btn primary" data-rq-approve="${r.id}">Одобрить</button><button class="btn danger" data-rq-reject="${r.id}">Отклонить</button>`;
    else if(r.status==='approved') act=`<button class="btn primary" data-rq-issue="${r.id}">Выдать по заявке</button>`;
    const pick= r.status==='new' ? `<label class="pick" title="Выбрать для массового одобрения"><input type="checkbox" data-rq-pick="${r.id}" aria-label="Выбрать заявку ${r.id}" ${rqPicked.has(r.id)?'checked':''}></label>` : '';
    return `<article class="req ${r.status==='new'?'is-new':''} ${rqPicked.has(r.id)?'picked':''}">
      <div class="req-top">${pick}<div style="flex:1;min-width:0"><h3>${esc(r.name)}</h3><div class="meta mono">${r.id} · ${dtstr(r.t)}</div>${r.verified?'':'<div class="unverified">Подана без входа: сверьте ФИО и телефон с документом при выдаче</div>'}</div><span class="pill ${RQ_CLASS[r.status]}">${RQ_LABEL[r.status]}</span></div>
      <dl>
        <dt>Группа</dt><dd class="mono">${esc(r.group)}</dd>
        <dt>Телефон</dt><dd><span class="mono">${esc(r.phone)}</span> <button class="copy" data-copy="${esc(r.phone)}">Копировать</button></dd>
        <dt>Предмет</dt><dd><b>${esc(r.item)}</b><br>${p&&p.available?`<span class="free-ok">свободно ${p.available} из ${p.total}</span>`:'<span class="free-no">сейчас нет свободных</span>'}</dd>
        ${r.comment?`<dt>Зачем</dt><dd>${esc(r.comment)}</dd>`:''}
        ${r.reason?`<dt>Причина</dt><dd>${esc(r.reason)}</dd>`:''}
        ${r.decidedBy?`<dt>Решение</dt><dd>${esc(STAFF[r.decidedBy]?.name||'')}, ${dtstr(r.decidedAt)}</dd>`:''}
      </dl>
      <div class="req-actions">${act}<button class="btn ghost" data-hist="request:${esc(r.id)}">История</button></div>
    </article>`;
  }).join('') || `<div class="empty">${q?'По запросу ничего не найдено.':empty}</div>`;
  updateBulk();
  if(rejecting && $('rjReason')){ $('rjReason').value=keepReason; $('rjReason').focus(); }
}
function updateBulk(){
  const vis=rqVisible.filter(r=>r.status==='new');
  $('rqBulk').hidden=!vis.length;
  const n=rqPicked.size;
  $('rqSelN').textContent= n?`Выбрано: ${n}`:'';
  $('rqBulkOk').disabled=!n; $('rqBulkOk').textContent= n?`Одобрить выбранные (${n})`:'Одобрить выбранные';
  $('rqAll').checked= vis.length>0 && vis.every(r=>rqPicked.has(r.id));
}
async function decide(ids,action,reason){
  try{ const d=await api('/requests/decide',{ids,action,reason:reason||''}); if(ids.length>1) rqFlash=`Одобрено заявок: ${d.count}. Студенты увидят решение в личном кабинете.`; }
  catch(e){ rqFlash=e.message; }
  try{ await refresh(); }catch(e){ renderRequests(); }
}
function bulkApprove(){ if(!rqPicked.size) return; const ids=[...rqPicked]; rqPicked.clear(); decide(ids,'approve'); }
async function issueByRequest(id){
  const r=S.requests.find(x=>x.id===id); if(!r) return;
  if(cur.basket.length){ showTab('desk'); beep(false); return setStatus('warn','Сначала завершите или отмените текущую операцию, затем выдавайте по заявке.'); }
  // Совпадение ФИО — только подсказка: сотрудник сверяет человека, а привязка заявки происходит при выдаче.
  let st=(r.studentId&&studById(r.studentId))||S.students.find(s=>s.active!==false&&sameStudent(r,s));
  if(!st){
    try{ const d=await api('/students',{name:r.name,group:r.group,phone:r.phone,fromRequest:r.id}); await refresh(); st=studById(d.student.id); showCredentials(st,d.tempPassword); }
    catch(e){ if(e.status===409&&e.data.id){ await refresh(); st=studById(e.data.id); } else { showTab('desk'); return setStatus('bad',esc(e.message)); } }
  }
  if(!st) return;
  showTab('desk'); setMode('issue'); selectStudent(st.id); cur.fromRequest=r.id;
  const p=products().find(x=>x.name===r.item);
  setStatus(p&&p.available?'ok':'warn',`Заявка ${esc(r.id)}: ${esc(r.name)}, ${esc(r.group)}. ${p&&p.available?`Отсканируйте предмет «${esc(r.item)}».`:`Свободных «${esc(r.item)}» сейчас нет.`}`);
}

const itemById = id => S.items.find(x=>x.id===id);
const studById = id => S.students.find(x=>x.id===id);
const isOver = it => it.status==='issued' && it.due && it.due < ymd(TODAY);
const initials = nm => nm.split(' ').slice(0,2).map(w=>w[0]).join('');
const shortName = nm => { const p=nm.split(' '); return p[0]+(p[1]?' '+p[1][0]+'.':'')+(p[2]?p[2][0]+'.':''); };

/* ---------- вход ---------- */
let staff=null, me=null;
const $=id=>document.getElementById(id);
function setRole(r){
  $('roleAdmin').setAttribute('aria-pressed',r==='admin'); $('roleStudent').setAttribute('aria-pressed',r==='student');
  $('auth').classList.toggle('student',r==='student');
  $('loginForm').inert=r!=='admin'; $('studentForm').inert=r!=='student';
  document.querySelector('.ov-left').inert=r!=='student'; document.querySelector('.ov-right').inert=r!=='admin';
  $('loginErr').textContent=''; $('sErr').textContent='';
  setTimeout(()=>(r==='admin'?$('staffCode'):$('sLogin')).focus({preventScroll:true}),450);
}
async function login(code,pass){
  if(!code||!pass){ $('loginErr').textContent='Введите код сотрудника и пароль.'; return; }
  let d;
  try{ d=await api('/login',{kind:'staff',login:code,password:pass}); }
  catch(e){ $('staffPass').value=''; $('loginErr').textContent=e.message; return; }
  $('loginErr').textContent=''; $('staffPass').value='';
  await enterAs(d.user,pass);
}
async function enterAs(u,typed){
  if(u.kind==='staff'){
    staff={code:u.id,name:u.name,role:u.role,roleTitle:u.roleTitle};
    $('whoName').textContent=u.name; $('drawerName').textContent=u.name; $('drawerRole').textContent=u.roleTitle+' · код '+u.id;
    $('addToggle').hidden=!isAdmin();
    try{ await refresh(); }catch(e){ if(!(e.data&&e.data.mustChange)){ staff=null; $('loginErr').textContent=e.message; return; } }
    showTab('desk'); $('login').hidden=true; $('app').hidden=false; $('stuQ').focus();
    if(bk.state==='paused') setStatus('warn','Автосохранение в Excel на паузе. Откройте «Настройки» и нажмите «Продолжить автосохранение».');
  } else {
    me=u.id;
    try{ await refresh(); }catch(e){ if(!(e.data&&e.data.mustChange)){ me=null; $('sErr').textContent=e.message; return; } }
    $('login').hidden=true; $('studentApp').hidden=false; showMeTab('mine'); if(S.students.length) renderMe();
  }
  if(u.mustChange) openPasswordForm(true,typed);
}
function sessionExpired(){ const m='Сессия закончилась: войдите снова.'; if(staff) logout(m); else if(me) studentLogout(m); }
async function logout(msg){
  closeMenu(); showTab('desk');
  try{ await api('/logout',{}); }catch(e){}
  staff=null; clearData(); resetOp(); setMode('issue'); $('stuQ').value=''; $('sugg').hidden=true; $('newStu').hidden=true;
  delete $('modal').dataset.lock; $('modal').hidden=true;
  $('app').hidden=true; $('login').hidden=false; $('staffCode').value=''; $('staffPass').value=''; setRole('admin'); $('loginErr').textContent=msg||'';
}

/* ---------- кабинет студента ---------- */
const norm=s=>s.toLowerCase().replace(/ё/g,'е').replace(/\s+/g,' ').trim();
async function studentLogin(){
  const login=$('sLogin').value.trim().toUpperCase(), pass=$('sPass').value;
  if(!login||!pass){ $('sErr').textContent='Введите номер студенческого и пароль.'; return; }
  let d;
  try{ d=await api('/login',{kind:'student',login,password:pass}); }
  catch(e){ $('sPass').value=''; $('sErr').textContent=e.message; return; }
  $('sErr').textContent=''; $('sPass').value='';
  await enterAs(d.user,pass);
}
async function studentLogout(msg){
  closeMenu();
  try{ await api('/logout',{}); }catch(e){}
  me=null; clearData(); delete $('modal').dataset.lock; $('modal').hidden=true;
  $('studentApp').hidden=true; $('login').hidden=false; $('sLogin').value=''; setRole('student'); $('sErr').textContent=msg||'';
}
function renderMe(){
  const s=studById(me); if(!s) return;
  const mine=S.items.filter(x=>x.holder===me).sort((a,b)=>a.due<b.due?-1:1);
  const today=ymd(TODAY), soon=addDays(TODAY,3);
  const late=mine.filter(isOver).length;
  $('meShort').textContent=shortName(s.name)+', '+s.group;
  $('meDrawerName').textContent=s.name; $('meDrawerRole').textContent='Студент · '+s.group;
  $('meCount').textContent=mine.length;
  $('meHead').innerHTML=`<div class="avatar">${esc(initials(s.name))}</div><div><div class="name">${esc(s.name)}</div><div class="mono" style="color:var(--muted)">${esc(s.group)} · ${s.id}</div></div>`;
  $('meTiles').innerHTML=[[mine.length,'предметов на руках'],[mine.length?dstr(mine[0].due):'—','ближайший срок возврата'],[late,'просрочено'],[dstr(SEM_END),'всё вернуть до конца семестра']]
    .map(([v,l],i)=>`<div class="tile"><div class="v" style="${i===2&&late?'color:var(--bad)':''}">${v}</div><div class="l">${l}</div></div>`).join('');
  $('meItems').innerHTML=mine.length?mine.map(it=>{const cls=it.due<today?'late':it.due<=soon?'soon':'';
    return `<div class="myitem"><span class="ico">${icon(it.cat)}</span><span class="nm"><b>${esc(it.name)}</b><span>${it.id} · выдан ${dstr(it.since)}</span></span>
    ${cls==='late'?'<span class="pill p-over">Просрочка</span>':''}<span class="due ${cls}">до ${dstr(it.due)}</span></div>`}).join('')
    :'<div class="empty">У вас ничего нет на руках.</div>';
  const q=$('meCatQ').value.trim().toLowerCase(), c=$('meCatCat').value;
  $('meCatalog').innerHTML=products().filter(p=>(!c||p.cat===c)&&(!q||p.name.toLowerCase().includes(q))).map(p=>`<div class="prod ro">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px"><span class="ico">${icon(p.cat)}</span><span class="cat">${esc(p.cat)}</span></div>
    <b>${esc(p.name)}</b>
    <div class="free">${p.available}<span> из ${p.total} свободно</span></div>
    <div class="stockbar"><i style="width:${p.available/p.total*100}%;background:var(--ok)"></i><i style="width:${p.issued/p.total*100}%;background:var(--accent)"></i><i style="width:${p.other/p.total*100}%;background:var(--warn)"></i></div>
    <span class="note" style="margin:0">${p.available?(p.loan?'Можно взять на '+p.loan+' дней':'Можно взять до конца семестра'):'Сейчас всё разобрано'}</span>
    <button class="btn" data-req-item="${esc(p.name)}">Оставить заявку</button></div>`).join('')||'<div class="empty">Ничего не найдено.</div>';
  const mr=S.requests.filter(r=>r.studentId===s.id||sameStudent(r,s)).slice().reverse();
  $('meReqCount').textContent=mr.filter(r=>r.status==='new'||r.status==='approved').length||'';
  const ready=mr.filter(r=>r.status==='approved').length; // одобрено — можно забирать
  $('meReqCount').classList.toggle('hot',ready>0); $('meBurgerDot').hidden=!ready; $('meBurgerDot').textContent=ready;
  $('meReqList').innerHTML=mr.length?mr.map(r=>`<div class="myitem"><span class="nm"><b>${esc(r.item)}</b><span>${r.id} · подана ${dtstr(r.t)}${r.status==='approved'?' · Подойдите в пункт выдачи за предметом':''}${r.status==='new'?' · Ждёт решения сотрудника':''}${r.reason?' · '+esc(r.reason):''}</span></span><span class="pill ${RQ_CLASS[r.status]}">${RQ_LABEL[r.status]}</span></div>`).join('')
    :'<div class="empty">Заявок пока нет. Нажмите «Новая заявка» или выберите предмет в разделе «Что есть на складе».</div>';
  const hist=S.log.filter(l=>l.student===me).slice().reverse();
  $('meLog').innerHTML=hist.length?hist.map(l=>`<tr><td class="mono">${dtstr(l.t)}</td><td><span class="pill ${l.type==='issue'?'p-issued':l.type==='return'?'p-available':'p-repair'}">${({issue:'Получено',return:'Возвращено',damage:'Сдано в ремонт'})[l.type]}</span></td>
    <td>${l.items.map(id=>`${esc(itemById(id)?.name||'')} <span class="mono" style="color:var(--muted)">${id}</span>`).join('<br>')}</td></tr>`).join(''):'<tr><td colspan="3" class="empty">Операций пока не было.</td></tr>';
}

/* ---------- звук ---------- */
let ac=null;
function beep(ok=true,times=1){
  try{
    if(settings().sound===false) return;
    ac = ac || new (window.AudioContext||window.webkitAudioContext)();
    for(let i=0;i<times;i++){
      const o=ac.createOscillator(), g=ac.createGain(); const t=ac.currentTime+i*0.13;
      o.frequency.value= ok?1760:330; o.type= ok?'square':'sawtooth';
      g.gain.setValueAtTime(0.06,t); g.gain.exponentialRampToValueAtTime(0.0001,t+(ok?0.09:0.25));
      o.connect(g).connect(ac.destination); o.start(t); o.stop(t+(ok?0.1:0.26));
    }
  }catch(e){}
}

/* ---------- пункт выдачи ---------- */
const cur={mode:'issue',student:null,basket:[],startedAt:null,fromRequest:null};
function resetOp(){ cur.basket=[]; cur.student=null; cur.startedAt=null; cur.fromRequest=null; }

function setStatus(kind,html){
  const el=$('status'); el.className='status '+kind; $('statusText').innerHTML=html;
  void el.offsetWidth; el.classList.add('flash');
}
function setMode(m){
  cur.mode=m; resetOp();
  $('mIssue').setAttribute('aria-pressed',m==='issue'); $('mReturn').setAttribute('aria-pressed',m==='return');
  setStatus('', m==='issue' ? 'Найдите студента по фамилии, затем сканируйте предметы.' : 'Отсканируйте возвращаемый предмет. Система сама найдёт, за кем он числится.');
  renderDesk();
}

function selectStudent(id){
  const st=studById(id); if(!st) return;
  if(st.active===false && cur.mode==='issue'){ beep(false); return setStatus('bad',`${esc(st.name)}: вход отключён, выдавать предметы нельзя. Принять возврат можно.`); }
  if(cur.basket.length && cur.student && cur.student!==id){ beep(false); return setStatus('warn','Сначала завершите или отмените текущую операцию.'); }
  if(cur.student!==id) cur.fromRequest=null;
  cur.student=id; cur.startedAt=cur.startedAt||Date.now();
  const onHand=S.items.filter(x=>x.holder===id).length;
  setStatus('ok',`${esc(st.name)}, ${esc(st.group)}. На руках: ${onHand}. ${cur.mode==='issue'?'Сканируйте предметы.':'Сканируйте возвращаемые предметы.'}`);
  $('stuQ').value=''; $('sugg').hidden=true; $('newStu').hidden=true;
  renderDesk(); $('scanInput').focus();
}

function scan(raw){
  let code=raw.trim().toUpperCase(); if(!code) return;
  if(/^\d{1,2}$/.test(code)) code=code.padStart(3,'0'); // «7» и «07» тоже найдут 007
  if(code.startsWith('ST-')){
    if(!studById(code)){ beep(false); return setStatus('bad',`Студенческий <b>${esc(code)}</b> не найден. Найдите студента по фамилии.`); }
    beep(); return selectStudent(code);
  }
  const it=itemById(code);
  if(!it){ beep(false); return setStatus('bad',`Предмет <b>${esc(code)}</b> не найден. Проверьте наклейку или добавьте позицию во вкладке «Все единицы».`); }
  if(cur.basket.some(b=>b.id===it.id)){ beep(false); return setStatus('warn',`${esc(it.name)} уже в списке.`); }

  if(cur.mode==='issue'){
    if(!cur.student){ beep(false); return setStatus('warn','Сначала укажите, кто берёт: начните вводить фамилию студента.'); }
    if(it.status!=='available'){
      beep(false);
      const why= it.status==='issued' ? `выдан: ${esc(studById(it.holder)?.name||'')}` : ST_LABEL[it.status].toLowerCase();
      return setStatus('bad',`Нельзя выдать ${esc(it.name)} (${it.id}): ${why}.`);
    }
    cur.basket.push({id:it.id}); beep();
    setStatus('ok',`Добавлено: ${esc(it.name)}. Вернуть до ${dstr(it.loan?addDays(TODAY,it.loan):SEM_END)}.`);
  } else {
    if(it.status!=='issued'){ beep(false); return setStatus('bad',`${esc(it.name)} (${it.id}) не числится выданным, статус «${ST_LABEL[it.status]}».`); }
    if(!cur.student){ cur.student=it.holder; cur.startedAt=Date.now(); }
    if(it.holder!==cur.student){ beep(false); return setStatus('warn',`Этот предмет числится за студентом ${esc(studById(it.holder).name)}. Оформите возврат отдельно.`); }
    cur.basket.push({id:it.id,cond:'ok'}); beep();
    setStatus('ok',`Принято: ${esc(it.name)} от ${esc(studById(it.holder).name)}. Отметьте состояние, если есть повреждения.`);
  }
  renderDesk();
}

async function confirmOp(){
  if(!cur.basket.length||confirmOp.busy) return;
  confirmOp.busy=true; $('confirmBtn').disabled=true;
  const ms=Date.now()-(cur.startedAt||Date.now()); const st=studById(cur.student); const ids=cur.basket.map(b=>b.id);
  try{
    if(cur.mode==='issue'){
      const rq=cur.fromRequest&&S.requests.find(x=>x.id===cur.fromRequest);
      const body={student:cur.student,items:ids,ms};
      if(rq&&rq.status==='approved'&&cur.basket.some(b=>itemById(b.id)?.name===rq.item)) body.request=rq.id;
      await api('/issue',body);
      setStatus('ok',`Готово. Выдано ${ids.length} шт.: ${esc(st.name)}, ${esc(st.group)}. Время операции ${(ms/1000).toFixed(1)} с.`);
    } else {
      const dmg=cur.basket.filter(b=>b.cond==='dmg').length;
      await api('/return',{items:cur.basket.map(b=>({id:b.id,cond:b.cond})),ms});
      setStatus('ok',`Готово. Принято ${ids.length} шт. от ${esc(st.name)}${dmg?`, из них ${dmg} отправлено в ремонт`:''}. Время ${(ms/1000).toFixed(1)} с.`);
    }
    beep(true,2); resetOp();
  }catch(e){
    beep(false);
    if(e.data&&Array.isArray(e.data.gone)) cur.basket=cur.basket.filter(b=>!e.data.gone.includes(b.id));
    setStatus('bad',esc(e.message));
  }finally{
    confirmOp.busy=false;
    try{ await refresh(); }catch(e){ renderDesk(); }
  }
}

/* поиск студента по ФИО */
let suggIdx=0, suggList=[];
function renderSugg(){
  const q=$('stuQ').value.trim().toLowerCase();
  if(q.length<2){ $('sugg').hidden=true; return; }
  const words=q.split(/\s+/);
  suggList=S.students.filter(s=>s.active!==false||cur.mode==='return').filter(s=>{ const nm=(s.name+' '+s.group).toLowerCase().split(/\s+/); return words.every(w=>nm.some(p=>p.startsWith(w))); }).slice(0,6);
  suggIdx=0;
  $('sugg').innerHTML=suggList.map((s,i)=>{const n=S.items.filter(x=>x.holder===s.id).length; return `<button type="button" data-stu="${s.id}" class="${i===0?'active':''}"><span class="nm"><b>${esc(s.name)}</b><span>${esc(s.group)}</span></span><span class="pill ${n?'p-issued':'p-available'}">на руках ${n}</span></button>`}).join('')
    + `<button type="button" id="suggNew"><span class="nm new">+ Новый студент «${esc($('stuQ').value.trim())}»</span></button>`;
  $('sugg').hidden=false;
}
function openNewStudent(){
  const q=$('stuQ').value.trim();
  $('nsName').value=q.split(/\s+/).map(w=>w? w[0].toUpperCase()+w.slice(1).toLowerCase():'').join(' ');
  $('newStu').hidden=false; $('sugg').hidden=true; $('nsName').focus();
}

function renderDesk(){
  const st=cur.student?studById(cur.student):null;
  if(st){
    const mine=S.items.filter(x=>x.holder===st.id);
    $('studentBox').innerHTML=`<div class="student"><div class="avatar">${esc(initials(st.name))}</div><div style="flex:1;min-width:0"><div class="name">${esc(st.name)}</div><div class="meta">${esc(st.group)} · ${st.id}${st.active===false?' · вход отключён':''}</div></div><button class="x" id="clearStu" aria-label="Сменить студента">×</button></div>
      <div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">${st.active!==false?`<button class="copy" id="resetStuPw">${st.hasPassword?'Выдать новый пароль для входа':'Выдать пароль для входа в кабинет'}</button>`:''}${isAdmin()?`<button class="copy" data-stu-active="${st.active===false?'enable':'disable'}" data-sid="${esc(st.id)}">${st.active===false?'Включить вход':'Отключить вход (отчислен, выпуск)'}</button><button class="copy" data-hist="student:${esc(st.id)}">История</button>`:''}</div>
      <div class="list" style="margin-top:10px">${mine.length?mine.map(it=>`<div class="row"><span class="code">${it.id}</span><span class="nm"><b>${esc(it.name)}</b><span>с ${dstr(it.since)} · до ${dstr(it.due)}</span></span>${isOver(it)?'<span class="pill p-over">Просрочка</span>':''}</div>`).join(''):'<div class="empty">Сейчас ничего не числится.</div>'}</div>`;
  } else $('studentBox').innerHTML='';

  $('basketTitle').textContent= cur.mode==='issue'?'К выдаче':'К приёму';
  $('basket').innerHTML= cur.basket.length ? cur.basket.map((b,i)=>{const it=itemById(b.id); return `<div class="row"><span class="code">${it.id}</span><span class="nm"><b>${esc(it.name)}</b><span>${esc(it.cat)}</span></span>
      ${cur.mode==='return'?`<span class="cond"><button class="g" aria-pressed="${b.cond==='ok'}" data-cond="${i}:ok">Исправен</button><button class="d" aria-pressed="${b.cond==='dmg'}" data-cond="${i}:dmg">Повреждён</button></span>`:''}
      <button class="x" data-rm="${i}" aria-label="Убрать">×</button></div>`}).join('') : '<div class="empty">Пока пусто, сканируйте предметы.</div>';
  $('confirmBtn').textContent= (cur.mode==='issue'?'Выдать':'Принять')+(cur.basket.length?' ('+cur.basket.length+')':'');
  $('confirmBtn').disabled=!cur.basket.length;
}
const opLabel=t=>({issue:'Выдача',return:'Возврат',damage:'В ремонт'}[t]);

setInterval(()=>{ $('timer').textContent= cur.startedAt?`Операция идёт ${Math.round((Date.now()-cur.startedAt)/1000)} с`:''; },500);

/* ---------- каталог ---------- */
function products(){
  const m=new Map();
  for(const it of S.items){
    if(!m.has(it.name)) m.set(it.name,{name:it.name,cat:it.cat,loan:it.loan,total:0,available:0,issued:0,other:0});
    const p=m.get(it.name); p.total++; if(it.status==='available') p.available++; else if(it.status==='issued') p.issued++; else p.other++;
  }
  return [...m.values()];
}
function renderCatalog(){
  const q=$('catQ').value.trim().toLowerCase(), c=$('catCat').value;
  const ps=products().filter(p=>(!c||p.cat===c)&&(!q||p.name.toLowerCase().includes(q)));
  $('catalog').innerHTML=ps.map(p=>`<button class="prod" data-prod="${esc(p.name)}">
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px"><span class="ico">${icon(p.cat)}</span><span class="cat">${esc(p.cat)}</span></div>
    <b>${esc(p.name)}</b>
    <div class="free">${p.available}<span> из ${p.total} свободно</span></div>
    <div class="stockbar"><i style="width:${p.available/p.total*100}%;background:var(--ok)"></i><i style="width:${p.issued/p.total*100}%;background:var(--accent)"></i><i style="width:${p.other/p.total*100}%;background:var(--warn)"></i></div>
    <span class="note" style="margin:0">${p.loan?'Выдаётся на '+p.loan+' дней':'Выдаётся до конца семестра'}</span></button>`).join('')||'<div class="empty">Ничего не найдено.</div>';
}

/* ---------- все единицы ---------- */
function renderStock(){
  const q=$('q').value.trim().toLowerCase(), fs=$('fStatus').value, fc=$('fCat').value;
  const rows=S.items.filter(it=>{
    if(fs&&it.status!==fs) return false; if(fc&&it.cat!==fc) return false;
    if(!q) return true; const s=it.holder?studById(it.holder):null;
    return (it.id+' '+it.name+' '+(s?s.name+' '+s.group:'')).toLowerCase().includes(q);
  });
  $('stockBody').innerHTML=rows.map(it=>{const s=it.holder?studById(it.holder):null; return `<tr class="click" data-item="${it.id}"><td class="mono">${it.id}</td><td>${esc(it.name)}</td><td>${esc(it.cat)}</td>
    <td><span class="pill p-${it.status}">${ST_LABEL[it.status]}</span></td><td>${s?esc(shortName(s.name))+' <span class="mono" style="color:var(--muted)">'+esc(s.group)+'</span>':'—'}</td>
    <td class="mono">${it.due?dstr(it.due):'—'} ${isOver(it)?'<span class="pill p-over">Просрочка</span>':''}</td></tr>`}).join('') || '<tr><td colspan="6" class="empty">Ничего не найдено.</td></tr>';
}

function qrSvg(text,cell=4){ try{ const q=qrcode(0,'M'); q.addData(text); q.make(); return q.createSvgTag({cellSize:cell,margin:0}); }catch(e){ return ''; } }
function drawBarcodes(root){
  try{ root.querySelectorAll('svg[data-bc]').forEach(el=>JsBarcode(el,el.dataset.bc,{format:'CODE128',width:2,height:60,fontSize:14,font:'monospace',margin:2,background:'#ffffff',lineColor:'#000000',displayValue:el.dataset.txt!=='0'})); }catch(e){}
}

function openItem(id){
  const it=itemById(id); const hist=S.log.filter(l=>l.items.includes(id)).slice().reverse();
  const h=it.holder?studById(it.holder):null;
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>${esc(it.name)}</h3><div class="mono" style="color:var(--muted)">${it.id} · ${esc(it.cat)}</div></div><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
    <div class="codes"><span class="q">${qrSvg(it.id)}</span><svg data-bc="${it.id}"></svg></div>
    <p style="margin:0 0 6px"><span class="pill p-${it.status}">${ST_LABEL[it.status]}</span> ${h?`у ${esc(h.name)}, ${esc(h.group)}, до ${dstr(it.due)}`:''} ${isOver(it)?'<span class="pill p-over">Просрочка</span>':''}</p>
    <p class="note" style="margin-top:0">Срок выдачи: ${it.loan?it.loan+' дней':'до конца семестра'}. Всего выдач: ${it.issues||0}.</p>
    ${isAdmin()&&it.status!=='issued'?`<div style="display:flex;gap:8px;flex-wrap:wrap">${it.status!=='available'?'<button class="btn" data-item-status="available">Вернуть на склад</button>':''}${it.status!=='repair'?'<button class="btn" data-item-status="repair">В ремонт</button>':''}${it.status!=='lost'?'<button class="btn danger" data-item-status="lost">Отметить утерянным</button>':''}</div>`:''}
    <h2 style="font-size:13px;letter-spacing:.07em;text-transform:uppercase;color:var(--muted);margin:16px 0 6px">История <button class="copy" data-hist="item:${esc(it.id)}" style="margin-left:6px">Все изменения</button></h2>
    <div class="list">${hist.length?hist.map(l=>{const s=studById(l.student); return `<div class="row"><span class="nm"><b>${opLabel(l.type)}</b><span>${esc(s?s.name+', '+s.group:'')} · ${dtstr(l.t)} · выдал ${esc(STAFF[l.staff]?.name||'—')}</span></span></div>`}).join(''):'<div class="empty">Операций ещё не было.</div>'}</div>`;
  $('modal').hidden=false; drawBarcodes($('modalCard'));
  $('closeModal').onclick=()=>{$('modal').hidden=true};
  $('modalCard').querySelectorAll('[data-item-status]').forEach(b=>b.onclick=async()=>{ try{ await api(`/items/${encodeURIComponent(id)}/status`,{status:b.dataset.itemStatus}); $('modal').hidden=true; await refresh(); }catch(e){ b.textContent=e.message; } });
}

/* ---------- история изменений ---------- */
const H_FIELD={status:'статус',name:'имя',grp:'группа',phone:'телефон',item:'предмет',comment:'комментарий',reason:'причина',decided_by:'решил',
  decided_at:'решено',issued_at:'выдано',student_id:'студент',cat:'категория',loan:'срок',holder:'у кого',since:'с',due:'до',active:'вход',must_change:'временный пароль',role:'роль'};
const hval=v=>v===null||v===undefined||v===''?'—':String(v);
async function openHistory(entity,id){
  let d; try{ d=await api(`/history/${entity}/${encodeURIComponent(id)}`); }catch(e){ return alert(e.message); }
  const rows=d.history.map(x=>{ const keys=Object.keys(x.after||x.before||{});
    const ch=keys.map(k=>`<span class="mono">${esc(H_FIELD[k]||k)}: ${x.before?esc(hval(x.before[k]))+' → ':''}${esc(hval((x.after||{})[k]))}</span>`).join('<br>');
    return `<div class="row"><span class="nm"><b>${esc(x.action)}</b><span>${dtstr(x.t)} · ${esc(x.who)}</span><span>${ch}</span></span></div>`; }).join('');
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>История: ${esc(id)}</h3><div class="note" style="margin:0">Записи только добавляются: изменить или удалить их нельзя.</div></div><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
    <div class="list" style="max-height:60vh;overflow:auto">${rows||'<div class="empty">Изменений пока нет. История ведётся с момента обновления сервера.</div>'}</div>`;
  $('modal').hidden=false; $('closeModal').onclick=()=>{$('modal').hidden=true};
}
document.addEventListener('click',async e=>{
  const hb=e.target.closest('[data-hist]');
  if(hb){ const [ent,...rest]=hb.dataset.hist.split(':'); return openHistory(ent,rest.join(':')); }
  const sa=e.target.closest('[data-stu-active]');
  if(sa){ sa.disabled=true;
    try{ await api(`/students/${encodeURIComponent(sa.dataset.sid)}/${sa.dataset.stuActive}`,{}); await refresh(); }
    catch(err){ setStatus('bad',esc(err.message)); } }
});

/* ---------- на руках ---------- */
function renderHolders(){
  $('semNote').textContent=`Семестр заканчивается ${toDate(SEM_END).toLocaleDateString('ru-RU')}, к этой дате всё должно вернуться на склад.`;
  const only=$('onlyOver').checked, g=$('hGroup').value;
  const data=S.students.filter(s=>!g||s.group===g).map(s=>{const its=S.items.filter(x=>x.holder===s.id); return {s,its,over:its.filter(isOver).length}})
    .filter(d=>d.its.length&&(!only||d.over)).sort((a,b)=>b.over-a.over||b.its.length-a.its.length);
  $('holdersList').innerHTML=data.map(d=>{
    // общий срок студента: самая частая дата сдачи среди его предметов
    const cnt={}; d.its.forEach(it=>cnt[it.due]=(cnt[it.due]||0)+1);
    const main=Object.keys(cnt).sort((a,b)=>cnt[b]-cnt[a]||(a<b?-1:1))[0];
    return `<div class="holder"><div class="hd"><b>${esc(d.s.name)}</b><span class="mono" style="color:var(--muted)">${esc(d.s.group)}</span>
    <span class="mono">до ${dstr(main)}</span>
    <span class="pill p-issued">${d.its.length} шт.</span>${d.over?`<span class="pill p-over">Просрочено: ${d.over}</span>`:''}</div>
    <ul>${d.its.map(it=>`<li class="${isOver(it)?'over':''}">${esc(it.name)} <span class="mono">${it.id}</span>${it.due!==main?` · до ${dstr(it.due)}`:''}</li>`).join('')}</ul></div>`;
  }).join('') || '<div class="empty">Никого нет.</div>';
}

/* ---------- этикетки ---------- */
let labFmt='qr'; const labSel=new Set();
function renderLabList(){
  const ps=products();
  if(!labSel.size && !renderLabList.done){ ps.slice(0,3).forEach(p=>labSel.add(p.name)); renderLabList.done=true; }
  $('labList').innerHTML=ps.map((p,i)=>`<label><input type="checkbox" id="lab${i}" data-lab="${esc(p.name)}" ${labSel.has(p.name)?'checked':''}> ${esc(p.name)} <span class="mono">${p.total}</span></label>`).join('');
  renderSheet();
}
function renderSheet(){
  const its=S.items.filter(it=>labSel.has(it.name));
  $('labCount').textContent= its.length? `На листе ${its.length} этикеток. Каждая клеится на свой предмет или коробку.` : 'Выберите позиции слева.';
  $('sheet').innerHTML=its.map(it=>{
    const tx=`<div class="tx"><em>ВИШ · Умный склад</em><b>${it.id}</b><span>${esc(it.name)}</span></div>`;
    if(labFmt==='qr') return `<div class="label"><span class="qr">${qrSvg(it.id,3)}</span>${tx}</div>`;
    if(labFmt==='bc') return `<div class="label col"><span class="bc"><svg data-bc="${it.id}" data-txt="0"></svg></span>${tx}</div>`;
    return `<div class="label"><span class="qr">${qrSvg(it.id,3)}</span><div style="flex:1;min-width:0"><span class="bc"><svg data-bc="${it.id}" data-txt="0"></svg></span>${tx}</div></div>`;
  }).join('');
  drawBarcodes($('sheet'));
}

/* ---------- аналитика ---------- */
function bars(el,rows,fmt=v=>v){ const mx=Math.max(1,...rows.map(r=>r[1])); $(el).innerHTML=rows.map(([n,v,w])=>`<div class="bar"><span class="lbl" title="${esc(n)}">${esc(n)}</span><span class="track"><span class="fill" style="display:block;width:${(w??v/mx*100)}%"></span></span><span class="num">${fmt(v)}</span></div>`).join(''); }
function renderStats(){
  const c=k=>S.items.filter(x=>x.status===k).length;
  const over=S.items.filter(isOver).length;
  $('tiles').innerHTML=[[S.items.length,'единиц в фонде'],[c('issued'),'на руках у студентов'],[c('available'),'свободно на складе'],[over+c('lost')+c('repair'),'проблемных: просрочка, ремонт, утеря']]
    .map(([v,l])=>`<div class="tile"><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');
  bars('catBars',CATS.map(cat=>{const all=S.items.filter(x=>x.cat===cat); const p=all.length?Math.round(all.filter(x=>x.status==='issued').length/all.length*100):0; return [cat,p,p];}),v=>v+'%');
  bars('topBars',products().map(p=>[p.name,S.items.filter(x=>x.name===p.name).reduce((a,x)=>a+(x.issues||0),0)]).sort((a,b)=>b[1]-a[1]).slice(0,8));
  const sch={}; for(const it of S.items) if(it.holder){ const s=studById(it.holder); if(s){ const k=school(s.group); sch[k]=(sch[k]||0)+1; } }
  bars('schoolBars',Object.entries(sch).sort((a,b)=>b[1]-a[1]));
  const days=[]; for(let i=20;i>=0;i--) days.push(addDays(TODAY,-i));
  const counts=days.map(d=>S.log.filter(l=>ymd(new Date(l.t))===d).length); const m=Math.max(1,...counts);
  $('dayCols').innerHTML=counts.map((v,i)=>`<div style="height:${v/m*100}%" title="${dstr(days[i])}: ${v}"></div>`).join('');
  $('dayAxis').innerHTML=`<span>${dstr(days[0])}</span><span>${dstr(days[10])}</span><span>${dstr(days[20])}</span>`;
  const timed=S.log.filter(l=>l.ms>0); const avg=timed.reduce((a,l)=>a+l.ms,0)/Math.max(1,timed.length);
  $('avgTime').textContent=`Среднее время одной операции: ${(avg/1000).toFixed(1)} с (по ${timed.length} операциям).`;
}

/* ---------- выгрузка в Excel ---------- */
const dfull = d => { const x=toDate(d); return dstr(x)+'.'+x.getFullYear(); };
const dtfull = d => { const x=toDate(d); return dfull(x)+' '+String(x.getHours()).padStart(2,'0')+':'+String(x.getMinutes()).padStart(2,'0'); };
// таблицы: первая строка — заголовки
function rowsRequests(list){
  return [['Номер','Подана','ФИО','Группа','Телефон','Предмет','Свободно сейчас','Для чего','Статус','Причина отказа','Решение принял','Когда решено']].concat(
    list.map(r=>{ const p=products().find(x=>x.name===r.item); return [r.id,dtfull(r.t),r.name,r.group,r.phone,r.item,p?p.available+' из '+p.total:'',r.comment||'',RQ_LABEL[r.status],r.reason||'',STAFF[r.decidedBy]?.name||'',r.decidedAt?dtfull(r.decidedAt):'']; }));
}
const logId = l => l.t+'|'+l.student+'|'+l.type;
function rowsLog(list=S.log.slice().reverse(), withId=false){
  return [['Когда','Операция','Студент','Группа','Предметы','Сотрудник','Время операции, с'].concat(withId?['ID записи']:[])].concat(
    list.map(l=>{ const s=studById(l.student); return [dtfull(l.t),opLabel(l.type),s?s.name:'',s?s.group:'',l.items.map(id=>id+' '+(itemById(id)?.name||'')).join(', '),STAFF[l.staff]?.name||'',l.ms?+(l.ms/1000).toFixed(1):''].concat(withId?[logId(l)]:[]); }));
}
function rowsHolders(only=false,g=''){
  const rows=[];
  for(const s of S.students.filter(s=>!g||s.group===g)) for(const it of S.items.filter(x=>x.holder===s.id)) if(!only||isOver(it)) rows.push([s.name,s.group,s.phone||'',it.id,it.name,dfull(it.since),dfull(it.due),isOver(it)?'да':'']);
  rows.sort((a,b)=>(b[7]?1:0)-(a[7]?1:0)||a[0].localeCompare(b[0],'ru'));
  return [['Студент','Группа','Телефон','Код','Предмет','Выдан','Вернуть до','Просрочка']].concat(rows);
}
function rowsItems(list=S.items){
  return [['Код','Наименование','Категория','Статус','У кого','Группа','Выдан','Вернуть до','Просрочка','Всего выдач']].concat(
    list.map(it=>{ const s=it.holder?studById(it.holder):null; return [it.id,it.name,it.cat,ST_LABEL[it.status],s?s.name:'',s?s.group:'',it.since?dfull(it.since):'',it.due?dfull(it.due):'',isOver(it)?'да':'',it.issues||0]; }));
}
function rowsStudents(list=S.students){
  return [['Номер','ФИО','Группа','Телефон','Предметов на руках']].concat(list.map(s=>[s.id,s.name,s.group,s.phone||'',S.items.filter(x=>x.holder===s.id).length]));
}
function makeSheet(rows){
  const ws=XLSX.utils.aoa_to_sheet(rows);
  ws['!cols']=rows[0].map((_,c)=>({wch:Math.min(50,Math.max(8,...rows.map(r=>String(r[c]??'').length))+2)}));
  if(rows.length>1) ws['!autofilter']={ref:ws['!ref']};
  return ws;
}
function buildWorkbook(){
  const wb=XLSX.utils.book_new(), add=(n,rows)=>XLSX.utils.book_append_sheet(wb,makeSheet(rows),n);
  add('Заявки',rowsRequests(S.requests.slice().sort((a,b)=>new Date(b.t)-new Date(a.t))));
  add('На руках',rowsHolders());
  add('Журнал',rowsLog());
  add('Все единицы',rowsItems());
  add('Студенты',rowsStudents());
  const x=new Date();
  add('О файле',[['Резервная копия «Умный склад ВИШ»'],['Сохранено',dfull(x)+' '+x.toLocaleTimeString('ru-RU')],['Заявок',S.requests.length],['Новых заявок',S.requests.filter(r=>r.status==='new').length],['Предметов в фонде',S.items.length],['На руках',S.items.filter(i=>i.status==='issued').length],['Просрочено',S.items.filter(isOver).length]]);
  return wb;
}
// запасной вариант, если библиотека Excel не загрузилась (нет интернета): CSV, тоже открывается в Excel
// На опубликованной странице claude.ai обычное скачивание запрещено: отдаём файл через разрешённый механизм.
// В файле на компьютере window.claude нет, и работает обычное скачивание.
let dlNs=null;
async function offerFile(filename,data){
  if(!(window.claude&&typeof window.claude.use==='function')) return false;
  try{ dlNs=dlNs||await window.claude.use('downloads'); }catch(e){ dlNs=null; }
  if(!dlNs) return false;
  try{ await dlNs.save({filename,data}); }catch(e){ if(e&&e.code&&e.code!=='declined') console.warn('Не удалось сохранить файл:',e.code); }
  return true;
}
function downloadCsv(name,rows){
  const cell=v=>{ v=v==null?'':String(v).replace(/^\+7(?= \()/,'8'); if(/^[=+\-@]/.test(v)) v="'"+v; return /[";\r\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v; };
  const csv='﻿'+rows.map(r=>r.map(cell).join(';')).join('\r\n');
  const fname=name+' '+dfull(TODAY)+'.csv';
  offerFile(fname,csv).then(ok=>{ if(ok) return;
    const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})); a.download=fname;
    document.body.appendChild(a); a.click(); setTimeout(()=>{ URL.revokeObjectURL(a.href); a.remove(); },1000); });
}
function downloadTable(name,rows){
  if(!window.XLSX) return downloadCsv(name,rows);
  const wb=XLSX.utils.book_new(); XLSX.utils.book_append_sheet(wb,makeSheet(rows),name.slice(0,31)); saveWorkbook(wb,name+' '+dfull(TODAY)+'.xlsx');
}
function saveWorkbook(wb,fname){
  offerFile(fname,XLSX.write(wb,{bookType:'xlsx',type:'array'})).then(ok=>{ if(!ok) XLSX.writeFile(wb,fname); });
}
const exportRequests=()=>downloadTable('Заявки',rowsRequests(rqVisible));
const exportLog=()=>downloadTable('Журнал операций',rowsLog());
const exportHolders=()=>downloadTable('На руках',rowsHolders($('onlyOver').checked,$('hGroup').value));

/* ---------- автосохранение в Excel-файл ----------
   Сотрудник один раз выбирает файл, дальше сайт сам перезаписывает его после каждого изменения.
   Работает в Chrome, Edge и Яндекс Браузере на компьютере. */
const canAutoSave=()=>'showSaveFilePicker' in window;
function idbHandle(op,val){ return new Promise(res=>{ try{ const rq=indexedDB.open('umny-sklad-files',1);
  rq.onupgradeneeded=()=>rq.result.createObjectStore('h');
  rq.onsuccess=()=>{ const st=rq.result.transaction('h',op==='get'?'readonly':'readwrite').objectStore('h'); const r= op==='get'?st.get('backup'): op==='del'?st.delete('backup'):st.put(val,'backup'); r.onsuccess=()=>res(r.result); r.onerror=()=>res(null); };
  rq.onerror=()=>res(null); }catch(e){ res(null); } }); }
function scheduleBackup(){ if(!bk.handle||bk.state==='paused') return; clearTimeout(bk.timer); bk.timer=setTimeout(writeBackup,700); }
async function writeBackup(){
  if(!bk.handle||!window.XLSX) return;
  try{
    const data=XLSX.write(buildWorkbook(),{bookType:'xlsx',type:'array'});
    const w=await bk.handle.createWritable(); await w.write(new Blob([data])); await w.close();
    bk.state='on'; bk.last=new Date(); bk.err='';
  }catch(e){
    if(e&&(e.name==='NotAllowedError'||e.name==='SecurityError')){ bk.state='paused'; bk.err=''; }
    else bk.err='Не получилось записать файл. Если он открыт в Excel, закройте его: сайт сохранит заново при следующем изменении.';
  }
  renderBackup();
}
async function enableBackup(){
  if(!canAutoSave()){ bk.err='Этот браузер не умеет сам сохранять в файл. Нужен Chrome, Edge или Яндекс Браузер на компьютере. Пока пользуйтесь кнопкой «Скачать всё одним файлом».'; return renderBackup(); }
  try{
    if(bk.handle&&bk.state==='paused'&&await bk.handle.requestPermission({mode:'readwrite'})==='granted'){ bk.state='on'; return writeBackup(); }
    const h=await window.showSaveFilePicker({suggestedName:'Умный склад ВИШ — резервная копия.xlsx',types:[{description:'Таблица Excel',accept:{'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':['.xlsx']}}]});
    bk.handle=h; bk.state='on'; bk.err=''; await idbHandle('put',h); await writeBackup();
  }catch(e){ if(!e||e.name!=='AbortError'){ bk.err='Не получилось подключить файл.'; renderBackup(); } }
}
async function disableBackup(){ clearTimeout(bk.timer); bk.handle=null; bk.state='off'; bk.err=''; await idbHandle('del'); renderBackup(); }
async function restoreBackup(){
  if(!canAutoSave()) return;
  const h=await idbHandle('get'); if(!h) return;
  bk.handle=h; try{ bk.state=(await h.queryPermission({mode:'readwrite'}))==='granted'?'on':'paused'; }catch(e){ bk.state='paused'; }
  renderBackup(); if(bk.state==='on') scheduleBackup();
}
function renderBackup(){
  if(!$('bkAuto')) return;
  const on=bk.state==='on', paused=bk.state==='paused', nm=bk.handle?esc(bk.handle.name):'';
  $('bkAuto').textContent= on?'Выключить автосохранение': paused?'Продолжить автосохранение':'Включить автосохранение в файл';
  $('bkAuto').classList.toggle('primary',!on);
  $('bkStatus').innerHTML= (bk.err?`<span style="color:var(--bad)">${esc(bk.err)}</span><br>`:'')
    + (on?`<span style="color:var(--ok)">●</span> Всё сохраняется в файл <b>${nm}</b>${bk.last?`, последний раз в ${bk.last.toLocaleTimeString('ru-RU')}`:''}.`
      : paused?`<span style="color:var(--warn)">●</span> Файл <b>${nm}</b> подключён. После перезапуска браузер просит подтвердить доступ: нажмите «Продолжить автосохранение».`
      : 'Автосохранение выключено.');
}

/* ---------- Google-таблица ----------
   Каждое изменение отправляется отдельной строкой. Если интернета нет, строка ждёт в очереди и уйдёт позже. */
const OUTBOX=KEY+'-outbox';
const readOutbox=()=>{ try{ return JSON.parse(localStorage.getItem(OUTBOX)||'[]'); }catch(e){ return []; } };
function pushSheet(sheet,key,rows){
  if(!SHEETS_URL||rows.length<2) return;
  const q=readOutbox(); q.push({id:Date.now().toString(36)+Math.random().toString(36).slice(2,7),body:JSON.stringify({sheet,key,header:rows[0],rows:rows.slice(1)})});
  try{ localStorage.setItem(OUTBOX,JSON.stringify(q)); }catch(e){}
  flushSheets();
}
async function flushSheets(){
  if(!SHEETS_URL||flushSheets.busy||!navigator.onLine) return; flushSheets.busy=true;
  try{ for(let item; (item=readOutbox()[0]); ){
      await fetch(SHEETS_URL,{method:'POST',mode:'no-cors',headers:{'Content-Type':'text/plain;charset=utf-8'},body:item.body});
      try{ localStorage.setItem(OUTBOX,JSON.stringify(readOutbox().filter(x=>x.id!==item.id))); }catch(e){} } }
  catch(e){ /* нет связи — попробуем позже */ } finally{ flushSheets.busy=false; }
}
const pushReq=list=>pushSheet('Заявки','Номер',rowsRequests(list));
const pushItems=ids=>pushSheet('Все единицы','Код',rowsItems(ids.map(itemById).filter(Boolean)));
const pushLog=list=>pushSheet('Журнал','ID записи',rowsLog(list,true));
const pushStud=list=>pushSheet('Студенты','Номер',rowsStudents(list));

/* ---------- журнал ---------- */
function renderLog(){
  $('logBody').innerHTML=S.log.slice().reverse().map(l=>{const s=studById(l.student); return `<tr><td class="mono">${dtstr(l.t)}</td><td><span class="pill ${l.type==='issue'?'p-issued':l.type==='return'?'p-available':'p-repair'}">${opLabel(l.type)}</span></td>
    <td>${esc(s?s.name:'')}<br><span class="mono" style="color:var(--muted)">${esc(s?s.group:'')}</span></td><td>${l.items.map(id=>`${esc(itemById(id)?.name||'')} <span class="mono" style="color:var(--muted)">${id}</span>`).join('<br>')}</td>
    <td>${esc(STAFF[l.staff]?.name||'—')}</td><td class="mono">${l.ms?(l.ms/1000).toFixed(1)+' с':'—'}</td></tr>`}).join('');
}

function renderAll(){
  renderRequests();
  $('cStock').textContent=S.items.length; $('cHold').textContent=S.items.filter(x=>x.status==='issued').length; $('cCat').textContent=products().length;
  renderDesk(); renderCatalog(); renderStock(); renderHolders(); renderLabList(); renderStats(); renderLog();
}

/* ---------- события ---------- */
const groupOptions = Object.entries(GROUPS).map(([k,gs])=>`<optgroup label="${k}">${gs.map(g=>`<option>${g}</option>`).join('')}</optgroup>`).join('');
$('nsGroup').innerHTML='<option value="">Выберите группу</option>'+groupOptions;
$('hGroup').innerHTML='<option value="">Все группы</option>'+groupOptions;
$('fCat').innerHTML='<option value="">Все категории</option>'+CATS.map(c=>`<option>${c}</option>`).join('');
$('catCat').innerHTML=$('fCat').innerHTML;
$('aCat').innerHTML=CATS.map(c=>`<option>${c}</option>`).join('');

$('meCatCat').innerHTML=$('fCat').innerHTML;
$('roleAdmin').onclick=$('toAdmin').onclick=()=>setRole('admin'); $('roleStudent').onclick=$('toStudent').onclick=()=>setRole('student');
setRole('admin');
$('pwToggle').onclick=()=>{ const p=$('staffPass'); const show=p.type==='password'; p.type=show?'text':'password'; $('pwToggle').textContent=show?'Скрыть':'Показать'; };
$('loginForm').addEventListener('submit',e=>{e.preventDefault(); login($('staffCode').value.trim(),$('staffPass').value);});
$('studentForm').addEventListener('submit',e=>{e.preventDefault(); studentLogin();});
$('logoutBtn').onclick=()=>logout(); $('meLogout').onclick=()=>studentLogout();
$('sPwToggle').onclick=()=>{ const p=$('sPass'); const show=p.type==='password'; p.type=show?'text':'password'; $('sPwToggle').textContent=show?'Скрыть':'Показать'; };
$('reqNoLogin').onclick=async()=>{ try{ if(!S.items.length) applyState(await api('/public')); }catch(e){ $('sErr').textContent=e.message; return; } openRequestForm({}); };
$('meNewReq').onclick=()=>openRequestForm({student:me});
document.addEventListener('submit',e=>{ if(e.target.id==='reqForm'){ e.preventDefault(); submitRequest(); } });
// Телефон форматируется на лету. Курсор остаётся на месте, а Backspace по скобке или дефису стирает цифру перед ним.
document.addEventListener('input',e=>{
  if(e.target.id!=='rqPhone') return;
  const el=e.target; let raw=el.value; const pos=el.selectionStart??raw.length, atEnd=pos>=raw.length;
  let before=raw.slice(0,pos).replace(/\D/g,'').length;
  if(e.inputType==='deleteContentBackward' && raw.replace(/\D/g,'')===(el.dataset.prev||'').replace(/\D/g,'') && before>1){
    let c=0; for(let i=0;i<raw.length;i++) if(/\d/.test(raw[i]) && ++c===before){ raw=raw.slice(0,i)+raw.slice(i+1); break; }
    before--;
  }
  el.value=fmtPhone(raw); el.dataset.prev=el.value;
  if(!atEnd){ let i=0,c=0; while(i<el.value.length&&c<before){ if(/\d/.test(el.value[i])) c++; i++; } el.setSelectionRange(i,i); }
});
document.addEventListener('keydown',e=>{ if(e.key==='Enter'&&e.target.id==='rjReason'){ e.preventDefault(); document.querySelector('[data-rq-reject-ok]')?.click(); } });
document.addEventListener('click',e=>{
  const ri=e.target.closest('[data-req-item]'); if(ri){ openRequestForm({student:me,item:ri.dataset.reqItem}); return; }
  const rf=e.target.closest('[data-rf]'); if(rf){ rqFilter=rf.dataset.rf; rejecting=null; document.querySelectorAll('[data-rf]').forEach(b=>b.setAttribute('aria-pressed',b===rf)); renderRequests(); return; }
  const find=a=>S.requests.find(r=>r.id===a);
  const ap=e.target.closest('[data-rq-approve]'); if(ap){ decide([ap.dataset.rqApprove],'approve'); return; }
  const rj=e.target.closest('[data-rq-reject]'); if(rj){ rejecting=rj.dataset.rqReject; renderRequests(); return; }
  if(e.target.closest('[data-rq-reject-cancel]')){ rejecting=null; renderRequests(); return; }
  const ro=e.target.closest('[data-rq-reject-ok]'); if(ro){ const why=$('rjReason').value.trim(); if(!why){ $('rjReason').classList.add('bad'); $('rjReason').placeholder='Напишите причину: студент увидит её в кабинете'; $('rjReason').focus(); return; }
    rejecting=null; decide([ro.dataset.rqRejectOk],'reject',why); return; }
  const is=e.target.closest('[data-rq-issue]'); if(is){ issueByRequest(is.dataset.rqIssue); return; }
  const cp=e.target.closest('[data-copy]'); if(cp){ const t=cp.dataset.copy;
    try{ navigator.clipboard.writeText(t).then(()=>{cp.textContent='Скопировано'; setTimeout(()=>cp.textContent='Копировать',1500);}).catch(()=>{ const r=document.createRange(); r.selectNodeContents(cp.previousElementSibling); const sel=getSelection(); sel.removeAllRanges(); sel.addRange(r); }); }catch(err){} return; }
});
['meCatQ','meCatCat'].forEach(id=>$(id).addEventListener('input',renderMe));
function showMeTab(name){
  const b=document.querySelector(`#meNav [data-mtab="${name}"]`); if(!b) return;
  document.querySelectorAll('#meNav button').forEach(x=>x===b?x.setAttribute('aria-current','page'):x.removeAttribute('aria-current'));
  ['mine','avail','req','hist'].forEach(k=>$('m-'+k).hidden= k!==name);
  $('mePageTitle').textContent=b.childNodes[1].textContent.trim();
  window.scrollTo(0,0);
}
$('meNav').addEventListener('click',e=>{ const b=e.target.closest('button[data-mtab]'); if(!b) return; showMeTab(b.dataset.mtab); closeMenu(); });

/* меню */
// одно и то же меню у сотрудника и у студента
const MENUS={app:['drawer','scrim','burger'],me:['meDrawer','meScrim','meBurger']};
function openMenu(k='app'){ const [d,s,b]=MENUS[k]; $(d).classList.add('open'); $(s).classList.add('open'); $(d).setAttribute('aria-hidden','false'); $(b).setAttribute('aria-expanded','true'); $(b).setAttribute('aria-label','Закрыть меню'); }
function closeMenu(){ for(const [d,s,b] of Object.values(MENUS)){ $(d).classList.remove('open'); $(s).classList.remove('open'); $(d).setAttribute('aria-hidden','true'); $(b).setAttribute('aria-expanded','false'); $(b).setAttribute('aria-label','Открыть меню'); } }
function showTab(name){
  const b=document.querySelector(`#tabs [data-tab="${name}"]`); if(!b) return;
  document.querySelectorAll('#tabs button').forEach(x=>x===b?x.setAttribute('aria-current','page'):x.removeAttribute('aria-current'));
  document.querySelectorAll('section[id^="tab-"]').forEach(s=>s.hidden= s.id!=='tab-'+name);
  $('pageTitle').textContent=b.childNodes[1].textContent.trim();
  if(name==='settings') renderSettings();
  window.scrollTo(0,0);
}
$('burger').onclick=()=>$('drawer').classList.contains('open')?closeMenu():openMenu();
$('scrim').onclick=closeMenu;
$('meBurger').onclick=()=>$('meDrawer').classList.contains('open')?closeMenu():openMenu('me');
$('meScrim').onclick=closeMenu;
$('tabs').addEventListener('click',e=>{ const b=e.target.closest('button[data-tab]'); if(!b) return; showTab(b.dataset.tab); closeMenu(); });

/* настройки */
function renderSettings(){
  renderBackup();
  $('sheetsNote').innerHTML= SHEETS_URL ? '<span style="color:var(--ok)">●</span> Google-таблица подключена: заявки со всех устройств попадают в неё сразу.' : 'Все данные хранятся на сервере, в файле базы sklad.db рядом с server.py.';
  applyTheme(); $('setSem').value=SEM_END; $('setSound').checked=settings().sound!==false;
  const adm=isAdmin();
  $('staffList').innerHTML=S.staff.map(st=>`<div class="row" style="flex-wrap:wrap"><span class="code">${esc(st.code)}</span><span class="nm" style="flex:1 1 170px"><b>${esc(st.name)}</b><span>${esc(st.roleTitle)}${st.active?'':' · отключён'}</span></span>${staff&&staff.code===st.code?'<span class="pill p-available">Это вы</span>':adm?`<span style="display:flex;gap:6px;flex-wrap:wrap;margin-left:auto"><button class="btn" data-staff-act="reset" data-code="${esc(st.code)}">Новый пароль</button><button class="btn ${st.active?'danger':''}" data-staff-act="${st.active?'disable':'enable'}" data-code="${esc(st.code)}">${st.active?'Отключить':'Включить'}</button></span>`:''}</div>`).join('');
  $('staffAdd').hidden=!adm; $('auditBtn').hidden=!adm; $('demoPanel').hidden=!(adm&&DEMO); $('setSem').disabled=!adm;
}
function flashSaved(t){ $('setSaved').textContent=t; clearTimeout(flashSaved.t); flashSaved.t=setTimeout(()=>$('setSaved').textContent='',2500); }
$('setSem').addEventListener('change',async e=>{ if(!e.target.value) return; try{ await api('/settings',{semEnd:e.target.value}); await refresh(); flashSaved('Сохранено: семестр заканчивается '+toDate(SEM_END).toLocaleDateString('ru-RU')+'.'); }catch(err){ e.target.value=SEM_END; flashSaved(err.message); } });
$('bkAuto').onclick=()=> bk.state==='on'?disableBackup():enableBackup();
$('bkNow').onclick=()=>{ if(!window.XLSX){ bk.err='Библиотека Excel не загрузилась: нужен интернет. Можно выгрузить таблицы по отдельности кнопками «Скачать в Excel».'; return renderBackup(); } saveWorkbook(buildWorkbook(),'Умный склад ВИШ — копия '+dfull(TODAY)+'.xlsx'); };
document.addEventListener('click',e=>{ const b=e.target.closest('[data-theme-set]'); if(!b) return; sync(); settings().theme=b.dataset.themeSet; save(); applyTheme(); flashSaved({light:'Включена светлая тема.',dark:'Включена тёмная тема.',system:'Тема как в системе.'}[b.dataset.themeSet]); });
$('setSound').addEventListener('change',e=>{ sync(); settings().sound=e.target.checked; save(); flashSaved(e.target.checked?'Звук включён.':'Звук выключен.'); if(e.target.checked) beep(); });
$('scanForm').addEventListener('submit',e=>{e.preventDefault(); scan($('scanInput').value); $('scanInput').value=''; $('scanInput').focus();});
$('mIssue').onclick=()=>setMode('issue'); $('mReturn').onclick=()=>setMode('return');
$('confirmBtn').onclick=confirmOp;
$('cancelBtn').onclick=()=>{resetOp(); setStatus('', 'Операция отменена.'); renderDesk();};

$('stuQ').addEventListener('input',()=>{ $('newStu').hidden=true; renderSugg(); });
$('stuQ').addEventListener('keydown',e=>{
  if($('sugg').hidden) return;
  const btns=[...$('sugg').querySelectorAll('button')];
  if(e.key==='ArrowDown'||e.key==='ArrowUp'){ e.preventDefault(); suggIdx=(suggIdx+(e.key==='ArrowDown'?1:-1)+btns.length)%btns.length; btns.forEach((b,i)=>b.classList.toggle('active',i===suggIdx)); }
  if(e.key==='Enter'){ e.preventDefault(); btns[suggIdx]?.click(); }
  if(e.key==='Escape'){ $('sugg').hidden=true; }
});
$('newStu').addEventListener('submit',e=>{
  e.preventDefault();
  const name=$('nsName').value.trim().replace(/\s+/g,' '), group=$('nsGroup').value;
  if(name.split(' ').length<2){ return setStatus('warn','Введите хотя бы фамилию и имя.'); }
  if(!group){ return setStatus('warn','Выберите группу из списка.'); }
  const dup=S.students.find(s=>norm(s.name)===norm(name)&&s.group===group);
  if(dup){ setStatus('warn','Такой студент уже есть, выбран из базы.'); return selectStudent(dup.id); }
  (async()=>{ try{ const d=await api('/students',{name,group}); await refresh(); $('newStu').reset(); selectStudent(d.student.id);
      setStatus('ok',`Студент добавлен: ${esc(name)}, ${esc(group)}. Сканируйте предметы.`); showCredentials(studById(d.student.id),d.tempPassword); }
    catch(err){ if(err.status===409&&err.data.id){ await refresh(); return selectStudent(err.data.id); } setStatus('bad',esc(err.message)); } })();
});

document.addEventListener('click',e=>{
  const sc=e.target.closest('[data-scan]'); if(sc){ scan(sc.dataset.scan); return; }
  const su=e.target.closest('[data-stu]'); if(su){ beep(); selectStudent(su.dataset.stu); return; }
  if(e.target.closest('#suggNew')){ openNewStudent(); return; }
  if(e.target.closest('#clearStu')){ if(cur.basket.length){ setStatus('warn','Сначала отмените или завершите операцию.'); return; } cur.student=null; cur.startedAt=null; renderDesk(); $('stuQ').focus(); return; }
  const rm=e.target.closest('[data-rm]'); if(rm){ cur.basket.splice(+rm.dataset.rm,1); renderDesk(); return; }
  const cd=e.target.closest('[data-cond]'); if(cd){ const [i,v]=cd.dataset.cond.split(':'); cur.basket[+i].cond=v; renderDesk(); return; }
  const tr=e.target.closest('[data-item]'); if(tr){ openItem(tr.dataset.item); return; }
  const pr=e.target.closest('[data-prod]'); if(pr){ $('q').value=pr.dataset.prod; $('fStatus').value=''; $('fCat').value=''; renderStock(); showTab('stock'); return; }
  const lf=e.target.closest('[data-lf]'); if(lf){ labFmt=lf.dataset.lf; document.querySelectorAll('[data-lf]').forEach(b=>b.setAttribute('aria-pressed',b===lf)); renderSheet(); return; }
  if(e.target.id==='modal') closeModal();
  if(!e.target.closest('.who-search')) $('sugg').hidden=true;
});
$('labList').addEventListener('change',e=>{ const n=e.target.dataset.lab; if(!n) return; e.target.checked?labSel.add(n):labSel.delete(n); renderSheet(); });
$('labAll').onclick=()=>{ products().forEach(p=>labSel.add(p.name)); renderLabList(); };
$('labNone').onclick=()=>{ labSel.clear(); renderLabList(); };
$('printBtn').onclick=()=>{ try{ window.print(); }catch(e){} };

document.addEventListener('keydown',e=>{
  if(e.key==='Escape'){ closeModal(); closeMenu(); }
  if($('app').hidden) return;
  const a=document.activeElement; const typing=a&&(a.tagName==='INPUT'||a.tagName==='SELECT'||a.tagName==='TEXTAREA');
  if(!typing && !$('tab-desk').hidden && e.key.length===1 && !e.ctrlKey && !e.metaKey) $('scanInput').focus();
});
['q','fStatus','fCat'].forEach(id=>$(id).addEventListener('input',renderStock));
['catQ','catCat'].forEach(id=>$(id).addEventListener('input',renderCatalog));
['onlyOver','hGroup'].forEach(id=>$(id).addEventListener('change',renderHolders));
$('addToggle').onclick=()=>{$('addForm').hidden=!$('addForm').hidden;};
$('addForm').addEventListener('submit',e=>{
  e.preventDefault(); const name=$('aName').value.trim(); if(!name) return;
  const cnt=Math.min(50,Math.max(1,+$('aCount').value||1));
  (async()=>{ try{ const d=await api('/items',{name,cat:$('aCat').value,count:cnt,loan:+$('aLoan').value}); labSel.add(name); $('addForm').reset(); $('addForm').hidden=true; await refresh(); openItem(d.made[0]); }
    catch(err){ alert(err.message); } })();
});
$('resetBox').addEventListener('click',e=>{
  if(e.target.id==='resetBtn'){ $('resetBox').innerHTML='<span class="inline-confirm">Сбросить все операции? <button class="btn danger" id="resetYes">Да</button><button class="btn" id="resetNo">Нет</button></span>'; }
  else if(e.target.id==='resetYes'){ $('resetBox').innerHTML='<button class="btn" id="resetBtn">Сбросить демо</button>'; api('/admin/reset-demo',{}).then(()=>{ resetOp(); setMode('issue'); return refresh(); }).catch(err=>alert(err.message)); }
  else if(e.target.id==='resetNo'){ $('resetBox').innerHTML='<button class="btn" id="resetBtn">Сбросить демо</button>'; }
});

$('rqQ').addEventListener('input',()=>{ rejecting=null; renderRequests(); });
$('rqSort').addEventListener('change',renderRequests);
$('reqList').addEventListener('change',e=>{ const id=e.target.dataset.rqPick; if(!id) return; e.target.checked?rqPicked.add(id):rqPicked.delete(id); e.target.closest('.req').classList.toggle('picked',e.target.checked); updateBulk(); });
$('rqAll').addEventListener('change',e=>{ rqVisible.filter(r=>r.status==='new').forEach(r=>e.target.checked?rqPicked.add(r.id):rqPicked.delete(r.id)); renderRequests(); });
$('rqBulkOk').onclick=bulkApprove;
$('rqCsv').onclick=exportRequests; $('logCsv').onclick=exportLog; $('holdCsv').onclick=exportHolders;
// Данные обновляются с сервера каждые 15 секунд: заявки студентов и выдачи на других стойках появляются сами.
setInterval(()=>{ if((staff||me)&&document.visibilityState==='visible'&&!$('modal').dataset.lock) refresh().catch(()=>{}); },15000);

/* ---------- пароли и безопасность ---------- */
function isAdmin(){ return !!staff&&staff.role==='admin'; }
function closeModal(){ if($('modal').dataset.lock) return; $('modal').hidden=true; }
function openPasswordForm(forced,typed=''){
  const m=$('modal'); if(forced) m.dataset.lock='1'; else delete m.dataset.lock;
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>${forced?'Придумайте свой пароль':'Смена пароля'}</h3><div class="note" style="margin:0">${forced?'Вы вошли по временному паролю. Чтобы продолжить, задайте свой — не короче 8 символов.':'Не короче 8 символов. После смены вход на других устройствах закроется.'}</div></div>${forced?'':'<button class="x" id="closeModal" aria-label="Закрыть">×</button>'}</div>
  <form class="rform" id="pwForm" autocomplete="on" novalidate>
    <label id="pwOldWrap">Текущий пароль<input id="pwOld" type="password" autocomplete="current-password"></label>
    <label>Новый пароль<input id="pwNew" type="password" autocomplete="new-password"></label>
    <label>Повторите новый пароль<input id="pwNew2" type="password" autocomplete="new-password"></label>
    <div class="err" id="pwErr"></div>
    <button class="btn primary" type="submit" style="padding:12px">Сохранить пароль</button>
    ${forced?'<button class="btn" type="button" id="pwLogout">Выйти</button>':''}
  </form>`;
  if(forced&&typed){ $('pwOld').value=typed; $('pwOldWrap').hidden=true; }
  m.hidden=false;
  if($('closeModal')) $('closeModal').onclick=closeModal;
  if($('pwLogout')) $('pwLogout').onclick=()=>{ delete m.dataset.lock; staff?logout():studentLogout(); };
  ($('pwOld').value?$('pwNew'):$('pwOld')).focus();
  $('pwForm').onsubmit=async ev=>{
    ev.preventDefault();
    const n=$('pwNew').value;
    if(n.length<8) return void($('pwErr').textContent='Пароль должен быть не короче 8 символов.');
    if(n!==$('pwNew2').value) return void($('pwErr').textContent='Пароли не совпадают.');
    try{ await api('/password',{old:$('pwOld').value,new:n}); }
    catch(e){ $('pwErr').textContent=e.message; if(e.data&&e.data.field==='old'){ $('pwOldWrap').hidden=false; $('pwOld').value=''; $('pwOld').focus(); } return; }
    delete m.dataset.lock; m.hidden=true; if(staff) flashSaved('Пароль изменён.');
    refresh().catch(()=>{});
  };
}
function showCredentials(who,pw,isStaff=false){
  if(!who||!pw) return;
  const login=isStaff?who.code:who.id;
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>Данные для входа</h3><div class="note" style="margin:0">${esc(who.name||'')}${!isStaff&&who.group?', '+esc(who.group):''}. Пароль показывается один раз: передайте его лично. При первом входе ${isStaff?'сотрудник':'студент'} придумает свой.</div></div><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
  <div class="codes" style="flex-direction:column;align-items:stretch;gap:10px;color:#111111;text-align:left">
    <div><div style="font-size:13px;color:#555555">${isStaff?'Код сотрудника':'Номер студенческого — логин'}</div><div class="mono" style="font-size:22px;font-weight:700">${esc(login)}</div></div>
    <div><div style="font-size:13px;color:#555555">Временный пароль</div><div class="mono" style="font-size:22px;font-weight:700">${esc(pw)}</div></div>
  </div>
  <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn primary" id="credCopy">Скопировать</button><button class="btn" id="credOk">Готово</button></div>`;
  delete $('modal').dataset.lock; $('modal').hidden=false;
  $('closeModal').onclick=$('credOk').onclick=closeModal;
  $('credCopy').onclick=()=>{ const t=`Умный склад ВИШ\nЛогин: ${login}\nВременный пароль: ${pw}`; try{ navigator.clipboard.writeText(t).then(()=>{ $('credCopy').textContent='Скопировано'; }).catch(()=>{}); }catch(e){} };
}
async function openAudit(){
  let d; try{ d=await api('/audit'); }catch(e){ return alert(e.message); }
  $('modalCard').innerHTML=`<div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start"><div><h3>Журнал безопасности</h3><div class="note" style="margin:0">Последние 300 событий: входы, неудачные попытки, пароли, действия администратора.</div></div><button class="x" id="closeModal" aria-label="Закрыть">×</button></div>
  <div class="tablebox" style="margin-top:12px"><table><thead><tr><th>Когда</th><th>Кто</th><th>Событие</th><th>Адрес</th></tr></thead><tbody>${d.audit.map(a=>`<tr><td class="mono">${esc(dtstr(a.t))}</td><td class="mono">${esc(a.actor||'')}</td><td>${esc(a.action)}${a.detail?`<br><span class="note" style="margin:0">${esc(a.detail)}</span>`:''}</td><td class="mono">${esc(a.ip||'')}</td></tr>`).join('')||'<tr><td colspan="4" class="empty">Событий пока нет.</td></tr>'}</tbody></table></div>`;
  delete $('modal').dataset.lock; $('modal').hidden=false; $('closeModal').onclick=closeModal;
}
document.addEventListener('click',async e=>{
  const sa=e.target.closest('[data-staff-act]');
  if(sa){ const code=sa.dataset.code, act=sa.dataset.staffAct; sa.disabled=true;
    try{ const d=await api(`/staff/${encodeURIComponent(code)}/${act}`,{}); await refresh(); renderSettings(); if(d.tempPassword) showCredentials(S.staff.find(x=>x.code===code)||{code,name:''},d.tempPassword,true); }
    catch(err){ alert(err.message); sa.disabled=false; } return; }
  if(e.target.id==='auditBtn'){ openAudit(); return; }
  if(e.target.id==='chPwBtn'||e.target.id==='meChPw'){ closeMenu(); openPasswordForm(false); return; }
  if(e.target.id==='resetStuPw'){ const st=studById(cur.student); if(!st) return;
    try{ const d=await api(`/students/${encodeURIComponent(st.id)}/reset-password`,{}); showCredentials(st,d.tempPassword); refresh().catch(()=>{}); }
    catch(err){ setStatus('bad',esc(err.message)); } return; }
});
$('staffAdd').addEventListener('submit',async e=>{
  e.preventDefault();
  const body={code:$('sfCode').value.trim(),name:$('sfName').value.trim(),role:$('sfRole').value};
  try{ const d=await api('/staff',body); $('staffAdd').reset(); await refresh(); renderSettings(); showCredentials({code:body.code,name:body.name},d.tempPassword,true); }
  catch(err){ alert(err.message); }
});
(async function boot(){
  let d; try{ d=await api('/session'); }catch(e){ $('loginErr').textContent=e.message; return; }
  DEMO=!!d.demo; $('demoBadge').hidden=!DEMO;
  if(d.today){ TODAY=toDate(d.today); TODAY.setHours(12,0,0,0); }
  if(d.settings&&d.settings.semEnd) SEM_END=d.settings.semEnd;
  if(d.demoHints){
    const h=d.demoHints;
    $('staffDemo').innerHTML='Демо: '+h.staff.map(x=>`код <b>${esc(x[0])}</b>, пароль <b>${esc(x[1])}</b> (${esc(x[2])})`).join('<br>или ');
    $('studentDemo').innerHTML=`Демо: номер <b>${esc(h.student[0])}</b>, пароль <b>${esc(h.student[1])}</b> (${esc(h.student[2])})`;
    $('staffDemo').hidden=false; $('studentDemo').hidden=false;
  }
  if(d.user) await enterAs(d.user,'');
})();
restoreBackup(); window.addEventListener('online',flushSheets); setInterval(flushSheets,60000); flushSheets();
$('staffCode').focus();
