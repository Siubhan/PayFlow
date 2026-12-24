"""Gateway state machine. External calls never run inside payment transactions."""
from datetime import datetime,timezone,timedelta
from uuid import uuid4
from psycopg.types.json import Jsonb
from .db import connect
from .errors import DomainError,conflict,missing
from .contracts import PaymentCreate,CommandCreate,ProviderResult,ProviderPaymentView,MerchantEvent
from .security import digest,password_ok
def now():return datetime.now(timezone.utc)
def audit(c,action,outcome,actor_id=None,payment_id=None,operation_id=None):
    c.execute("INSERT INTO audit_log(actor_id,payment_id,operation_id,action,outcome) VALUES(%s,%s,%s,%s,%s)",(actor_id,payment_id,operation_id,action,outcome))
def get_actor(dsn,login,password):
    with connect(dsn) as c:
        a=c.execute("SELECT a.* FROM actor a LEFT JOIN merchant m ON m.id=a.merchant_id WHERE a.login=%s AND (a.role='finance' OR m.active)",(login,)).fetchone()
    if not a or not password_ok(password,a['password_hash']):raise DomainError(401,"invalid_credentials")
    return a
def require(a,role):
    if not a or a["role"]!=role:raise DomainError(403,"not_permitted")
def key_ok(key):
    if not key or not 1<=len(key)<=128:raise DomainError(422,"invalid_idempotency_key")
def store_id_lock(c,*parts):
    c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(":".join(map(str,parts)),))
def create_payment(dsn,a,key,data:PaymentCreate):
    require(a,'merchant');key_ok(key);mid=a['merchant_id'];dg=digest(data.model_dump(mode="json"))
    with connect(dsn) as c:
        # Store-wide row lock only for creation, so different keys for same order cannot race.
        if not c.execute("SELECT id FROM merchant WHERE id=%s AND active FOR UPDATE",(mid,)).fetchone():raise DomainError(403,'not_permitted')
        old=c.execute("SELECT r.request_digest,p.* FROM creation_request r JOIN payment p ON p.id=r.payment_id WHERE r.merchant_id=%s AND r.idempotency_key=%s",(mid,key)).fetchone()
        if old:
            if old.pop("request_digest")!=dg:conflict("idempotency_conflict")
            return old
        if c.execute("SELECT 1 FROM payment WHERE merchant_id=%s AND order_ref=%s",(mid,data.order_ref)).fetchone():conflict("order_already_exists")
        p=c.execute("INSERT INTO payment(id,merchant_id,order_ref,currency_code,amount_minor) VALUES(%s,%s,%s,%s,%s) RETURNING *",(uuid4(),mid,data.order_ref,data.currency_code,data.amount_minor)).fetchone()
        c.execute("INSERT INTO creation_request VALUES(%s,%s,%s,%s,%s)",(mid,key,dg,p['id'],p['currency_code']))
        audit(c,"CREATE","accepted",a['id'],p['id'])
        return p
def payment_owned(c,a,pid,lock=False):
    require(a,'merchant')
    row=c.execute("SELECT * FROM payment WHERE id=%s AND merchant_id=%s"+(" FOR UPDATE" if lock else ""),(pid,a['merchant_id'])).fetchone()
    if not row:missing()
    return row
def payment_detail(dsn,a,pid):
    with connect(dsn) as c:return payment_owned(c,a,pid)
def payment_list(dsn,a,offset,limit,order_ref=None,status=None):
    require(a,'merchant')
    with connect(dsn) as c:
        rows=c.execute("""SELECT * FROM payment WHERE merchant_id=%s AND (%s::text IS NULL OR order_ref=%s)
         AND (%s::text IS NULL OR status=%s) ORDER BY created_at DESC,id LIMIT %s OFFSET %s""",(a['merchant_id'],order_ref,order_ref,status,status,limit+1,offset)).fetchall()
        return dict(items=rows[:limit],has_more=len(rows)>limit)
def operation_list(dsn,a,pid,offset,limit):
    with connect(dsn) as c:
        payment_owned(c,a,pid)
        rows=c.execute("SELECT * FROM operation WHERE payment_id=%s AND merchant_id=%s ORDER BY created_at DESC,id LIMIT %s OFFSET %s",(pid,a['merchant_id'],limit+1,offset)).fetchall()
        return dict(items=rows[:limit],has_more=len(rows)>limit)
def operation_detail(dsn,a,oid):
    require(a,'merchant')
    with connect(dsn) as c:
        o=c.execute("SELECT * FROM operation WHERE id=%s AND merchant_id=%s",(oid,a['merchant_id'])).fetchone()
        if not o:missing()
        return o
def accept_command(dsn,a,pid,key,data:CommandCreate):
    require(a,'merchant');key_ok(key);mid=a['merchant_id'];body=data.model_dump(mode="json");dg=digest({"payment":str(pid),"command":body})
    if (data.kind=="AUTHORIZE") != (data.token is not None):raise DomainError(422,"token_only_for_authorization")
    with connect(dsn) as c:
        # Lock key first, then payment; all effect writers lock payment first and never acquire key locks.
        store_id_lock(c,"operation",mid,data.kind,key)
        old=c.execute("SELECT * FROM operation WHERE merchant_id=%s AND kind=%s AND idempotency_key=%s",(mid,data.kind,key)).fetchone()
        if old:
            if old["request_digest"]!=dg:conflict("idempotency_conflict")
            return old
        p=payment_owned(c,a,pid,True)
        amount=data.amount_minor;kind=data.kind
        if kind!='REFUND':
            if c.execute("SELECT 1 FROM operation WHERE payment_id=%s AND kind<>'REFUND' AND state IN ('ACCEPTED','PENDING')",(pid,)).fetchone():conflict("non_refund_pending")
        if kind=='AUTHORIZE':
            if p['status']!='CREATED' or amount!=p['amount_minor']:conflict("authorization_not_permitted")
        elif kind in ('CAPTURE','VOID'):
            if p['status']!='AUTHORIZED' or amount>p['authorized_minor'] or (kind=='VOID' and amount!=p['authorized_minor']):conflict("final_operation_not_permitted")
            if p['authorization_expires_at'] and p['authorization_expires_at']<=now():conflict("authorization_expiry_unconfirmed")
        elif kind=='REFUND':
            if p['status'] not in ('CAPTURED','PARTIALLY_REFUNDED') or amount>p['captured_minor']-p['refunded_minor']-p['pending_refund_minor']:conflict("insufficient_refundable_amount")
            c.execute("UPDATE payment SET pending_refund_minor=pending_refund_minor+%s,updated_at=now() WHERE id=%s",(amount,pid))
        o=c.execute("""INSERT INTO operation(id,payment_id,merchant_id,currency_code,kind,amount_minor,idempotency_key,request_digest,request_body)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",(uuid4(),pid,mid,p['currency_code'],kind,amount,key,dg,Jsonb(body))).fetchone()
        c.execute("INSERT INTO provider_command(operation_id) VALUES(%s)",(o['id'],))
        audit(c,kind,"accepted",a['id'],pid,o['id'])
        return o
def emit(c,p,merchant_code,o):
    event=MerchantEvent(event_id=uuid4(),payment_id=p['id'],payment_version=p['version'],merchant_code=merchant_code,
       status=p['status'],operation_id=o['id'] if o else None,operation_state=o['state'] if o else None,
       captured_minor=p['captured_minor'],refunded_minor=p['refunded_minor'],currency_code=p['currency_code'])
    c.execute("INSERT INTO merchant_event(id,payment_id,payment_version,operation_id,body) VALUES(%s,%s,%s,%s,%s)",
              (event.event_id,p['id'],p['version'],event.operation_id,Jsonb(event.model_dump(mode='json'))))
def apply_result_tx(c,r:ProviderResult):
    # First lookup immutable payment id, then lock payment, then inspect current operation.
    link=c.execute("SELECT payment_id FROM operation WHERE id=%s",(r.gateway_operation_id,)).fetchone()
    if not link:missing()
    p=c.execute("SELECT p.*, m.code AS merchant_code FROM payment p JOIN merchant m ON m.id=p.merchant_id WHERE p.id=%s FOR UPDATE OF p",(link['payment_id'],)).fetchone()
    o=c.execute("SELECT * FROM operation WHERE id=%s FOR UPDATE",(r.gateway_operation_id,)).fetchone()
    if (r.gateway_payment_id,r.merchant_code,r.kind,r.amount_minor,r.currency_code)!=(p['id'],p['merchant_code'],o['kind'],o['amount_minor'],o['currency_code']):conflict("provider_result_mismatch")
    if (r.state=='FAILED') != bool(r.failure_code):conflict("provider_result_invalid")
    if o['state'] in ('SUCCEEDED','FAILED'):
        if r.kind=='AUTHORIZE' and r.state=='SUCCEEDED' and p['authorization_expires_at']!=r.authorization_expires_at:conflict('provider_result_conflict')
        if (o['state'],o['provider_operation_id'],o['provider_occurred_at'],o['failure_code'])!=(r.state,r.id,r.occurred_at,r.failure_code):conflict("provider_result_conflict")
        return False
    # Authorization result expiry must be meaningful for successful AUTHORIZE.
    if r.kind=='AUTHORIZE' and r.state=='SUCCEEDED' and (not r.authorization_expires_at or r.authorization_expires_at<=r.occurred_at):conflict("provider_expiry_invalid")
    auth,cap,ref,pending=p['authorized_minor'],p['captured_minor'],p['refunded_minor'],p['pending_refund_minor']
    status=p['status'];expiry=p['authorization_expires_at']
    if r.kind=='REFUND':
        if pending<r.amount_minor:conflict("refund_reservation_missing")
        pending-=r.amount_minor
    if r.state=='SUCCEEDED':
        if r.kind=='AUTHORIZE':
            if status!='CREATED':conflict("invalid_authorization_state")
            auth=r.amount_minor;expiry=r.authorization_expires_at;status='AUTHORIZED'
        elif r.kind=='CAPTURE':
            if status!='AUTHORIZED' or r.amount_minor>auth:conflict("invalid_capture_state")
            cap=r.amount_minor;status='CAPTURED'
        elif r.kind=='VOID':
            if status!='AUTHORIZED':conflict("invalid_void_state")
            status='VOIDED'
        else:
            if status not in ('CAPTURED','PARTIALLY_REFUNDED') or ref+r.amount_minor>cap:conflict("invalid_refund_state")
            ref+=r.amount_minor;status='REFUNDED' if ref==cap else 'PARTIALLY_REFUNDED'
    elif r.failure_code=='EXPIRED' and r.kind in ('CAPTURE','VOID') and status=='AUTHORIZED':status='EXPIRED'
    o=c.execute("""UPDATE operation SET state=%s,provider_operation_id=%s,provider_occurred_at=%s,
         failure_code=%s,completed_at=now() WHERE id=%s RETURNING *""",(r.state,r.id,r.occurred_at,r.failure_code,o['id'])).fetchone()
    p2=c.execute("""UPDATE payment SET authorized_minor=%s,captured_minor=%s,refunded_minor=%s,pending_refund_minor=%s,
       status=%s,authorization_expires_at=%s,version=version+1,updated_at=now() WHERE id=%s RETURNING *""",(auth,cap,ref,pending,status,expiry,p['id'])).fetchone()
    if r.state=='SUCCEEDED' and r.kind in ('CAPTURE','REFUND'):
        eid=uuid4()
        c.execute("INSERT INTO journal_entry(id,operation_id,merchant_id,currency_code,occurred_at) VALUES(%s,%s,%s,%s,%s)",(eid,o['id'],p['merchant_id'],p['currency_code'],r.occurred_at))
        sides=('D','C') if r.kind=='CAPTURE' else ('C','D')
        c.execute("INSERT INTO journal_posting VALUES(%s,'PROVIDER_CLEARING',%s,%s),(%s,'MERCHANT_CLEARING',%s,%s)",(eid,sides[0],r.amount_minor,eid,sides[1],r.amount_minor))
    c.execute("UPDATE provider_command SET done_at=now(),lease_token=NULL,lease_until=NULL WHERE operation_id=%s",(o['id'],))
    emit(c,p2,p['merchant_code'],o);audit(c,r.kind,r.state,None,p['id'],o['id'])
    return True
def apply_result(dsn,r):
    with connect(dsn) as c:return apply_result_tx(c,r)
def receive_event(dsn,event):
    body=event.model_dump(mode="json");dg=digest(body)
    with connect(dsn) as c:
        store_id_lock(c,"provider_event",event.event_id)
        old=c.execute("SELECT digest,result FROM provider_inbox WHERE event_id=%s",(event.event_id,)).fetchone()
        if old:
            if old['digest']!=dg:conflict("event_id_conflict")
            return False
        # Apply and store inbox in one transaction. If invalid, reject without effect.
        applied=apply_result_tx(c,event.result)
        c.execute("INSERT INTO provider_inbox(event_id,operation_id,digest,body,processed_at,result) VALUES(%s,%s,%s,%s,now(),%s)",(event.event_id,event.result.gateway_operation_id,dg,Jsonb(body),"APPLIED" if applied else "DUPLICATE"))
        return applied
def confirm_expiry(dsn,r:ProviderPaymentView):
    if r.status!='EXPIRED':return False
    with connect(dsn) as c:
        p=c.execute("SELECT p.*,m.code merchant_code FROM payment p JOIN merchant m ON m.id=p.merchant_id WHERE p.id=%s FOR UPDATE OF p",(r.gateway_payment_id,)).fetchone()
        if not p or p['status']!='AUTHORIZED':return False
        if (p['merchant_code'],p['currency_code'],p['authorized_minor'],p['captured_minor'],p['refunded_minor'])!=(r.merchant_code,r.currency_code,r.authorized_minor,r.captured_minor,r.refunded_minor):conflict("provider_expiry_mismatch")
        if c.execute("SELECT 1 FROM operation WHERE payment_id=%s AND state IN ('ACCEPTED','PENDING')",(p['id'],)).fetchone():return False
        row=c.execute("UPDATE payment SET status='EXPIRED',version=version+1,updated_at=now() WHERE id=%s RETURNING *",(p['id'],)).fetchone()
        emit(c,row,p['merchant_code'],None);audit(c,"EXPIRE","confirmed",None,p['id'])
        return True
def journal_list(dsn,a,pid,offset,limit):
    with connect(dsn) as c:
        payment_owned(c,a,pid)
        rows=c.execute("""SELECT e.id,e.operation_id,e.currency_code,e.occurred_at FROM journal_entry e
          JOIN operation o ON o.id=e.operation_id WHERE o.payment_id=%s AND e.merchant_id=%s
          ORDER BY e.occurred_at,e.id LIMIT %s OFFSET %s""",(pid,a['merchant_id'],limit+1,offset)).fetchall()
        ids=[r['id'] for r in rows[:limit]]
        postings=c.execute("SELECT entry_id,account,side,amount_minor FROM journal_posting WHERE entry_id=ANY(%s::uuid[]) ORDER BY side DESC,account",(ids,)).fetchall()
        indexed={eid:[] for eid in ids}
        for item in postings:indexed[item.pop('entry_id')].append(item)
        return dict(items=[{**r,"postings":indexed[r['id']]} for r in rows[:limit]],has_more=len(rows)>limit)
