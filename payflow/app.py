"""Loopback demo apps: gateway and independent provider."""
import os,logging,threading,hmac
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID
from datetime import datetime
import httpx
import psycopg
from fastapi import FastAPI,Depends,Request,Header,Query
from fastapi.security import HTTPBasic,HTTPBasicCredentials
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse,PlainTextResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime,ValidationError
from starlette.concurrency import run_in_threadpool
from . import contracts as c,gateway as g,provider as p,reconciliation as r
from .db import config_dsn,connect
from .errors import DomainError
from .security import required_secret,verify_event
from .worker import Worker
LOG=logging.getLogger(__name__)
MAX_BODY=512*1024
WEB=Path(__file__).resolve().parent/'web'
basic=HTTPBasic(auto_error=False)
Offset=Annotated[int,Query(ge=0)]
Limit=Annotated[int,Query(ge=1,le=200)]
Key=Annotated[str,Header(alias="Idempotency-Key",min_length=1,max_length=128)]

class Protection:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        headers=dict(scope['headers'])
        async def secured(message):
            if message['type']=='http.response.start':
                message['headers']=list(message.get('headers',[]))+[(b'x-content-type-options',b'nosniff'),(b'referrer-policy',b'no-referrer'),(b'cache-control',b'no-store'),(b'content-security-policy',b"default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")]
            await send(message)
        async def reject(status,detail):
            await JSONResponse({"detail":detail},status_code=status)(scope,receive,secured)
        origin=headers.get(b'origin')
        if origin and origin!=scope['scheme'].encode()+b'://'+headers.get(b'host',b''):
            return await reject(403,'origin_not_allowed')
        if scope['method'] in ('POST','PUT','PATCH','DELETE'):
            try:
                if int(headers.get(b'content-length',b'0'))>MAX_BODY:return await reject(413,'request_too_large')
            except ValueError:return await reject(400,'invalid_content_length')
            body=bytearray()
            while True:
                message=await receive()
                if message['type']=='http.disconnect':return
                body.extend(message.get('body',b''))
                if len(body)>MAX_BODY:return await reject(413,'request_too_large')
                if not message.get('more_body'):break
            sent=False
            async def wrapped():
                nonlocal sent
                if sent:return await receive()
                sent=True;return {"type":"http.request","body":bytes(body),"more_body":False}
            return await self.app(scope,wrapped,secured)
        return await self.app(scope,receive,secured)
def standard_app(title,worker,kind,run_worker):
    @asynccontextmanager
    async def lifespan(app):
        stop=threading.Event()
        def loop():
            while not stop.is_set():
                try:
                    if kind=='gateway':
                        worked=worker.command_once();worked=worker.deliver_once('merchant') or worked;worked=worker.expiry_once() or worked
                    else:worked=worker.deliver_once('provider')
                except Exception as exc:
                    LOG.warning("worker retry: %s",type(exc).__name__);worked=False
                stop.wait(.1 if worked else .5)
        thread=threading.Thread(target=loop,daemon=True)
        if run_worker:thread.start()
        yield
        stop.set()
        if run_worker:await run_in_threadpool(thread.join,20)
    app=FastAPI(title=title,version="0.1.0",docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.add_middleware(Protection)
    @app.exception_handler(DomainError)
    async def domain(_,e):
        return JSONResponse({"detail":e.reason},status_code=e.status)
    @app.exception_handler(RequestValidationError)
    async def validation(_,e):return JSONResponse({"detail":"invalid_request"},status_code=422)
    @app.exception_handler(psycopg.IntegrityError)
    async def integrity(_,e):return JSONResponse({"detail":"database_conflict"},status_code=409)
    return app
def model_view(model,row):
    return model(**{name:row[name] for name in model.model_fields})
def list_view(model,item_model,result):
    return model(items=[model_view(item_model,x) for x in result['items']],has_more=result['has_more'])
def app_gateway(dsn=None,provider_url=None,provider_token=None,provider_secret=None,merchant_secret=None,run_worker=True):
    dsn=dsn or config_dsn('gateway');provider_url=provider_url or os.environ['PAYFLOW_PROVIDER_URL']
    provider_token=provider_token or required_secret('PAYFLOW_PROVIDER_TOKEN')
    provider_secret=provider_secret or required_secret('PAYFLOW_PROVIDER_SECRET')
    merchant_secret=merchant_secret or required_secret('PAYFLOW_MERCHANT_SECRET')
    worker=Worker(dsn,provider_url,provider_token,merchant_secret)
    app=standard_app('PayFlow gateway',worker,'gateway',run_worker);app.state.worker=worker
    def actor(credentials: Annotated[HTTPBasicCredentials|None,Depends(basic)]):
        if not credentials:raise DomainError(401,'credentials_required')
        return g.get_actor(dsn,credentials.username,credentials.password)
    Actor=Annotated[dict,Depends(actor)]
    @app.get('/healthz',response_model=c.Ack)
    def health():
        with connect(dsn) as db:db.execute("SELECT 1")
        return {"ok":True}
    @app.get('/api/me',response_model=c.MeView)
    def me(a:Actor):return model_view(c.MeView,a)
    @app.post('/api/payments',response_model=c.PaymentView,status_code=201)
    def create(data:c.PaymentCreate,key:Key,a:Actor):return model_view(c.PaymentView,g.create_payment(dsn,a,key,data))
    @app.get('/api/payments',response_model=c.PaymentList)
    def payments(a:Actor,offset:Offset=0,limit:Limit=50,order_ref:str|None=None,status:str|None=None):
        return list_view(c.PaymentList,c.PaymentView,g.payment_list(dsn,a,offset,limit,order_ref,status))
    @app.get('/api/payments/{payment_id}',response_model=c.PaymentView)
    def payment(payment_id:UUID,a:Actor):return model_view(c.PaymentView,g.payment_detail(dsn,a,payment_id))
    @app.post('/api/payments/{payment_id}/operations',response_model=c.OperationView,status_code=202)
    def command(payment_id:UUID,data:c.CommandCreate,key:Key,a:Actor):
        return model_view(c.OperationView,g.accept_command(dsn,a,payment_id,key,data))
    @app.get('/api/payments/{payment_id}/operations',response_model=c.OperationList)
    def operations(payment_id:UUID,a:Actor,offset:Offset=0,limit:Limit=50):
        return list_view(c.OperationList,c.OperationView,g.operation_list(dsn,a,payment_id,offset,limit))
    @app.get('/api/operations/{operation_id}',response_model=c.OperationView)
    def operation(operation_id:UUID,a:Actor):return model_view(c.OperationView,g.operation_detail(dsn,a,operation_id))
    @app.get('/api/payments/{payment_id}/journal',response_model=c.JournalList)
    def journal(payment_id:UUID,a:Actor,offset:Offset=0,limit:Limit=50):
        return c.JournalList.model_validate(g.journal_list(dsn,a,payment_id,offset,limit))
    @app.post('/api/reconciliation',response_model=c.BatchView,status_code=201)
    def import_batch(data:c.ReconciliationImport,a:Actor):return model_view(c.BatchView,r.import_batch(dsn,a,data))
    @app.get('/api/reconciliation',response_model=c.BatchList)
    def batches(a:Actor,offset:Offset=0,limit:Limit=50):return list_view(c.BatchList,c.BatchView,r.batches(dsn,a,offset,limit))
    @app.get('/api/reconciliation/register',response_class=PlainTextResponse)
    def register(a:Actor,period_from:AwareDatetime,period_to:AwareDatetime):
        g.require(a,'finance');r.period_ok(period_from,period_to)
        try:
            resp=httpx.get(provider_url.rstrip('/')+'/internal/register',params={'period_from':period_from.isoformat(),'period_to':period_to.isoformat()},headers={'Authorization':'Bearer '+provider_token},timeout=5,trust_env=False)
            if resp.status_code==422:raise DomainError(422,'provider_register_limit')
            resp.raise_for_status()
        except httpx.HTTPError:raise DomainError(503,'provider_unavailable') from None
        return PlainTextResponse(resp.text,media_type='text/csv')
    @app.get('/api/reconciliation/{batch_id}/results',response_model=c.ResultList)
    def results(batch_id:UUID,a:Actor,offset:Offset=0,limit:Limit=50):return list_view(c.ResultList,c.ResultView,r.results(dsn,a,batch_id,offset,limit))
    @app.get('/api/reconciliation/{batch_id}/summary',response_model=c.ReconciliationSummary)
    def summary(batch_id:UUID,a:Actor):return c.ReconciliationSummary.model_validate(r.summary(dsn,a,batch_id))
    @app.post('/api/reconciliation/results/{result_id}/resolutions',status_code=201,response_model=c.ResolutionView)
    def resolve(result_id:UUID,data:c.ResolutionCreate,a:Actor):return model_view(c.ResolutionView,r.resolve(dsn,a,result_id,data))
    @app.get('/api/reconciliation/results/{result_id}/resolutions',response_model=c.ResolutionList)
    def resolutions(result_id:UUID,a:Actor,offset:Offset=0,limit:Limit=50):
        return list_view(c.ResolutionList,c.ResolutionView,r.resolution_list(dsn,a,result_id,offset,limit))
    @app.post('/internal/provider-events',response_model=c.Ack)
    async def provider_event(request:Request):
        body=await request.body()
        if not verify_event(provider_secret,body,request.headers.get('X-Event-Timestamp'),request.headers.get('X-Event-Signature')):raise DomainError(401,'invalid_signature')
        try:event=c.ProviderEvent.model_validate_json(body)
        except ValidationError:raise DomainError(422,'invalid_event') from None
        await run_in_threadpool(g.receive_event,dsn,event)
        return {'ok':True}
    if WEB.exists():
        app.mount('/static',StaticFiles(directory=WEB),name='static')
        @app.get('/',include_in_schema=False)
        def root():return FileResponse(WEB/'index.html')
    return app
def app_provider(dsn=None,gateway_url=None,provider_token=None,provider_secret=None,merchant_secret=None,run_worker=True):
    dsn=dsn or config_dsn('provider');gateway_url=gateway_url or os.environ['PAYFLOW_GATEWAY_URL']
    provider_token=provider_token or required_secret('PAYFLOW_PROVIDER_TOKEN')
    provider_secret=provider_secret or required_secret('PAYFLOW_PROVIDER_SECRET')
    merchant_secret=merchant_secret or required_secret('PAYFLOW_MERCHANT_SECRET')
    worker=Worker(dsn,'http://127.0.0.1',provider_token,merchant_secret,gateway_url,provider_secret)
    app=standard_app('PayFlow provider simulator',worker,'provider',run_worker);app.state.worker=worker
    def authorized(authorization:Annotated[str|None,Header()]=None):
        if not hmac.compare_digest((authorization or '').encode(),('Bearer '+provider_token).encode()):raise DomainError(401,'invalid_provider_token')
    Auth=Annotated[None,Depends(authorized)]
    @app.get('/healthz',response_model=c.Ack)
    def health():
        with connect(dsn) as db:db.execute("SELECT 1")
        return {"ok":True}
    @app.post('/internal/operations',response_model=c.ProviderResult)
    def execute_command(data:c.ProviderCommand,_:Auth):
        result,new=p.apply_command(dsn,data)
        if data.scenario=='lost_response' and new:raise DomainError(503,'simulated_response_loss')
        return result
    @app.get('/internal/operations/{gateway_operation_id}',response_model=c.ProviderResult)
    def operation(gateway_operation_id:UUID,_:Auth):return p.query_operation(dsn,gateway_operation_id)
    @app.get('/internal/payments/{payment_id}',response_model=c.ProviderPaymentView)
    def payment(payment_id:UUID,_:Auth):return p.query_payment(dsn,payment_id)
    @app.get('/internal/register',response_class=PlainTextResponse)
    def register(period_from:AwareDatetime,period_to:AwareDatetime,_:Auth):
        return PlainTextResponse(r.provider_csv(dsn,period_from,period_to),media_type='text/csv')
    @app.post('/demo/merchant-events',response_model=c.Ack)
    async def merchant_event(request:Request):
        body=await request.body()
        if not verify_event(merchant_secret,body,request.headers.get('X-Event-Timestamp'),request.headers.get('X-Event-Signature')):raise DomainError(401,'invalid_signature')
        try:event=c.MerchantEvent.model_validate_json(body)
        except ValidationError:raise DomainError(422,'invalid_event') from None
        await run_in_threadpool(p.receive_merchant_event,dsn,event)
        return {'ok':True}
    return app
