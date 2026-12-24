"""Start two dedicated PostgreSQL clusters and two local apps; never touch system services."""
import argparse,os,json,secrets,socket,subprocess,sys,tempfile,time,signal
from pathlib import Path
from urllib.parse import quote
import psycopg
from psycopg import sql
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from payflow.db import migrate
from payflow.seed import seed,USERS
def port_free(port):
    with socket.socket() as s:
        try:s.bind(('127.0.0.1',port));return True
        except OSError:return False
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--pg-bin',required=True,type=Path)
    parser.add_argument('--gateway-db-port',type=int,default=55481)
    parser.add_argument('--provider-db-port',type=int,default=55482)
    parser.add_argument('--gateway-port',type=int,default=8804)
    parser.add_argument('--provider-port',type=int,default=8805)
    parser.add_argument('--data-dir',type=Path,help="Separate PayFlow local root")
    a=parser.parse_args()
    base=a.data_dir or (Path(os.environ['LOCALAPPDATA']) if os.name=='nt' else Path.home()/'.local/share')/'PayFlow'
    base=base.resolve();base.mkdir(parents=True,exist_ok=True)
    config=base/'secrets.json'
    keys=['gateway_db','provider_db','provider_token','provider_secret','merchant_secret','demo_password']
    if config.exists():cfg=json.loads(config.read_text(encoding='utf8'))
    else:
        cfg={k:secrets.token_hex(24) for k in keys}
        fd=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w',encoding='utf8') as f:json.dump(cfg,f,indent=2)
    if not all(isinstance(cfg.get(k),str) and len(cfg[k])>=20 for k in keys):raise SystemExit('Некорректный локальный конфиг.')
    ext='.exe' if os.name=='nt' else ''
    init=a.pg_bin/('initdb'+ext);ctl=a.pg_bin/('pg_ctl'+ext)
    if not init.is_file() or not ctl.is_file():raise SystemExit('Не найдены initdb и pg_ctl.')
    if len({a.gateway_db_port,a.provider_db_port,a.gateway_port,a.provider_port})!=4:raise SystemExit('Порты должны различаться.')
    if not port_free(a.gateway_port) or not port_free(a.provider_port):raise SystemExit('HTTP-порт занят; остановите прежний PayFlow.')
    started=[];apps=[];urls={}
    def interrupted(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGINT,interrupted)
    signal.signal(signal.SIGTERM,interrupted)
    try:
        for kind,port in [('gateway',a.gateway_db_port),('provider',a.provider_db_port)]:
            data=base/('pg-'+kind);marker=base/('owner-'+kind)
            if data.exists() and any(data.iterdir()) and not marker.exists():raise SystemExit('Неизвестный каталог БД: '+str(data))
            if not (data/'PG_VERSION').exists():
                if data.exists() and any(data.iterdir()):raise SystemExit('Незавершённый initdb: '+str(data))
                if not port_free(port):raise SystemExit('Порт БД занят: '+str(port))
                fd,pw=tempfile.mkstemp(dir=base,text=True)
                try:
                    with os.fdopen(fd,'w',encoding='utf8') as f:f.write(cfg[kind+'_db']+'\n')
                    subprocess.run([str(init),'-D',str(data),'-U','payflow','--auth=scram-sha-256','--encoding=UTF8','--locale=C','--pwfile='+pw],check=True)
                    marker.write_text('PayFlow '+kind+' cluster v1',encoding='utf8')
                finally:Path(pw).unlink(missing_ok=True)
            if not marker.exists():raise SystemExit('Нет метки PayFlow: '+str(data))
            status=subprocess.run([str(ctl),'status','-D',str(data)],capture_output=True).returncode
            if status==3:
                if not port_free(port):raise SystemExit('Порт отдельной БД занят: '+str(port))
                opts=f'-h 127.0.0.1 -p {port}'+(" -k ''" if os.name!='nt' else '')
                subprocess.run([str(ctl),'start','-D',str(data),'-l',str(base/(kind+'.log')),'-o',opts,'-w'],check=True);started.append(data)
            elif status!=0:raise SystemExit('Неожиданный статус PostgreSQL: '+kind)
            root=f"postgresql://payflow:{quote(cfg[kind+'_db'],safe='')}@127.0.0.1:{port}/"
            with psycopg.connect(root+'postgres',autocommit=True) as db:
                if Path(db.execute('SHOW data_directory').fetchone()[0]).resolve()!=data.resolve():raise SystemExit('На порту обнаружен другой кластер.')
                if not db.execute('SELECT 1 FROM pg_database WHERE datname=%s',(kind,)).fetchone():db.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(kind)))
            urls[kind]=root+kind;migrate(urls[kind],kind)
        seed(urls['gateway'],cfg['demo_password'])
        env={**os.environ,'PAYFLOW_GATEWAY_DSN':urls['gateway'],'PAYFLOW_PROVIDER_DSN':urls['provider'],
             'PAYFLOW_PROVIDER_URL':f'http://127.0.0.1:{a.provider_port}','PAYFLOW_GATEWAY_URL':f'http://127.0.0.1:{a.gateway_port}',
             'PAYFLOW_PROVIDER_TOKEN':cfg['provider_token'],'PAYFLOW_PROVIDER_SECRET':cfg['provider_secret'],
             'PAYFLOW_MERCHANT_SECRET':cfg['merchant_secret'],'PAYFLOW_DEMO_PASSWORD':cfg['demo_password'],'PAYFLOW_BIND':'127.0.0.1'}
        for kind,port in [('provider',a.provider_port),('gateway',a.gateway_port)]:
            apps.append(subprocess.Popen([sys.executable,'-m','payflow.start',kind],cwd=ROOT,env={**env,'PAYFLOW_PORT':str(port)}))
        print(f'PayFlow: http://127.0.0.1:{a.gateway_port}\nУчётные записи: '+', '.join(USERS)+'\nЛокальный демо-пароль: '+cfg['demo_password']+'\nОстановка: Ctrl+C. Службы PostgreSQL системы не изменяются.',flush=True)
        while all(p.poll() is None for p in apps):time.sleep(.5)
        raise SystemExit('Один из процессов завершился.')
    except KeyboardInterrupt:pass
    finally:
        for app in apps:
            if app.poll() is None:app.terminate()
        for app in apps:
            try:app.wait(timeout=15)
            except subprocess.TimeoutExpired:app.kill();app.wait()
        for data in reversed(started):subprocess.run([str(ctl),'stop','-D',str(data),'-m','fast','-w'],check=False)
if __name__=='__main__':main()
