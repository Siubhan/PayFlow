"""Reproducible, isolated PostgreSQL benchmark; no provider network I/O."""
import argparse,concurrent.futures,json,math,os,platform,statistics,time,threading
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from payflow.db import connect,migrate
from payflow.gateway import accept_command
from payflow.contracts import CommandCreate
def metrics(ms):
    ordered=sorted(ms)
    return dict(n=len(ms),p50_ms=round(statistics.median(ms),3),p95_ms=round(ordered[math.ceil(.95*len(ms))-1],3),max_ms=round(max(ms),3))
def run(base,out):
    schema="pf_bench_"+uuid4().hex;mid=uuid4();actor=uuid4()
    with psycopg.connect(base,autocommit=True) as db:db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    dsn=make_conninfo(base,options="-c search_path="+schema,application_name=schema)
    try:
        migrate(dsn,'gateway')
        with connect(dsn) as c:
            ver=c.execute('show server_version').fetchone()['server_version']
            c.execute("INSERT INTO merchant(id,code,name) VALUES(%s,'benchmark','Benchmark')",(mid,))
            c.execute("INSERT INTO actor(id,login,password_hash,role,merchant_id) VALUES(%s,'bench','not-a-login','merchant',%s)",(actor,mid))
            c.execute("""INSERT INTO payment(id,merchant_id,order_ref,currency_code,amount_minor,created_at)
             SELECT md5('bench-'||i)::uuid,%s,'B-'||i,'RUB',100000,now()-i*interval '1 second' FROM generate_series(1,100000) i""",(mid,))
            c.execute('ANALYZE payment')
        out.mkdir(parents=True,exist_ok=True)
        query="SELECT id,order_ref,amount_minor,status,created_at FROM payment WHERE merchant_id=%s AND status='CREATED' ORDER BY created_at DESC,id LIMIT 50"
        with connect(dsn) as c:
            c.execute(query,(mid,)).fetchall()
            plan=c.execute('EXPLAIN (ANALYZE, BUFFERS) '+query,(mid,)).fetchall()
            (out/'read-indexed.txt').write_text('\n'.join(r['QUERY PLAN'] for r in plan)+'\n')
            c.execute('DROP INDEX payment_merchant_date, payment_merchant_status_date')
            plan=c.execute('EXPLAIN (ANALYZE, BUFFERS) '+query,(mid,)).fetchall()
            (out/'read-no-list-indexes.txt').write_text('\n'.join(r['QUERY PLAN'] for r in plan)+'\n')
            c.rollback() # Restore both index definitions; no global DDL.
        def reads(_):
            ms=[]
            with connect(dsn) as c:
                for _ in range(10):
                    t=time.perf_counter();items=c.execute(query,(mid,)).fetchall()
                    assert len(items)==50
                    ms.append((time.perf_counter()-t)*1000)
            return ms
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
            read=metrics([v for group in pool.map(reads,range(20)) for v in group])
        with connect(dsn) as c:
            payments=c.execute("SELECT id FROM payment WHERE merchant_id=%s ORDER BY created_at DESC LIMIT 100",(mid,)).fetchall()
        def accept(n):
            t=time.perf_counter()
            accept_command(dsn,{"id":actor,"merchant_id":mid,"role":"merchant"},payments[n]['id'],"bench-"+str(n),
                          CommandCreate(kind="AUTHORIZE",amount_minor=100000,token="test_ok"))
            return (time.perf_counter()-t)*1000
        stop=threading.Event();samples=[]
        def sample():
            with psycopg.connect(base,autocommit=True) as db:
                while not stop.is_set():
                    active,locks=db.execute("SELECT count(*),count(*) FILTER(WHERE wait_event_type='Lock') FROM pg_stat_activity WHERE application_name=%s AND state='active'",(schema,)).fetchone()
                    samples.append((active,locks));stop.wait(.01)
        monitor=threading.Thread(target=sample);monitor.start()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:accepted=metrics(list(pool.map(accept,range(100))))
        finally:
            stop.set();monitor.join()
        waits=dict(samples=len(samples),active_observations=sum(x[0] for x in samples),lock_wait_observations=sum(x[1] for x in samples))
        with connect(dsn) as c:
            counts=dict(payments=c.execute("SELECT count(*) n FROM payment").fetchone()['n'],
              commands=c.execute("SELECT count(*) n FROM provider_command").fetchone()['n'],
              payment_discrepancies=c.execute("SELECT count(*) n FROM payment_discrepancy").fetchone()['n'],
              journal_discrepancies=c.execute("SELECT count(*) n FROM journal_discrepancy").fetchone()['n'])
        assert counts==dict(payments=100000,commands=100,payment_discrepancies=0,journal_discrepancies=0),counts
        results=dict(postgres=ver,platform=platform.platform(),logical_cpus=os.cpu_count(),clients=20,
           counts=counts,warm_read_roundtrip=read,accept_command_including_connection=accepted,accept_lock_samples=waits)
        (out/'results.json').write_text(json.dumps(results,indent=2)+'\n')
        print(json.dumps(results,indent=2))
    finally:
        with psycopg.connect(base,autocommit=True) as db:db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=Path('docs/performance'))
    args=parser.parse_args();run(os.environ['PAYFLOW_BENCHMARK_DSN'],args.out)
