"""Storage adapter for InfraVision SQLite schema v3. No imported archive code."""
import sqlite3, json, math
from contextlib import contextmanager
from datetime import datetime, date, time, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MSK = timezone(timedelta(hours=3))
LABELS = {0:'В удовлетворительном состоянии',1:'Требует проверки',2:'Требует ремонта'}

def utc(dt=None):
    return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')

def cutoff(day):
    return utc(datetime.combine(date.fromisoformat(day),time.max,MSK))

def localday(ts):
    return datetime.fromisoformat(ts.replace('Z','+00:00')).astimezone(MSK).date().isoformat()

class Store:
    def __init__(self, data_dir=ROOT/'data'):
        self.root = Path(data_dir).resolve()
        self.db = self.root/'infravision.sqlite3'

    def ensure_object_types(self, types):
        with self.connect(write=True) as c:
            c.executemany('INSERT INTO object_types(code,name) VALUES (?,?) ON CONFLICT(code) DO NOTHING', types.items())

    @contextmanager
    def connect(self, write=False):
        c=sqlite3.connect(self.db.as_uri()+('?mode=rw' if write else '?mode=ro'),uri=True,timeout=10)
        c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA trusted_schema=OFF')
            c.execute('PRAGMA foreign_keys=ON')
            if write: c.execute('PRAGMA synchronous=FULL')
            if c.execute('PRAGMA application_id').fetchone()[0]!=0x494E4656 or c.execute('PRAGMA user_version').fetchone()[0]!=3:
                raise RuntimeError('Неподдерживаемая схема БД')
            c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield c
            c.commit()
        except BaseException:
            c.rollback();raise
        finally: c.close()

    @staticmethod
    def dates(c):
        return [r[0] for r in c.execute("SELECT DISTINCT date(captured_at,'+3 hours') d FROM images ORDER BY d")]

    @staticmethod
    def row(r):
        d=dict(r)
        if 'metadata' in d:
            d['metadata']=json.loads(d['metadata'] or '{}')
            d['confidence']=max(d['metadata'].values(),default=None)
        return d

    @staticmethod
    def enrich(c,items,history=False):
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ingest_jobs'").fetchone(): return
        rows={r['observation_id']:r for r in c.execute("SELECT observation_id,photo_uuid,employee,device_id,device_type,vehicle_id,compass,result FROM ingest_jobs WHERE state='completed'")}
        for item in items:
            row=rows.get(item['id' if history else 'observation_id'])
            if row:
                result=json.loads(row['result']);item.update({k:row[k] for k in ('photo_uuid','employee','device_id','device_type','vehicle_id','compass')})
                item['severity']=result.get('severity');item['is_mock']=result.get('is_mock',False)

    def snapshot(self, day=None):
        with self.connect() as c:
            dates=self.dates(c)
            day=day or (dates[-1] if dates else datetime.now(MSK).date().isoformat())
            end=cutoff(day)
            rows=c.execute('''WITH ranked AS (
              SELECT o.*,i.file_path AS image_path,i.captured_at,
              ROW_NUMBER() OVER(PARTITION BY o.object_id ORDER BY i.captured_at DESC,o.id DESC) AS rn,
              MIN(i.captured_at) OVER(PARTITION BY o.object_id) AS first_captured_at
              FROM observations o JOIN images i ON i.id=o.image_id WHERE i.captured_at<=?)
              SELECT a.id,a.external_id,a.address,a.latitude,a.longitude,a.location_source,
              t.code AS type_code,t.name AS type_name,r.effective_status AS status,r.effective_damage AS damage,
              r.id AS observation_id,r.image_path,r.captured_at,r.first_captured_at,r.metadata,r.review_status,r.status AS ml_status
              FROM ranked r JOIN objects a ON a.id=r.object_id JOIN object_types t ON t.id=a.type_id WHERE rn=1 ORDER BY a.id''',(end,)).fetchall()
            items=[self.row(r) for r in rows]
            self.enrich(c,items)
            counts=[sum(o['status']==s for o in items) for s in range(3)]
            types=[dict(r) for r in c.execute('SELECT code,name FROM object_types ORDER BY id')]
            # For each capture day, compute the actual effective snapshot, not number of observations.
            hist=[];state={};ix=0
            events=c.execute('''SELECT o.object_id,o.effective_status,i.captured_at FROM observations o JOIN images i ON i.id=o.image_id
             WHERE i.captured_at<=? ORDER BY i.captured_at,o.id''',(end,)).fetchall()
            for d in [x for x in dates if x<=day]+([day] if day not in dates else []):
                limit=cutoff(d)
                while ix<len(events) and events[ix]['captured_at']<=limit:
                    e=events[ix];state[e['object_id']]=e['effective_status'];ix+=1
                hist.append({'date':d,'counts':[sum(v==s for v in state.values()) for s in range(3)]})
            return {'date':day,'dates':dates,'items':items,'counts':counts,'types':types,'trend':hist}

    def history(self, object_id, day):
        with self.connect() as c:
            rows=c.execute('''SELECT o.*,i.file_path AS image_path,i.captured_at FROM observations o JOIN images i ON i.id=o.image_id
                WHERE o.object_id=? AND i.captured_at<=? ORDER BY i.captured_at DESC,o.id DESC''',(object_id,cutoff(day))).fetchall()
            items=[self.row(r) for r in rows]
            self.enrich(c,items,True)
            return items

    @staticmethod
    def rebuild(c,oid):
        """A repair requirement persists until manual review, as in original v3."""
        rows=c.execute('''SELECT o.*,i.captured_at FROM observations o JOIN images i ON i.id=o.image_id WHERE object_id=? ORDER BY i.captured_at,o.id''',(oid,)).fetchall()
        status,damage=1,None
        for r in rows:
            if r['review_status'] is not None: status,damage=r['review_status'],r['review_damage']
            elif status!=2 or r['status']==2: status,damage=r['status'],r['damage']
            if (status,damage)!=(r['effective_status'],r['effective_damage']):
                c.execute('UPDATE observations SET effective_status=?,effective_damage=? WHERE id=?',(status,damage,r['id']))
        c.execute('''UPDATE objects SET status=?,last_damage=?,first_captured_at=?,last_captured_at=?,last_observation_id=?,updated_at=? WHERE id=?''',
            (status,damage,rows[0]['captured_at'] if rows else None,rows[-1]['captured_at'] if rows else None,rows[-1]['id'] if rows else None,utc(),oid))

    def review(self, obs_id, status, damage):
        if type(status) is not int or status not in LABELS or (damage is not None and (not isinstance(damage,str) or not 0<len(damage)<=4096)) or (status==0 and damage is not None):
            raise ValueError('Некорректное состояние или описание')
        with self.connect(True) as c:
            row=c.execute('SELECT object_id FROM observations WHERE id=?',(obs_id,)).fetchone()
            if not row: raise KeyError(obs_id)
            c.execute('''UPDATE observations SET review_status=?,review_damage=?,reviewed_at=?,effective_status=?,effective_damage=? WHERE id=?''',(status,damage,utc(),status,damage,obs_id))
            self.rebuild(c,row['object_id'])
