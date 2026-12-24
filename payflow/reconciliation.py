"""Immutable imports and comparison against confirmed financial operations."""
import csv,io,hashlib
from datetime import datetime,timezone,timedelta
from uuid import UUID,uuid4
from psycopg.types.json import Jsonb
from .db import connect
from .gateway import require,audit,store_id_lock
from .errors import DomainError,missing
from .contracts import ReconciliationImport,ResolutionCreate
FIELDS=["provider_operation_id","merchant_code","operation_type","amount_minor","currency","occurred_at"]
def period_ok(start,end):
    if start.tzinfo is None or end.tzinfo is None or not start<end or end-start>timedelta(days=31):
        raise DomainError(422,"invalid_period_max_31_days")
def iso(dt):return dt.astimezone(timezone.utc).isoformat()
def provider_csv(dsn,start,end):
    period_ok(start,end)
    with connect(dsn) as c:
        rows=c.execute("""SELECT o.id provider_operation_id,p.merchant_code,o.kind operation_type,
               o.amount_minor,p.currency_code currency,o.occurred_at FROM provider_operation o JOIN provider_payment p
               ON p.gateway_payment_id=o.gateway_payment_id WHERE o.state='SUCCEEDED' AND o.kind IN ('CAPTURE','REFUND')
                 AND o.occurred_at>=%s AND o.occurred_at<%s ORDER BY o.occurred_at,o.id LIMIT 5001""",(start,end)).fetchall()
    if len(rows)>5000:raise DomainError(422,"register_too_large_reduce_period")
    stream=io.StringIO();w=csv.DictWriter(stream,fieldnames=FIELDS,lineterminator='\n');w.writeheader()
    for r in rows:w.writerow({**r,"occurred_at":iso(r['occurred_at'])})
    return stream.getvalue()
def parse_register(raw,start,end):
    period_ok(start,end); reader=csv.DictReader(io.StringIO(raw,newline=''))
    if reader.fieldnames!=FIELDS:raise DomainError(422,"invalid_register_header")
    result={}
    try:
        for i,row in enumerate(reader,2):
            oid=UUID(row['provider_operation_id'])
            amount=int(row['amount_minor'])
            currency=row['currency'];merchant=row['merchant_code'];kind=row['operation_type'];at=datetime.fromisoformat(row['occurred_at'].replace('Z','+00:00'))
            if None in row or not merchant or len(merchant)>64 or row['amount_minor']!=str(amount) or not 1<=amount<=10**12 or currency not in ('EUR','RUB') or kind not in ('CAPTURE','REFUND') or at.tzinfo is None or not start<=at<end or oid in result or len(result)>=5000:
                raise ValueError()
            result[oid]={"provider_operation_id":oid,"merchant_code":merchant,"kind":kind,
                         "amount_minor":amount,"currency_code":currency,"occurred_at":at}
    except (ValueError,TypeError,KeyError,csv.Error,AttributeError):raise DomainError(422,"invalid_register_row_"+str(reader.line_num)) from None
    return result
def import_batch(dsn,a,data:ReconciliationImport):
    require(a,'finance');start,end=data.period_from,data.period_to
    external=parse_register(data.csv,start,end);dg=hashlib.sha256(data.csv.encode()).hexdigest()
    with connect(dsn) as c:
        # Hash-scoped lock ensures idempotency; comparison reads one snapshot.
        store_id_lock(c,"reconciliation",iso(start),iso(end),dg)
        existing=c.execute("SELECT * FROM reconciliation_batch WHERE period_from=%s AND period_to=%s AND digest=%s",(start,end,dg)).fetchone()
        if existing:return existing
        bid=uuid4()
        batch=c.execute("INSERT INTO reconciliation_batch(id,imported_by,period_from,period_to,digest) VALUES(%s,%s,%s,%s,%s) RETURNING *",(bid,a['id'],start,end,dg)).fetchone()
        rows=c.execute("""SELECT o.id operation_id,o.provider_operation_id,m.code merchant_code,o.kind,o.amount_minor,
               o.currency_code,o.provider_occurred_at occurred_at FROM operation o JOIN merchant m ON m.id=o.merchant_id
             WHERE o.state='SUCCEEDED' AND o.kind IN ('CAPTURE','REFUND') AND
             ((o.provider_occurred_at>=%s AND o.provider_occurred_at<%s) OR o.provider_operation_id=ANY(%s::uuid[]))
             ORDER BY o.id LIMIT 10001""",(start,end,list(external))).fetchall()
        if len(rows)>10000:raise DomainError(422,"comparison_too_large")
        internal={r['provider_operation_id']:r for r in rows}
        for oid in sorted(set(internal)|set(external),key=str):
            e=external.get(oid);i=internal.get(oid)
            if e:c.execute("INSERT INTO reconciliation_row VALUES(%s,%s,%s,%s,%s,%s,%s)",(bid,oid,e['merchant_code'],e['kind'],e['amount_minor'],e['currency_code'],e['occurred_at']))
            keys=('merchant_code','kind','amount_minor','currency_code','occurred_at')
            if not e:status='MISSING_EXTERNAL'
            elif not i:status='MISSING_INTERNAL'
            else:status='MATCHED' if all(i[k]==e[k] for k in keys) else 'ATTRIBUTE_MISMATCH'
            def snapshot(r):return {k: (iso(r[k]) if k=='occurred_at' else r[k]) for k in keys} if r else None
            detail={"internal":snapshot(i),"external":snapshot(e),"fields":[k for k in keys if i and e and i[k]!=e[k]]}
            c.execute("INSERT INTO reconciliation_result(id,batch_id,provider_operation_id,operation_id,result,difference) VALUES(%s,%s,%s,%s,%s,%s)",(uuid4(),bid,oid,i['operation_id'] if i else None,status,Jsonb(detail)))
        audit(c,"RECONCILE","imported",a['id'])
        return batch
def batches(dsn,a,offset,limit):
    require(a,'finance')
    with connect(dsn) as c:
        rows=c.execute("SELECT * FROM reconciliation_batch ORDER BY created_at DESC,id LIMIT %s OFFSET %s",(limit+1,offset)).fetchall()
        return dict(items=rows[:limit],has_more=len(rows)>limit)
def results(dsn,a,bid,offset,limit):
    require(a,'finance')
    with connect(dsn) as c:
        if not c.execute("SELECT 1 FROM reconciliation_batch WHERE id=%s",(bid,)).fetchone():missing()
        rows=c.execute("SELECT * FROM reconciliation_result WHERE batch_id=%s ORDER BY CASE WHEN result='MATCHED' THEN 1 ELSE 0 END,id LIMIT %s OFFSET %s",(bid,limit+1,offset)).fetchall()
        return dict(items=rows[:limit],has_more=len(rows)>limit)
def resolve(dsn,a,rid,data:ResolutionCreate):
    require(a,'finance')
    with connect(dsn) as c:
        r=c.execute("SELECT * FROM reconciliation_result WHERE id=%s FOR UPDATE",(rid,)).fetchone()
        if not r:missing()
        if r['result']=='MATCHED':raise DomainError(409,"no_discrepancy")
        row=c.execute("INSERT INTO reconciliation_resolution(id,result_id,actor_id,decision,comment) VALUES(%s,%s,%s,%s,%s) RETURNING *",(uuid4(),rid,a['id'],data.decision,data.comment)).fetchone()
        audit(c,"RECONCILIATION_RESOLUTION",data.decision,a['id'])
        return row
def resolution_list(dsn,a,rid,offset,limit):
    require(a,'finance')
    with connect(dsn) as c:
        if not c.execute("SELECT 1 FROM reconciliation_result WHERE id=%s",(rid,)).fetchone():missing()
        rows=c.execute("SELECT * FROM reconciliation_resolution WHERE result_id=%s ORDER BY created_at DESC,id LIMIT %s OFFSET %s",(rid,limit+1,offset)).fetchall()
        return dict(items=rows[:limit],has_more=len(rows)>limit)
def summary(dsn,a,bid):
    require(a,'finance')
    with connect(dsn) as c:
        if not c.execute("SELECT 1 FROM reconciliation_batch WHERE id=%s",(bid,)).fetchone():missing()
        rows=c.execute("SELECT result,difference FROM reconciliation_result WHERE batch_id=%s",(bid,)).fetchall()
    counts={s:0 for s in ('MATCHED','MISSING_EXTERNAL','MISSING_INTERNAL','ATTRIBUTE_MISMATCH')};totals={}
    for row in rows:
        counts[row['result']]+=1
        for side in ('internal','external'):
            x=row['difference'].get(side)
            if not x:continue
            key=(x['merchant_code'],x['currency_code'])
            t=totals.setdefault(key,dict(merchant_code=key[0],currency_code=key[1],internal_captures=0,internal_refunds=0,internal_net=0,external_captures=0,external_refunds=0,external_net=0,internal_count=0,external_count=0))
            amount=x['amount_minor'];is_cap=x['kind']=='CAPTURE'
            t[side+('_captures' if is_cap else '_refunds')]+=amount;t[side+'_net']+=amount if is_cap else -amount;t[side+'_count']+=1
    return dict(counts=counts,totals=[totals[k] for k in sorted(totals)])
