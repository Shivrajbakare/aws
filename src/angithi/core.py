"""Pure scheduling logic: decides what is due for a household at a given moment.

Kept free of AWS calls so it can be unit tested directly.
"""
import datetime as dt
import re

IST = dt.timezone(dt.timedelta(hours=5, minutes=30), "IST")

# A morning check-in is only sent within this window after morning_time,
# so a household registered in the afternoon is not pinged "good morning".
MORNING_WINDOW = dt.timedelta(hours=4)

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
PHONE = re.compile(r"^\+\d{10,15}$")


def parse_hhmm(value):
    hours, minutes = value.split(":")
    return dt.time(int(hours), int(minutes))


def minutes_since(iso_timestamp, now):
    return (now - dt.datetime.fromisoformat(iso_timestamp)).total_seconds() / 60


def due_actions(hh, now):
    """Return the actions due now, in order: 'night', 'morning', 'nudge', 'escalate'."""
    if not hh.get("active", True) or not hh.get("elder_chat_id"):
        return []

    actions = []
    today = now.date().isoformat()

    if now.time() >= parse_hhmm(hh["night_time"]) and hh.get("last_night_date") != today:
        actions.append("night")

    morning_at = dt.datetime.combine(now.date(), parse_hhmm(hh["morning_time"]), tzinfo=now.tzinfo)
    if morning_at <= now < morning_at + MORNING_WINDOW and hh.get("last_morning_date") != today:
        actions.append("morning")
    elif hh.get("pending_since") and not hh.get("escalated"):
        waited = minutes_since(hh["pending_since"], now)
        escalate_after = int(hh["escalate_after_min"])
        nudge_after = int(hh["nudge_after_min"])
        if waited >= escalate_after:
            actions.append("escalate")
        elif not hh.get("nudged") and nudge_after < escalate_after and waited >= nudge_after:
            actions.append("nudge")

    return actions


def validate_registration(body):
    """Validate a registration request. Returns (clean_fields, error_message)."""
    if not isinstance(body, dict):
        return None, "Body must be a JSON object."

    name = str(body.get("elder_name", "")).strip()
    if not 1 <= len(name) <= 40:
        return None, "elder_name is required (max 40 characters)."

    language = body.get("language", "hi")
    if language not in ("hi", "en"):
        return None, "language must be 'hi' or 'en'."

    night_time = body.get("night_time", "22:00")
    morning_time = body.get("morning_time", "07:00")
    for label, value in (("night_time", night_time), ("morning_time", morning_time)):
        if not isinstance(value, str) or not HHMM.match(value):
            return None, f"{label} must be HH:MM in 24-hour IST, e.g. 22:00."

    try:
        escalate_after = int(body.get("escalate_after_min", 30))
    except (TypeError, ValueError):
        return None, "escalate_after_min must be a number."
    if not 1 <= escalate_after <= 240:
        return None, "escalate_after_min must be between 1 and 240."

    phones = body.get("family_phones", [])
    if not isinstance(phones, list) or len(phones) > 5 or not all(
        isinstance(p, str) and PHONE.match(p) for p in phones
    ):
        return None, "family_phones must be up to 5 numbers in +91XXXXXXXXXX format."

    return {
        "elder_name": name,
        "language": language,
        "night_time": night_time,
        "morning_time": morning_time,
        "escalate_after_min": escalate_after,
        "nudge_after_min": max(1, escalate_after // 2),
        "family_phones": phones,
    }, None
