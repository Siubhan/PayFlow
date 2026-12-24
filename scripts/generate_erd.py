"""Generate readable ERD source and SVG previews using Graphviz."""
from pathlib import Path
import subprocess
from html import escape

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'docs/erd'
# Node rows list key constraints and central columns. Full columns in migration.
GATEWAY={
 'currency':'PK code|minor_unit',
 'merchant':'PK id|UQ code|name, active',
 'actor':'PK id|UQ login|password_hash, role|FK merchant_id (nullable)',
 'payment':'PK id|FK merchant_id, currency_code|UQ merchant_id + order_ref|amount, authorized, captured|refunded, pending_refund|status, version, timestamps',
 'creation_request':'PK merchant_id + idempotency_key|FK payment_id + merchant + currency|request_digest',
 'operation':'PK id|FK payment_id + merchant + currency|UQ merchant + kind + key|kind, state, amount|request_digest, request_body|UQ provider_operation_id|provider timestamps, failure_code',
 'provider_command':'PK/FK operation_id|attempts, available_at|lease_token, lease_until|done_at, last_error',
 'provider_inbox':'PK event_id|FK operation_id (nullable)|digest, body, result|received_at, processed_at',
 'merchant_event':'PK id|FK payment_id, operation_id|UQ payment_id + version|body, attempts, lease, delivered_at',
 'journal_entry':'PK id|UQ FK op + merchant + currency|occurred_at, created_at',
 'journal_posting':'PK entry_id + account|FK entry_id|side, amount_minor',
 'audit_log':'PK id|FK actor_id, payment_id, operation_id|action, outcome, created_at',
 'reconciliation_batch':'PK id|FK imported_by|period_from, period_to, digest|UQ period + digest',
 'reconciliation_row':'PK batch_id + provider_operation_id|FK batch_id, currency_code|merchant_code, kind, amount, occurred_at',
 'reconciliation_result':'PK id|FK batch_id, operation_id|UQ batch + provider_operation_id|result, difference, created_at',
 'reconciliation_resolution':'PK id|FK result_id, actor_id|decision, comment, created_at'
}
E=[
 ('merchant','actor','1 : 0..*'),('merchant','payment','1 : 0..*'),('currency','payment','1 : 0..*'),
 ('merchant','creation_request','1 : 0..*'),('payment','creation_request','1 : 0..*'),
 ('payment','operation','1 : 0..*'),('operation','provider_command','1 : 0..1'),
 ('operation','provider_inbox','0..1 : 0..*'),('payment','merchant_event','1 : 0..*'),
 ('operation','merchant_event','0..1 : 0..*'),('operation','journal_entry','1 : 0..1'),
 ('journal_entry','journal_posting','1 : 2'),('actor','audit_log','0..1 : 0..*'),
 ('payment','audit_log','0..1 : 0..*'),('operation','audit_log','0..1 : 0..*'),
 ('actor','reconciliation_batch','1 : 0..*'),('reconciliation_batch','reconciliation_row','1 : 0..*'),
 ('currency','reconciliation_row','1 : 0..*'),('reconciliation_batch','reconciliation_result','1 : 0..*'),
 ('operation','reconciliation_result','0..1 : 0..*'),('reconciliation_result','reconciliation_resolution','1 : 0..*'),
 ('actor','reconciliation_resolution','1 : 0..*')
]
PROVIDER={'provider_payment':'PK gateway_payment_id|merchant_code, currency_code|amount, authorized, captured, refunded|status, expires_at',
 'provider_operation':'PK id|UQ gateway_operation_id|FK gateway_payment_id|request_digest, kind, amount|state, result, occurred_at',
 'provider_event':'PK id|UQ FK provider_operation_id|body, attempts, available_at|lease_token, lease_until, delivered_at|duplicate_delivery',
 'merchant_demo_event':'PK event_id|digest, body, received_at'}
PE=[('provider_payment','provider_operation','1 : 0..*'),('provider_operation','provider_event','1 : 0..1')]
def make(name,title,all_nodes,nodes,edges):
    out=['digraph ERD {','graph [rankdir=LR,bgcolor="#f7f9fc",pad=.25,nodesep=.35,ranksep=.9,labelloc=t,fontname="DejaVu Sans",fontsize=20,label="'+title+'"];',
         'node [shape=plain,fontname="DejaVu Sans"];','edge [color="#5c748a",fontname="DejaVu Sans",fontsize=9,arrowsize=.7];']
    for n in nodes:
        attrs=all_nodes[n].split('|')
        rows=''.join(f'<TR><TD ALIGN="LEFT" BGCOLOR="#ffffff">{escape(a)}</TD></TR>' for a in attrs)
        out.append(f'{n} [label=<<TABLE BORDER="1" CELLBORDER="0" CELLSPACING="0" CELLPADDING="7" COLOR="#92a9c2"><TR><TD BGCOLOR="#dcecfb"><B>{n}</B></TD></TR>{rows}</TABLE>>];')
    for a,b,label in edges:
        if a in nodes and b in nodes:out.append(f'{a} -> {b} [label="{label}"];')
    out.append('}')
    p=OUT/(name+'.dot');p.write_text('\n'.join(out)+'\n')
    subprocess.run(['dot','-Tsvg',str(p),'-o',str(OUT/(name+'.svg'))],check=True)
if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    make('gateway-payments','PayFlow · Платежи и доставка',GATEWAY,list(GATEWAY)[:12],E)
    make('gateway-reconciliation','PayFlow · Финансовая сверка',GATEWAY,['currency','merchant','actor','payment','operation','journal_entry','journal_posting','reconciliation_batch','reconciliation_row','reconciliation_result','reconciliation_resolution'],E)
    make('provider','Симулятор · Независимая БД',PROVIDER,list(PROVIDER),PE)
