"""The app's own notifications (Web Push): payload encryption a browser can open, VAPID signing, device storage, the
phone dispatcher's routing beside Telegram, and the owner routes. No live sends: the push service is a stub."""

import json
import struct

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.database import engine, get_session
from app.engine import phone, telegram, web_push
from app.models import ChartSettingsRecord
from app.routers import web_push as routes

KEY = web_push.b64u((7 ** 80 % (2 ** 255)).to_bytes(32, "big"))
APPLE = "https://web.push.apple.com/QGtest-device-token"
CLIENT = httpx.Client


class Browser:
    """A subscribed browser: its own key pair and auth secret, and the receiving half of RFC 8291."""

    def __init__(self, endpoint=APPLE):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = self.key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.auth = b"0123456789abcdef"
        self.endpoint = endpoint

    def subscription(self):
        return {"endpoint": self.endpoint, "keys": {"p256dh": web_push.b64u(self.public), "auth": web_push.b64u(self.auth)}}

    def open(self, body: bytes) -> dict:
        salt, (rs, idlen) = body[:16], struct.unpack("!IB", body[16:21])
        as_public, sealed = body[21:21 + idlen], body[21 + idlen:]
        assert rs == 4096 and idlen == 65
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
        ikm = web_push._hmac(web_push._hmac(self.auth, shared), b"WebPush: info\x00" + self.public + as_public + b"\x01")
        prk = web_push._hmac(salt, ikm)
        cek = web_push._hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
        nonce = web_push._hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
        plain = AESGCM(cek).decrypt(nonce, sealed, None)
        assert plain.endswith(b"\x02")
        return json.loads(plain[:-1])


@pytest.fixture
def store():
    def clear():
        with Session(engine) as db:
            row = db.get(ChartSettingsRecord, web_push.STORE)
            if row is not None:
                db.delete(row)
                db.commit()
    clear()
    yield
    clear()


@pytest.fixture
def on(monkeypatch, store):
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NTFY_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WEB_PUSH_VAPID_KEY", KEY)
    monkeypatch.setenv("WEB_PUSH_ENABLED", "true")


def stub(monkeypatch, status=201):
    """Every push goes to a recording stub; returns the list of requests."""
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(status(request) if callable(status) else status)

    monkeypatch.setattr(web_push.httpx, "Client", lambda **kw: CLIENT(transport=httpx.MockTransport(handler), **kw))
    return seen


def add(browser):
    with Session(engine) as db:
        web_push.add_device(db, browser.endpoint, **browser.subscription()["keys"], label="iPhone")


def test_off_without_both_the_switch_and_a_valid_key(monkeypatch):
    monkeypatch.delenv("WEB_PUSH_ENABLED", raising=False)
    monkeypatch.setenv("WEB_PUSH_VAPID_KEY", KEY)
    assert not web_push.enabled() and web_push.public_key()
    monkeypatch.setenv("WEB_PUSH_ENABLED", "true")
    assert web_push.enabled()
    monkeypatch.setenv("WEB_PUSH_VAPID_KEY", "not a key!")
    assert not web_push.enabled() and web_push.public_key() is None


def test_a_ping_is_encrypted_for_the_browser_and_signed_for_its_push_service(on, monkeypatch):
    browser = Browser()
    add(browser)
    seen = stub(monkeypatch)
    assert web_push.send("🔴 NVDA 180C −31% · Cut?", "Under your cut line.", path="/copilot-lab?card=a", loud=True, kind="cut_cross") == 1
    request = seen[0]
    assert str(request.url) == APPLE
    assert request.headers["Content-Encoding"] == "aes128gcm" and request.headers["Urgency"] == "high" and int(request.headers["TTL"]) > 0
    payload = browser.open(request.content)
    assert payload["title"] == "🔴 NVDA 180C −31% · Cut?" and payload["body"] == "Under your cut line."
    assert payload["url"] == "/copilot-lab?card=a" and payload["loud"] is True
    scheme, rest = request.headers["Authorization"].split(" ", 1)
    token, k = (part.split("=", 1)[1] for part in rest.split(", "))
    assert scheme == "vapid" and k == web_push.public_key()
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), web_push.unb64u(k))
    claims = jwt.decode(token, public, algorithms=["ES256"], audience="https://web.push.apple.com")
    assert claims["sub"].startswith(("mailto:", "https:"))


def test_a_quiet_ping_is_normal_urgency_and_long_text_is_cut(on, monkeypatch):
    browser = Browser()
    add(browser)
    seen = stub(monkeypatch)
    web_push.send("Evening review", "x" * 5000, kind="evening_review")
    payload = browser.open(seen[0].content)
    assert seen[0].headers["Urgency"] == "normal" and payload["loud"] is False and payload["url"] == "/copilot-lab"
    assert len(payload["body"]) == web_push.BODY_LIMIT and len(seen[0].content) < 4096


def test_a_device_the_push_service_forgot_is_dropped_and_none_left_is_an_error(on, monkeypatch):
    gone, kept = Browser("https://fcm.googleapis.com/fcm/send/gone-device"), Browser()
    add(gone)
    add(kept)
    stub(monkeypatch, lambda request: 410 if "gone" in str(request.url) else 201)
    assert web_push.send("T", "m", kind="prep") == 1
    with Session(engine) as db:
        assert [d["endpoint"] for d in web_push.devices(db)] == [APPLE]
    stub(monkeypatch, 410)
    with pytest.raises(web_push.Error) as raised:
        web_push.send("T", "m", kind="prep")
    assert raised.value.__cause__ is None  # surely unsent: senders may retry
    with pytest.raises(phone.SendError):
        web_push.send("T", "m", kind="prep")  # no devices left


def test_a_read_timeout_may_have_reached_the_phone(on, monkeypatch):
    add(Browser())

    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)
    monkeypatch.setattr(web_push.httpx, "Client", lambda **kw: CLIENT(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(web_push.Error) as raised:
        web_push.send("T", "m", kind="prep")
    assert isinstance(raised.value.__cause__, httpx.ReadTimeout)


def test_the_same_endpoint_replaces_itself_and_bad_keys_are_refused(store):
    browser = Browser()
    with Session(engine) as db:
        web_push.add_device(db, browser.endpoint, **browser.subscription()["keys"])
        web_push.add_device(db, browser.endpoint, **browser.subscription()["keys"], label="again")
        assert [d["label"] for d in web_push.devices(db)] == ["again"]
        with pytest.raises(ValueError):
            web_push.add_device(db, "https://x.example/y", p256dh=web_push.b64u(b"short"), auth=web_push.b64u(b"0" * 16))
        assert web_push.remove_device(db, browser.endpoint) and web_push.devices(db) == []


def test_phone_sends_app_notifications_alone_once_telegram_is_off(on, monkeypatch):
    browser = Browser()
    add(browser)
    seen = stub(monkeypatch)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")  # ntfy stays for server health only
    monkeypatch.setattr(phone.ntfy, "publish", lambda *a, **k: pytest.fail("ntfy should not carry trading pings"))
    assert phone.configured() and phone.transport() == "web_push"
    assert phone.send("T", "m", kind="cut_cross", path="/copilot-lab?card=x", buttons=(("Cut it", "fb:a"),)) == (None, "off")
    assert browser.open(seen[0].content)["loud"] is True
    phone.send("T", "m", kind="giveback", sound=False)
    assert seen[1].headers["Urgency"] == "normal"


def test_phone_copies_to_app_notifications_beside_telegram_and_never_fails_on_them(on, monkeypatch):
    add(Browser())
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    sent = []
    monkeypatch.setattr(telegram, "publish", lambda title, message, **kw: sent.append(title) or "42")
    seen = stub(monkeypatch, 500)  # the push service is down
    assert phone.transport() == "telegram"
    assert phone.send("T", "m", kind="cut_cross")[0] == "42" and sent == ["T"] and len(seen) == 1
    monkeypatch.setenv("WEB_PUSH_ENABLED", "false")
    phone.send("T2", "m", kind="cut_cross")
    assert len(seen) == 1 and sent == ["T", "T2"]


def test_routes_save_a_device_send_a_test_and_remove_it(on, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router, prefix="/copilot/web-push")

    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_session] = session
    browser = Browser()
    seen = stub(monkeypatch)
    with TestClient(app) as client:
        state = client.get("/copilot/web-push").json()
        assert state["enabled"] and state["public_key"] == web_push.public_key() and state["devices"] == []
        saved = client.post("/copilot/web-push/devices", json={**browser.subscription(), "expirationTime": None, "label": "iPhone"})
        assert saved.status_code == 200 and saved.json()["devices"][0]["label"] == "iPhone"
        assert client.post("/copilot/web-push/test").json() == {"sent": 1}
        assert browser.open(seen[0].content)["url"] == "/copilot-lab"
        assert client.post("/copilot/web-push/devices/remove", json={"endpoint": browser.endpoint}).json()["devices"] == []
        assert client.post("/copilot/web-push/test").status_code == 502
        monkeypatch.delenv("WEB_PUSH_VAPID_KEY")
        assert client.post("/copilot/web-push/devices", json=browser.subscription()).status_code == 409


def test_each_device_gets_only_the_groups_it_chose(on, monkeypatch):
    phone_, laptop = Browser(), Browser("https://fcm.googleapis.com/fcm/send/laptop")
    add(phone_)
    add(laptop)
    with Session(engine) as db:
        assert web_push.set_categories(db, laptop.endpoint, ["reviews", "bogus"])
        assert [d["categories"] for d in web_push.devices(db)] == [list(web_push.CATEGORIES), ["reviews"]]
        add(laptop)  # signing up again keeps the choice
        assert web_push.devices(db)[-1]["categories"] == ["reviews"]
    seen = stub(monkeypatch)
    assert web_push.send("T", "m", kind="cut_cross", loud=True) == 1 and str(seen[-1].url) == APPLE
    assert web_push.send("T", "m", kind="evening_review") == 2
    with Session(engine) as db:
        web_push.set_categories(db, phone_.endpoint, [])
    assert web_push.send("T", "m", kind="radar_event") == 0  # nobody wants Other: chosen, not failed
    assert phone.send("T", "m", kind="radar_event") == (None, "off")
    assert web_push.send("Test", "m", kind="test", loud=True, every=True) == 2
    assert web_push.category("cut_cross", True) == "guards" and web_push.category("morning_glance", True) == "reviews"


def test_a_unicode_heavy_ping_stays_under_the_push_size_limit(on, monkeypatch):
    browser = Browser()
    add(browser)
    seen = stub(monkeypatch)
    web_push.send("🔴 " * 50, "• 🔴 ✅ ñ\n" * 700, kind="evening_review")
    assert len(seen[0].content) <= 4096
    payload = browser.open(seen[0].content)
    assert payload["body"].endswith("…") and payload["body"].startswith("• 🔴")


def test_a_bad_curve_point_is_refused_and_a_stored_one_does_not_stop_the_others(on, monkeypatch):
    bogus = web_push.b64u(b"\x04" + b"\x01" * 64)  # 65 bytes, not on P-256
    with Session(engine) as db, pytest.raises(ValueError):
        web_push.add_device(db, "https://x.example/y", bogus, web_push.b64u(b"0" * 16))
    good = Browser()
    add(good)
    with Session(engine) as db:  # an older row that slipped in before the check
        rows = [{"endpoint": "https://x.example/bad", "p256dh": bogus, "auth": web_push.b64u(b"0" * 16)}, *web_push.devices(db)]
        web_push._save(db, rows)
    seen = stub(monkeypatch)
    assert web_push.send("T", "m", kind="prep") == 1 and [str(r.url) for r in seen] == [APPLE]


def test_no_copy_when_telegram_fails_so_a_retry_does_not_repeat_it(on, monkeypatch):
    add(Browser())
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")

    def refused(*a, **k):
        raise telegram.TelegramError("401")
    monkeypatch.setattr(telegram, "publish", refused)
    seen = stub(monkeypatch)
    with pytest.raises(phone.SendError):
        phone.send("T", "m", kind="cut_cross")
    assert seen == []
