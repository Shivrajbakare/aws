"""Lambda entry points.

api_handler      HTTP API: register a household, read its status, trigger demo steps
webhook_handler  Telegram webhook: link chats, receive "I'm OK" replies
tick_handler     EventBridge Scheduler, every 5 minutes: send whatever is due
"""
import base64
import datetime as dt
import hmac
import json
import logging
import os
import secrets

from . import core

log = logging.getLogger()
log.setLevel(logging.INFO)

OK_WORDS = {"ok", "okay", "theek", "thik", "ठीक", "yes", "haan", "han", "हाँ", "हां", "fine"}
# Checked first: "theek nahi" means NOT ok and must never count as a check-in.
NOT_OK_WORDS = {"nahi", "nahin", "nhi", "नहीं", "नही", "not", "no", "help", "madad", "मदद", "bachao", "बचाओ"}

_deps = None


def set_deps(store, notifier):
    """Inject dependencies (used by tests)."""
    global _deps
    _deps = (store, notifier)


def get_deps():
    global _deps
    if _deps is None:
        from .notifier import Notifier, SnsSms
        from .store import DynamoStore
        from .telegram import Telegram
        from .voice import PollyVoice

        sms = SnsSms() if os.environ.get("SMS_ENABLED", "false").lower() == "true" else None
        notifier = Notifier(Telegram(os.environ["BOT_TOKEN"]), PollyVoice(os.environ.get("POLLY_VOICE", "Kajal")), sms)
        _deps = (DynamoStore(os.environ["TABLE_NAME"]), notifier)
    return _deps


def now_ist():
    return dt.datetime.now(core.IST)


# ---------------------------------------------------------------- actions


def run_action(hh, action, now):
    """Send one action and record it. Sending happens first, so a failed send is retried next tick."""
    store, notifier = get_deps()
    hid = hh["id"]
    if action == "night":
        notifier.night(hh)
        store.update(hid, last_night_date=now.date().isoformat())
    elif action == "morning":
        notifier.morning(hh)
        store.update(
            hid,
            last_morning_date=now.date().isoformat(),
            pending_since=now.isoformat(),
            nudged=False,
            escalated=False,
        )
    elif action == "nudge":
        notifier.nudge(hh)
        store.update(hid, nudged=True)
    elif action == "escalate":
        minutes = int(core.minutes_since(hh["pending_since"], now))
        notifier.escalate(hh, minutes)
        store.update(hid, escalated=True)
        log.warning("ESCALATED household=%s after %s min", hid, minutes)
    else:
        raise ValueError(f"Unknown action {action}")


def mark_ok(hh, now):
    store, notifier = get_deps()
    was_pending = bool(hh.get("pending_since"))
    was_escalated = bool(hh.get("escalated"))
    store.update(hh["id"], pending_since=None, nudged=False, escalated=False, last_ok_at=now.isoformat())
    notifier.thanks(hh)
    if was_pending:
        notifier.family_ok(hh, now.strftime("%H:%M"), after_alert=was_escalated)


def run_tick(now):
    store, _ = get_deps()
    sent = 0
    for hh in store.all_households():
        for action in core.due_actions(hh, now):
            try:
                run_action(hh, action, now)
                sent += 1
            except Exception:  # noqa: BLE001 - one household must not block the others
                log.exception("Action %s failed for household %s", action, hh.get("id"))
    return sent


# ---------------------------------------------------------------- HTTP helpers


def _response(status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}


def _json_body(event):
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    return json.loads(raw)


def _status_view(hh):
    if not hh.get("elder_chat_id"):
        state = "waiting_for_elder_to_link"
    elif hh.get("escalated"):
        state = "family_alerted"
    elif hh.get("pending_since"):
        state = "waiting_for_reply"
    else:
        state = "ok"
    return {
        "household_id": hh["id"],
        "elder_name": hh["elder_name"],
        "language": hh["language"],
        "night_time": hh["night_time"],
        "morning_time": hh["morning_time"],
        "escalate_after_min": hh["escalate_after_min"],
        "elder_linked": bool(hh.get("elder_chat_id")),
        "family_linked": len(hh.get("family_chat_ids", [])),
        "state": state,
        "pending_since": hh.get("pending_since"),
        "last_ok_at": hh.get("last_ok_at"),
        "last_night_date": hh.get("last_night_date"),
        "last_morning_date": hh.get("last_morning_date"),
    }


def _links(hid):
    bot = os.environ.get("BOT_USERNAME", "AngithiAlertBot")
    return {
        "elder_link": f"https://t.me/{bot}?start=e_{hid}",
        "family_link": f"https://t.me/{bot}?start=f_{hid}",
    }


# ---------------------------------------------------------------- API


def api_handler(event, context):
    store, _ = get_deps()
    route = event.get("routeKey", "")
    hid = (event.get("pathParameters") or {}).get("id")

    try:
        if route == "GET /health":
            return _response(200, {"ok": True})

        if route == "POST /households":
            clean, error = core.validate_registration(_json_body(event))
            if error:
                return _response(400, {"error": error})
            hh = {
                "id": secrets.token_hex(5),
                **clean,
                "family_chat_ids": [],
                "active": True,
                "created_at": now_ist().isoformat(),
            }
            store.create(hh)
            return _response(201, {**_status_view(hh), **_links(hh["id"])})

        hh = store.get(hid) if hid else None
        if route in ("GET /households/{id}", "POST /households/{id}/simulate") and not hh:
            return _response(404, {"error": "Household not found."})

        if route == "GET /households/{id}":
            return _response(200, {**_status_view(hh), **_links(hid)})

        if route == "POST /households/{id}/simulate":
            step = _json_body(event).get("step")
            if step not in ("night", "morning", "nudge", "escalate"):
                return _response(400, {"error": "step must be night, morning, nudge or escalate."})
            if not hh.get("elder_chat_id"):
                return _response(409, {"error": "The elder has not opened their Telegram link yet."})
            now = now_ist()
            if step in ("nudge", "escalate") and not hh.get("pending_since"):
                started = now - dt.timedelta(minutes=int(hh["escalate_after_min"]))
                store.update(hid, pending_since=started.isoformat())
                hh["pending_since"] = started.isoformat()
            run_action(hh, step, now)
            return _response(200, _status_view(store.get(hid)))
    except json.JSONDecodeError:
        return _response(400, {"error": "Body must be valid JSON."})

    return _response(404, {"error": "Not found."})


# ---------------------------------------------------------------- Telegram webhook


def webhook_handler(event, context):
    expected = os.environ.get("WEBHOOK_SECRET", "")
    received = (event.get("headers") or {}).get("x-telegram-bot-api-secret-token", "")
    if not expected or not hmac.compare_digest(expected, received):
        return _response(401, {"error": "Bad secret."})

    try:
        handle_update(_json_body(event), now_ist())
    except Exception:  # noqa: BLE001 - always 200 so Telegram doesn't retry forever
        log.exception("Failed to handle Telegram update")
    return _response(200, {"ok": True})


def handle_update(update, now):
    store, notifier = get_deps()

    callback = update.get("callback_query")
    if callback:
        chat_id = callback["message"]["chat"]["id"]
        data = callback.get("data", "")
        hh = store.get(data[3:]) if data.startswith("ok:") else None
        if hh and hh.get("elder_chat_id") == chat_id:
            mark_ok(hh, now)
        notifier.tg.answer_callback(callback["id"], "✅")
        return

    message = update.get("message")
    if not message or "text" not in message:
        return
    chat_id = message["chat"]["id"]
    text = message["text"].strip()

    if text.startswith("/start"):
        _link(text, chat_id, store, notifier)
        return

    link = store.chat(chat_id)
    hh = store.get(link["household_id"]) if link and link["role"] == "elder" else None
    if hh:
        words = text.lower().replace("?", " ").replace("!", " ").replace(".", " ").split()
        if any(word in NOT_OK_WORDS for word in words):
            notifier.not_well(hh)
            store.update(hh["id"], escalated=True)
            log.warning("ELDER ASKED FOR HELP household=%s", hh["id"])
            return
        if any(word in OK_WORDS for word in words):
            mark_ok(hh, now)
            return
    notifier.reply(chat_id, hh["language"] if hh else "hi", "help")


def _link(text, chat_id, store, notifier):
    payload = text.split(maxsplit=1)[1] if " " in text else ""
    role_code, _, hid = payload.partition("_")
    hh = store.get(hid) if hid else None
    if not hh or role_code not in ("e", "f"):
        notifier.reply(chat_id, "hi", "help")
        return

    lang = hh["language"]
    if role_code == "e":
        if hh.get("elder_chat_id") not in (None, chat_id):
            notifier.reply(chat_id, lang, "already_linked")
            return
        store.update(hid, elder_chat_id=chat_id)
        store.link_chat(chat_id, hid, "elder")
        notifier.reply(chat_id, lang, "linked_elder", name=hh["elder_name"],
                       night=hh["night_time"], morning=hh["morning_time"])
    else:
        if chat_id not in hh.get("family_chat_ids", []) and not store.add_family_chat(hid, chat_id):
            notifier.reply(chat_id, lang, "family_full")
            return
        store.link_chat(chat_id, hid, "family")
        notifier.reply(chat_id, lang, "linked_family", name=hh["elder_name"],
                       escalate=hh["escalate_after_min"])


# ---------------------------------------------------------------- scheduler


def tick_handler(event, context):
    sent = run_tick(now_ist())
    log.info("Tick done, %s messages sent", sent)
    return {"sent": sent}
