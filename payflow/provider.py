"""Simulator with independent database, replay-safe command execution."""
from uuid import uuid4
from datetime import datetime,timezone,timedelta
from psycopg.types.json import Jsonb
from .db import connect
from .contracts import ProviderCommand,ProviderResult,ProviderPaymentView,ProviderEvent
from .security import digest
from .errors import conflict,missing
from .gateway import store_id_lock
def now():return datetime.now(timezone.utc)
def expire_if_due(c,p):
    if p['status']=='AUTHORIZED' and p['expires_at']<=now():
        p=c.execute("UPDATE provider_payment SET status='EXPIRED' WHERE gateway_payment_id=%s RETURNING *",(p['gateway_payment_id'],)).fetchone()
    return p
def apply_command(dsn,req:ProviderCommand):
    body=req.model_dump(mode='json');dg=digest(body)
    with connect(dsn) as c:
        store_id_lock(c,"provider_operation",req.gateway_operation_id)
        old=c.execute("SELECT request_digest,result FROM provider_operation WHERE gateway_operation_id=%s",(req.gateway_operation_id,)).fetchone()
        if old:
            if old['request_digest']!=dg:conflict("provider_idempotency_conflict")
            return ProviderResult.model_validate(old['result']),False
        if req.kind=='AUTHORIZE':
            c.execute("""INSERT INTO provider_payment(gateway_payment_id,merchant_code,currency_code,amount_minor)
             VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(req.gateway_payment_id,req.merchant_code,req.currency_code,req.payment_amount_minor))
        p=c.execute("SELECT * FROM provider_payment WHERE gateway_payment_id=%s FOR UPDATE",(req.gateway_payment_id,)).fetchone()
        if not p:missing()
        if (p['merchant_code'],p['currency_code'],p['amount_minor'])!=(req.merchant_code,req.currency_code,req.payment_amount_minor):conflict("provider_payment_identity_conflict")
        p=expire_if_due(c,p)
        status=p['status'];auth,cap,ref=p['authorized_minor'],p['captured_minor'],p['refunded_minor'];expiry=p['expires_at']
        failure=None;at=now()
        if req.scenario=='decline' or req.token=='test_declined':failure='DECLINED'
        elif req.kind=='AUTHORIZE':
            if status!='CREATED' or req.amount_minor!=p['amount_minor'] or req.token!='test_ok':failure='AUTH_NOT_PERMITTED'
            else:status='AUTHORIZED';auth=req.amount_minor;expiry=at+timedelta(minutes=30)
        elif req.kind=='CAPTURE':
            if status=='EXPIRED':failure='EXPIRED'
            elif status!='AUTHORIZED' or req.amount_minor>auth:failure='CAPTURE_NOT_PERMITTED'
            else:cap=req.amount_minor;status='CAPTURED'
        elif req.kind=='VOID':
            if status=='EXPIRED':failure='EXPIRED'
            elif status!='AUTHORIZED' or req.amount_minor!=auth:failure='VOID_NOT_PERMITTED'
            else:status='VOIDED'
        elif req.kind=='REFUND':
            if status not in ('CAPTURED','PARTIALLY_REFUNDED') or req.amount_minor>cap-ref:failure='REFUND_NOT_PERMITTED'
            else:ref+=req.amount_minor;status='REFUNDED' if ref==cap else 'PARTIALLY_REFUNDED'
        if not failure:
            c.execute("UPDATE provider_payment SET status=%s,authorized_minor=%s,captured_minor=%s,refunded_minor=%s,expires_at=%s WHERE gateway_payment_id=%s",(status,auth,cap,ref,expiry,p['gateway_payment_id']))
        result=ProviderResult(id=uuid4(),gateway_operation_id=req.gateway_operation_id,gateway_payment_id=req.gateway_payment_id,
            merchant_code=req.merchant_code,kind=req.kind,amount_minor=req.amount_minor,currency_code=req.currency_code,
            state="FAILED" if failure else "SUCCEEDED",occurred_at=at,authorization_expires_at=expiry if req.kind=='AUTHORIZE' and not failure else None,failure_code=failure)
        c.execute("""INSERT INTO provider_operation(id,gateway_operation_id,gateway_payment_id,request_digest,kind,amount_minor,state,result,occurred_at)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",(result.id,req.gateway_operation_id,req.gateway_payment_id,dg,req.kind,req.amount_minor,result.state,Jsonb(result.model_dump(mode='json')),at))
        event=ProviderEvent(event_id=uuid4(),result=result)
        c.execute("INSERT INTO provider_event(id,provider_operation_id,body,duplicate_delivery) VALUES(%s,%s,%s,%s)",(event.event_id,result.id,Jsonb(event.model_dump(mode='json')),req.scenario=='duplicate_event'))
        return result,True
def query_operation(dsn,oid):
    with connect(dsn) as c:
        row=c.execute("SELECT result FROM provider_operation WHERE gateway_operation_id=%s",(oid,)).fetchone()
        if not row:missing()
        return ProviderResult.model_validate(row['result'])
def query_payment(dsn,pid):
    with connect(dsn) as c:
        row=c.execute("SELECT * FROM provider_payment WHERE gateway_payment_id=%s FOR UPDATE",(pid,)).fetchone()
        if not row:missing()
        p=expire_if_due(c,row)
        return ProviderPaymentView(**{k:p[k] for k in ProviderPaymentView.model_fields})
def receive_merchant_event(dsn,event):
    data=event.model_dump(mode="json");dg=digest(data)
    with connect(dsn) as c:
        store_id_lock(c,"merchant_demo_event",event.event_id)
        row=c.execute("SELECT digest FROM merchant_demo_event WHERE event_id=%s",(event.event_id,)).fetchone()
        if row:
            if row['digest']!=dg:conflict("merchant_event_conflict")
            return False
        c.execute("INSERT INTO merchant_demo_event(event_id,digest,body) VALUES(%s,%s,%s)",(event.event_id,dg,Jsonb(data)))
        return True
