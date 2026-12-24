import os,sys
import uvicorn
from .db import migrate,config_dsn
from .seed import seed
from .security import required_secret
def main():
    kind=sys.argv[1]
    dsn=config_dsn(kind);migrate(dsn,kind)
    if kind=='gateway':seed(dsn,required_secret('PAYFLOW_DEMO_PASSWORD'))
    uvicorn.run('payflow.app:app_'+kind,factory=True,
        host=os.environ.get('PAYFLOW_BIND','127.0.0.1'),port=int(os.environ.get('PAYFLOW_PORT','8804' if kind=='gateway' else '8805')),access_log=False)
if __name__=='__main__':main()
