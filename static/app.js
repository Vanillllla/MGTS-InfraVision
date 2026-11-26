'use strict';
const $=s=>document.querySelector(s), main=$('#main'), modal=$('#modal-root');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=n=>Number(n).toLocaleString('ru-RU'), dateFmt=d=>d?String(d).slice(0,10).split('-').reverse().join('.'):'—';
const moscowDate = new Intl.DateTimeFormat('ru-RU', {timeZone:'Europe/Moscow', year:'numeric', month:'2-digit', day:'2-digit'});
const localDate = ts => ts ? moscowDate.format(new Date(ts)) : '—';
const statusNames=['В удовлетворительном состоянии','Требует проверки','Требует ремонта'];
const shortNames=['Удовлетворительное','Требует проверки','Требует ремонта'];
const paths={plus:'<path d="M12 5v14M5 12h14"/>',minus:'<path d="M5 12h14"/>',close:'<path d="m6 6 12 12M18 6 6 18"/>',reset:'<path d="M3 11a9 9 0 1 1 2 7M3 4v7h7"/>',home:'<path d="M3 11 12 3l9 8v10H3zM9 21v-8h6v8"/>',pin:'<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0z"/><circle cx="12" cy="10" r="3"/>',chart:'<rect x="3" y="12" width="4" height="9" rx="1"/><rect x="10" y="6" width="4" height="15" rx="1"/><rect x="17" y="2" width="4" height="19" rx="1"/>',list:'<path d="M8 5h13M8 12h13M8 19h13"/><circle cx="3" cy="5" r="1"/><circle cx="3" cy="12" r="1"/><circle cx="3" cy="19" r="1"/>',calendar:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M7 2v5M17 2v5"/>',layers:'<path d="m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5"/>',wrench:'<path d="M15 3a6 6 0 0 0-7 8L2 17a3 3 0 0 0 4 4l6-6a6 6 0 0 0 8-7l-4 4-4-4z"/>',warn:'<path d="m12 3 10 18H2zM12 9v5M12 17v.5"/>',check:'<path d="m4 12 5 5L20 6"/>',pole:'<path d="M12 3v19M5 7h14M8 5v4M16 5v4"/>',cabinet:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M12 3v18M15 11v2"/>',target:'<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 1v4M12 19v4M1 12h4M19 12h4"/>',upload:'<path d="M7 17H5a4 4 0 0 1 0-8 7 7 0 0 1 13-2 5 5 0 0 1 0 10h-2M12 21V10m-4 4 4-4 4 4"/>',open:'<path d="M14 3h7v7M21 3 11 13M10 3H4v17h17v-7"/>',edit:'<path d="m3 17 13-13 4 4L7 21H3zM13 7l4 4"/>',download:'<path d="M12 3v12m-5-5 5 5 5-5M3 17v4h18v-4"/>'};
const icon=n=>`<span class="icon"><svg viewBox="0 0 24 24" aria-hidden="true">${paths[n]||paths.layers}</svg></span>`;
const kindIcon=o=>icon(o.type_code==='pole'?'pole':o.type_code==='cabinet'?'cabinet':'layers');
const badge=s=>`<span class="badge b${s}">${esc(statusNames[s]||'Неизвестно')}</span>`;
const photo=p=>p?'/media/'+p.split('/').map(encodeURIComponent).join('/'):'', img=(p,cls='thumb')=>p?`<img class="${cls}" src="${esc(photo(p))}" alt="Фото объекта" decoding="async" loading="${cls==='thumb'||cls==='gallery-photo'?'lazy':'eager'}">`:`<div class="${cls}"></div>`;
const idText=o=>o.external_id||`№${o.id}`;
const conf=o=>o.confidence==null?'—':`${Math.round(o.confidence*100)}%`;
const severity=o=>o.severity??o.effective_status??o.status;
const coordinates=o=>Number.isFinite(o.latitude)&&Number.isFinite(o.longitude)?`${o.latitude.toFixed(6)}, ${o.longitude.toFixed(6)}`:'Нет координат';
const critical=s=>['Низкая','Средняя','Высокая'][s]||'—';
const crit=s=>`<span class="badge b${s}">${critical(s)}</span>`;
let data=null, screen='dashboard', selected=null,lastObject=null,returnScreen='registry', filters={type:'',status:'',critical:'',search:'',damage:'',review:''}, order={key:'id',dir:1}, page=1, perPage=10, mapMode='objects', mapView=null, detail=null, refreshSeq=0;
let currentMap = null, previewItem = null;
async function api(url,opts={}){const r=await fetch(url,opts);if(!r.ok){let d;try{d=await r.json()}catch{};const e=d?.detail;throw Error(typeof e==='string'?e:e?.message||`Ошибка ${r.status}`)}return r.json()}
function toast(s){const t=$('#toast');t.textContent=s;t.style.display='block';clearTimeout(t.timer);t.timer=setTimeout(()=>t.style.display='none',4200)}
function resetFilters(){filters={type:'',status:'',critical:'',search:'',damage:'',review:''};page=1}
function setDateOptions(){const el=$('#date');el.innerHTML=data.dates.map(d=>`<option value="${esc(d)}" ${d===data.date?'selected':''}>${dateFmt(d)}</option>`).join('');if(!data.dates.includes(data.date))el.insertAdjacentHTML('beforeend',`<option selected>${esc(data.date)}</option>`)}
async function refresh(day){const seq=++refreshSeq;try{const next=await api('/api/snapshot'+(day?'?date='+encodeURIComponent(day):''));if(seq!==refreshSeq)return;data=next;setDateOptions();if(!data.items.some(o=>o.id===selected))selected=null;if(!data.items.some(o=>o.id===lastObject))lastObject=null;detail=null;render()}catch(e){if(seq===refreshSeq){if(data){$('#date').value=data.date;toast(e.message)}else main.innerHTML=`<div class="card empty">${esc(e.message)} <button data-action="retry">Повторить</button></div>`;}}}
const navItems=[['dashboard','home','Дашборд'],['map','pin','Карта'],['analytics','chart','Аналитика'],['registry','list','Реестр объектов']];
function nav() {
  const bar = $('#nav');
  if (!bar.children.length) bar.innerHTML = navItems.map(([key, i, label]) =>
    `<button data-nav="${key}">${icon(i)}${label}</button>`).join('');
  for (const button of bar.children) {
    const active = button.dataset.nav === screen;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
}
function go(next) {
  if (!data) return;
  if (next !== screen) {
    screen = next;
    detail = null;
  }
  render();
  window.scrollTo(0, 0);
}
function openObject(id) {
  if (screen !== 'analytics') returnScreen = screen;
  lastObject = selected = Number(id);
  go('analytics');
}
function updatePreview() {
  const host = $('#preview-host');
  if (!host) return;
  const obj = selectedObj() || null;
  if (obj !== previewItem) host.innerHTML = preview(obj);
  previewItem = obj;
  host.hidden = !obj;
  host.parentElement.classList.toggle('no-side', !obj);
  currentMap?.setSelected(selected);
  for (const row of main.querySelectorAll('tr[data-select]')) {
    row.classList.toggle('selected', Number(row.dataset.select) === selected);
  }
}
function select(id) {
  selected = lastObject = Number(id);
  updatePreview();
}
function filtered(){const q=filters.search.trim().toLocaleLowerCase('ru');return data.items.filter(o=>(!filters.type||o.type_code===filters.type)&&(!filters.status||o.status===+filters.status)&&(!filters.critical||severity(o)===+filters.critical)&&(!filters.damage||o.damage===filters.damage)&&(!filters.review||(filters.review==='pending'?o.review_status==null:o.review_status!=null))&&(!q||[idText(o),o.address,o.damage,o.type_name].some(v=>String(v??'').toLocaleLowerCase('ru').includes(q))))}
function selectedObj(){return data.items.find(o=>o.id===selected)}
function kpis(small=false){const total=data.items.length, defs=[['all','layers','Всего объектов',total,''],['2','wrench','Требуют ремонта',data.counts[2],'red'],['1','warn','Требуют проверки',data.counts[1],'yellow'],['0','check','Удовлетворительное состояние',data.counts[0],'green']];return `<div class="kpis ${small?'registry-kpis':''}">${defs.map(([s,i,t,n,c])=>`<button class="card kpi ${c}" data-kpi="${s}"><span class="metric-icon">${icon(i)}</span><span><strong>${fmt(n)}</strong><span class="label">${t}</span></span>${s!=='all'?`<span class="pct badge b${s}">${total?(n/total*100).toLocaleString('ru-RU',{maximumFractionDigits:1}):0}%</span>`:''}</button>`).join('')}</div>`}
function donut(){const t=data.items.length, a=t?data.counts[0]/t*100:0,b=t?data.counts[1]/t*100:0;return `<div class="donut-wrap"><div class="donut" style="background:${t?`conic-gradient(#25bd53 0 ${a}%,#ffba00 ${a}% ${a+b}%,#ff3547 ${a+b}% 100%)`:'#e5eaf4'}"><div class="donut-inner"><b>${fmt(t)}</b><span>объектов</span></div></div><div class="legend">${[0,1,2].map(s=>`<div class="legend-row"><i class="dot s${s}"></i><span>${shortNames[s]}</span><strong>${fmt(data.counts[s])}</strong></div>`).join('')}</div></div>`}
function chart(values,labels,levels=false){if(!values.length)return '<div class="empty">Нет данных</div>';const w=500,h=180,l=levels?72:35,r=18,top=10,bt=31,max=levels?2:Math.max(4,Math.ceil(Math.max(...values)/4)*4);const xs=values.map((_,i)=>values.length===1?(w+l-r)/2:l+i*(w-l-r)/(values.length-1));const ys=values.map(v=>top+(max-v)/max*(h-top-bt));let out=`<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="График динамики">`;const ticks=levels?[0,1,2]:[0,max/4,max/2,max*3/4,max];for(const t of ticks){const y=top+(max-t)/max*(h-top-bt);out+=`<line class="grid" x1="${l}" x2="${w-r}" y1="${y}" y2="${y}"/><text x="${l-6}" y="${y+3}" text-anchor="end">${levels?critical(t):fmt(t)}</text>`}if(values.length>1){out+=`<path d="M${xs[0]},${h-bt} L${xs.map((x,i)=>`${x},${ys[i]}`).join(' L')} L${xs.at(-1)},${h-bt} Z" fill="#ff35471b"/><polyline class="line" points="${xs.map((x,i)=>`${x},${ys[i]}`).join(' ')}"/>`}xs.forEach((x,i)=>{out+=`<circle class="point" cx="${x}" cy="${ys[i]}" r="4.5"><title>${esc(labels[i])}: ${levels?critical(values[i]):values[i]}</title></circle>`;if(i===0||i===xs.length-1||xs.length<=8||i%Math.ceil(xs.length/6)===0)out+=`<text x="${x}" y="${h-7}" text-anchor="middle">${esc(labels[i])}</text>`});return out+'</svg>'}
function dashboard(){const types=data.types.map(t=>({...t,n:data.items.filter(o=>o.type_code===t.code).length})),criticalItems=[...data.items].filter(o=>o.status>0).sort((a,b)=>severity(b)-severity(a)||a.id-b.id).slice(0,5);main.innerHTML=`<div class="page-head"><div><h1>Дашборд</h1></div></div>${kpis()}<div class="dashboard-top"><section class="card"><h2>Распределение состояния объектов</h2>${donut()}</section><section class="card"><h2>Динамика объектов, требующих ремонта</h2>${chart(data.trend.map(t=>t.counts[2]),data.trend.map(t=>dateFmt(t.date).slice(0,5)))}<p class="muted">Состояние на конец каждой даты обследования</p></section><section class="card bars"><h2>Распределение по типам объектов</h2>${types.map(t=>`<div class="bar-row"><span>${esc(t.name)}</span><div class="bar-track"><div class="bar-fill" style="width:${data.items.length?t.n/data.items.length*100:0}%"></div></div><strong>${fmt(t.n)}</strong></div>`).join('')}</section></div><div class="dashboard-bottom"><section class="card"><div class="section-head"><h2>Карта проблемных объектов</h2><button class="text" data-nav="map">Открыть карту →</button></div><div id="mini-map" class="map mini"></div></section><section class="card"><div class="section-head"><h2>Наиболее критичные объекты</h2><button class="text" data-action="critical-all">Смотреть все →</button></div><div class="table-wrap"><table class="mini-table"><thead><tr><th>ID объекта</th><th>Фото</th><th>Повреждение</th><th>Адрес</th><th>Статус</th></tr></thead><tbody>${criticalItems.map(o=>`<tr class="selectable" tabindex="0" data-open="${o.id}"><td><b>${esc(idText(o))}</b></td><td>${img(o.image_path)}</td><td>${esc(o.damage||'—')}</td><td>${esc(o.address||'—')}</td><td>${badge(o.status)}</td></tr>`).join('')||'<tr><td colspan="5">Нет проблемных объектов</td></tr>'}</tbody></table></div></section></div>`;currentMap=mountMap($('#mini-map'),data.items.filter(o=>o.status>0),true)}
function filterHTML(isMap=false){const opt=(val,label,key)=>`<option value="${esc(val)}" ${filters[key]===String(val)?'selected':''}>${esc(label)}</option>`;return `<div class="filters"><label>Тип объекта<select data-filter="type">${opt('','Все типы','type')}${data.types.map(t=>opt(t.code,t.name,'type')).join('')}</select></label><label>Статус<select data-filter="status">${opt('','Все статусы','status')}${statusNames.map((s,i)=>opt(i,s,'status')).join('')}</select></label>${isMap?'':`<label>Повреждение<select data-filter="damage">${opt('','Любое','damage')}${[...new Set(data.items.map(o=>o.damage).filter(Boolean))].sort().map(d=>opt(d,d,'damage')).join('')}</select></label>`}<label>Критичность<select data-filter="critical">${opt('','Все уровни','critical')}${[0,1,2].map(i=>opt(i,critical(i),'critical')).join('')}</select></label>${isMap?'':`<label class="search">Поиск<input id="search" data-filter="search" placeholder="ID, адрес или описание" value="${esc(filters.search)}"></label><button class="text" data-action="reset">${icon('reset')} Сбросить фильтры</button>`}</div>`}
function field(i,k,v){return `<div class="detail-row"><span class="key">${icon(i)}${k}</span><span class="value">${v}</span></div>`}
function preview(o){if(!o)return '';return `<aside class="card preview"><div class="section-head"><h2>Объект ${esc(idText(o))}</h2><button class="icon-btn" data-action="close-preview" aria-label="Закрыть">${icon('close')}</button></div>${img(o.image_path,'preview-img')}<div class="preview-fields">${field('layers','Тип объекта',esc(o.type_name))}${field('wrench','Повреждение',esc(o.damage||'—'))}${field('warn','Статус',badge(o.status))}${field('chart','Критичность',crit(severity(o)))}${field('pin','Адрес',esc(o.address||'—'))}${field('target','Координаты',coordinates(o))}${field('calendar','Дата обследования',localDate(o.captured_at))}</div><button class="primary" data-open="${o.id}">${icon('open')} Открыть карточку объекта</button></aside>`}
function sortedItems(){const key=order.key;return [...filtered()].sort((a,b)=>{let x=key==='critical'?severity(a):a[key],y=key==='critical'?severity(b):b[key];if(x==null)return y==null?a.id-b.id:1;if(y==null)return -1;return order.dir*(typeof x==='number'?x-y:String(x).localeCompare(String(y),'ru'))||a.id-b.id})}
const registryCols = [['external_id','ID объекта'],['','Фото'],['type_name','Тип объекта'],['damage','Повреждение'],['status','Статус'],['confidence','Уверенность ML'],['critical','Критичность'],['address','Адрес']];
function registry() {
  main.innerHTML = `<div class="page-head"><div><h1>Реестр объектов</h1></div><div class="object-actions"><button data-action="email-report">Отправить отчёт</button><button data-action="export">${icon('download')} Экспорт CSV</button></div></div><div id="registry-kpis">${kpis(true)}</div><div class="split no-side"><section class="card registry-main">${filterHTML()}
    <div class="table-wrap"><table><thead><tr>${registryCols.map(([k,t])=>`<th>${k?`<button data-sort="${k}">${t} <span class="sort-arrow" aria-hidden="true"></span></button>`:t}</th>`).join('')}</tr></thead><tbody></tbody></table></div>
    <div class="pagination"><span id="range-label"></span><div class="pages">
      <label>Строк на странице: <select id="per-page">${[10,25,50,100].map(n=>`<option>${n}</option>`).join('')}</select></label>
      <button aria-label="Предыдущая страница" data-page="0">‹</button><span id="page-label"></span><button aria-label="Следующая страница" data-page="2">›</button>
    </div></div></section><div id="preview-host" hidden></div></div>`;
  updateRegistry();
}
function updateRegistry() {
  const items = sortedItems();
  const pages = Math.max(1,Math.ceil(items.length/perPage));
  page = Math.min(page, pages);
  const part = items.slice((page-1)*perPage,page*perPage);
  const table = main.querySelector('.registry-main table');
  for (const button of table.querySelectorAll('[data-sort]')) {
    const active = button.dataset.sort === order.key;
    button.lastElementChild.textContent = active ? (order.dir===1?'↑':'↓') : '↕';
    button.parentElement.setAttribute('aria-sort', active ? (order.dir===1?'ascending':'descending') : 'none');
  }
  table.tBodies[0].innerHTML = part.map(o=>`<tr class="selectable ${o.id===selected?'selected':''}" data-select="${o.id}" tabindex="0"><td><b>${esc(idText(o))}</b></td><td>${img(o.image_path)}</td><td>${esc(o.type_name)}</td><td>${esc(o.damage||'—')}</td><td>${badge(o.status)}</td><td>${conf(o)}</td><td>${crit(severity(o))}</td><td>${esc(o.address||'—')}</td></tr>`).join('')||'<tr><td colspan="8" class="empty">Нет объектов по выбранным фильтрам</td></tr>';
  $('#per-page').value = perPage;
  $('#range-label').textContent = `Показано ${items.length ? (page-1)*perPage+1 : 0}–${Math.min(page*perPage,items.length)} из ${fmt(items.length)}`;
  $('#page-label').textContent = `${page} / ${pages}`;
  const [previous, next] = main.querySelectorAll('[data-page]');
  previous.dataset.page = page-1;
  previous.disabled = page <= 1;
  next.dataset.page = page+1;
  next.disabled = page >= pages;
  updatePreview();
}
function mapPage() {
  main.innerHTML = `<section class="card map-toolbar">${filterHTML(true)}<div class="segmented">
    <button data-mapmode="objects">${icon('pin')} Объекты</button>
    <button data-mapmode="heat">${icon('layers')} Тепловая карта</button></div></section>
    <div class="map-stage no-side"><section class="card map-card"><div class="map" id="big-map" aria-label="Карта объектов"></div></section>
    <div id="preview-host" hidden></div></div>`;
  currentMap = mountMap($('#big-map'), filtered(), false);
  updateMapControls();
  updatePreview();
}
function updateMapControls() {
  for (const b of main.querySelectorAll('[data-mapmode]')) {
    const active = b.dataset.mapmode === mapMode;
    b.classList.toggle('on', active);
    b.setAttribute('aria-pressed', String(active));
  }
}
function updateResults() {
  if (!filtered().some(o=>o.id===selected)) selected=null;
  if (screen === 'registry') updateRegistry();
  if (screen === 'map') {
    currentMap.setItems(filtered());
    updatePreview();
  }
}
function syncFilters() {
  for (const el of main.querySelectorAll('[data-filter]')) el.value = filters[el.dataset.filter];
}
function objectPage(){const o=data.items.find(o=>o.id===lastObject);if(!o){main.innerHTML='<section class="card empty"><h2>Выберите объект для анализа</h2><p>Карточка содержит историю обследований выбранного объекта.</p><br><button class="primary" data-nav="registry">Открыть реестр объектов</button></section>';return}if(!detail||detail.object.id!==o.id){if (!main.querySelector('.object-layout')) main.innerHTML='<div class="empty">Загрузка карточки…</div>';main.inert=true;main.setAttribute('aria-busy','true');const d=data.date,id=o.id;api(`/api/objects/${id}?date=${encodeURIComponent(d)}`).then(result=>{if(screen==='analytics'&&lastObject===id&&data.date===d){detail=result;render()}}).catch(e=>{if(screen==='analytics'&&lastObject===id&&data.date===d){main.inert=false;main.removeAttribute('aria-busy');main.innerHTML=`<div class="empty">${esc(e.message)} <button data-action="retry">Повторить</button></div>`}});return}const h=detail.history,chron=[...h].reverse(),last=h[0];main.innerHTML=`<div class="breadcrumb"><button class="text" data-action="back-object">← Назад</button><span>/</span><span>Аналитика</span><span>/</span><span>Объект ${esc(idText(o))}</span></div><div class="object-layout"><div class="object-side"><section class="card"><div class="object-title"><h1>Объект ${esc(idText(o))}</h1>${badge(o.status)}</div><a href="${esc(photo(o.image_path))}" target="_blank" rel="noopener">${img(o.image_path,'object-photo')}</a>${field('layers','Тип объекта',esc(o.type_name))}${field('wrench','Повреждение',esc(o.damage||'—'))}${field('pin','Адрес',esc(o.address||'—'))}${field('target','Координаты',coordinates(o))}${o.location_source==='camera_gps'?field('pin','Источник координат','GPS камеры (приблизительно)'):''}${o.employee?field('layers','Сотрудник',esc(o.employee)):''}${o.device_id?field('layers','Устройство',esc(o.device_id)):''}${o.vehicle_id?field('layers','Автомобиль',esc(o.vehicle_id)):''}${o.compass!=null?field('target','Азимут',esc(o.compass)+'°'):''}${o.is_mock?'<p class="muted">Демонстрационное предсказание (MockPipeline)</p>':''}${field('calendar','Первое выявление',localDate(o.first_captured_at))}${field('calendar','Последнее обследование',localDate(o.captured_at))}${field('chart','Уверенность ML',conf(o))}${field('warn','Критичность',crit(severity(o)))}${field('check','Верификация',last?.review_status==null?'Не проверено':'Проверено инженером')}<div class="object-actions"><button class="primary" data-action="object-map" ${o.latitude==null||o.longitude==null?'disabled':''}>${icon('pin')} Показать на карте</button><button data-action="edit">${icon('edit')} Редактировать</button></div><div id="review-panel"></div></section></div><div class="stack"><div class="object-top"><section class="card"><h2>Динамика состояния объекта</h2>${chart(chron.map(r=>severity(r)),chron.map(r=>localDate(r.captured_at).slice(0,5)),true)}<p class="muted">Критичность ML; для записей без отдельной оценки — технический статус.</p></section><section class="card"><h2>Изменение критичности</h2>${h.slice(0,6).map(r=>`<div class="history-row"><i class="dot s${r.effective_status}"></i><span>${localDate(r.captured_at)}</span><span>→</span>${crit(severity(r))}</div>`).join('')}</section></div><section class="card"><h2>История обследований</h2><div class="table-wrap"><table><thead><tr><th>Дата</th><th>Статус</th><th>Критичность</th><th>Повреждение</th><th>Уверенность ML</th><th>Фото</th></tr></thead><tbody>${h.map(r=>`<tr><td class="nowrap">${localDate(r.captured_at)}</td><td>${badge(r.effective_status)}</td><td>${crit(severity(r))}</td><td>${esc(r.effective_damage||'—')}</td><td>${conf(r)}${r.review_status!=null?' <span title="Проверено инженером">✓</span>':''}</td><td><a href="${esc(photo(r.image_path))}" target="_blank" rel="noopener">Фото ↗</a></td></tr>`).join('')}</tbody></table></div></section><section class="card"><h2>Фотографии обследований</h2><div class="gallery">${chron.map(r=>`<a class="gallery-item" href="${esc(photo(r.image_path))}" target="_blank" rel="noopener">${img(r.image_path,'gallery-photo')}<span>${localDate(r.captured_at)} ${badge(r.effective_status)}</span></a>`).join('')}</div></section></div></div>`}
function reviewEdit(){const last=detail?.history[0];if(!last)return;$('#review-panel').innerHTML=`<div class="notice"><b>Ручная верификация наблюдения</b><div class="filters" style="margin:12px 0"><label>Состояние<select id="review-status">${statusNames.map((s,i)=>`<option value="${i}" ${last.effective_status===i?'selected':''}>${s}</option>`).join('')}</select></label></div><div class="filters"><label>Повреждение<input id="review-damage" value="${esc(last.effective_damage||'')}" maxlength="4096"></label></div><p class="muted">Исходный прогноз модели не изменится.</p><div class="object-actions"><button data-action="cancel-review">Отмена</button><button class="primary" data-action="save-review">Сохранить</button></div></div>`;const st=$('#review-status'),d=$('#review-damage');const toggle=()=>{d.disabled=st.value==='0';if(d.disabled)d.value=''};st.onchange=toggle;toggle()}
function render() {
  if (!data) return;
  nav();
  const sameScreen = main.dataset.screen === screen;
  if (sameScreen && (screen === 'map' || screen === 'registry')) {
    const region = main.querySelector('.filters');
    const template = document.createElement('template');
    template.innerHTML = filterHTML(screen === 'map');
    for (const fresh of template.content.querySelectorAll('select')) {
      const el = region.querySelector(`[data-filter="${fresh.dataset.filter}"]`);
      if (el.innerHTML !== fresh.innerHTML) el.replaceChildren(...fresh.children);
    }
    syncFilters();
    if (screen === 'registry') $('#registry-kpis').innerHTML = kpis(true);
    updateResults();
    return;
  }
  currentMap?.destroy();
  currentMap = null;
  previewItem = null;
  main.dataset.screen = screen;
  main.inert = false;
  main.removeAttribute('aria-busy');
  if (screen === 'dashboard') dashboard();
  else if (screen === 'map') mapPage();
  else if (screen === 'registry') registry();
  else objectPage();
}
function download(){const rows=sortedItems();const csvCell=v=>{let s=String(v??'');if(/^[\s]*[=+\-@\t\r\n]/.test(s))s="'"+s;return '"'+s.replace(/"/g,'""')+'"'};const cols=['ID','Тип','Повреждение','Статус','Уверенность ML','Адрес','Широта','Долгота','Дата'];const content=[cols,...rows.map(o=>[idText(o),o.type_name,o.damage,statusNames[o.status],o.confidence,o.address,o.latitude,o.longitude,localDate(o.captured_at)])].map(r=>r.map(csvCell).join(';')).join('\r\n');const url=URL.createObjectURL(new Blob(['\ufeff'+content],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download=`registry_${data.date}.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);toast('Реестр выгружен')}
let uploadState=null;
function showUpload(){uploadState={device:'',date:data?.date||new Date().toISOString().slice(0,10),photos:[],metadata:null,result:null,busy:false,error:''};renderUpload()}
const sizeFmt=n=>n>=1048576?`${(n/1048576).toFixed(1)} МБ`:`${Math.max(1,Math.round(n/1024))} КБ`;
const backupMode=u=>u.photos.length===1&&/\.zip$/i.test(u.photos[0].name)&&!u.metadata;
function renderUpload() {
  const u = uploadState;
  if (!u) {
    const dialog = modal.querySelector('dialog');
    if (dialog) { dialog.close(); dialog.remove(); $('#upload').focus({preventScroll:true}); }
    return;
  }
  if (!modal.firstElementChild) {
    modal.innerHTML = `<dialog class="modal" aria-label="Загрузка данных"><div class="modal-head"><div><h1>${icon('upload')} Загрузка данных</h1><p class="sub">Добавьте фотографии обследования и таблицу метаданных.</p></div><button class="icon-btn" aria-label="Закрыть загрузку" data-upload="close" >${icon('close')}</button></div><label class="field">Дата обследования<input type="date" id="upload-date" value="${esc(u.date)}" ></label><div class="upload-grid"><div><h3>Фотографии или архив</h3><label class="drop" data-drop="photos">${icon('upload')}<b>Перетащите файлы сюда</b><strong>или выберите на компьютере</strong><span class="muted">JPG, PNG, ZIP • до 64 МБ</span><input class="file-input" type="file" id="photos-input" multiple accept=".jpg,.jpeg,.png,.zip" ></label></div><div><h3>Метаданные (таблица)</h3><label class="drop" data-drop="metadata">${icon('upload')}<b>Перетащите файл сюда</b><strong>или выберите на компьютере</strong><span class="muted">CSV, XLSX • до 4 МБ</span><input class="file-input" type="file" id="metadata-input" accept=".csv,.xlsx" ></label></div></div><p class="muted" style="margin-top:8px"><a href="/api/import/template">Скачать шаблон таблицы CSV</a> · Для новых объектов нужны тип, идентификатор и координаты.</p><div id="backup-device" hidden><label class="field">Устройство резервного ZIP<select id="device-select"><option value="">Выберите устройство</option></select></label><p class="muted">ZIP с listing.csv: дата каждого снимка берётся из CSV.</p></div><div id="upload-validation" aria-live="polite"></div><div class="notice pipeline-notice">${data?.pipeline?.is_mock?'Демонстрационный MockPipeline: результаты из таблицы или синтетические предсказания. Не использовать для реальных ремонтных решений.':'Подключённый пайплайн: '+esc(data?.pipeline?.name||'ML')+'. Анализ выполняется после запуска.'}</div><div id="upload-progress" role="status" hidden><div class="progress"><span></span></div><p class="muted">Обработка файлов…</p></div><div class="modal-actions"><button data-upload="close" >Отмена</button><button data-upload="check" >Проверить данные</button><button class="primary" data-upload="commit" >Запустить обработку</button></div></dialog>`;
    const dialog = modal.firstElementChild;
    dialog.addEventListener('cancel', e => {
      e.preventDefault();
      if (!u.busy) { uploadState = null; renderUpload(); }
    });
    dialog.showModal();
    $('#device-select').onchange=e=>{u.device=e.target.value;u.result=null;renderUpload()};
    api('/api/ingestion/devices').then(devices=>{if(uploadState!==u)return;$('#device-select').innerHTML='<option value="">Выберите устройство</option>'+devices.map(d=>`<option value="${esc(d.device_id)}">${esc(d.device_id)} · ${esc(d.device_type)}${d.vehicle_id?' · '+esc(d.vehicle_id):''}</option>`).join('');$('#device-select').value=u.device;renderUpload()}).catch(e=>{if(uploadState===u&&backupMode(u)){u.error=e.message;renderUpload()}});
    $('#upload-date').onchange = e => { u.date=e.target.value; u.result=null; renderUpload(); };
    for (const el of modal.querySelectorAll('[data-drop]')) {
      const field = el.querySelector('input');
      field.onchange = () => { addFiles(el.dataset.drop, [...field.files]); field.value=''; };
      el.ondragover = e => { e.preventDefault(); if (!u.busy) el.classList.add('drag'); };
      el.ondragleave = () => el.classList.remove('drag');
      el.ondrop = e => {
        e.preventDefault(); el.classList.remove('drag');
        if (!u.busy) addFiles(el.dataset.drop, [...e.dataTransfer.files]);
      };
    }
  }
  const backup=backupMode(u);$('#backup-device').hidden=!backup;$('#device-select').disabled=u.busy;
  const r = u.result;
  const files = [...u.photos.map((f,i)=>({f,key:'p'+i})), ...(u.metadata?[{f:u.metadata,key:'m'}]:[])];
  $('#upload-validation').innerHTML = `<div class="validation-grid"><div class="file-list"><b>Добавленные файлы (${files.length})</b>${files.map(({f,key})=>`<div class="file-row">${icon('layers')}<span>${esc(f.name)}</span><span class="muted">${sizeFmt(f.size)}</span><button class="icon-btn" aria-label="Убрать файл" data-remove="${key}" ${u.busy?'disabled':''}>${icon('close')}</button></div>`).join('')||'<p class="muted" style="margin-top:8px">Файлы не выбраны</p>'}</div><div class="file-list"><b>Проверка данных</b>${r?`<div class="detail-row"><span>Фотографий найдено</span><b>${r.photos}</b></div><div class="detail-row"><span>Записей в таблице</span><b>${r.rows}</b></div><div class="detail-row"><span>Корректных записей</span><b>${r.valid}</b></div><div class="detail-row"><span>Предупреждений / ошибок</span><b>${r.warnings.length} / ${r.errors.length}</b></div>`:'<p class="muted" style="margin-top:8px">Выберите файлы и проверьте данные.</p>'}</div></div>${r?.warnings.length?`<details class="notice warn"><summary>Предупреждения (${r.warnings.length})</summary><ul>${r.warnings.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:''}${r?.errors.length?`<details class="notice error" open><summary>Ошибки (${r.errors.length})</summary><ul>${r.errors.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></details>`:''}${u.error?`<div class="notice error">${esc(u.error)}</div>`:''}`;
  $('#upload-progress').hidden = !u.busy;
  for (const el of modal.querySelectorAll('input, [data-upload="close"], [data-remove]')) el.disabled = u.busy;
  modal.querySelector('[data-upload="check"]').disabled = u.busy || !u.photos.length || (backup?!u.device:(!u.metadata || !u.date));
  modal.querySelector('[data-upload="commit"]').disabled = u.busy || !r || !!r.errors.length || !r.valid;
}
function addFiles(kind,files){const u=uploadState;if(!u||u.busy)return;if(kind==='photos')u.photos.push(...files);else u.metadata=files[0]||null;u.result=null;u.error='';renderUpload()}
async function sendUpload(commit){let u=uploadState;if(!u||u.busy)return;const backup=backupMode(u);u.busy=true;u.error='';renderUpload();let fd=new FormData();if(backup){fd.append('archive',u.photos[0]);fd.append('device_id',u.device)}else{fd.append('date',u.date);for(const f of u.photos)fd.append('photos',f);fd.append('metadata',u.metadata)}try{let res=await api((backup?'/api/ingestion/archive/':'/api/import/')+(commit?'commit':'preview'),{method:'POST',body:fd});if(commit){const d=u.date;uploadState=null;renderUpload();resetFilters();selected=null;screen='registry';await refresh(backup?undefined:d);toast(backup?`В очереди: ${res.queued}; повторов: ${res.duplicates}`:`Импортировано наблюдений: ${res.saved.observations}`);return}u.result=res}catch(e){u.error=e.message}finally{if(uploadState===u){u.busy=false;renderUpload()}}}
modal.addEventListener('click',e=>{const b=e.target.closest('button');if(!b||!uploadState)return;const u=uploadState;if(b.dataset.remove){if(b.dataset.remove==='m')u.metadata=null;else u.photos.splice(+b.dataset.remove.slice(1),1);u.result=null;renderUpload()}else if(b.dataset.upload==='close'&&!u.busy){uploadState=null;renderUpload()}else if(b.dataset.upload==='check')sendUpload(false);else if(b.dataset.upload==='commit')sendUpload(true)});
document.addEventListener('click',async e=>{if(modal.contains(e.target))return;const b=e.target.closest('[data-nav],[data-action],[data-select],[data-open],[data-kpi],[data-sort],[data-page],[data-mapmode]');if(!b)return;if(b.dataset.nav){if(b.dataset.nav===screen)return;if(b.dataset.nav==='map'&&screen==='dashboard'){selected=null;mapView=null;resetFilters()}go(b.dataset.nav);return}if(b.dataset.open){openObject(b.dataset.open);return}if(b.dataset.select){select(b.dataset.select);return}if(b.dataset.kpi!==undefined){resetFilters();filters.status=b.dataset.kpi==='all'?'':b.dataset.kpi;selected=null;go('registry');return}if(b.dataset.sort){const k=b.dataset.sort;order={key:k,dir:order.key===k?-order.dir:(k==='critical'?-1:1)};page=1;updateRegistry();return}if(b.dataset.page){page=+b.dataset.page;updateRegistry();return}if(b.dataset.mapmode){if(mapMode!==b.dataset.mapmode){mapMode=b.dataset.mapmode;updateMapControls();currentMap.setItems(filtered())}return}switch(b.dataset.action){case 'retry':refresh();break;case 'reset':resetFilters();selected=null;syncFilters();updateResults();break;case 'close-preview':{const id=selected;selected=null;updatePreview();main.querySelector(`[data-marker="${id}"],[data-select="${id}"]`)?.focus({preventScroll:true});break}case 'critical-all':resetFilters();filters.critical='2';order={key:'critical',dir:-1};selected=null;go('registry');break;case 'export':download();break;case 'email-report':showEmail();break;case 'back-object':go(returnScreen==='analytics'?'registry':returnScreen);break;case 'object-map':resetFilters();selected=lastObject;mapMode='objects';mapView=null;go('map');break;case 'edit':reviewEdit();break;case 'cancel-review':$('#review-panel').innerHTML='';break;case 'save-review':{b.disabled=true;let status=+$('#review-status').value,damage=$('#review-damage').value.trim()||null;try{await api(`/api/observations/${detail.history[0].id}/review`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status,damage})});await refresh(data.date);toast('Результат верификации сохранён')}catch(err){b.disabled=false;toast(err.message)}break}}});
document.addEventListener('change', e => {
  if (e.target.dataset.filter && e.target.dataset.filter !== 'search') {
    filters[e.target.dataset.filter] = e.target.value;
    page = 1;
    updateResults();
  }
  if (e.target.id === 'per-page') { perPage = +e.target.value; page = 1; updateRegistry(); }
});
let searchTimer;
document.addEventListener('input', e => {
  if (e.target.id !== 'search') return;
  filters.search = e.target.value;
  page = 1;
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { if (e.target.isConnected) updateResults(); }, 150);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && uploadState && !uploadState.busy) { uploadState=null; renderUpload(); }
  if (e.key === 'Enter' && e.target.matches('tr[data-select],tr[data-open]')) e.target.click();
});
$('#date').onchange=e=>{page=1;refresh(e.target.value)};$('#upload').onclick=showUpload;document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon));refresh();

// Queue indicator and refresh without interfering with dragging or form edits.
let queueRevision=null, queuePollBusy=false, pointerActive=false, lastGesture=0;
window.addEventListener('pointerdown',()=>{pointerActive=true});
for(const event of ['pointerup','pointercancel','blur'])window.addEventListener(event,()=>{pointerActive=false;lastGesture=Date.now()});
window.addEventListener('wheel',()=>{lastGesture=Date.now()},{passive:true});
async function pollQueue(){
  if(queuePollBusy||document.hidden)return;queuePollBusy=true;
  try{
    const q=await api('/api/ingestion/stats');const badge=$('#queue-status');
    badge.textContent=`Очередь: ${q.pending+q.processing} · Ошибки: ${q.failed}`;
    badge.hidden=false;badge.title=`Ожидают: ${q.pending}; обработано: ${q.completed}; ошибки: ${q.failed}`;
    if(data&&queueRevision!==q.revision&&!pointerActive&&Date.now()-lastGesture>400&&!uploadState&&!$('#email-dialog')&&!$('#queue-dialog')&&!$('#review-panel input')&&!main.inert&&!document.activeElement?.matches('input,select,textarea')){
      const followLatest=data.date===data.dates.at(-1);queueRevision=q.revision;
      if(q.revision||!followLatest)await refresh(followLatest?undefined:data.date);
    }
  }catch(e){const badge=$('#queue-status');badge.textContent='Очередь недоступна';badge.hidden=false}finally{queuePollBusy=false}
}
setInterval(pollQueue,2000);pollQueue();
function showEmail(){
  if($('#email-dialog'))return;
  const ids=sortedItems().map(o=>o.id),day=data.date;
  if(!ids.length){toast('Нет объектов для отправки');return}
  const dialog=document.createElement('dialog');dialog.id='email-dialog';dialog.className='modal';
  dialog.innerHTML=`<div class="modal-head"><h1>Отправить результаты</h1><button class="icon-btn" aria-label="Закрыть" data-close>${icon('close')}</button></div><p>Дата: ${esc(dateFmt(day))} · Объектов по текущему фильтру: ${ids.length}</p><label class="field">Получатель<input type="email" id="report-email" maxlength="254" placeholder="engineer@example.org" required></label><p class="muted">Сводка и CSV будут отправлены ответственному сотруднику.</p><div id="email-error" role="status"></div><div class="modal-actions"><button data-close>Отмена</button><button class="primary" id="send-report">Отправить</button></div>`;
  document.body.appendChild(dialog);dialog.showModal();let busy=false;
  const close=()=>{if(!busy){dialog.close();dialog.remove()}};
  dialog.querySelectorAll('[data-close]').forEach(b=>b.onclick=close);dialog.oncancel=e=>{e.preventDefault();close()};
  dialog.querySelector('#send-report').onclick=async()=>{const input=dialog.querySelector('input');if(!input.reportValidity()||busy)return;busy=true;const btn=dialog.querySelector('#send-report');btn.disabled=true;try{await api('/api/reports/email',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({recipient:input.value,date:day,object_ids:ids})});busy=false;close();toast('Отчёт принят почтовым сервером')}catch(e){dialog.querySelector('#email-error').textContent=e.message;busy=false;btn.disabled=false}};
}

$('#queue-status').onclick=async()=>{
  if($('#queue-dialog'))return;
  const d=document.createElement('dialog');d.id='queue-dialog';d.className='modal';
  d.innerHTML='<div class="modal-head"><h1>Очередь обработки</h1><button data-close class="icon-btn" aria-label="Закрыть">×</button></div><div id="queue-list" class="table-wrap">Загрузка…</div><div class="modal-actions"><button data-refresh>Обновить</button><button data-close>Закрыть</button></div>';
  document.body.appendChild(d);d.showModal();d.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>d.close());d.onclose=()=>d.remove();
  const update=async()=>{try{const [stats,jobs]=await Promise.all([api('/api/ingestion/stats'),api('/api/ingestion/jobs')]);if(!d.isConnected)return;d.querySelector('#queue-list').innerHTML=`<p>Ожидают: ${stats.pending} · Обрабатываются: ${stats.processing} · Завершено: ${stats.completed} · Ошибки: ${stats.failed}</p><p class="muted">Последние 100 снимков</p><table><thead><tr><th>UUID</th><th>Сотрудник</th><th>Статус</th><th>Попытки</th></tr></thead><tbody>${jobs.map(j=>`<tr><td title="${esc(j.photo_uuid)}">${esc(j.photo_uuid.slice(0,8))}…</td><td>${esc(j.employee)}</td><td>${esc(({pending:'В очереди',processing:'Обработка',completed:'Готово',failed:'Ошибка'})[j.state])}${j.error?' · '+esc(j.error):''}${j.state==='failed'?` <button data-retry="${esc(j.photo_uuid)}">Повторить</button>`:''}</td><td>${j.attempts}</td></tr>`).join('')}</tbody></table>`;d.querySelectorAll('[data-retry]').forEach(b=>b.onclick=async()=>{b.disabled=true;try{await api('/api/ingestion/jobs/'+encodeURIComponent(b.dataset.retry)+'/retry',{method:'POST'});await update()}catch(e){toast(e.message);b.disabled=false}})}catch(e){if(d.isConnected)d.querySelector('#queue-list').textContent=e.message}};
  d.querySelector('[data-refresh]').onclick=update;await update();
};
