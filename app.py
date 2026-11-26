"""Local MVP. Start: python app.py"""
from pathlib import Path
import os, re, sqlite3, csv, io, logging
from threading import Lock
from contextlib import asynccontextmanager
import base64, binascii, secrets
from queue_ingest import Queue, Worker, Reject, validate, parse_archive
from mail_report import send_report
from fastapi import Header
from fastapi import FastAPI, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictInt
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from store import Store,ROOT,cutoff
from ingest import prepare,analyze_batch,save_batch,PipelineError,MAX_UPLOAD,MAX_TABLE
from pipeline import Pipeline, MockPipeline
from model_adapter import InfraVisionPipeline, CABINET_TYPES

store=Store(os.environ.get('INFRAVISION_DATA',str(ROOT/'data')))
# Replace only this instance to attach your implementation.
def make_pipeline():
    mode=os.getenv('INFRAVISION_PIPELINE','real')
    if mode=='mock':return MockPipeline()
    if mode=='real':return InfraVisionPipeline()
    raise RuntimeError('INFRAVISION_PIPELINE must be real or mock')

pipeline: Pipeline = make_pipeline()
pipeline_lock=Lock()

def pipeline_info():
    return {'name':type(pipeline).__name__,'is_mock':pipeline.is_mock}

def analyze_and_save(imgs,rows):
    # Serialize access to a shared model; DB writes start only after successful inference.
    with pipeline_lock:
        analyzed=analyze_batch(pipeline,imgs,rows)
    return save_batch(store,imgs,analyzed)

_queue=None
_queue_lock=Lock()
def get_queue():
    global _queue
    with _queue_lock:
        if _queue is None or _queue.store is not store:
            _queue=Queue(store,max_pending=int(os.getenv('INFRAVISION_MAX_PENDING','10000')))
        return _queue

@asynccontextmanager
async def lifespan(app):
    if os.getenv('INFRAVISION_REQUIRE_HTTPS')=='1' and not os.getenv('INFRAVISION_WEB_PASSWORD'):
        raise RuntimeError('Production mode requires INFRAVISION_WEB_PASSWORD')
    if isinstance(pipeline,InfraVisionPipeline):
        await run_in_threadpool(pipeline.load)
    q=get_queue()
    worker=Worker(q,pipeline,pipeline_lock,size=max(1,min(64,int(os.getenv('INFRAVISION_BATCH_SIZE','16')))),poll=max(.05,float(os.getenv('INFRAVISION_BATCH_WAIT','1'))),max_attempts=max(1,int(os.getenv('INFRAVISION_MAX_ATTEMPTS','3'))))
    worker.start()
    try:yield
    finally:await run_in_threadpool(worker.close)

app=FastAPI(title='InfraVision',docs_url=None,redoc_url=None,lifespan=lifespan)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
# Local by default; explicitly configure additional trusted hosts for LAN/reverse-proxy deployments.
allowed_hosts=[x.strip() for x in os.getenv('INFRAVISION_ALLOWED_HOSTS','localhost,127.0.0.1,testserver').split(',') if x.strip()]
if not allowed_hosts or any('*' in h for h in allowed_hosts):raise RuntimeError('Explicit trusted hosts required')
app.add_middleware(TrustedHostMiddleware,allowed_hosts=allowed_hosts,www_redirect=False)

@app.middleware('http')
async def guard(request:Request,call_next):
    # Device credentials are upload-only. Browser credentials are independent.
    device_route=request.url.path=='/api/v1/observations' and request.method=='POST'
    if os.getenv('INFRAVISION_REQUIRE_HTTPS')=='1' and request.url.scheme!='https':
        return JSONResponse({'detail':'HTTPS required'},403)
    password=os.getenv('INFRAVISION_WEB_PASSWORD','')
    if not device_route:
        if request.headers.get('x-api-key'):
            return JSONResponse({'detail':'Device keys only permit upload'},403)
        if password:
            valid=False
            try:
                scheme,encoded=request.headers.get('authorization','').split(' ',1)
                supplied=base64.b64decode(encoded,validate=True).decode('utf-8')
                valid=scheme.lower()=='basic' and secrets.compare_digest(supplied.encode(),(os.getenv('INFRAVISION_WEB_USER','engineer')+':'+password).encode())
            except (ValueError,UnicodeError,binascii.Error):pass
            if not valid:return JSONResponse({'detail':'Web authorization required'},401,headers={'WWW-Authenticate':'Basic realm="InfraVision", charset="UTF-8"'})
    # Require a bounded upload length before multipart parsing (clients know file size).
    if device_route or request.url.path.startswith('/api/ingestion/archive/') or request.url.path.startswith('/api/import/') and request.method=='POST':
        length=request.headers.get('content-length')
        if length is None:return JSONResponse({'detail':'Content-Length required'},411)
        try:
            size=int(length)
            if size<0:raise ValueError()
            if size>(12*1024*1024+65536 if device_route else MAX_UPLOAD+MAX_TABLE+2*1024*1024):return JSONResponse({'detail':'Request too large'},413)
        except ValueError:return JSONResponse({'detail':'Invalid Content-Length'},400)
        if device_route:
            try:
                q=await run_in_threadpool(get_queue)
                await run_in_threadpool(q.auth,request.headers.get('x-api-key'))
            except Reject as e:return JSONResponse({'detail':str(e)},e.code)
    if request.method not in ('GET','HEAD','OPTIONS'):
        origin=request.headers.get('origin')
        if origin and origin not in (f'http://{request.headers.get("host")}',f'https://{request.headers.get("host")}'):
            return JSONResponse({'detail':'Недопустимый источник запроса'},403)
        if request.headers.get('sec-fetch-site')=='cross-site':return JSONResponse({'detail':'Недопустимый источник запроса'},403)
        try:
            if int(request.headers.get('content-length','0'))>MAX_UPLOAD+MAX_TABLE+2*1024*1024:return JSONResponse({'detail':'Слишком большой запрос'},413)
        except ValueError:return JSONResponse({'detail':'Некорректный размер запроса'},400)
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff';response.headers['Referrer-Policy']='strict-origin-when-cross-origin';response.headers['X-Frame-Options']='DENY'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    return response

@app.get('/')
def index():return FileResponse(ROOT/'static/index.html')

@app.get('/api/snapshot')
def snapshot(date:str|None=None):
    try:return {**store.snapshot(date),'pipeline':pipeline_info()}
    except ValueError:raise HTTPException(400,'Некорректная дата')

@app.get('/api/objects/{object_id}')
def detail(object_id:int,date:str):
    try:
        data=store.snapshot(date);obj=next((o for o in data['items'] if o['id']==object_id),None)
        if not obj:raise HTTPException(404,'Объект не найден на выбранную дату')
        return {'object':obj,'history':store.history(object_id,date)}
    except ValueError:raise HTTPException(400,'Некорректная дата')

class Review(BaseModel):
    status:StrictInt
    damage:str|None=None

@app.post('/api/observations/{obs_id}/review')
def review(obs_id:int,body:Review):
    try:store.review(obs_id,body.status,body.damage or None)
    except KeyError:raise HTTPException(404,'Наблюдение не найдено')
    except ValueError as e:raise HTTPException(400,str(e))
    return {'ok':True}

@app.get('/media/{kind}/{name}')
def media(kind:str,name:str):
    if kind not in ('images','masks') or not re.fullmatch(r'[a-zA-Z0-9_-]+\.(jpg|jpeg|png)',name):raise HTTPException(404)
    folder=store.root/kind;p=folder/name
    if folder.is_symlink() or p.is_symlink() or not p.is_file():raise HTTPException(404)
    return FileResponse(p,media_type='image/png' if name.endswith('.png') else 'image/jpeg',headers={'Cache-Control':'private, max-age=3600'})

@app.get('/api/import/template')
def template():
    return Response('filename,external_id,type_code,latitude,longitude,address,status,damage,confidence,captured_at,cabinet_subtype\nexample.jpg,NEW-001,tksh,55.75,37.62,Пример адреса,,,,,\n',media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="import_template.csv"'})

async def import_files(day,photos,metadata,commit):
    if len(photos)>1000:raise HTTPException(400,'Максимум 1000 файлов')
    raw=[];total=0
    try:
        for f in photos:
            b=await f.read(MAX_UPLOAD-total+1);total+=len(b)
            if total>MAX_UPLOAD:raise ValueError('Фотографии и архивы: максимум 64 МБ')
            raw.append((f.filename or '',b))
        table=await metadata.read(MAX_TABLE+1)
        if len(table)>MAX_TABLE:raise ValueError('Таблица: максимум 4 МБ')
        imgs,rows,result=await run_in_threadpool(prepare,store,day,raw,(metadata.filename or '',table))
        if commit:
            if result['errors'] or not rows:raise HTTPException(422,{'message':'Исправьте ошибки импорта','validation':result})
            result['saved']=await run_in_threadpool(analyze_and_save,imgs,rows)
        result['pipeline']=pipeline_info()
        return result
    except PipelineError as e:
        logging.getLogger(__name__).exception('Pipeline failed')
        raise HTTPException(500,str(e))
    except ValueError as e:raise HTTPException(400,str(e))
    except HTTPException:raise
    except Exception:raise HTTPException(400,'Не удалось обработать файлы. Проверьте формат и содержимое.')
    finally:
        for f in photos:await f.close()
        await metadata.close()

@app.post('/api/import/preview')
async def preview(date:str=Form(...),photos:list[UploadFile]=File(...),metadata:UploadFile=File(...)):
    return await import_files(date,photos,metadata,False)

@app.post('/api/import/commit')
async def commit(date:str=Form(...),photos:list[UploadFile]=File(...),metadata:UploadFile=File(...)):
    return await import_files(date,photos,metadata,True)

# v0.3 field ingestion: durable receipt; no model invocation in request.
@app.post('/api/v1/observations',status_code=201)
async def receive(file:UploadFile=File(...),long:str|None=Form(None),lat:str|None=Form(None),compass:str|None=Form(None),date:str=Form(...),user:str=Form(...),type_code:str|None=Form(None),x_api_key:str|None=Header(None)):
    try:
        q=await run_in_threadpool(get_queue)
        device=await run_in_threadpool(q.auth,x_api_key)
        raw=await file.read(12*1024*1024+1)
        item=await run_in_threadpool(validate,file.filename,raw,dict(long=long,lat=lat,compass=compass,date=date,user=user,type_code=type_code))
        n,_=await run_in_threadpool(q.accept,device,[item],True,x_api_key)
        return JSONResponse({'photo_uuid':item['photo_uuid'],'stored':True,'status':'accepted'},201 if n else 200)
    except Reject as exc:raise HTTPException(exc.code,str(exc))
    except (OSError,sqlite3.Error):
        logging.exception('Durable ingestion failed');raise HTTPException(503,'Storage unavailable')
    finally:await file.close()

@app.get('/api/ingestion/stats')
def ingestion_stats():return get_queue().stats()

@app.get('/api/ingestion/devices')
def ingestion_devices():return get_queue().devices()

@app.get('/api/ingestion/jobs')
def ingestion_jobs(limit:int=100):return get_queue().jobs(max(1,min(1000,limit)))

@app.post('/api/ingestion/jobs/{photo_uuid}/retry')
def ingestion_retry(photo_uuid:str):
    if not get_queue().retry(photo_uuid):raise HTTPException(409,'Only failed jobs can be retried')
    return {'ok':True}

async def archive_request(archive,device_id,commit):
    try:
        raw=await archive.read(MAX_UPLOAD+1)
        items=await run_in_threadpool(parse_archive,raw)
        q=await run_in_threadpool(get_queue)
        n,dups=await run_in_threadpool(q.accept,device_id,items,commit)
        warnings=[f'Нет координат: {i["photo_uuid"]}' for i in items if i['latitude'] is None]
        return {'photos':len(items),'rows':len(items),'valid':len(items),'warnings':warnings,'errors':[],'queued':n,'duplicates':dups,'pipeline':pipeline_info()}
    except Reject as e:raise HTTPException(e.code,str(e))
    except (OSError,sqlite3.Error):raise HTTPException(503,'Storage unavailable')
    finally:await archive.close()

@app.post('/api/ingestion/archive/preview')
async def archive_preview(archive:UploadFile=File(...),device_id:str=Form(...)):
    return await archive_request(archive,device_id,False)

@app.post('/api/ingestion/archive/commit')
async def archive_commit(archive:UploadFile=File(...),device_id:str=Form(...)):
    return await archive_request(archive,device_id,True)

class ReportRequest(BaseModel):
    recipient:str
    date:str
    object_ids:list[int]

@app.post('/api/reports/email')
def email_report(body:ReportRequest):
    try:return send_report(store,body.recipient,body.date,body.object_ids)
    except Reject as e:raise HTTPException(e.code,str(e))

if __name__=='__main__':
    import uvicorn
    uvicorn.run(app,host='127.0.0.1',port=int(os.environ.get('PORT','8080')))
