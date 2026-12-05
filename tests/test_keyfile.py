import os as _os, tempfile as _tf; _os.environ.setdefault("ENGINE_DATA_DIR", _tf.mkdtemp())  # tests never write to the repo
"""The client reads its private key from K_PRIVATE_KEY_FILE (Oracle: /etc/kapp/kalshi-key.pem), K_PRIVATE_KEY
text still wins (Render), and the default path is used when neither is set.
Run:  python tests/test_keyfile.py"""
import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
import engine as kb  # noqa: E402

def pem():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return k, k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

for v in ("K_PRIVATE_KEY", "KALSHI_PRIVATE_KEY", "BOT_PRIVATE_KEY", "K_PRIVATE_KEY_FILE"):
    os.environ.pop(v, None)
d = tempfile.mkdtemp()
k1, p1 = pem(); f1 = os.path.join(d, "a.pem"); open(f1, "wb").write(p1)
k2, p2 = pem(); f2 = os.path.join(d, "b.pem"); open(f2, "wb").write(p2)
pub = lambda k: k.public_key().public_numbers().n

assert pub(kb.Kapp("id", f2).key) == pub(k2), "default path not used"
os.environ["K_PRIVATE_KEY_FILE"] = f1
assert pub(kb.Kapp("id", f2).key) == pub(k1), "K_PRIVATE_KEY_FILE ignored"
os.environ["K_PRIVATE_KEY"] = p2.decode()
assert pub(kb.Kapp("id", f1).key) == pub(k2), "key text should win over the file"
os.environ.pop("K_PRIVATE_KEY")
os.environ["K_PRIVATE_KEY_FILE"] = os.path.join(d, "missing.pem")
try:
    kb.Kapp("id", f2); raise SystemExit("a missing key file must fail loudly")
except FileNotFoundError:
    pass
print("key file ok")
