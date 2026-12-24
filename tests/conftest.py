import os
from uuid import uuid4
import pytest
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from payflow.db import migrate,connect
from payflow.security import password_hash
@pytest.fixture
def stores():
    connections=[];schemas=[]
    for kind in ('gateway','provider'):
        base=os.environ.get('PAYFLOW_TEST_'+kind.upper()+'_DSN')
        if not base:pytest.fail("Set separate test PostgreSQL DSNs (PAYFLOW_TEST_GATEWAY_DSN and PAYFLOW_TEST_PROVIDER_DSN)")
        name="pf_test_"+uuid4().hex
        with psycopg.connect(base,autocommit=True) as db:db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))
        schemas.append((base,name));dsn=make_conninfo(base,options="-c search_path="+name)
        migrate(dsn,kind);connections.append(dsn)
    try:yield tuple(connections)
    finally:
        for base,name in schemas:
            with psycopg.connect(base,autocommit=True) as db:db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
@pytest.fixture
def actors(stores):
    g,_=stores;out={}
    with connect(g) as c:
        for name,role in [('a','merchant'),('b','merchant'),('finance','finance')]:
            mid=uuid4() if role=='merchant' else None
            if mid:c.execute("INSERT INTO merchant(id,code,name) VALUES(%s,%s,%s)",(mid,name,name))
            out[name]=c.execute("INSERT INTO actor(id,login,password_hash,role,merchant_id) VALUES(%s,%s,%s,%s,%s) RETURNING *",(uuid4(),name,password_hash("test-only-password"),role,mid)).fetchone()
    return out
