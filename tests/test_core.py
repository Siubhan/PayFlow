from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import pytest,psycopg
from payflow import gateway as g,provider as p,reconciliation as r
from payflow.db import connect
from payflow.errors import DomainError
from payflow.contracts import PaymentCreate,CommandCreate,ProviderCommand,ProviderEvent,ReconciliationImport,ResolutionCreate
from payflow.security import signed_headers,verify_event

def create(stores,actors,amount=100000):
    return g.create_payment(stores[0],actors['a'],'create',PaymentCreate(order_ref='A-1',currency_code='RUB',amount_minor=amount))
def accept(stores,actors,pay,kind,amount,key,**kwargs):
    if kind=='AUTHORIZE':kwargs.setdefault('token','test_ok')
    return g.accept_command(stores[0],actors['a'],pay['id'],key,CommandCreate(kind=kind,amount_minor=amount,**kwargs))
def req(pay,op):
    return ProviderCommand(gateway_operation_id=op['id'],gateway_payment_id=pay['id'],merchant_code='a',
       currency_code=pay['currency_code'],payment_amount_minor=pay['amount_minor'],kind=op['kind'],amount_minor=op['amount_minor'],
       token=op['request_body'].get('token'),scenario=op['request_body']['scenario'])
def execute(stores,pay,op):
    result,new=p.apply_command(stores[1],req(pay,op));g.apply_result(stores[0],result);return result
def authorized(stores,actors,amount=100000):
    pay=create(stores,actors,amount);execute(stores,pay,accept(stores,actors,pay,'AUTHORIZE',amount,'auth'));return pay
def captured(stores,actors,amount=100000,capture=80000):
    pay=authorized(stores,actors,amount);execute(stores,pay,accept(stores,actors,pay,'CAPTURE',capture,'cap'));return pay
def assert_clean(dsn):
    with connect(dsn) as c:
        assert c.execute("SELECT count(*) n FROM payment_discrepancy").fetchone()['n']==0
        assert c.execute("SELECT count(*) n FROM journal_discrepancy").fetchone()['n']==0
def test_create_and_scope(stores,actors):
    pay=create(stores,actors)
    assert create(stores,actors)['id']==pay['id']
    with pytest.raises(DomainError,match='idempotency_conflict'):create(stores,actors,100)
    with pytest.raises(DomainError) as e:g.payment_detail(stores[0],actors['b'],pay['id'])
    assert e.value.status==404
    assert g.payment_list(stores[0],actors['b'],0,10)['items']==[]
    with pytest.raises(DomainError) as e:g.create_payment(stores[0],actors['finance'],'x',PaymentCreate(order_ref='bad',currency_code='RUB',amount_minor=1))
    assert e.value.status==403
def test_happy_path_and_reconcile(stores,actors):
    pay=captured(stores,actors)
    for k in ('r1','r2'):execute(stores,pay,accept(stores,actors,pay,'REFUND',20000,k))
    row=g.payment_detail(stores[0],actors['a'],pay['id'])
    assert (row['status'],row['captured_minor'],row['refunded_minor'])==('PARTIALLY_REFUNDED',80000,40000)
    with connect(stores[0]) as c:
        assert c.execute("SELECT count(*) n FROM journal_entry").fetchone()['n']==3
        assert c.execute("SELECT sum(CASE side WHEN 'D' THEN amount_minor ELSE -amount_minor END) n FROM journal_posting WHERE account='PROVIDER_CLEARING'").fetchone()['n']==40000
    end=datetime.now(timezone.utc)+timedelta(seconds=5);start=end-timedelta(hours=2)
    raw=r.provider_csv(stores[1],start,end)
    data=ReconciliationImport(period_from=start,period_to=end,csv=raw)
    b=r.import_batch(stores[0],actors['finance'],data)
    assert r.import_batch(stores[0],actors['finance'],data)['id']==b['id']
    assert [x['result'] for x in r.results(stores[0],actors['finance'],b['id'],0,10)['items']]==['MATCHED']*3
    execute(stores,pay,accept(stores,actors,pay,'REFUND',40000,'r3'))
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='REFUNDED'
    assert_clean(stores[0])
def test_decline_and_void(stores,actors):
    pay=create(stores,actors)
    result=execute(stores,pay,accept(stores,actors,pay,'AUTHORIZE',100000,'decline',token='test_declined'))
    assert result.state=='FAILED'
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='CREATED'
    execute(stores,pay,accept(stores,actors,pay,'AUTHORIZE',100000,'auth'))
    execute(stores,pay,accept(stores,actors,pay,'VOID',100000,'void'))
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='VOIDED'
    with pytest.raises(DomainError):accept(stores,actors,pay,'CAPTURE',1000,'bad')
    with connect(stores[0]) as c:assert c.execute("SELECT count(*) n FROM journal_entry").fetchone()['n']==0
def test_idempotent_lost_response_and_events(stores,actors):
    pay=authorized(stores,actors)
    op=accept(stores,actors,pay,'CAPTURE',80000,'cap',scenario='lost_response')
    result,new=p.apply_command(stores[1],req(pay,op))
    assert new
    prior,new=p.apply_command(stores[1],req(pay,op))
    assert not new and prior==result
    retrieved=p.query_operation(stores[1],op['id']);assert retrieved==result
    with pytest.raises(DomainError):accept(stores,actors,pay,'VOID',100000,'void')
    e=ProviderEvent(event_id=uuid4(),result=result)
    assert g.receive_event(stores[0],e)
    assert not g.receive_event(stores[0],e)
    assert not g.apply_result(stores[0],result)
    assert accept(stores,actors,pay,'CAPTURE',80000,'cap',scenario='lost_response')['id']==op['id']
    with pytest.raises(DomainError):g.receive_event(stores[0],e.model_copy(update={'result':result.model_copy(update={'amount_minor':80001})}))
    with connect(stores[0]) as c:assert c.execute("SELECT count(*) n FROM journal_entry").fetchone()['n']==1
    assert_clean(stores[0])
def test_concurrent_refunds(stores,actors):
    pay=captured(stores,actors,10000,10000)
    def attempt(n):
        try:return accept(stores,actors,pay,'REFUND',1000,f'refund-{n}')
        except DomainError as e:assert e.status==409;return None
    with ThreadPoolExecutor(max_workers=20) as pool:out=list(pool.map(attempt,range(20)))
    ops=[o for o in out if o]
    assert len(ops)==10
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['pending_refund_minor']==10000
    with ThreadPoolExecutor(max_workers=10) as pool:list(pool.map(lambda o:execute(stores,pay,o),ops))
    row=g.payment_detail(stores[0],actors['a'],pay['id'])
    assert row['refunded_minor']==10000 and row['pending_refund_minor']==0 and row['status']=='REFUNDED'
    assert_clean(stores[0])
def test_concurrent_capture_void(stores,actors):
    pay=authorized(stores,actors)
    def attempt(kind):
        try:return accept(stores,actors,pay,kind,100000,kind)
        except DomainError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:out=list(pool.map(attempt,('CAPTURE','VOID')))
    assert sum(o is not None for o in out)==1
    execute(stores,pay,next(o for o in out if o))
    assert_clean(stores[0])
def test_rejected_refund_releases_limit(stores,actors):
    pay=captured(stores,actors)
    execute(stores,pay,accept(stores,actors,pay,'REFUND',80000,'bad-r',scenario='decline'))
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['pending_refund_minor']==0
    execute(stores,pay,accept(stores,actors,pay,'REFUND',80000,'ok-r'))
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='REFUNDED'
def test_expiry_confirmed_by_provider(stores,actors):
    pay=authorized(stores,actors)
    with connect(stores[1]) as c:c.execute("UPDATE provider_payment SET expires_at=now()-interval '1 second'")
    with connect(stores[0]) as c:c.execute("UPDATE payment SET authorization_expires_at=now()-interval '1 second'")
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='AUTHORIZED'
    assert g.confirm_expiry(stores[0],p.query_payment(stores[1],pay['id']))
    assert g.payment_detail(stores[0],actors['a'],pay['id'])['status']=='EXPIRED'
    with pytest.raises(DomainError):accept(stores,actors,pay,'CAPTURE',1000,'late')
def test_journal_guard(stores,actors):
    pay=authorized(stores,actors)
    op=accept(stores,actors,pay,'CAPTURE',80000,'cap')
    with pytest.raises(psycopg.errors.CheckViolation):
        with connect(stores[0]) as c:c.execute("""UPDATE operation SET state='SUCCEEDED',provider_operation_id=%s,provider_occurred_at=now(),completed_at=now() WHERE id=%s""",(uuid4(),op['id']))
    execute(stores,pay,op)
    with pytest.raises(psycopg.errors.CheckViolation):
        with connect(stores[0]) as c:c.execute("UPDATE journal_posting SET amount_minor=1")
    assert_clean(stores[0])
def test_signature_validation():
    body=b'{"ok":true}';secret='a'*32;h=signed_headers(secret,body)
    assert verify_event(secret,body,h['X-Event-Timestamp'],h['X-Event-Signature'])
    assert not verify_event(secret,body+b' ',h['X-Event-Timestamp'],h['X-Event-Signature'])
    assert not verify_event(secret,body,h['X-Event-Timestamp'],h['X-Event-Signature'],now=int(h['X-Event-Timestamp'])+301)
def test_reconcile_discrepancies(stores,actors):
    pay=captured(stores,actors)
    execute(stores,pay,accept(stores,actors,pay,'REFUND',1000,'r1'))
    end=datetime.now(timezone.utc)+timedelta(seconds=10);start=end-timedelta(hours=1)
    raw=r.provider_csv(stores[1],start,end);header,cap,refund=raw.strip().splitlines()
    assert ',CAPTURE,' in cap
    false_id=str(uuid4());extra=f"{false_id},a,REFUND,123,RUB,{datetime.now(timezone.utc).isoformat()}"
    changed=cap.replace(',80000,',',81000,')
    data=ReconciliationImport(period_from=start,period_to=end,csv='\n'.join([header,changed,extra])+'\n')
    b=r.import_batch(stores[0],actors['finance'],data)
    rs=r.results(stores[0],actors['finance'],b['id'],0,10)['items']
    assert {x['result'] for x in rs}=={'MISSING_EXTERNAL','MISSING_INTERNAL','ATTRIBUTE_MISMATCH'}
    r.resolve(stores[0],actors['finance'],rs[0]['id'],ResolutionCreate(decision='INVESTIGATE',comment='verify'))
    assert_clean(stores[0])
def test_register_rejects_duplicate_and_invalid_amount(stores,actors):
    at=datetime.now(timezone.utc)
    line=f"{uuid4()},a,CAPTURE,100,RUB,{at.isoformat()}"
    header=','.join(r.FIELDS)
    for raw in [header+'\n'+line+'\n'+line+'\n',header+'\n'+line.replace(',100,',',1.0,')+'\n']:
        with pytest.raises(DomainError) as e:
            r.import_batch(stores[0],actors['finance'],ReconciliationImport(period_from=at-timedelta(days=1),period_to=at+timedelta(days=1),csv=raw))
        assert e.value.status==422
def test_invalid_capture_and_filter_paging(stores,actors):
    pay=create(stores,actors)
    with pytest.raises(DomainError):accept(stores,actors,pay,'CAPTURE',1000,'bad-created')
    execute(stores,pay,accept(stores,actors,pay,'AUTHORIZE',100000,'auth'))
    with pytest.raises(DomainError):accept(stores,actors,pay,'CAPTURE',100001,'over')
    execute(stores,pay,accept(stores,actors,pay,'CAPTURE',80000,'cap'))
    with pytest.raises(DomainError):accept(stores,actors,pay,'CAPTURE',100,'duplicate')
    for i in range(3):g.create_payment(stores[0],actors['a'],f'new-{i}',PaymentCreate(order_ref=f'ORD-{i}',currency_code='EUR',amount_minor=1000))
    x=g.payment_list(stores[0],actors['a'],0,2,status='CREATED');assert len(x['items'])==2 and x['has_more']
    y=g.payment_list(stores[0],actors['a'],2,2,status='CREATED');assert len(y['items'])==1 and not y['has_more']
    assert g.payment_list(stores[0],actors['a'],0,2,order_ref='ORD-2')['items'][0]['order_ref']=='ORD-2'
    assert g.payment_list(stores[0],actors['b'],0,2)['items']==[]
    with connect(stores[0]) as db:
        events=db.execute("SELECT action,outcome,operation_id FROM audit_log WHERE payment_id=%s ORDER BY id",(pay['id'],)).fetchall()
        assert {e['action'] for e in events}=={'CREATE','AUTHORIZE','CAPTURE'}
        assert any(e['outcome']=='SUCCEEDED' and e['operation_id'] for e in events)
