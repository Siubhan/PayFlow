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
