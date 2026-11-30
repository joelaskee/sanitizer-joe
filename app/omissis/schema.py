"""Schema segnaposto -> dati, cifrato con password (scrypt + AES-256-GCM)."""
import base64, hashlib, json, os

VERSION = 1


def _key(password, salt, n=2 ** 15, r=8, p=1):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def _aes():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM
    except ImportError:
        raise RuntimeError("Manca il pacchetto 'cryptography' (pip install cryptography)")


def encrypt(vault_dict, password):
    if len(password) < 8:
        raise ValueError("La password dello schema deve avere almeno 8 caratteri.")
    salt, nonce = os.urandom(16), os.urandom(12)
    data = json.dumps(vault_dict, ensure_ascii=False).encode("utf-8")
    ct = _aes()(_key(password, salt)).encrypt(nonce, data, b"omissis-schema-v1")
    b = lambda x: base64.b64encode(x).decode()
    return json.dumps({"formato": "omissis-schema", "v": VERSION, "kdf": "scrypt", "n": 2 ** 15, "r": 8, "p": 1,
                       "salt": b(salt), "nonce": b(nonce), "dati": b(ct)}).encode("utf-8")


def decrypt(blob, password):
    try:
        d = json.loads(blob.decode("utf-8"))
        assert d.get("formato") == "omissis-schema"
    except Exception:
        raise ValueError("Il file non è uno schema Omissis valido.")
    u = lambda x: base64.b64decode(x)
    try:
        data = _aes()(_key(password, u(d["salt"]), d["n"], d["r"], d["p"])).decrypt(u(d["nonce"]), u(d["dati"]), b"omissis-schema-v1")
    except RuntimeError:
        raise
    except Exception:
        raise ValueError("Password errata o schema danneggiato.")
    return json.loads(data.decode("utf-8"))
