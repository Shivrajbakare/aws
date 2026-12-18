import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from angithi import app, core  # noqa: E402
from angithi.notifier import Notifier  # noqa: E402
from angithi.store import MemoryStore  # noqa: E402

IST = core.IST
ELDER, SON, DAUGHTER = 111, 222, 333


def at(hour, minute=0, day=19):
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=IST)


class FakeTelegram:
    def __init__(self):
        self.sent = []  # (chat_id, kind, text, buttons)

    def send_message(self, chat_id, text, buttons=None):
        self.sent.append((chat_id, "text", text, buttons))

    def send_audio(self, chat_id, audio, title):
        self.sent.append((chat_id, "audio", audio, None))

    def answer_callback(self, callback_id, text=""):
        self.sent.append((None, "callback", text, None))

    def to(self, chat_id):
        return [m for m in self.sent if m[0] == chat_id]


class FakeVoice:
    def synth(self, text, language):
        return b"mp3:" + text.encode()


def household(**overrides):
    hh = {
        "id": "abc",
        "elder_name": "Dadi",
        "language": "hi",
        "night_time": "22:00",
        "morning_time": "07:00",
        "escalate_after_min": 30,
        "nudge_after_min": 15,
        "elder_chat_id": ELDER,
    }
    hh.update(overrides)
    return hh


class DueActionsTest(unittest.TestCase):
    def test_night_reminder_once_after_night_time(self):
        self.assertEqual(core.due_actions(household(), at(21, 55)), [])
        self.assertEqual(core.due_actions(household(), at(22, 0)), ["night"])
        self.assertEqual(core.due_actions(household(last_night_date="2026-12-19"), at(22, 5)), [])

    def test_morning_only_inside_window(self):
        self.assertEqual(core.due_actions(household(), at(7, 3)), ["morning"])
        self.assertEqual(core.due_actions(household(), at(11, 30)), [])
        self.assertEqual(core.due_actions(household(last_morning_date="2026-12-19"), at(7, 10)), [])

    def test_nudge_then_escalate(self):
        pending = household(last_morning_date="2026-12-19", pending_since=at(7).isoformat())
        self.assertEqual(core.due_actions(pending, at(7, 10)), [])
        self.assertEqual(core.due_actions(pending, at(7, 16)), ["nudge"])
        self.assertEqual(core.due_actions({**pending, "nudged": True}, at(7, 20)), [])
        self.assertEqual(core.due_actions({**pending, "nudged": True}, at(7, 31)), ["escalate"])
        self.assertEqual(core.due_actions({**pending, "escalated": True}, at(7, 50)), [])

    def test_nothing_before_elder_links(self):
        self.assertEqual(core.due_actions(household(elder_chat_id=None), at(22, 30)), [])

    def test_validation(self):
        self.assertIsNotNone(core.validate_registration({})[1])
        self.assertIsNotNone(core.validate_registration({"elder_name": "Dadi", "night_time": "25:00"})[1])
        self.assertIsNotNone(core.validate_registration({"elder_name": "Dadi", "family_phones": ["98765"]})[1])
        clean, error = core.validate_registration({"elder_name": "Dadi", "escalate_after_min": 2})
        self.assertIsNone(error)
        self.assertEqual(clean["nudge_after_min"], 1)


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        os.environ["WEBHOOK_SECRET"] = "test-secret-1234567890"
        os.environ["BOT_USERNAME"] = "AngithiAlertBot"
        self.store = MemoryStore()
        self.tg = FakeTelegram()
        app.set_deps(self.store, Notifier(self.tg, FakeVoice()))

    def api(self, route, body=None, hid=None):
        event = {"routeKey": route, "body": json.dumps(body or {}), "pathParameters": {"id": hid} if hid else None}
        response = app.api_handler(event, None)
        return response["statusCode"], json.loads(response["body"])

    def telegram(self, update, secret="test-secret-1234567890"):
        event = {"headers": {"x-telegram-bot-api-secret-token": secret}, "body": json.dumps(update)}
        return app.webhook_handler(event, None)["statusCode"]

    def message(self, chat_id, text):
        return self.telegram({"message": {"chat": {"id": chat_id}, "text": text}})

    def test_full_day(self):
        status, body = self.api("POST /households", {"elder_name": "Dadi", "escalate_after_min": 30})
        self.assertEqual(status, 201)
        hid = body["household_id"]
        self.assertEqual(body["elder_link"], f"https://t.me/AngithiAlertBot?start=e_{hid}")
        self.assertEqual(body["state"], "waiting_for_elder_to_link")

        # Elder and two family members open their links.
        self.message(ELDER, f"/start e_{hid}")
        self.message(SON, f"/start f_{hid}")
        self.message(DAUGHTER, f"/start f_{hid}")
        self.message(SON, f"/start f_{hid}")  # opening twice must not duplicate
        hh = self.store.get(hid)
        self.assertEqual(hh["elder_chat_id"], ELDER)
        self.assertEqual(hh["family_chat_ids"], [SON, DAUGHTER])

        # A stranger can't take over the elder link.
        self.message(999, f"/start e_{hid}")
        self.assertEqual(self.store.get(hid)["elder_chat_id"], ELDER)

        # 22:00 night reminder: text + Hindi voice note to the elder only.
        self.tg.sent.clear()
        self.assertEqual(app.run_tick(at(22, 0, day=18)), 1)
        kinds = [m[1] for m in self.tg.to(ELDER)]
        self.assertEqual(kinds, ["text", "audio"])
        self.assertIn("अंगीठी", self.tg.to(ELDER)[0][2])
        self.assertNotIn(b"\xf0\x9f", self.tg.to(ELDER)[1][2])  # emoji stripped before speech
        self.assertEqual(app.run_tick(at(22, 5, day=18)), 0)  # not sent twice

        # 07:00 check-in with an "I'm OK" button.
        self.tg.sent.clear()
        app.run_tick(at(7, 0))
        text_msg = self.tg.to(ELDER)[0]
        self.assertEqual(text_msg[3], [("✅ मैं ठीक हूँ", f"ok:{hid}")])

        # No answer: nudge at 15 min, family alert at 30 min.
        app.run_tick(at(7, 15))
        self.assertIn("जवाब नहीं आया", self.tg.to(ELDER)[-2][2])
        self.tg.sent.clear()
        app.run_tick(at(7, 30))
        self.assertTrue(all("ज़रूरी" in m[2] for m in self.tg.to(SON) + self.tg.to(DAUGHTER)))
        self.assertEqual(len(self.tg.to(SON)), 1)
        self.assertEqual(self.api("GET /households/{id}", hid=hid)[1]["state"], "family_alerted")
        app.run_tick(at(7, 35))
        self.assertEqual(len(self.tg.to(SON)), 1)  # alerted once, not every tick

        # Dadi finally taps the button: family gets the relief message.
        self.tg.sent.clear()
        self.telegram({"callback_query": {"id": "cb1", "data": f"ok:{hid}", "message": {"chat": {"id": ELDER}}}})
        self.assertIn("राहत", self.tg.to(SON)[0][2])
        self.assertEqual(self.api("GET /households/{id}", hid=hid)[1]["state"], "ok")

    def test_elder_can_reply_by_typing(self):
        _, body = self.api("POST /households", {"elder_name": "Nana", "language": "en"})
        hid = body["household_id"]
        self.message(ELDER, f"/start e_{hid}")
        self.message(SON, f"/start f_{hid}")
        app.run_tick(at(7, 0))
        self.tg.sent.clear()
        self.message(ELDER, "Theek hoon beta")
        self.assertIn("confirmed they are OK", self.tg.to(SON)[0][2])

    def test_not_ok_reply_alerts_family_immediately(self):
        _, body = self.api("POST /households", {"elder_name": "Dadi"})
        hid = body["household_id"]
        self.message(ELDER, f"/start e_{hid}")
        self.message(SON, f"/start f_{hid}")
        app.run_tick(at(7, 0))
        self.tg.sent.clear()
        self.message(ELDER, "theek nahi hoon")
        self.assertIn("ठीक नहीं", self.tg.to(SON)[0][2])
        self.assertIsNotNone(self.store.get(hid).get("pending_since"))  # NOT marked ok
        self.assertEqual(self.api("GET /households/{id}", hid=hid)[1]["state"], "family_alerted")

    def test_only_the_elder_can_press_ok(self):
        _, body = self.api("POST /households", {"elder_name": "Dadi"})
        hid = body["household_id"]
        self.message(ELDER, f"/start e_{hid}")
        app.run_tick(at(7, 0))
        self.telegram({"callback_query": {"id": "x", "data": f"ok:{hid}", "message": {"chat": {"id": 999}}}})
        self.assertIsNotNone(self.store.get(hid).get("pending_since"))

    def test_simulate_for_demo(self):
        _, body = self.api("POST /households", {"elder_name": "Dadi"})
        hid = body["household_id"]
        self.assertEqual(self.api("POST /households/{id}/simulate", {"step": "morning"}, hid)[0], 409)
        self.message(ELDER, f"/start e_{hid}")
        self.message(SON, f"/start f_{hid}")
        status, view = self.api("POST /households/{id}/simulate", {"step": "escalate"}, hid)
        self.assertEqual(status, 200)
        self.assertEqual(view["state"], "family_alerted")

    def test_bad_input_and_secret(self):
        self.assertEqual(self.api("POST /households", {"elder_name": ""})[0], 400)
        self.assertEqual(self.api("GET /households/{id}", hid="nope")[0], 404)
        self.assertEqual(self.telegram({"message": {}}, secret="wrong"), 401)


if __name__ == "__main__":
    unittest.main()
