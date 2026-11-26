"""Durable ingestion queue. SQLite owns raw PNG, metadata, and processing state.
One elected worker per data directory, short transactions, no inference under DB lock.
"""
import csv, io, json, math, os, re, secrets, sqlite3, tempfile, time, uuid, zipfile, logging, zlib
from datetime import datetime, timezone
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from threading import Event, Thread
from PIL import Image
from ingest import decode_image, MAX_IMAGE, MAX_UPLOAD, MAX_FILES, MAX_TABLE, safe_name
from pipeline import validate_prediction
from store import utc
from model_adapter import CABINET_TYPES

LOG=logging.getLogger(__name__)
UUID_NAME=re.compile(r'photo_([0-9a-fA-F-]{36})\.png')
FIELDS=['photo_uuid','long','lat','compass','date','user']
TYPE_HINTS={'tksh','rq','cabinet','manhole','pole','unknown'}
SCHEMA=[
'''CREATE TABLE IF NOT EXISTS ingest_devices(device_id TEXT PRIMARY KEY,device_type TEXT NOT NULL CHECK(device_type IN ('mobile','vehicle')),vehicle_id TEXT,allowed_users TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1)''',
'''CREATE TABLE IF NOT EXISTS ingest_keys(key_hash TEXT PRIMARY KEY,device_id TEXT NOT NULL REFERENCES ingest_devices(device_id),enabled INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,expires_at TEXT)''',
'''CREATE TABLE IF NOT EXISTS ingest_shifts(id INTEGER PRIMARY KEY,device_id TEXT NOT NULL REFERENCES ingest_devices(device_id),employee TEXT NOT NULL,start_at TEXT NOT NULL,end_at TEXT NOT NULL,CHECK(start_at<end_at))''',
'''CREATE TABLE IF NOT EXISTS ingest_jobs(photo_uuid TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, device_id TEXT NOT NULL REFERENCES ingest_devices(device_id), device_type TEXT NOT NULL, vehicle_id TEXT, shift_id INTEGER NOT NULL REFERENCES ingest_shifts(id), employee TEXT NOT NULL, longitude REAL, latitude REAL, compass REAL, captured_at TEXT NOT NULL, raw_png BLOB NOT NULL, state TEXT NOT NULL CHECK(state IN ('pending','processing','completed','failed')), attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT, result TEXT, observation_id INTEGER UNIQUE REFERENCES observations(id))''',
'''CREATE INDEX IF NOT EXISTS ingest_ready ON ingest_jobs(state,next_at,created_at)''',
'''CREATE INDEX IF NOT EXISTS ingest_shifts_lookup ON ingest_shifts(device_id,employee,start_at,end_at)''',
]
class Reject(ValueError):
    def __init__(self,code,message): super().__init__(message); self.code=code

def normalized_date(value):
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        if d.tzinfo is None: raise ValueError()
        return utc(d)
    except (ValueError,TypeError,OverflowError): raise Reject(422,'date must be ISO 8601 with timezone')

def field_num(v,lo,hi,exclusive=False):
    if v is None or v=='':return None
    try:
        x=float(v)
        if not math.isfinite(x) or not lo<=x<=hi or (exclusive and x==hi):raise ValueError()
        return 0.0 if x==0 else x
    except (ValueError,TypeError): raise Reject(422,'Invalid coordinates or compass')

def identifier(v):
    if not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9_.@-]{1,128}',v):raise Reject(422,'Invalid identifier')
    return v

def validate(name,raw,fields):
    m=UUID_NAME.fullmatch(name or '')
    if not m:raise Reject(422,'Expected photo_[uuid].png')
    try: uid=str(uuid.UUID(m[1]))
    except ValueError:raise Reject(422,'Invalid UUID')
    try:
        if len(raw)>MAX_IMAGE or not raw.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError()
        with Image.open(io.BytesIO(raw)) as im:
            if im.format!='PNG' or im.width*im.height>16_000_000 or getattr(im,'is_animated',False):raise ValueError()
            im.verify()
        with Image.open(io.BytesIO(raw)) as im: im.load() # validate pixels, no JPEG transcode on request path
    except Exception:raise Reject(422,'Invalid PNG (max 12 MiB, 16 MP)')
    lon=field_num(fields.get('long'),-180,180);lat=field_num(fields.get('lat'),-90,90)
    if (lon is None)!=(lat is None):raise Reject(422,'Both coordinates or neither are required')
    item=dict(photo_uuid=uid,raw_png=raw,longitude=lon,latitude=lat,compass=field_num(fields.get('compass'),0,360,True),captured_at=normalized_date(fields.get('date')),employee=identifier(fields.get('user')))
    hint=fields.get('type_code')
    if hint:
        if hint not in TYPE_HINTS:raise Reject(422,'Invalid type_code hint')
        item['type_hint']=hint
    return item

def init_schema(store):
    """Add queue tables and permit absent GPS. Preserve all original rows and constraints."""
    c=sqlite3.connect(store.db,timeout=30)
    try:
        c.execute('PRAGMA trusted_schema=OFF');c.execute('PRAGMA synchronous=FULL')
        if c.execute('PRAGMA application_id').fetchone()[0]!=0x494E4656 or c.execute('PRAGMA user_version').fetchone()[0]!=3:raise RuntimeError('Unsupported database')
        c.execute('PRAGMA foreign_keys=OFF');c.execute('BEGIN IMMEDIATE')
        cols={r[1]:r[3] for r in c.execute('PRAGMA table_info(objects)')}
        if cols['latitude'] or cols['longitude']:
            ddl=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='objects'").fetchone()[0]
            # Only the reviewed v3 layout; refuse unexpected DDL instead of executing arbitrary schema text.
            expected=Path(__file__).with_name('objects_v3.sql').read_text().strip()
            if ddl.strip()!=expected:raise RuntimeError('Unexpected objects schema; migration refused')
            c.execute(expected.replace('CREATE TABLE objects (','CREATE TABLE objects_new (',1).replace('latitude REAL NOT NULL','latitude REAL').replace('longitude REAL NOT NULL','longitude REAL'))
            c.execute('INSERT INTO objects_new SELECT * FROM objects');c.execute('DROP TABLE objects');c.execute('ALTER TABLE objects_new RENAME TO objects')
            for stmt in ('CREATE INDEX objects_type_status ON objects(type_id,status)','CREATE INDEX objects_status ON objects(status)','CREATE INDEX objects_geo ON objects(latitude,longitude)','CREATE INDEX objects_type_geo ON objects(type_id,latitude,longitude)'):c.execute(stmt)
        for stmt in SCHEMA:c.execute(stmt)
        for table in ('ingest_devices','ingest_jobs'):
            if 'type_hint' not in {r[1] for r in c.execute(f'PRAGMA table_info({table})')}:
                c.execute(f'ALTER TABLE {table} ADD COLUMN type_hint TEXT')
        c.executemany('INSERT INTO object_types(code,name) VALUES (?,?) ON CONFLICT(code) DO NOTHING', CABINET_TYPES.items())
        if c.execute('PRAGMA foreign_key_check').fetchone():raise RuntimeError('Foreign key violation')
        c.commit()
    except BaseException:c.rollback();raise
    finally:c.close()

class Queue:
    def __init__(self,store,max_pending=10000):
        self.store=store;self.max_pending=max_pending;init_schema(store)
    def register(self,device_id,device_type,users,vehicle_id=None,expires_at=None):
        identifier(device_id);users=list(dict.fromkeys(identifier(u) for u in users))
        if not users or device_type not in ('mobile','vehicle') or (device_type=='vehicle' and not vehicle_id):raise Reject(422,'Invalid device registration')
        if vehicle_id:identifier(vehicle_id)
        expiry=normalized_date(expires_at) if expires_at else None
        key=secrets.token_urlsafe(32)
        with self.store.connect(True) as c:
            existing=c.execute('SELECT * FROM ingest_devices WHERE device_id=?',(device_id,)).fetchone()
            attrs=(device_type,vehicle_id,json.dumps(users))
            if existing and (existing['device_type'],existing['vehicle_id'],set(json.loads(existing['allowed_users'])))!=(device_type,vehicle_id,set(users)):raise Reject(409,'Device attributes differ')
            if not existing:c.execute('INSERT INTO ingest_devices(device_id,device_type,vehicle_id,allowed_users) VALUES(?,?,?,?)',(device_id,*attrs))
            c.execute('INSERT INTO ingest_keys(key_hash,device_id,created_at,expires_at) VALUES(?,?,?,?)',(sha256(key.encode()).hexdigest(),device_id,utc(),expiry))
        return key
    def set_type_hint(self,device_id,kind):
        if kind not in TYPE_HINTS and kind is not None:raise Reject(422,'Invalid type hint')
        with self.store.connect(True) as c:
            self._device(c,device_id)
            c.execute('UPDATE ingest_devices SET type_hint=? WHERE device_id=?',(kind,device_id))
    def revoke(self,device_id):
        with self.store.connect(True) as c:return c.execute('UPDATE ingest_keys SET enabled=0 WHERE device_id=?',(device_id,)).rowcount
    def shift(self,device_id,user,start,end):
        start,end=normalized_date(start),normalized_date(end)
        with self.store.connect(True) as c:
            d=self._device(c,device_id)
            if user not in json.loads(d['allowed_users']) or start>=end:raise Reject(422,'Invalid shift')
            if c.execute('SELECT 1 FROM ingest_shifts WHERE device_id=? AND start_at<? AND end_at>?',(device_id,end,start)).fetchone():raise Reject(409,'Overlapping shift')
            return c.execute('INSERT INTO ingest_shifts(device_id,employee,start_at,end_at) VALUES(?,?,?,?)',(device_id,user,start,end)).lastrowid
    @staticmethod
    def _device(c,device_id):
        d=c.execute('SELECT * FROM ingest_devices WHERE device_id=? AND enabled=1',(device_id,)).fetchone()
        if d is None:raise Reject(403,'Device not registered or disabled')
        return d
    def auth(self,key):
        if not key or len(key)>512:raise Reject(401,'Invalid X-API-Key')
        with self.store.connect() as c:
            r=c.execute('SELECT k.device_id FROM ingest_keys k JOIN ingest_devices d USING(device_id) WHERE key_hash=? AND k.enabled=1 AND d.enabled=1 AND (expires_at IS NULL OR expires_at>?)',(sha256(key.encode()).hexdigest(),utc())).fetchone()
            if not r:raise Reject(401,'Invalid X-API-Key')
            return r['device_id']
    def devices(self):
        with self.store.connect() as c:return [dict(r) for r in c.execute('SELECT device_id,device_type,vehicle_id FROM ingest_devices WHERE enabled=1 ORDER BY device_id')]
    def _check(self,c,device_id,item):
        d=self._device(c,device_id)
        user=item['employee'];captured=item['captured_at']
        if user not in json.loads(d['allowed_users']):raise Reject(403,'Employee not allowed')
        shift=c.execute('SELECT id FROM ingest_shifts WHERE device_id=? AND employee=? AND start_at<=? AND end_at>?',(device_id,user,captured,captured)).fetchone()
        if not shift:raise Reject(403,'No authorized shift at capture time')
        payload={k:v for k,v in item.items() if k!='raw_png'};payload['device_id']=device_id
        fp=sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()+b'\0'+item['raw_png']).hexdigest()
        existing=c.execute('SELECT fingerprint FROM ingest_jobs WHERE photo_uuid=?',(item['photo_uuid'],)).fetchone()
        if existing and existing['fingerprint']!=fp:raise Reject(409,'UUID conflict')
        return d,shift['id'],fp,existing is not None
    def accept(self,device_id,items,commit=True,key=None):
        with self.store.connect(commit) as c:
            if key is not None:
                # Verify again in the same transaction (revocation race).
                r=c.execute('SELECT 1 FROM ingest_keys WHERE key_hash=? AND device_id=? AND enabled=1 AND (expires_at IS NULL OR expires_at>?)',(sha256(key.encode()).hexdigest(),device_id,utc())).fetchone()
                if not r:raise Reject(401,'Invalid X-API-Key')
            checked=[self._check(c,device_id,i) for i in items]
            n=sum(not x[3] for x in checked)
            if n and c.execute("SELECT count(*) FROM ingest_jobs WHERE state IN ('pending','processing')").fetchone()[0]+n>self.max_pending:raise Reject(429,'Queue full')
            if commit:
                now=utc()
                for i,(d,shift,fp,duplicate) in zip(items,checked):
                    if duplicate:continue
                    c.execute('''INSERT INTO ingest_jobs(photo_uuid,fingerprint,device_id,device_type,vehicle_id,shift_id,employee,longitude,latitude,compass,captured_at,raw_png,state,created_at,updated_at,type_hint) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(i['photo_uuid'],fp,device_id,d['device_type'],d['vehicle_id'],shift,i['employee'],i['longitude'],i['latitude'],i['compass'],i['captured_at'],i['raw_png'],'pending',now,now,i.get('type_hint') or d['type_hint']))
            return n,len(items)-n
    def stats(self):
        with self.store.connect() as c:
            counts={s:0 for s in ('pending','processing','completed','failed')};counts.update(dict(c.execute('SELECT state,count(*) FROM ingest_jobs GROUP BY state').fetchall()))
            counts['revision']=c.execute("SELECT coalesce(max(observation_id),0) FROM ingest_jobs WHERE state='completed'").fetchone()[0]
            return counts
    def jobs(self,limit=100):
        with self.store.connect() as c:return [dict(r) for r in c.execute('SELECT photo_uuid,device_id,employee,captured_at,state,attempts,error,observation_id,updated_at FROM ingest_jobs ORDER BY created_at DESC LIMIT ?',(limit,))]
    def retry(self,uid):
        with self.store.connect(True) as c:return bool(c.execute("UPDATE ingest_jobs SET state='pending',attempts=0,next_at=0,error=NULL,updated_at=? WHERE photo_uuid=? AND state='failed'",(utc(),uid)).rowcount)
    def recover(self):
        with self.store.connect(True) as c:c.execute("UPDATE ingest_jobs SET state='pending',next_at=0,attempts=max(0,attempts-1),updated_at=? WHERE state='processing'",(utc(),))
    def claim(self,size):
        with self.store.connect(True) as c:
            # Bound decoded batch memory as well as count (raw max 12 MiB each).
            ids=[r[0] for r in c.execute("SELECT photo_uuid FROM ingest_jobs WHERE state='pending' AND next_at<=? ORDER BY created_at,photo_uuid LIMIT ?",(time.time(),size))]
            jobs=[];total=0
            for uid in ids:
                r=c.execute('SELECT * FROM ingest_jobs WHERE photo_uuid=?',(uid,)).fetchone()
                if jobs and total+len(r['raw_png'])>64*1024*1024:break
                total+=len(r['raw_png']);c.execute("UPDATE ingest_jobs SET state='processing',attempts=attempts+1,updated_at=? WHERE photo_uuid=?",(utc(),uid));jobs.append(dict(r,attempts=r['attempts']+1))
            return jobs
    def fail(self,job,exc,max_attempts):
        LOG.error('Ingestion failure %s: %s',job['photo_uuid'],type(exc).__name__)
        with self.store.connect(True) as c:c.execute("UPDATE ingest_jobs SET state=?,next_at=?,error=?,updated_at=? WHERE photo_uuid=? AND state='processing'",('failed' if job['attempts']>=max_attempts else 'pending',time.time()+min(60,2**min(job['attempts'],6)),type(exc).__name__,utc(),job['photo_uuid']))
    def complete(self,job,pred,jpeg,is_mock):
        uid=job['photo_uuid'];now=utc();rel='images/ingest_'+uid.replace('-','')+'.jpg';dest=self.store.root/rel
        # File is durable before DB commit. A crash can leave an orphan but never an ACKed missing raw PNG.
        fd,tmp=tempfile.mkstemp(dir=dest.parent,prefix='.ingest-')
        try:
            with os.fdopen(fd,'wb') as f:f.write(jpeg);f.flush();os.fsync(f.fileno())
            os.replace(tmp,dest)
            if os.name=='posix':
                dfd=os.open(dest.parent,os.O_DIRECTORY)
                try:os.fsync(dfd)
                finally:os.close(dfd)
        finally:Path(tmp).unlink(missing_ok=True)
        with self.store.connect(True) as c:
            row=c.execute('SELECT state FROM ingest_jobs WHERE photo_uuid=?',(uid,)).fetchone()
            if row['state']!='processing':raise RuntimeError('Job not claimed')
            kind=pred.object_type
            if not kind:raise ValueError('object_type required for automatic ingestion')
            typ=c.execute('SELECT id FROM object_types WHERE code=?',(kind,)).fetchone()
            if not typ:raise ValueError('Unknown object_type')
            # No object identifier in mobile contract: do not invent physical-object matching.
            oid=c.execute('INSERT INTO objects(type_id,external_id,latitude,longitude,location_source,created_at,updated_at) VALUES(?,?,?,?,?,?,?)',(typ['id'],'AUTO-'+uid,job['latitude'],job['longitude'],'camera_gps' if job['latitude'] is not None else 'unknown',now,now)).lastrowid
            iid=c.execute('INSERT INTO images(file_path,captured_at,uploaded_at) VALUES(?,?,?)',(rel,job['captured_at'],job['created_at'])).lastrowid
            obs=c.execute('INSERT INTO observations(object_id,image_id,status,damage,bbox,metadata,analyzed_at,effective_status,effective_damage) VALUES(?,?,?,?,?,?,?,?,?)',(oid,iid,pred.status,pred.damage,json.dumps(pred.bbox) if pred.bbox else None,json.dumps(pred.probabilities,ensure_ascii=False),now,pred.status,pred.damage)).lastrowid
            self.store.rebuild(c,oid)
            c.execute("UPDATE ingest_jobs SET state='completed',result=?,observation_id=?,error=NULL,updated_at=? WHERE photo_uuid=?",(json.dumps(dict(asdict(pred),is_mock=is_mock),ensure_ascii=False),obs,now,uid))
    def process_once(self,pipeline,lock,size=16,max_attempts=3):
        jobs=self.claim(size)
        if not jobs:return 0
        ready=[];images=[];records=[]
        for job in jobs:
            try:
                image=decode_image(job['raw_png']);images.append(image);ready.append(job)
                record={k: '' if job[k] is None else str(job[k]) for k in ('photo_uuid','latitude','longitude','compass','captured_at','employee','device_id','device_type','vehicle_id')}
                record.update(long=record['longitude'],lat=record['latitude'],date=record['captured_at'],user=record['employee'])
                if job.get('type_hint'):record['type_code']=job['type_hint']
                records.append(record)
            except Exception as e:self.fail(job,e,max_attempts)
        if not ready:return len(jobs)
        try:
            with lock:results=list(pipeline.predict_batch(images,records))
            if len(results)!=len(ready):raise ValueError('Wrong batch size')
        except Exception as e:
            for job in ready:self.fail(job,e,max_attempts)
            return len(jobs)
        for job,pred,jpeg in zip(ready,results,images):
            try:self.complete(job,validate_prediction(pred),jpeg,pipeline.is_mock)
            except Exception as e:self.fail(job,e,max_attempts)
        return len(jobs)

class Worker:
    def __init__(self,queue,pipeline,lock,size=16,poll=1.0,max_attempts=3):
        self.queue=queue;self.pipeline=pipeline;self.lock=lock;self.size=size;self.poll=poll;self.max_attempts=max_attempts;self.stop=Event();self.thread=Thread(target=self.run,name='ingestion-worker',daemon=True)
    def start(self):self.thread.start()
    def close(self):self.stop.set();self.thread.join()
    def run(self):
        # Cross-process lock, OS releases it on crash. Windows lock supported too.
        lockfile=self.queue.store.root/'.ingestion-worker.lock'
        with lockfile.open('a+b') as f:
            if os.name=='nt':
                import msvcrt
                if f.tell()==0:f.write(b'0');f.flush()
                def acquire():f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                def acquire():fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            while not self.stop.is_set():
                try:acquire();break
                except OSError:self.stop.wait(self.poll)
            if self.stop.is_set():return
            self.queue.recover()
            while not self.stop.is_set():
                try:
                    if not self.queue.process_once(self.pipeline,self.lock,self.size,self.max_attempts):self.stop.wait(self.poll)
                except Exception:
                    LOG.exception('Worker loop failed');self.stop.wait(self.poll);self.queue.recover()

def parse_archive(raw):
    """Strict v0.3 ZIP, never extract files. All items validated before transaction."""
    if len(raw)>MAX_UPLOAD:raise Reject(413,'ZIP too large')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries={};total=0
            if len(z.infolist())>MAX_FILES+5:raise Reject(422,'Too many ZIP entries')
            for info in z.infolist():
                name=info.filename;safe_name(name)
                if info.is_dir():
                    if name!='photos/':raise Reject(422,'Unexpected directory')
                    continue
                if name in entries or info.flag_bits&1 or (info.external_attr>>16)&0o170000==0o120000:raise Reject(422,'Invalid ZIP entry')
                if name!='listing.csv' and not (name.startswith('photos/') and UUID_NAME.fullmatch(name[7:])):raise Reject(422,'Unexpected ZIP entry')
                total+=info.file_size
                if total>MAX_UPLOAD or info.file_size>(MAX_TABLE if name=='listing.csv' else MAX_IMAGE):raise Reject(413,'Expanded ZIP too large')
                entries[name]=z.read(info)
            if 'listing.csv' not in entries:raise Reject(422,'Missing listing.csv')
            reader=csv.DictReader(io.StringIO(entries.pop('listing.csv').decode('utf-8-sig')))
            if reader.fieldnames not in (FIELDS,FIELDS+['type_code']):raise Reject(422,'Invalid listing.csv header')
            items=[];seen=set()
            for r in reader:
                if None in r or any(v is None for v in r.values()):raise Reject(422,'Invalid CSV row')
                uid=str(uuid.UUID(r.pop('photo_uuid')));name='photo_'+uid+'.png'
                if uid in seen or 'photos/'+name not in entries:raise Reject(422,'Duplicate UUID or missing photo')
                seen.add(uid);items.append(validate(name,entries.pop('photos/'+name),r))
            if not items or entries:raise Reject(422,'Unmatched photos or empty listing')
            return items
    except Reject:raise
    except (ValueError,KeyError,RuntimeError,zipfile.BadZipFile,NotImplementedError,OSError,EOFError,zlib.error):raise Reject(422,'Invalid archive')
