import os,hashlib,hmac,json,time,re
from secrets import token_hex
from datetime import datetime
from uuid import UUID
def canonical(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()
def digest(data):
    return hashlib.sha256(canonical(data)).hexdigest()
def password_hash(password):
    salt=token_hex(16)
    return salt+":"+hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1).hex()
def password_ok(password,stored):
    try:
        if len(password)>256:return False
        salt,val=stored.split(":",1)
        return hmac.compare_digest(hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1).hex(),val)
    except (ValueError,TypeError):
        return False
def signature(secret,body,timestamp):
    return hmac.new(secret.encode(),str(timestamp).encode()+b"."+body,hashlib.sha256).hexdigest()
def signed_headers(secret,body):
    ts=str(int(time.time()))
    return {"Content-Type":"application/json","X-Event-Timestamp":ts,"X-Event-Signature":signature(secret,body,ts)}
def verify_event(secret,body,ts,provided,now=None):
    if not ts or not provided or len(ts)>12 or not ts.isascii() or not ts.isdecimal() or not re.fullmatch(r'[0-9a-f]{64}',provided):return False
    if abs(int(ts)-(time.time() if now is None else now))>300:return False
    return hmac.compare_digest(signature(secret,body,ts),provided)
def required_secret(name):
    value=os.environ[name]
    if len(value)<20:raise RuntimeError(name+" must be a long random secret")
    return value
