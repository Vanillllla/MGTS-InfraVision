"""Optional reporting, not document management. Explicit send by web operator."""
import csv, io, os, re, smtplib, ssl
from email.message import EmailMessage
from queue_ingest import Reject
from store import LABELS, utc

def safe_csv(v):
    if v is None:return ''
    if isinstance(v,(int,float)):return v
    s=str(v)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) or s.startswith(('\t','\r','\n')) else s

def send_report(store,recipient,day,ids):
    host=os.getenv('INFRAVISION_SMTP_HOST');sender=os.getenv('INFRAVISION_SMTP_FROM')
    if not host or not sender:raise Reject(503,'SMTP не настроен')
    if not re.fullmatch(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}',recipient) or len(recipient)>254:raise Reject(422,'Некорректный email')
    allowed={x.strip().lower() for x in os.getenv('INFRAVISION_SMTP_RECIPIENTS','').split(',') if x.strip()}
    if recipient.lower() not in allowed:raise Reject(403,'Получатель не в списке разрешённых')
    if not ids or len(ids)>10000:raise Reject(422,'Выберите объекты (до 10000)')
    try:data=store.snapshot(day)
    except ValueError:raise Reject(422,'Некорректная дата')
    wanted=set(ids);rows=[o for o in data['items'] if o['id'] in wanted]
    if len(rows)!=len(wanted):raise Reject(422,'Некоторые объекты не найдены на дату')
    out=io.StringIO();w=csv.writer(out,delimiter=';');w.writerow(['ID','Тип','Повреждение','Статус','Критичность','Уверенность','Адрес','Широта','Долгота','Дата','Сотрудник','Устройство','Автомобиль','Источник'])
    for o in rows:w.writerow([safe_csv(v) for v in (o['external_id'] or o['id'],o['type_name'],o['damage'],LABELS[o['status']],o.get('severity',o['status']),o['confidence'],o['address'],o['latitude'],o['longitude'],o['captured_at'],o.get('employee'),o.get('device_id'),o.get('vehicle_id'),'Mock' if o.get('is_mock') else 'Исходный реестр / ML')])
    msg=EmailMessage();msg['Subject']='InfraVision: результаты обследования '+day;msg['From']=sender;msg['To']=recipient
    counts=[sum(o['status']==s for o in rows) for s in range(3)]
    msg.set_content(f'Обследование на {day}.\nОбъектов: {len(rows)}. Требуют ремонта: {counts[2]}. Требуют проверки: {counts[1]}.\nРезультаты в приложенном CSV. Демонстрационные прогнозы не являются основанием для ремонта.\n')
    msg.add_attachment(('\ufeff'+out.getvalue()).encode(),maintype='text',subtype='csv',filename=f'infravision_{day}.csv')
    # Persist intent before network call; SMTP acceptance is not mailbox delivery.
    with store.connect(True) as c:
        c.execute('CREATE TABLE IF NOT EXISTS report_email_log(id INTEGER PRIMARY KEY,recipient TEXT NOT NULL,day TEXT NOT NULL,objects INTEGER NOT NULL,created_at TEXT NOT NULL,status TEXT NOT NULL,updated_at TEXT NOT NULL)')
        audit_id=c.execute('INSERT INTO report_email_log(recipient,day,objects,created_at,status,updated_at) VALUES(?,?,?,?,?,?)',(recipient,day,len(rows),utc(),'sending',utc())).lastrowid
    try:
        mode=os.getenv('INFRAVISION_SMTP_TLS','starttls');ctx=ssl.create_default_context();port=int(os.getenv('INFRAVISION_SMTP_PORT','465' if mode=='ssl' else '587'))
        if mode not in ('ssl','starttls'):raise ValueError('TLS required')
        conn=smtplib.SMTP_SSL(host,port,timeout=15,context=ctx) if mode=='ssl' else smtplib.SMTP(host,port,timeout=15)
        with conn as client:
            if mode=='starttls':client.starttls(context=ctx)
            if os.getenv('INFRAVISION_SMTP_USER'):client.login(os.environ['INFRAVISION_SMTP_USER'],os.getenv('INFRAVISION_SMTP_PASSWORD',''))
            refused=client.send_message(msg)
            if refused:raise smtplib.SMTPException('Recipient refused')
    except (OSError,smtplib.SMTPException,ValueError):
        with store.connect(True) as c:c.execute('UPDATE report_email_log SET status=?,updated_at=? WHERE id=?',('unconfirmed',utc(),audit_id))
        raise Reject(502,'Почтовый сервер не подтвердил приём')
    with store.connect(True) as c:c.execute('UPDATE report_email_log SET status=?,updated_at=? WHERE id=?',('accepted',utc(),audit_id))
    return {'accepted':True,'objects':len(rows),'recipient':recipient}
