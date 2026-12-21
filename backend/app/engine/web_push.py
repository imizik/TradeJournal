"""Phone pings as the app's own notifications: Web Push to the installed home-screen app (iPhone 16.4+, Android, desktop).

Off unless ``WEB_PUSH_ENABLED=true`` and ``WEB_PUSH_VAPID_KEY`` (the server's private P-256 key, base64url of its 32-byte
value; ``python -m app.engine.web_push key`` makes one) are set. Each browser that turns notifications on in the menu
saves its subscription here (``POST /web-push/devices``); they are kept as one JSON document in the ``chart_settings``
table under ``web-push`` (the store the scanner's universe also uses), so no migration is needed. ``phone.send`` calls
``send`` beside Telegram while Telegram is set up, and instead of ntfy once it is not.

The message is encrypted for each device (RFC 8291, ``aes128gcm``) and signed with VAPID (RFC 8292), using the
``cryptography`` and ``PyJWT`` packages the app already has. The service worker (``frontend/public/sw.js``) shows it;
a tap opens the ping's own path in the app (the desk card). A web notification carries no reply buttons on iPhone, so
Cut it / Holding / Robinhood are on the card it opens. A device the push service says is gone (404/410) is dropped.
"""

import base64
import json
import logging
import os
import struct
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlmodel import Session

from app.engine.ntfy import NtfyError

log = logging.getLogger(__name__)

STORE = "web-push"  # ChartSettingsRecord.name
MAX_DEVICES = 10
BODY_LIMIT = 1800  # characters; the lock screen shows far less
PAYLOAD_BYTES = 3000  # the JSON before encryption: push services need only take 4,096 bytes with 103 bytes of overhead (RFC 8291 section 4)
TTL = 4 * 3600  # an undelivered ping older than this is stale


# What each device may choose to get (the same groups as the desk's notification list): Guards are the position-risk
# pings that make a sound (``phone.LOUD``, or a sender's own ``sound``); Reviews are the scheduled read-outs; Other is
# the rest (Radar, plans, thesis watch, the companion, research). A new device gets all three.
CATEGORIES = ("guards", "reviews", "other")
REVIEWS = frozenset({"morning_glance", "evening_review", "week_review", "week_review_auto", "day_replay", "leak_bill",
                     "note_digest", "prep", "premarket_prep", "paper_review", "macro_digest", "close_note"})


def category(kind: str, loud: bool) -> str:
    return "reviews" if kind in REVIEWS else "guards" if loud else "other"


class Error(NtfyError):
    """No device took the ping (``phone.SendError``, like ntfy's and Telegram's)."""


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    """Strict base64url (padding optional); raises ``ValueError`` on anything else."""
    return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)


def _key() -> ec.EllipticCurvePrivateKey | None:
    raw = os.environ.get("WEB_PUSH_VAPID_KEY", "").strip()
    if not raw:
        return None
    try:
        value = unb64u(raw)
        if len(value) != 32:
            raise ValueError("not 32 bytes")
        return ec.derive_private_key(int.from_bytes(value, "big"), ec.SECP256R1())
    except (ValueError, TypeError):
        log.warning("WEB_PUSH_VAPID_KEY is not a base64url P-256 private key")
        return None


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key() -> str | None:
    """The VAPID public key the browser subscribes with (base64url, uncompressed point), or None when not set up."""
    key = _key()
    return b64u(_point(key.public_key())) if key else None


def enabled() -> bool:
    return os.environ.get("WEB_PUSH_ENABLED") == "true" and _key() is not None


# ------------------------------------------------------------------ devices

def _db():
    from app.database import engine
    return Session(engine)


def devices(db: Session) -> list[dict]:
    from app.models import ChartSettingsRecord
    row = db.get(ChartSettingsRecord, STORE)
    if row is None:
        return []
    try:
        return list(json.loads(row.data_json).get("devices", []))
    except (ValueError, AttributeError):
        return []


def _save(db: Session, rows: list[dict]) -> None:
    from app.models import ChartSettingsRecord
    row = db.get(ChartSettingsRecord, STORE)
    text = json.dumps({"devices": rows})
    if row is None:
        row = ChartSettingsRecord(name=STORE, data_json=text, revision=1)
    else:
        row.data_json, row.revision, row.updated_at = text, row.revision + 1, datetime.now(timezone.utc).replace(tzinfo=None)
    db.add(row)
    db.commit()


def add_device(db: Session, endpoint: str, p256dh: str, auth: str, label: str = "") -> dict:
    """Save one browser's subscription (replacing the same endpoint); the newest ``MAX_DEVICES`` are kept."""
    try:
        point = unb64u(p256dh)
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)  # a real P-256 point, not just 65 bytes
        valid = len(point) == 65 and len(unb64u(auth)) == 16
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Not a Web Push subscription key")
    rows = [d for d in devices(db) if d.get("endpoint") != endpoint]
    old = next((d for d in devices(db) if d.get("endpoint") == endpoint), {})
    device = {"endpoint": endpoint, "p256dh": p256dh, "auth": auth, "label": label[:60], "added_at": int(time.time()),
              "categories": old.get("categories", list(CATEGORIES))}
    rows = [*rows, device][-MAX_DEVICES:]
    _save(db, rows)
    return device


def set_categories(db: Session, endpoint: str, chosen: list[str]) -> bool:
    """Which groups of pings this device gets (``CATEGORIES``; an empty list mutes it without signing it out)."""
    rows = devices(db)
    for row in rows:
        if row.get("endpoint") == endpoint:
            row["categories"] = [c for c in CATEGORIES if c in chosen]
            _save(db, rows)
            return True
    return False


def remove_device(db: Session, endpoint: str) -> bool:
    rows = devices(db)
    kept = [d for d in rows if d.get("endpoint") != endpoint]
    if len(kept) != len(rows):
        _save(db, kept)
    return len(kept) != len(rows)


# ------------------------------------------------------------------ crypto

def _hmac(key: bytes, data: bytes) -> bytes:
    mac = hmac.HMAC(key, hashes.SHA256())
    mac.update(data)
    return mac.finalize()


def encrypt(payload: bytes, p256dh: str, auth: str, *, salt: bytes | None = None,
            local: ec.EllipticCurvePrivateKey | None = None) -> bytes:
    """One ``aes128gcm`` record for this subscription (RFC 8291 section 3.4, RFC 8188); ``salt``/``local`` for tests."""
    ua_public = unb64u(p256dh)
    secret = unb64u(auth)
    local = local or ec.generate_private_key(ec.SECP256R1())
    as_public = _point(local.public_key())
    shared = local.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public))
    salt = salt or os.urandom(16)
    ikm = _hmac(_hmac(secret, shared), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    sealed = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack("!IB", 4096, len(as_public)) + as_public + sealed


def _vapid(endpoint: str, key: ec.EllipticCurvePrivateKey) -> str:
    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600,
              "sub": os.environ.get("WEB_PUSH_SUBJECT") or "mailto:pings@tradejournal.app"}
    token = jwt.encode(claims, key, algorithm="ES256")
    return f"vapid t={token}, k={b64u(_point(key.public_key()))}"


# ------------------------------------------------------------------ send

def _payload(title: str, message: str, path: str, loud: bool, kind: str) -> bytes:
    """The JSON the worker shows, cut to ``BODY_LIMIT`` characters and then to ``PAYLOAD_BYTES`` bytes."""
    fields = {"title": title[:200], "url": (path or "/copilot-lab")[:500], "loud": loud, "kind": kind[:40],
              "tag": f"{kind[:40]}-{int(time.time() * 1000)}"}
    text, cut = message[:BODY_LIMIT - 1], len(message) > BODY_LIMIT - 1
    while True:
        payload = json.dumps({**fields, "body": text + ("…" if cut else "")}, ensure_ascii=False).encode()
        if len(payload) <= PAYLOAD_BYTES or not text:
            return payload
        # Every character is at least one byte of JSON, so dropping the excess in characters always makes progress.
        text, cut = text[:-(len(payload) - PAYLOAD_BYTES)], True


def send(title: str, message: str, *, path: str = "", loud: bool = False, kind: str = "",
         client: httpx.Client | None = None, every: bool = False) -> int:
    """Push one ping to every saved device that chose its ``category``; returns how many took it (0 when every device
    left that group out, which is the owner's choice, not a failure). Raises ``Error`` when none of the devices that
    wanted it took it, or none are saved. ``loud``: a position-risk ping (``phone.LOUD``), sent at high urgency with
    sound; the rest arrive silently. ``every``: ignore each device's choice (the test ping)."""
    key = _key()
    if key is None:
        raise Error("Web Push has no VAPID key")
    with _db() as db:
        rows = devices(db)
    if not rows:
        raise Error("No device has turned on notifications")
    group = category(kind, loud)
    rows = rows if every else [d for d in rows if group in d.get("categories", CATEGORIES)]
    if not rows:
        return 0
    payload = _payload(title, message, path, loud, kind)
    own = client is None
    client = client or httpx.Client(timeout=10)
    sent, gone, uncertain = 0, [], None
    try:
        for device in rows:
            endpoint = device["endpoint"]
            try:
                sealed = encrypt(payload, device["p256dh"], device["auth"])
            except ValueError as exc:  # a stored key that is not a curve point: skip this device, keep the rest
                log.warning("Web Push to %s skipped: %s", urlsplit(endpoint).netloc, exc)
                continue
            try:
                response = client.post(endpoint, content=sealed, headers={
                    "Authorization": _vapid(endpoint, key), "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream", "TTL": str(TTL), "Urgency": "high" if loud else "normal"})
            except httpx.HTTPError as exc:
                if not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
                    uncertain = exc  # a read timeout may still have reached the push service
                log.warning("Web Push to %s failed: %s", urlsplit(endpoint).netloc, exc)
                continue
            if response.status_code in (404, 410):
                gone.append(endpoint)
            elif response.status_code >= 300:
                log.warning("Web Push to %s refused: %s %s", urlsplit(endpoint).netloc, response.status_code, response.text[:200])
            else:
                sent += 1
    finally:
        if own:
            client.close()
    if gone:
        with _db() as db:
            _save(db, [d for d in devices(db) if d.get("endpoint") not in gone])
        log.info("Web Push dropped %d device(s) the push service no longer knows", len(gone))
    if not sent:
        # No cause: certainly unsent (position_alerts._surely_unsent); an ambiguous failure is the cause otherwise.
        raise Error("No device took the ping") from uncertain
    return sent


if __name__ == "__main__":
    if sys.argv[1:] == ["key"]:
        private = ec.generate_private_key(ec.SECP256R1())
        print(f"WEB_PUSH_VAPID_KEY={b64u(private.private_numbers().private_value.to_bytes(32, 'big'))}")
    else:
        print("usage: python -m app.engine.web_push key", file=sys.stderr)
        sys.exit(2)
