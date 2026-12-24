"""Synthetic accounts only. Repeatable; never reset an existing password."""
from uuid import uuid5,NAMESPACE_URL
from .db import connect
from .security import password_hash
USERS=("merchant-a","merchant-b","finance")
def stable(s):return uuid5(NAMESPACE_URL,"payflow-demo/"+s)
def seed(dsn,password):
    with connect(dsn) as c:
        for i in ("a","b"):
            c.execute("INSERT INTO merchant(id,code,name) VALUES(%s,%s,%s) ON CONFLICT(id) DO NOTHING",(stable("merchant-"+i),i,"Магазин "+i.upper()))
        for name in USERS:
            role="finance" if name=="finance" else "merchant"
            mid=None if role=="finance" else stable(name)
            if not c.execute("SELECT 1 FROM actor WHERE id=%s",(stable("actor-"+name),)).fetchone():
                c.execute("INSERT INTO actor(id,login,password_hash,role,merchant_id) VALUES(%s,%s,%s,%s,%s)",(stable("actor-"+name),name,password_hash(password),role,mid))
