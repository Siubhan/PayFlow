"""Generate an explicit design-first OpenAPI contract from shared wire models."""
from pathlib import Path
import json
from payflow import contracts as c
ROOT=Path(__file__).resolve().parents[1]
def schema(model,schemas):
    ref=f"#/components/schemas/{model.__name__}"
    if model.__name__ not in schemas:
        body=model.model_json_schema(ref_template="#/components/schemas/{model}")
        schemas.update(body.pop("$defs",{}));schemas[model.__name__]=body
    return {"$ref":ref}
def build():
    schemas={}
    paths={}
    auth={"merchantBasic":[]}
    provider={"providerBearer":[]}
    event={"eventSignature":[]}
    merchant_event={"merchantEventSignature":[]}
    ident=lambda key,loc="path",typ="string",fmt="uuid",req=True:{"name":key,"in":loc,"required":req,"schema":{"type":typ,**({"format":fmt} if fmt else {})}}
    paging=[{"name":"offset","in":"query","schema":{"type":"integer","minimum":0,"default":0}},{"name":"limit","in":"query","schema":{"type":"integer","minimum":1,"maximum":200,"default":50}}]
    idem={"name":"Idempotency-Key","in":"header","required":True,"schema":{"type":"string","minLength":1,"maxLength":128}}
    timestamp={"name":"X-Event-Timestamp","in":"header","required":True,"schema":{"type":"string"}}
    def add(path,method,title,security,response,body=None,params=(),code="200",errors=("401","403","404","409","422"),csv=False):
        spec={"summary":title,"operationId":method+"_"+path.strip("/").replace("/","_").replace("{","").replace("}","").replace("-","_"),"security":[security] if security else [],"parameters":list(params),"responses":{code:{"description":"Confirmed or accepted result","content":{"text/csv":{"schema":{"type":"string"}}} if csv else {"application/json":{"schema":schema(response,schemas)}}}}}
        for e in errors:spec["responses"][e]={"description":{"401":"Authentication required","403":"Not permitted","404":"Not found","409":"Conflict or inconsistent state","422":"Validation error","503":"Temporarily unavailable"}[e]}
        if body:spec["requestBody"]={"required":True,"content":{"application/json":{"schema":schema(body,schemas)}}}
        paths.setdefault(path,{})[method]=spec
    add("/healthz","get","Health check",{},c.Ack,errors=())
    add("/api/me","get","Current actor",auth,c.MeView,errors=("401",))
    add("/api/payments","post","Create payment",auth,c.PaymentView,c.PaymentCreate,[idem],code="201")
    add("/api/payments","get","List merchant payments",auth,c.PaymentList,params=[*paging,ident("order_ref","query",fmt=None,req=False),ident("status","query",fmt=None,req=False)])
    add("/api/payments/{payment_id}","get","Read payment",auth,c.PaymentView,params=[ident("payment_id")])
    add("/api/payments/{payment_id}/operations","post","Accept payment operation",auth,c.OperationView,c.CommandCreate,[ident("payment_id"),idem],code="202")
    add("/api/payments/{payment_id}/operations","get","Operation history",auth,c.OperationList,params=[ident("payment_id"),*paging])
    add("/api/operations/{operation_id}","get","Read operation",auth,c.OperationView,params=[ident("operation_id")])
    add("/api/payments/{payment_id}/journal","get","Journal of confirmed payment operations",auth,c.JournalList,params=[ident("payment_id"),*paging])
    add("/api/reconciliation","post","Import provider register and compare",auth,c.BatchView,c.ReconciliationImport,code="201")
    add("/api/reconciliation","get","List reconciliation batches",auth,c.BatchList,params=paging)
    add("/api/reconciliation/{batch_id}/results","get","List reconciliation differences",auth,c.ResultList,params=[ident("batch_id"),*paging])
    add("/api/reconciliation/{batch_id}/summary","get","Totals by merchant and currency",auth,c.ReconciliationSummary,params=[ident("batch_id")])
    add("/api/reconciliation/register","get","Download simulator register",auth,None,params=[ident("period_from","query",fmt="date-time"),ident("period_to","query",fmt="date-time")],csv=True)
    add("/api/reconciliation/results/{result_id}/resolutions","post","Record decision",auth,c.ResolutionView,c.ResolutionCreate,[ident("result_id")],code="201")
    add("/api/reconciliation/results/{result_id}/resolutions","get","Read resolution history",auth,c.ResolutionList,params=[ident("result_id"),*paging])
    add("/internal/provider-events","post","Receive signed provider notification",event,c.Ack,c.ProviderEvent,[timestamp])
    provider_paths={}
    gateway_paths=paths
    paths=provider_paths
    add("/healthz","get","Provider health",{},c.Ack,errors=())
    add("/internal/operations","post","Apply idempotent command",provider,c.ProviderResult,c.ProviderCommand,errors=("401","409","422","503"))
    add("/internal/operations/{gateway_operation_id}","get","Query operation",provider,c.ProviderResult,params=[ident("gateway_operation_id")])
    add("/internal/payments/{payment_id}","get","Query confirmed provider state",provider,c.ProviderPaymentView,params=[ident("payment_id")])
    add("/internal/register","get","Generate reconciliation CSV",provider,None,params=[ident("period_from","query",fmt="date-time"),ident("period_to","query",fmt="date-time")],csv=True)
    add("/demo/merchant-events","post","Receive signed merchant notification (simulator)",merchant_event,c.Ack,c.MerchantEvent,[timestamp])
    schemes={"merchantBasic":{"type":"http","scheme":"basic"},"providerBearer":{"type":"http","scheme":"bearer"},"eventSignature":{"type":"apiKey","in":"header","name":"X-Event-Signature"},"merchantEventSignature":{"type":"apiKey","in":"header","name":"X-Event-Signature"}}
    def doc(title,paths):return {"openapi":"3.1.0","info":{"title":title,"version":"0.1.0"},"paths":paths,"components":{"schemas":schemas,"securitySchemes":schemes}}
    return doc("PayFlow gateway",gateway_paths),doc("PayFlow provider simulator",provider_paths)
if __name__=="__main__":
    for name,value in zip(("gateway","provider"),build()):
        (ROOT/"docs/api"/f"{name}.openapi.json").write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n")
