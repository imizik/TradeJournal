"""The app's own phone notifications (Web Push): the key a browser subscribes with, its saved subscription, and a test
ping; see app/engine/web_push.py. Owner-only through the route boundary (access_manifest.DOMAIN_ROUTES)."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session

from app.database import get_session
from app.engine import web_push

router = APIRouter()


class Keys(BaseModel):
    model_config = ConfigDict(extra="ignore")
    p256dh: str = Field(min_length=80, max_length=120)
    auth: str = Field(min_length=16, max_length=40)


class Device(BaseModel):
    model_config = ConfigDict(extra="ignore")  # the browser's PushSubscription JSON also carries expirationTime
    endpoint: str = Field(min_length=20, max_length=1000, pattern=r"^https://")
    keys: Keys
    label: str = Field(default="", max_length=60)


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=1, max_length=1000)


class Categories(BaseModel):
    model_config = ConfigDict(extra="forbid")
    endpoint: str = Field(min_length=1, max_length=1000)
    categories: list[Literal["guards", "reviews", "other"]] = Field(max_length=3)


def _state(db: Session) -> dict:
    return {"enabled": web_push.enabled(), "public_key": web_push.public_key(), "categories": list(web_push.CATEGORIES),
            "devices": [{"endpoint": d["endpoint"], "label": d.get("label", ""), "added_at": d.get("added_at"),
                         "categories": d.get("categories", list(web_push.CATEGORIES))} for d in web_push.devices(db)]}


@router.get("")
def state(db: Session = Depends(get_session)):
    return _state(db)


@router.post("/devices")
def add(body: Device, db: Session = Depends(get_session)):
    if web_push.public_key() is None:
        raise HTTPException(409, "App notifications are not set up on this server.")
    try:
        web_push.add_device(db, body.endpoint, body.keys.p256dh, body.keys.auth, body.label)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _state(db)


@router.post("/devices/categories")
def choose(body: Categories, db: Session = Depends(get_session)):
    if not web_push.set_categories(db, body.endpoint, list(body.categories)):
        raise HTTPException(404, "This device is not signed up for notifications.")
    return _state(db)


@router.post("/devices/remove")
def remove(body: Endpoint, db: Session = Depends(get_session)):
    web_push.remove_device(db, body.endpoint)
    return _state(db)


@router.post("/test")
def test():
    """One loud test ping to every saved device, opening the desk."""
    if web_push.public_key() is None:
        raise HTTPException(409, "App notifications are not set up on this server.")
    try:
        sent = web_push.send("🔔 TradeJournal notifications work", "Cut-line and guard pings will arrive like this. Tap to open the desk.",
                             path="/copilot-lab", loud=True, kind="test", every=True)
    except web_push.Error as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"sent": sent}
