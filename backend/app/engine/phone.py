"""The one way the app's own trading pings reach the phone: Telegram when it is set up, else the app's own
notifications (Web Push) when they are on, else ntfy.

Every trading sender asks ``notification_policy.decide`` first, then calls ``send``. With ``TELEGRAM_BOT_TOKEN`` and
``TELEGRAM_CHAT_ID`` set the ping goes to the Telegram bot (``engine/telegram.py``), with its reply ``buttons``
(label, callback data from ``engine/telegram_replies.py``) under the text; otherwise it goes to ntfy exactly as the
senders sent it before, with ``ntfy_options`` (``tags``, ``direct_click``, ``more``) passed through unchanged (ntfy
cannot carry reply buttons, so those are left off). Server health, deploy and watchdog pings (``deploy/alerts.py``)
stay on ntfy and never come here.

With ``WEB_PUSH_ENABLED`` (``engine/web_push.py``) every ping also goes to each device that turned on notifications in
the installed app, beside Telegram, so both can be tried side by side; with Telegram's settings removed, Web Push alone
carries them. A tap opens the ping's ``path`` in the app; reply buttons, links and pictures stay Telegram's.

``send`` returns ``(receipt, image state)`` as ``ping_images.publish`` does, and raises ``SendError`` (ntfy's error,
which Telegram's extends) with the same at-most-once meaning on either transport. On Telegram ``more`` becomes extra
link buttons beside Open, unless the ping has reply ``buttons``: then ``more`` holds ntfy's answer links for the same
answers, and the buttons replace them. ``broker_link`` (an open-trade alert's Robinhood button) is a whole URL, not an
app path. A picture whose text is too long for a photo caption goes as text alone.

On Telegram every factual ping also gets a Why? button (``ask:<kind>``): a tap asks copilot about that ping's own text
(``telegram_replies``). The AI-written summaries and the companion, which answer or ask for themselves, do not, and a
ping that already has its own Why? (an open-trade alert's ``why:``) keeps just that one.
"""

import logging
import os
from urllib.parse import quote, urlencode

from app.engine import ntfy, ping_images, telegram, web_push

log = logging.getLogger(__name__)

# Two tiers (docs/phone-pings.md § Two tiers): only a ping about risk on an open position makes a sound. Everything else
# (Radar, briefs, paper, plan nudges, reviews, the companion, digests) arrives silently: Telegram's
# ``disable_notification``, ntfy's low priority. A fill-time pattern interrupt is loud only for its size-by-adding
# rule, and a day-before-expiry alert is silent on a green position (the sender says, with ``sound``).
# The November 25, 2026 ping review retired some of these kinds at their senders (``expiry_first``, ``wrong_way``, the
# one-hour alert outside its deep-red short-dated case, ``day_loss``): they are recorded and never sent.
LOUD = frozenset({"giveback", "hold_hour", "expiry_first", "expiry_final", "expiry_eve", "wrong_way", "no_exit", "ratchet", "no_stop", "same_day_1pm", "cut_cross", "deep_red",
                  "day_loss", "day_green", "plan_size", "plan_exit", "plan_late", "hold_check_in", "invalidation", "target", "time_stop", "level_alert"})
SILENT = 2  # Telegram sends priority 2 or lower without a sound; ntfy's 2 is "low": no sound or vibration


def loud(kind: str, said: bool | None = None) -> bool:
    """Whether a ``kind`` ping makes a sound: ``said`` when the sender decides (a pattern interrupt), else ``LOUD``."""
    return said if said is not None else kind in LOUD

SendError = ntfy.NtfyError
NO_WHY = frozenset({"prep", "week_review", "day_replay", "evening_review", "companion_adopt", "companion_update",
                    "paper_review", "self_check", "note_digest", "leak_bill", "copilot_self_test", "morning_glance", "close_note",
                    "macro_digest",  # its buttons are the story ratings
                    "job_health",  # server health, not a trading read (engine/job_health.py)
                    # The owner's plain cut rule: no Claude Why? (the Nov 27, 2026 leak replay; position_alerts.CUT_KINDS)
                    "cut_cross", "hold_hour", "same_day_1pm", "deep_red"})


def with_why(kind: str, buttons: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    """``buttons`` plus a Why? for ``kind``, unless it is an AI summary or already has one."""
    if kind in NO_WHY or any(data.startswith(("why:", "ask:")) for _, data in buttons):
        return tuple(buttons)
    return (*buttons, ("Why?", f"ask:{kind}"[:64]))


def desk_link(fallback: str, **params: str | None) -> str:
    """Where a ping's tap opens: the desk (``/copilot-lab``, the owner's home while the copilot is on) on ``params`` (its
    deep-link parameters: ``symbol``, ``investigation``, ``radar``, ``feed``; docs/copilot-lab.md § Where a ping opens), else
    ``fallback``, the page the ping opened before, so a tap still lands somewhere while the copilot is off. Empty values
    are left out."""
    if os.environ.get("COPILOT_ENABLED") != "true":
        return fallback
    query = urlencode({key: value for key, value in params.items() if value}, quote_via=quote)
    return f"/copilot-lab?{query}" if query else "/copilot-lab"


def configured() -> bool:
    return telegram.configured() or web_push.enabled() or ntfy.configured()


def transport() -> str | None:
    if telegram.configured():
        return "telegram"
    return "web_push" if web_push.enabled() else "ntfy" if ntfy.configured() else None


def ntfy_style(kind: str, *, sound: bool | None = None):
    """A drop-in for ``ntfy.publish`` (same arguments, returns the receipt, raises ``SendError``) that goes through
    ``send`` as ``kind``, so senders written against ntfy (the setup scanner, stock watch, conditional plans, the market
    watch's wakes and follow-ups) also reach the app's notifications. Before December 14, 2026 they called ntfy
    directly and, with Web Push alone carrying pings, never reached the phone."""
    def push(title: str, message: str, *, priority: int = 4, tags: tuple[str, ...] = ("bell",), path: str = "",
             direct_click: bool = False, more: tuple[tuple[str, str], ...] = ()) -> str | None:
        extra = {k: v for k, v in (("tags", tags), ("direct_click", direct_click), ("more", more))
                 if v != {"tags": ("bell",), "direct_click": False, "more": ()}[k]}  # ntfy's own defaults stay unsaid
        receipt, _ = send(title, message, kind=kind, path=path, priority=priority, sound=sound, **extra)
        return receipt
    return push


def _web_push(title: str, message: str, kind: str, path: str, sound: bool) -> int | None:
    """The app-notification copy beside Telegram: never fails the ping, which Telegram still carries."""
    try:
        return web_push.send(title, message, path=path, loud=sound, kind=kind)
    except Exception as exc:  # noqa: BLE001
        log.warning("%s ping: app notification not sent: %s", kind, exc)
        return None


def send(title: str, message: str, *, kind: str, path: str = "", buttons: tuple[tuple[str, str], ...] = (), image: bytes | None = None,
         priority: int | None = None, reply_to: str | None = None, open_label: str = "Open",
         broker_link: tuple[str, str] | None = None, sound: bool | None = None, keep_links: bool = False,
         rich: str | None = None, **ntfy_options) -> tuple[str | None, str]:
    """Send one ping of ``kind`` (the policy's kind, for the log); see the module docstring. ``reply_to`` (a Telegram
    message id) and ``open_label`` are Telegram's only: ntfy has no threads, and its Open is its own. ``broker_link`` is
    (label, whole https URL), a button beside Open on Telegram; on ntfy only while its three actions have room.
    ``sound``: the sender's own tier (``loud``); a ping that is not loud goes at ``SILENT`` priority or lower.
    ``keep_links``: ``more`` are action links, not ntfy's copies of the reply ``buttons``, so Telegram shows both.
    ``rich``: the message as Telegram HTML with its own links (``telegram.text_for``); ntfy sends the plain one."""
    is_loud = loud(kind, sound)
    if not is_loud:
        priority = min(3 if priority is None else priority, SILENT)
    external = (broker_link,) if broker_link else ()
    if not telegram.configured() and web_push.enabled():
        web_push.send(title, message, path=path, loud=is_loud, kind=kind)
        return None, "none" if ping_images.enabled() else "off"  # no message id to reply to, no picture
    if telegram.configured():
        # The ping's own answer buttons replace its answer links; the added Why? does not.
        options = {"path": path, "buttons": with_why(kind, tuple(buttons)), "priority": 4 if priority is None else priority,
                   "links": (() if buttons and not keep_links else tuple(ntfy_options.get("more", ()))) + external, "reply_to": reply_to,
                   "open_label": open_label, "rich": rich}
        sent = None
        if image is not None and telegram.caption_fits(title, message):
            try:
                sent = telegram.publish(title, message, image=image, **options), "attached"
            except telegram.ImageRefused as exc:
                log.warning("%s ping: %s; sending the text alone", kind, exc)
        sent = sent or (telegram.publish(title, message, **options), "none" if ping_images.enabled() else "off")
        # The copy only after Telegram took the ping: a Telegram failure is retried by the sender, and a copy sent
        # before it would repeat on every try.
        if web_push.enabled():
            _web_push(title, message, kind, path, is_loud)
        return sent
    if priority is not None:
        ntfy_options["priority"] = priority
    if external and len(ntfy_options.get("more", ())) < 2:  # ntfy shows three actions, Open app first
        ntfy_options["more"] = (*ntfy_options.get("more", ()), *external)
    return ping_images.publish(title, message, image, path=path, **ntfy_options)
