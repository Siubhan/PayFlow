"""Lease one task, do network I/O outside transaction, then finalize or retry."""
import time
from uuid import uuid4
from datetime import datetime,timezone
import httpx
from .db import connect
from .contracts import ProviderCommand,ProviderResult,ProviderPaymentView
from .security import canonical,signed_headers
from .gateway import apply_result,confirm_expiry
from .errors import DomainError
class Worker:
    def __init__(self,dsn,provider_url,provider_token,merchant_secret,gateway_url=None,provider_secret=None):
        self.dsn=dsn;self.provider_url=provider_url.rstrip('/');self.token=provider_token;self.merchant_secret=merchant_secret
        self.gateway_url=gateway_url.rstrip('/') if gateway_url else None;self.provider_secret=provider_secret
    @property
    def headers(self):return {"Authorization":"Bearer "+self.token}
    def claim(self,table,key):
        # Only internal constants reach SQL identifiers; all user input bound separately.
        assert (table,key) in [('provider_command','operation_id'),('merchant_event','id'),('provider_event','id')]
        done='done_at' if table=='provider_command' else 'delivered_at'
        lease=uuid4()
        with connect(self.dsn) as c:
            row=c.execute(f"""SELECT * FROM {table} WHERE {done} IS NULL AND available_at<=now()
                 AND (lease_until IS NULL OR lease_until<now())
                 ORDER BY available_at,{key} LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
            if not row:return None
            return c.execute(f"""UPDATE {table} SET attempts=attempts+1,lease_token=%s,lease_until=now()+interval '30 seconds'
                            WHERE {key}=%s RETURNING *""",(lease,row[key])).fetchone()
    def retry(self,table,key,row,reason=None):
        assert (table,key) in [('provider_command','operation_id'),('merchant_event','id'),('provider_event','id')]
        with connect(self.dsn) as c:
            if table=='provider_command':c.execute("UPDATE provider_command SET last_error=%s WHERE operation_id=%s AND lease_token=%s",(reason,row[key],row['lease_token']))
            c.execute(f"UPDATE {table} SET lease_token=NULL,lease_until=NULL,available_at=now()+%s*interval '1 second' WHERE {key}=%s AND lease_token=%s",
                      (min(60,2**min(row['attempts'],6)),row[key],row['lease_token']))
    def command_once(self):
        row=self.claim('provider_command','operation_id')
        if not row:return False
        oid=row['operation_id']
        try:
            with connect(self.dsn) as c:
                o=c.execute("""SELECT o.*,p.amount_minor payment_amount_minor,m.code merchant_code
                    FROM operation o JOIN payment p ON p.id=o.payment_id JOIN merchant m ON m.id=o.merchant_id WHERE o.id=%s""",(oid,)).fetchone()
                if o['state'] in ('SUCCEEDED','FAILED'):return True
            req=ProviderCommand(gateway_operation_id=oid,gateway_payment_id=o['payment_id'],merchant_code=o['merchant_code'],
                currency_code=o['currency_code'],payment_amount_minor=o['payment_amount_minor'],kind=o['kind'],amount_minor=o['amount_minor'],
                token=o['request_body'].get('token'),scenario=o['request_body'].get('scenario','ok'))
            with httpx.Client(timeout=5,trust_env=False) as client:
                result=None
                if row['attempts']>1:
                    resp=client.get(self.provider_url+'/internal/operations/'+str(oid),headers=self.headers)
                    if resp.status_code==200:result=ProviderResult.model_validate(resp.json())
                    elif resp.status_code!=404:resp.raise_for_status()
                if result is None:
                    resp=client.post(self.provider_url+'/internal/operations',headers=self.headers,json=req.model_dump(mode='json'))
                    resp.raise_for_status();result=ProviderResult.model_validate(resp.json())
                apply_result(self.dsn,result)
        except (httpx.HTTPError,ValueError,DomainError) as exc:
            # Network failure and malformed or conflicting result are not an explicit financial refusal.
            with connect(self.dsn) as c:
                c.execute("UPDATE operation SET state='PENDING' WHERE id=%s AND state='ACCEPTED'",(oid,))
            self.retry('provider_command','operation_id',row,type(exc).__name__)
        return True
    def deliver_once(self,kind):
        if kind=='merchant':
            table='merchant_event';url=self.provider_url+'/demo/merchant-events';secret=self.merchant_secret
        else:
            table='provider_event';url=self.gateway_url+'/internal/provider-events';secret=self.provider_secret
        row=self.claim(table,'id')
        if not row:return False
        try:
            body=canonical(row['body'])
            with httpx.Client(timeout=5,trust_env=False) as client:
                r=client.post(url,headers=signed_headers(secret,body),content=body);r.raise_for_status()
                # Replay simulation: send a second identical provider event, re-signed.
                if kind=='provider' and row.get('duplicate_delivery'):
                    r=client.post(url,headers=signed_headers(secret,body),content=body);r.raise_for_status()
            with connect(self.dsn) as c:
                c.execute(f"UPDATE {table} SET delivered_at=now(),lease_token=NULL,lease_until=NULL WHERE id=%s AND lease_token=%s",(row['id'],row['lease_token']))
        except (httpx.HTTPError,ValueError):self.retry(table,'id',row)
        return True
    def expiry_once(self):
        with connect(self.dsn) as c:
            row=c.execute("""SELECT p.id FROM payment p WHERE status='AUTHORIZED' AND authorization_expires_at<=now()
              AND NOT EXISTS (SELECT 1 FROM operation o WHERE o.payment_id=p.id AND o.state IN ('ACCEPTED','PENDING'))
              ORDER BY authorization_expires_at LIMIT 1""").fetchone()
        if not row:return False
        try:
            with httpx.Client(timeout=5,trust_env=False) as client:
                r=client.get(self.provider_url+'/internal/payments/'+str(row['id']),headers=self.headers);r.raise_for_status()
                return confirm_expiry(self.dsn,ProviderPaymentView.model_validate(r.json()))
        except (httpx.HTTPError,ValueError,DomainError):return False
