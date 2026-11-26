import json, sys, time, statistics, math, gzip
from playwright.sync_api import sync_playwright
from qa_common import EVIDENCE, server, launch, fixture_tile

def profile(stage, engine, run):
    tile=fixture_tile()
    with server(stage) as url,sync_playwright() as pw:
        browser=launch(pw,engine)
        ctx=browser.new_context(viewport={'width':1366,'height':768})
        ctx.route('https://tile.openstreetmap.org/**',lambda r:r.fulfill(content_type='image/png',body=tile))
        p=ctx.new_page();p.goto(url);p.locator('nav [data-nav=map]').click()
        el=p.locator('#big-map');el.wait_for();p.wait_for_timeout(700)
        box=el.bounding_box()
        # Start away from controls. Keep all four legs inside the viewport.
        x,y=int(box['x']+box['width']*.37),int(box['y']+box['height']*.42)
        p.mouse.move(x,y)
        cdp=ctx.new_cdp_session(p) if engine=='chromium' else None
        root=EVIDENCE/'profiles';root.mkdir(exist_ok=True);name=f'{stage}-{engine}-{run}'
        perf=lambda: {m['name']:m['value'] for m in cdp.send('Performance.getMetrics')['metrics']}
        if cdp:
            cdp.send('Performance.enable');start=perf()
            if run==1:cdp.send('Tracing.start',{'categories':'devtools.timeline,blink.user_timing,cc,benchmark','transferMode':'ReturnAsStream'})
        p.evaluate("""() => {
          const el=document.querySelector('#big-map'); window.tracePan={frames:[],moves:0,added:0,removed:0,featuresAdded:0,featuresRemoved:0,t0:performance.now()};
          const s=window.tracePan;const tick=t=>{s.frames.push(t);s.raf=requestAnimationFrame(tick)};s.raf=requestAnimationFrame(tick);
          el.addEventListener('mousemove',()=>s.moves++);
          s.observer=new MutationObserver(rs=>{for(const r of rs){s.added+=r.addedNodes.length;s.removed+=r.removedNodes.length;
            for(const n of r.addedNodes)if(n.matches?.('.marker,.cluster,.heat'))s.featuresAdded++;
            for(const n of r.removedNodes)if(n.matches?.('.marker,.cluster,.heat'))s.featuresRemoved++}});
          s.observer.observe(el,{childList:true,subtree:true});
          performance.mark('pan-start');
        }""")
        p.mouse.down()
        vertices=[(x+310,y),(x+310,y+205),(x-130,y+140),(x,y-68),(x,y)]
        for dest in vertices:
            sx,sy=x,y
            for i in range(1,25):
                x=round(sx+(dest[0]-sx)*i/24);y=round(sy+(dest[1]-sy)*i/24)
                p.mouse.move(x,y)
                time.sleep(.006)
        p.mouse.up()
        p.wait_for_timeout(350)
        raw=p.evaluate("""() => {const s=tracePan;cancelAnimationFrame(s.raf);s.observer.disconnect();
          performance.mark('pan-end');performance.measure('pan','pan-start','pan-end');
          return {frames:s.frames,moves:s.moves,added:s.added,removed:s.removed,featuresAdded:s.featuresAdded,featuresRemoved:s.featuresRemoved,duration:performance.now()-s.t0};}""")
        if cdp:
            end=perf();raw['cdp']={k:round(end[k]-start[k],5) for k in ('LayoutCount','RecalcStyleCount','LayoutDuration','RecalcStyleDuration','ScriptDuration','TaskDuration')}
            if run==1:
                events=[]
                cdp.once('Tracing.tracingComplete',lambda e:events.append(e))
                cdp.send('Tracing.end')
                for _ in range(150):
                    if events:break
                    p.wait_for_timeout(40)
                stream=events[0]['stream']
                with gzip.open(root/f'{name}.trace.json.gz','wt') as f:
                    while True:
                        part=cdp.send('IO.read',{'handle':stream});f.write(part['data'])
                        if part.get('eof'):break
                cdp.send('IO.close',{'handle':stream})
        ds=[b-a for a,b in zip(raw['frames'],raw['frames'][1:])];sd=sorted(ds)
        out={'stage':stage,'engine':engine,'version':browser.version,'run':run,'fps':round(1000/statistics.mean(ds),2),'p50_ms':round(statistics.median(ds),2),'p95_ms':round(sd[math.ceil(.95*len(sd))-1],2),'max_ms':round(max(ds),2),'over25ms':sum(d>25 for d in ds),'intervals':len(ds),**raw}
        (root/f'{name}.json').write_text(json.dumps(out,indent=2));print(name,{k:out[k] for k in ('fps','p95_ms','added','removed','moves')},flush=True);browser.close()

if __name__=='__main__':
    for engine in ('chromium','firefox'):
        for n in range(1,4):profile(sys.argv[1] if len(sys.argv)>1 else 'after',engine,n)
