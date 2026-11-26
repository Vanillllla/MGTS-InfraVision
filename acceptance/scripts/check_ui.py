import json,time,sys,math,base64,zipfile,io
from openpyxl import Workbook
from playwright.sync_api import sync_playwright
from qa_common import PROJECT,EVIDENCE,server,launch,fixture_tile

def run(engine):
 with server('after') as url,sync_playwright() as pw:
    browser=launch(pw,engine);ctx=browser.new_context(viewport={'width':1366,'height':768},locale='ru-RU')
    tile=fixture_tile();pending=[];net={'delay':False,'offline':False}
    def handle(r):
        if net['delay']:pending.append(r);return
        if net['offline']:r.abort();return
        r.fulfill(content_type='image/png',body=tile)
    ctx.route('https://tile.openstreetmap.org/**',handle)
    p=ctx.new_page();p.set_default_timeout(4000)
    errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
    result={'engine':engine,'version':browser.version,'passed':[]}
    def ok(name):
        print(engine,name,flush=True);result['passed'].append(name)
    click=lambda selector:p.locator(selector).first.click()
    nav=lambda name:click(f'nav [data-nav="{name}"]')
    def marker():
        coords=p.evaluate("""() => [...document.querySelectorAll('#big-map [data-marker]')].map(el=>{let r=el.getBoundingClientRect(),x=r.x+r.width/2,y=r.y+r.height/2;return {id:el.dataset.marker,x,y,visible:x>30&&x<innerWidth-32&&y>200&&y<innerHeight-70&&document.elementFromPoint(x,y)?.closest('[data-marker]')===el}}).find(m=>m.visible)""")
        if not coords:raise AssertionError('no clickable marker')
        return coords
    p.goto(url);p.locator('#mini-map').wait_for()
    assert not p.get_by_text('Состояние инфраструктуры на',exact=False).count()
    p.evaluate("() => { L.Map.addInitHook(function(){if(this.getContainer().id==='big-map')window.qaMap=this;}); }")
    click('[data-kpi="2"]');assert p.locator('[data-filter=status]').input_value()=='2'
    click('[data-action=reset]');assert len(p.locator('tbody tr').all())==10;ok('dashboard KPI → filtered registry → reset')
    nav('map');p.wait_for_timeout(250)
    p.evaluate("""() => {window.initialEl=document.querySelector('#big-map');window.mapWas=qaMap;window.pane=document.querySelector('#big-map .leaflet-map-pane')}""")
    qzoom=lambda: p.evaluate("qaMap.getZoom()")
    camera=lambda: p.evaluate("({z:qaMap.getZoom(),c:qaMap.getCenter()})")
    def stable():return p.evaluate("initialEl===document.querySelector('#big-map')&&mapWas===qaMap&&pane===document.querySelector('#big-map .leaflet-map-pane')")
    def marker_check(name):
        m=marker();cam=camera()
        p.mouse.click(m['x'],m['y']);p.locator('.preview').wait_for()
        assert p.locator('.preview [data-open]').get_attribute('data-open')==m['id']
        assert camera()==cam and stable()
        click('[data-action=close-preview]');assert not p.locator('.preview').count() and camera()==cam and stable();ok(name)
    marker_check('marker click, preview and close preserve camera and map nodes')
    m=marker();x,y=m['x'],m['y']
    p.evaluate("""id=>{
      const pin=document.querySelector('[data-marker="'+id+'"]'), tile=document.querySelector('#big-map .leaflet-tile-loaded');
      const delta=()=>{const a=pin.getBoundingClientRect(),b=tile.getBoundingClientRect();return [a.x-b.x,a.y-b.y]};
      window.pinProbe={pin,tile,delta,initial:delta()};
      qaMap.once('dragend',()=>{
        const s=window.pinProbe;
        window.releaseCenter=qaMap.getCenter();
        s.endError=s.pin.isConnected&&s.tile.isConnected&&getComputedStyle(s.pin).visibility==='visible'
          ? Math.max(...s.delta().map((n,i)=>Math.abs(n-s.initial[i]))) : Infinity;
      });
    }""",m['id'])
    p.mouse.move(x,y);p.mouse.down()
    delta=[(8,4),(18,9),(32,16),(50,24),(72,32),(96,42)]
    for a,b in delta:p.mouse.move(x+a,y+b);time.sleep(.012)
    p.mouse.up();p.wait_for_timeout(450)
    drift=p.evaluate('pinProbe.endError')
    assert drift<1,drift
    result['marker_tile_drift_px']=round(drift,2)
    beforeup=p.evaluate('releaseCenter')
    assert not p.locator('.preview').count();afterup=p.evaluate('qaMap.getCenter()')
    inertia=p.evaluate('([a,b])=>qaMap.project(a).distanceTo(qaMap.project(b))',[beforeup,afterup]);assert inertia>1,inertia
    result['inertia_px']=round(inertia,2);ok('drag starting on a marker does not click; camera continues after release')
    click('[data-fit]');p.wait_for_timeout(500)
    click('[data-mapmode=heat]');assert p.locator('.heat').count()==60 and stable()
    box=p.locator('#big-map').bounding_box();x=round(box['x']+box['width']*.44);y=round(box['y']+box['height']*.55)
    # Compare positions of the same tile and heat node between successive real moves.
    p.evaluate("""() => {window.tileN=document.querySelector('#big-map .leaflet-tile-loaded');window.heatN=document.querySelector('.heat');}""")
    pos=lambda: p.evaluate("""()=>[tileN,heatN].map(n=>{const r=n.getBoundingClientRect();return [r.x,r.y]})""")
    was=pos();p.mouse.move(x,y);p.mouse.down();p.mouse.move(x+140,y+60,steps=16);p.wait_for_timeout(35);now=pos()
    diffs=[[b-a for a,b in zip(aa,bb)] for aa,bb in zip(was,now)]
    assert all(abs(a-b)<=1 for a,b in zip(*diffs)) and diffs[0][0]>130,diffs
    result['heat_tile_drift_px']=round(max(abs(a-b) for a,b in zip(*diffs)),2)
    p.mouse.up();p.wait_for_timeout(550);ok('heat and loaded tile move in sync during drag')
    click('[data-mapmode=objects]');click('[data-fit]');p.wait_for_timeout(650)
    def anchor():return p.evaluate('([x,y])=>qaMap.mouseEventToLatLng({clientX:x,clientY:y})',[x,y])
    anc=anchor();prev=qzoom();p.mouse.move(x,y);p.mouse.wheel(0,-100);p.wait_for_timeout(550);assert qzoom()>prev
    drift=p.evaluate('([a,b])=>qaMap.project(a).distanceTo(qaMap.project(b))',[anc,anchor()]);assert drift<4,drift
    result['anchor_error_px']=round(drift,2);ok('wheel zoom anchored at pointer')
    for i in range(12):
        p.mouse.wheel(0,-3 if i<8 else 2);p.wait_for_timeout(12)
    p.wait_for_timeout(450);click('[data-fit]');p.wait_for_timeout(550)
    cluster=p.locator('[data-cluster]').first;prev=qzoom();cluster.click();p.wait_for_timeout(550);assert qzoom()>prev;ok('small wheel deltas, rapid zoom and cluster drill-down')
    click('[data-fit]');p.wait_for_timeout(550)
    net['delay']=True
    p.mouse.move(x,y);p.mouse.down();p.mouse.move(x+380,y+50,steps=14);p.mouse.up();p.wait_for_timeout(700)
    assert pending,'held no tiles'
    tiles=p.locator('#big-map .leaflet-tile-loaded').count();view1=camera()
    p.mouse.move(x,y);p.mouse.down();p.mouse.move(x-230,y-80,steps=12);p.mouse.up();p.wait_for_timeout(450)
    assert camera()!=view1 and tiles>0 and stable()
    result['pending_tiles']=len(pending)
    net['delay']=False
    for r in pending:r.fulfill(content_type='image/png',body=tile)
    pending.clear();click('[data-fit]');p.wait_for_timeout(650);marker_check('markers remain selectable after continuous pan with delayed tiles')
    m=marker();p.mouse.click(m['x'],m['y']);cam=camera();click('.preview [data-open]');p.locator('.object-layout').wait_for()
    click('[data-action=back-object]');p.locator('.preview').wait_for();same=camera()
    assert same['z']==cam['z'] and abs(same['c']['lat']-cam['c']['lat'])<.0005 and abs(same['c']['lng']-cam['c']['lng'])<.0005
    ok('full object card → back restores map zoom and center')
    el=p.locator('#big-map').element_handle()
    p.locator('[data-filter=type]').select_option('pole');p.locator('[data-filter=status]').select_option('2')
    assert p.evaluate("(el)=>el===document.querySelector('#big-map')",el)
    p.locator('#date').select_option('2026-09-01');p.wait_for_function("() => data.date==='2026-09-01'")
    assert p.evaluate("(el)=>el===document.querySelector('#big-map')",el)
    p.locator('#date').select_option('2026-11-22');p.wait_for_function("() => data.date==='2026-11-22'")
    ok('map filters and date update in place')
    nav('registry');click('[data-action=reset]');p.locator('#per-page').select_option('25');assert p.locator('tbody tr').count()==25
    click('.pages button:last-child');assert '26–50' in p.locator('.pagination').inner_text()
    click('[data-sort=confidence]');click('[data-sort=confidence]')
    p.locator('#search').fill('DEMO-CABINET-003');p.wait_for_function("() => document.querySelectorAll('tbody tr[data-select]').length===1")
    with p.expect_download() as d:click('[data-action=export]')
    csv=d.value.path().read_text(encoding='utf-8-sig');assert 'DEMO-CABINET-003' in csv and len(csv.splitlines())==2
    tr=p.locator('tbody tr[data-select]');node=tr.element_handle();tr.click()
    assert p.evaluate("el=>el===document.querySelector('tr.selected')",node)
    click('.preview [data-open]');p.locator('.object-layout').wait_for()
    assert p.locator('.gallery-item').count()==6
    with p.expect_popup() as pop:click('.gallery-item')
    pop.value.wait_for_load_state();assert '/media/' in pop.value.url;pop.value.close()
    ok('registry pagination, sort, search, filtered CSV, stable selected row, photo and history')
    click('[data-action=edit]');click('[data-action=cancel-review]');click('[data-action=edit]')
    p.locator('#review-status').select_option('1');p.locator('#review-damage').fill('Синтетическая проверка интерфейса')
    click('[data-action=save-review]');p.get_by_text('Проверено инженером',exact=True).first.wait_for()
    click('[data-action=object-map]');assert qzoom()==15;ok('save engineer review and center object on map')
    nav('dashboard');nav('map');click('[data-fit]');p.wait_for_timeout(500)
    net['offline']=True;click('[data-zoom="-1"]');p.wait_for_timeout(550)
    p.locator('.map-msg:not([hidden])').wait_for();assert p.locator('#big-map .leaflet-tile-loaded').count()
    ok('unavailable basemap falls back to geographic grid');net['offline']=False
    click('#upload');p.locator('dialog[open]').wait_for();assert p.locator('[data-upload=commit]').is_disabled()
    with p.expect_download() as tpl:click('[href="/api/import/template"]')
    assert 'filename' in tpl.value.path().read_text(encoding='utf-8-sig')
    p.locator('#photos-input').set_input_files(str(PROJECT/'data/images/manhole_001_01.jpg'))
    p.locator('[data-remove=p0]').click();assert not p.locator('[data-remove=p0]').count()
    p.locator('#photos-input').set_input_files(str(PROJECT/'data/images/manhole_001_01.jpg'))
    p.locator('#upload-date').fill('2026-11-25')
    header='filename,external_id,type_code,latitude,longitude,address,status,damage,confidence\n'
    def metadata(lat):
        return {'name':'meta.csv','mimeType':'text/csv','buffer':(header+f'manhole_001_01.jpg,UI-CHECK,manhole,{lat},37.62,Test,2,Crack,0.85\n').encode()}
    p.locator('#metadata-input').set_input_files(metadata(300));click('[data-upload=check]');p.locator('.notice.error').wait_for();assert p.locator('[data-upload=commit]').is_disabled()
    p.locator('#metadata-input').set_input_files(metadata(55.75));click('[data-upload=check]');p.wait_for_function("() => !document.querySelector('[data-upload=commit]').disabled")
    click('[data-upload=commit]');p.wait_for_function("() => !document.querySelector('dialog') && data.date==='2026-11-25'")
    p.locator('#search').fill('UI-CHECK');p.get_by_text('UI-CHECK',exact=True).wait_for()
    click('#upload');p.keyboard.press('Escape');assert not p.locator('dialog').count();ok('upload form, template, removal, validation error, preview, commit, Escape')
    # Exercise the real drop targets, archive unpacking and workbook reader.
    click('#upload')
    raw=(PROJECT/'data/images/manhole_001_01.jpg').read_bytes()
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as archive:
        archive.writestr('used.jpg',raw);archive.writestr('extra.jpg',raw)
    wb=Workbook();sheet=wb.active
    sheet.append(['filename','external_id','type_code','latitude','longitude'])
    sheet.append(['used.jpg','UI-ZIP','manhole',55.75,37.62])
    xlsx=io.BytesIO();wb.save(xlsx)
    for drop,filename,payload in [('photos','photos.zip',buf.getvalue()),('metadata','rows.xlsx',xlsx.getvalue())]:
        p.evaluate("""([kind,name,bytes])=>{
          const dt=new DataTransfer();
          dt.items.add(new File([Uint8Array.from(atob(bytes),c=>c.charCodeAt(0))],name));
          document.querySelector('[data-drop="'+kind+'"]').dispatchEvent(new DragEvent('drop',{bubbles:true,cancelable:true,dataTransfer:dt}));
        }""",[drop,filename,base64.b64encode(payload).decode()])
    click('[data-upload=check]');p.locator('.notice.warn').wait_for()
    assert not p.locator('[data-upload=commit]').is_disabled()
    click('[data-upload=close]');ok('ZIP and XLSX dropped onto the form; warnings remain compatible with commit')
    assert not errors,errors;result['page_errors']=errors
    (EVIDENCE/f'behavior-{engine}.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    browser.close()
for e in sys.argv[1:] or ['chromium','firefox']:run(e)
