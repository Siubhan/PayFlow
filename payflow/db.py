"""Transactional DB helpers and checksummed migrations."""
from pathlib import Path
import hashlib
import os
import psycopg
from psycopg.rows import dict_row
ROOT=Path(__file__).resolve().parents[1]
def connect(dsn):
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5)
def migrate(dsn,kind):
    if kind not in ("gateway","provider"):raise ValueError(kind)
    with connect(dsn) as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",("payflow-migrate:"+kind,))
        c.execute("CREATE TABLE IF NOT EXISTS schema_migration (name text PRIMARY KEY, digest text NOT NULL)")
        for p in sorted((ROOT/"db"/kind).glob("*.sql")):
            data=p.read_bytes();d=hashlib.sha256(data).hexdigest()
            row=c.execute("SELECT digest FROM schema_migration WHERE name=%s",(p.name,)).fetchone()
            if row:
                if row["digest"]!=d:raise RuntimeError("Migration checksum changed: "+p.name)
                continue
            c.execute(data.decode("utf8"))
            c.execute("INSERT INTO schema_migration VALUES(%s,%s)",(p.name,d))
def config_dsn(kind):
    return os.environ["PAYFLOW_"+kind.upper()+"_DSN"]
if __name__=="__main__":
    import sys
    for kind in sys.argv[1:] or ("gateway","provider"):migrate(config_dsn(kind),kind)
