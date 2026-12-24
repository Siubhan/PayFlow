"""Create demo Compose environment without overwriting existing credentials."""
import os,secrets
from pathlib import Path
root=Path(__file__).resolve().parents[1]
p=root/'.env'
if not p.exists():
    values={k:secrets.token_hex(24) for k in ('PAYFLOW_GATEWAY_DB_PASSWORD','PAYFLOW_PROVIDER_DB_PASSWORD','PAYFLOW_PROVIDER_TOKEN','PAYFLOW_PROVIDER_SECRET','PAYFLOW_MERCHANT_SECRET','PAYFLOW_DEMO_PASSWORD')}
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:
        for k,v in values.items():f.write(f'{k}={v}\n')
    print("Created .env. Local demo password is PAYFLOW_DEMO_PASSWORD.")
else:print("Existing .env preserved.")
