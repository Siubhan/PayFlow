from fastapi.testclient import TestClient
from payflow.app import app_gateway,app_provider
from payflow.contracts import ProviderCommand
from payflow import gateway as g,provider as p
from payflow.security import canonical,signed_headers
from uuid import uuid4
import json
TOKEN='token-for-testing-only-123'
PSECRET='provider-signature-secret-123'
MSECRET='merchant-signature-secret-123'
def gateway_client(stores):
    return TestClient(app_gateway(stores[0],'http://127.0.0.1:8805',TOKEN,PSECRET,MSECRET,False))
def provider_client(stores):
    return TestClient(app_provider(stores[1],'http://127.0.0.1:8804',TOKEN,PSECRET,MSECRET,False))
def test_http_roles_and_limits(stores,actors):
    with gateway_client(stores) as client:
        assert client.get('/healthz').json()=={'ok':True}
        assert client.get('/api/me').status_code==401
        auth=('a','test-only-password')
        assert client.get('/api/me',auth=auth).json()['role']=='merchant'
        body={'order_ref':'ORD','amount_minor':100000,'currency_code':'RUB'}
        req=client.post('/api/payments',headers={'Idempotency-Key':'new'},json=body,auth=auth)
        assert req.status_code==201,req.text
        pid=req.json()['id']
        assert client.get('/api/payments/'+pid,auth=('b','test-only-password')).status_code==404
        assert client.post('/api/payments',auth=auth,headers={'Idempotency-Key':'float'},json={**body,'amount_minor':0.5}).status_code==422
        assert client.post('/api/payments',auth=auth,headers={'Idempotency-Key':'origin','Origin':'https://foreign.example'},json=body).status_code==403
        assert client.post('/api/payments',auth=auth,content=b'a'*(513*1024)).status_code==413
        assert client.post('/api/payments/'+pid+'/operations',auth=('finance','test-only-password'),headers={'Idempotency-Key':'bad'},json={'kind':'AUTHORIZE','amount_minor':100000,'token':'test_ok'}).status_code==403
        op=client.post('/api/payments/'+pid+'/operations',auth=auth,headers={'Idempotency-Key':'auth'},json={'kind':'AUTHORIZE','amount_minor':100000,'token':'test_ok'})
        assert op.status_code==202,op.text
        assert op.json()['state']=='ACCEPTED'
        assert client.get('/api/operations/'+op.json()['id'],auth=auth).json()['state']=='ACCEPTED'
        assert client.get('/api/payments/'+pid+'/journal',auth=auth).json()['items']==[]
def test_http_provider_lost_response_and_webhook(stores,actors):
    with gateway_client(stores) as gw,provider_client(stores) as pr:
        auth=('a','test-only-password');headers={'Idempotency-Key':'create'}
        pay=gw.post('/api/payments',headers=headers,json={'order_ref':'ORD','amount_minor':100000,'currency_code':'RUB'},auth=auth).json()
        op=gw.post('/api/payments/'+pay['id']+'/operations',headers={'Idempotency-Key':'auth'},json={'kind':'AUTHORIZE','amount_minor':100000,'token':'test_ok'},auth=auth).json()
        data={'gateway_operation_id':op['id'],'gateway_payment_id':pay['id'],'merchant_code':'a','currency_code':'RUB','payment_amount_minor':100000,'kind':'AUTHORIZE','amount_minor':100000,'token':'test_ok','scenario':'lost_response'}
        assert pr.post('/internal/operations',json=data).status_code==401
        h={'Authorization':'Bearer '+TOKEN}
        assert pr.post('/internal/operations',json=data,headers=h).status_code==503
        resp=pr.get('/internal/operations/'+op['id'],headers=h)
        assert resp.status_code==200
        assert pr.post('/internal/operations',json=data,headers=h).json()==resp.json()
        body=canonical({'event_id':str(uuid4()),'result':resp.json()})
        assert gw.post('/internal/provider-events',content=body).status_code==401
        signature=signed_headers(PSECRET,body)
        assert gw.post('/internal/provider-events',content=body,headers=signature).status_code==200
        assert gw.post('/internal/provider-events',content=body,headers=signature).status_code==200
        assert gw.get('/api/payments/'+pay['id'],auth=auth).json()['status']=='AUTHORIZED'
        assert gw.post('/internal/provider-events',content=body+b' ',headers=signature).status_code==401
def test_contract_paths(stores):
    for name,client in [('gateway',gateway_client(stores)),('provider',provider_client(stores))]:
        spec=json.load(open('docs/api/'+name+'.openapi.json'))
        expected={(p,m.upper()) for p,methods in spec['paths'].items() for m in methods}
        runtime={(x.path,m) for x in client.app.routes if getattr(x,'include_in_schema',False) for m in x.methods}
        assert expected==runtime
def test_worker_recovers_after_restart_from_provider_status(stores,actors,monkeypatch):
    from urllib.parse import urlsplit
    from payflow.worker import Worker
    from payflow.db import connect
    from payflow.contracts import PaymentCreate,CommandCreate
    import httpx
    pay=g.create_payment(stores[0],actors['a'],'c',PaymentCreate(order_ref='lost',amount_minor=1000,currency_code='RUB'))
    op=g.accept_command(stores[0],actors['a'],pay['id'],'a',CommandCreate(kind='AUTHORIZE',amount_minor=1000,token='test_ok',scenario='lost_response'))
    with provider_client(stores) as client:
        class Bridge:
            def __init__(self,**kwargs):pass
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def post(self,url,**kwargs):return client.post(urlsplit(url).path,**kwargs)
            def get(self,url,**kwargs):return client.get(urlsplit(url).path,**kwargs)
        monkeypatch.setattr(httpx,'Client',Bridge)
        worker=Worker(stores[0],'http://simulator',TOKEN,MSECRET)
        assert worker.command_once()
        p_result=p.query_operation(stores[1],op['id']);assert p_result.state=='SUCCEEDED'
        assert g.operation_detail(stores[0],actors['a'],op['id'])['state']=='PENDING'
        with connect(stores[0]) as db:db.execute("UPDATE provider_command SET available_at=now() WHERE operation_id=%s",(op['id'],))
        # Replacement worker reads persisted queue; no callback was delivered.
        assert Worker(stores[0],'http://simulator',TOKEN,MSECRET).command_once()
        assert g.operation_detail(stores[0],actors['a'],op['id'])['state']=='SUCCEEDED'
        with connect(stores[1]) as db:assert db.execute("SELECT count(*) n FROM provider_operation").fetchone()['n']==1
        with connect(stores[0]) as db:assert db.execute("SELECT attempts,done_at FROM provider_command").fetchone()['attempts']==2

def test_outbox_receiver_replay(stores,actors):
    from payflow.contracts import MerchantEvent
    from payflow.db import connect
    from payflow.security import canonical,signed_headers
    event=MerchantEvent(event_id=uuid4(),payment_id=uuid4(),payment_version=1,merchant_code='a',
       status='AUTHORIZED',operation_id=uuid4(),operation_state='SUCCEEDED',captured_minor=0,refunded_minor=0,currency_code='RUB')
    data=canonical(event.model_dump(mode='json'))
    with provider_client(stores) as client:
        assert client.post('/demo/merchant-events',content=data,headers=signed_headers(PSECRET,data)).status_code==401
        assert client.post('/demo/merchant-events',content=data,headers=signed_headers(MSECRET,data)).status_code==200
        assert client.post('/demo/merchant-events',content=data,headers=signed_headers(MSECRET,data)).status_code==200
        altered=canonical(event.model_copy(update={'payment_version':2}).model_dump(mode='json'))
        assert client.post('/demo/merchant-events',content=altered,headers=signed_headers(MSECRET,altered)).status_code==409
    with connect(stores[1]) as db:assert db.execute("SELECT count(*) n FROM merchant_demo_event").fetchone()['n']==1
import pytest
@pytest.mark.parametrize('bad',[0,-1,'100',True,0.5,10**12+1])
def test_money_rejects_non_minor_units(bad):
    from payflow.contracts import PaymentCreate
    from pydantic import ValidationError
    with pytest.raises(ValidationError):PaymentCreate(order_ref='A',currency_code='RUB',amount_minor=bad)
