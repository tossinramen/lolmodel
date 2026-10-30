"""Encrypt the NBA sim files so only someone with the password can read them.

The site is static (Vercel serves lol-site/public as-is), so the files are
public URLs; sealing them with AES-GCM under a password-derived key makes
them useless without it. The browser decrypts after the password is typed
(SimsPanel.jsx, WebCrypto: PBKDF2-SHA256 -> AES-GCM, same parameters).

    python -m nbasim.seal            # seal everything (run.py / past.py call it too)

The password comes from NBA_SIMS_PASSWORD (default "123").
"""
import base64
import json
import os
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from nbaprops import config

PUBLIC = config.ROOT.parent / "lol-site" / "public"
ITERATIONS = 150_000


def password():
    return os.environ.get("NBA_SIMS_PASSWORD", "123")


def seal_bytes(raw: bytes, pw: str) -> dict:
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS).derive(pw.encode())
    ct = AESGCM(key).encrypt(iv, raw, None)
    b64 = lambda b: base64.b64encode(b).decode()
    return {"sealed": 1, "iter": ITERATIONS, "salt": b64(salt), "iv": b64(iv), "data": b64(ct)}


def unseal(obj, pw=None):
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=base64.b64decode(obj["salt"]),
                     iterations=obj["iter"]).derive((pw or password()).encode())
    return json.loads(AESGCM(key).decrypt(base64.b64decode(obj["iv"]), base64.b64decode(obj["data"]), None))


def seal_file(path, pw=None):
    """Seal a JSON file in place (no-op if it is already sealed)."""
    raw = path.read_bytes()
    try:
        if json.loads(raw).get("sealed"):
            return False
    except (ValueError, AttributeError):
        pass
    path.write_text(json.dumps(seal_bytes(raw, pw or password()), separators=(",", ":")), encoding="utf-8")
    return True


def seal_all():
    files = [PUBLIC / "nba_sims.json", PUBLIC / "nba_past.json", PUBLIC / "nba_parlays.json", PUBLIC / "nba_top20.json"] + sorted((PUBLIC / "nba_past").glob("*.json"))
    n = sum(seal_file(f) for f in files if f.exists())
    return n


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    print(f"sealed {seal_all()} file(s)")
