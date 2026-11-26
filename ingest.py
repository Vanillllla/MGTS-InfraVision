"""Safe local batch ingestion: validated rasters + CSV/XLSX, no arbitrary archive execution."""
import csv, io, uuid, warnings, zipfile
from datetime import datetime, date, time
from pathlib import PurePosixPath
from PIL import Image, ImageOps
from openpyxl import load_workbook
from store import utc, MSK
from pipeline import Pipeline, reference_prediction, validate_prediction

MAX_UPLOAD=64*1024*1024
MAX_IMAGE=12*1024*1024
MAX_FILES=1000
MAX_PIXELS=16_000_000
MAX_TABLE=4*1024*1024
Image.MAX_IMAGE_PIXELS=MAX_PIXELS

def safe_name(name):
    if not isinstance(name,str) or '\\' in name or '\x00' in name or name.startswith('/') or len(name)>512: raise ValueError('Недопустимое имя файла')
    p=PurePosixPath(name)
    if any(x in ('..','.') for x in name.split('/')) or any(':' in x for x in p.parts): raise ValueError('Недопустимый путь в архиве')
    return p.name

def decode_image(raw):
    if not raw or len(raw)>MAX_IMAGE: raise ValueError('Размер изображения превышает 12 МБ')
    with warnings.catch_warnings():
        warnings.simplefilter('error',Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ('JPEG','PNG') or im.width*im.height>MAX_PIXELS or getattr(im,'is_animated',False): raise ValueError('Допускаются JPG/PNG до 16 Мп')
            im.load(); img=ImageOps.exif_transpose(im).convert('RGB');out=io.BytesIO();img.save(out,'JPEG',quality=90)
            return out.getvalue()

def images_from(files):
    imgs={};total=0;decoded_total=0
    def add(name, raw):
        nonlocal total,decoded_total
        name=safe_name(name)
        if name in imgs: raise ValueError('Повтор имени изображения: '+name)
        if len(imgs)>=MAX_FILES: raise ValueError('Максимум 1000 фотографий за импорт')
        total+=len(raw)
        if total>MAX_UPLOAD: raise ValueError('Распакованный объём превышает 64 МБ')
        try: imgs[name]=decode_image(raw)
        except Exception as e: raise ValueError(f'Некорректное изображение: {name}') from e
        decoded_total+=len(imgs[name])
        if decoded_total>MAX_UPLOAD:raise ValueError('Объём декодированных JPEG превышает 64 МБ')
    for name,raw in files:
        if name.lower().endswith('.zip'):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    if len(z.infolist())>MAX_FILES*2: raise ValueError('Слишком много записей ZIP')
                    for info in z.infolist():
                        safe_name(info.filename)
                        if info.is_dir():continue
                        if not info.filename.lower().endswith(('.jpg','.jpeg','.png')): continue
                        if info.file_size>MAX_IMAGE or info.file_size+total>MAX_UPLOAD or info.flag_bits&1 or (info.external_attr>>16)&0o170000==0o120000: raise ValueError('Недопустимая запись ZIP')
                        add(info.filename,z.read(info))
            except zipfile.BadZipFile as e: raise ValueError('Некорректный ZIP') from e
        else: add(name,raw)
    return imgs

def table(name,raw):
    if len(raw)>MAX_TABLE: raise ValueError('Таблица не более 4 МБ')
    if name.lower().endswith('.csv'):
        text=raw.decode('utf-8-sig'); delimiter=';' if text.splitlines() and text.splitlines()[0].count(';')>text.splitlines()[0].count(',') else ','
        rows=csv.DictReader(io.StringIO(text),delimiter=delimiter)
    elif name.lower().endswith('.xlsx'):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>MAX_UPLOAD: raise ValueError('Слишком большой распакованный XLSX')
        book=load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)
        try:
            ws=book.active
            if ws.max_column and ws.max_column>64 or ws.max_row and ws.max_row>MAX_FILES*4+1:raise ValueError('Слишком большая таблица')
            vals=ws.iter_rows(values_only=True); headers=next(vals,());rows=[dict(zip(headers,r)) for r in vals]
        finally:book.close()
    else: raise ValueError('Метаданные: CSV или XLSX')
    out=[]
    for r in rows:
        if len(out)>=MAX_FILES*4:raise ValueError('Слишком много строк таблицы')
        r={str(k).strip().lower():str(v).strip() if v is not None else '' for k,v in r.items() if k is not None}
        if any(r.values()):out.append(r)
    if not out:raise ValueError('Таблица пуста')
    return out

def prepare(store,day,files,meta):
    date.fromisoformat(day); imgs=images_from(files);records=table(*meta)
    errors=[];warn=[];valid=[];seen=set();used=set();new={}
    with store.connect() as c:
        types={r['code']:r['id'] for r in c.execute('SELECT id,code FROM object_types')}
        existing={r['external_id']:dict(r) for r in c.execute('SELECT * FROM objects WHERE external_id IS NOT NULL')}
    for idx,r in enumerate(records,2):
        try:
            name=safe_name(r.get('filename',''));eid=r.get('external_id','');kind=r.get('type_code','')
            if name not in imgs:raise ValueError('Фотография не найдена: '+name)
            if not eid or len(eid)>256:raise ValueError('Требуется external_id (до 256 символов)')
            obj=existing.get(eid)
            if obj:
                tid=obj['type_id'];lat=obj['latitude'];lon=obj['longitude'];addr=obj['address']
                if kind and types.get(kind)!=tid:raise ValueError('Тип существующего объекта не совпадает')
            else:
                if kind not in types:raise ValueError('Неизвестный type_code: '+kind)
                tid=types[kind];lat=float(r.get('latitude',''));lon=float(r.get('longitude',''));addr=r.get('address') or None
                if not (-90<=lat<=90 and -180<=lon<=180) or (addr and len(addr)>4096):raise ValueError('Некорректные координаты или адрес')
                signature=(tid,lat,lon,addr)
                if eid in new and new[eid]!=signature:raise ValueError('Разные атрибуты одного объекта')
                new[eid]=signature
            cap=r.get('captured_at','')
            if cap:
                dt=datetime.fromisoformat(cap.replace('Z','+00:00'))
                if dt.tzinfo is None:raise ValueError('captured_at должен содержать часовой пояс')
                if dt.astimezone(MSK).date().isoformat()!=day:raise ValueError('captured_at не соответствует дате обследования')
            else:dt=datetime.combine(date.fromisoformat(day),time(12),MSK)
            captured=utc(dt)
            if (eid,name) in seen:raise ValueError('Повтор пары объект/фото')
            reference_prediction(r)  # validate optional labels, never call the model here
            seen.add((eid,name))
            context=dict(r, type_code=next(code for code, value in types.items() if value==tid))
            used.add(name);valid.append(dict(name=name,eid=eid,type_id=tid,latitude=lat,longitude=lon,address=addr,captured=captured,record=context))
        except (ValueError,KeyError,TypeError,OverflowError) as e:errors.append(f'Строка {idx}: {e}')
    for name in sorted(set(imgs)-used):warn.append('Нет корректных метаданных: '+name)
    return imgs,valid,{'photos':len(imgs),'rows':len(records),'valid':len(valid),'warnings':warn,'errors':errors}

class PipelineError(RuntimeError):
    pass


def analyze_batch(pipeline: Pipeline, imgs, rows):
    """Run inference exactly once per valid observation, before DB writes."""
    analyzed=[]
    for offset in range(0,len(rows),16):
        chunk=rows[offset:offset+16]; records=[]
        for row in chunk:
            record=dict(row['record'])
            if not pipeline.is_mock:
                for key in ('status','damage','confidence'): record.pop(key,None)
            records.append(record)
        try:
            results=list(pipeline.predict_batch([imgs[r['name']] for r in chunk],records))
            if len(results)!=len(chunk): raise ValueError('Batch length mismatch')
            for row,result in zip(chunk,results):
                result=validate_prediction(result)
                analyzed.append(dict(row,status=result.status,damage=result.damage,metadata=result.probabilities,bbox=result.bbox))
        except Exception as exc:
            raise PipelineError('Ошибка ML-пайплайна. Импорт не сохранён.') from exc
    return analyzed

def save_batch(store,imgs,rows):
    created=[];image_ids={};objects=set();now=utc()
    try:
        with store.connect(True) as c:
            for r in rows:
                obj=c.execute('SELECT id,type_id FROM objects WHERE external_id=?',(r['eid'],)).fetchone()
                if obj:
                    if obj['type_id']!=r['type_id']:raise ValueError('Тип объекта изменился после проверки')
                    oid=obj['id']
                else:
                    oid=c.execute('''INSERT INTO objects(type_id,external_id,latitude,longitude,address,location_source,created_at,updated_at) VALUES(?,?,?,?,?,'metadata',?,?)''',(r['type_id'],r['eid'],r['latitude'],r['longitude'],r['address'],now,now)).lastrowid
                key=(r['name'],r['captured'])
                if key not in image_ids:
                    path='images/'+uuid.uuid4().hex+'.jpg';dest=store.root/path
                    with dest.open('xb') as f:f.write(imgs[r['name']])
                    created.append(dest)
                    image_ids[key]=c.execute('INSERT INTO images(file_path,captured_at,uploaded_at) VALUES(?,?,?)',(path,r['captured'],now)).lastrowid
                c.execute('''INSERT INTO observations(object_id,image_id,status,damage,metadata,bbox,analyzed_at,effective_status,effective_damage) VALUES(?,?,?,?,?,?,?,?,?)''',(oid,image_ids[key],r['status'],r['damage'],__import__('json').dumps(r['metadata'],ensure_ascii=False),__import__('json').dumps(r.get('bbox')) if r.get('bbox') else None,now,r['status'],r['damage']))
                objects.add(oid)
            for oid in objects:store.rebuild(c,oid)
        return {'objects':len(objects),'observations':len(rows),'images':len(image_ids)}
    except BaseException:
        for p in created:p.unlink(missing_ok=True)
        raise
