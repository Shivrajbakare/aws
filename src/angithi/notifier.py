"""Sends reminders, check-ins and alerts over Telegram (text + Polly voice) and optional SMS."""
import logging
import re

from .messages import t

log = logging.getLogger(__name__)

EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]")


def speakable(text):
    return EMOJI.sub("", text).strip()


class SnsSms:
    """SMS through Amazon SNS. Sending to Indian numbers needs TRAI DLT registration."""

    def __init__(self):
        import boto3

        self.client = boto3.client("sns")

    def send(self, phone, text):
        self.client.publish(
            PhoneNumber=phone,
            Message=text,
            MessageAttributes={"AWS.SNS.SMS.SMSType": {"DataType": "String", "StringValue": "Transactional"}},
        )


class Notifier:
    def __init__(self, telegram, voice=None, sms=None):
        self.tg = telegram
        self.voice = voice
        self.sms = sms

    # ---- elder ---------------------------------------------------------
    def _to_elder(self, hh, key, with_button=False, speak=True):
        lang = hh["language"]
        text = t(lang, key, name=hh["elder_name"])
        buttons = [(t(lang, "ok_button"), f"ok:{hh['id']}")] if with_button else None
        self.tg.send_message(hh["elder_chat_id"], text, buttons)
        if speak:
            self._speak(hh["elder_chat_id"], text, lang)

    def _speak(self, chat_id, text, lang):
        if not self.voice:
            return
        try:
            audio = self.voice.synth(speakable(text), lang)
            if audio:
                self.tg.send_audio(chat_id, audio, "Angithi Alert")
        except Exception:  # noqa: BLE001 - the text already went out
            log.warning("Voice message failed", exc_info=True)

    def night(self, hh):
        self._to_elder(hh, "night")

    def morning(self, hh):
        self._to_elder(hh, "morning", with_button=True)

    def nudge(self, hh):
        self._to_elder(hh, "nudge", with_button=True)

    def thanks(self, hh):
        self._to_elder(hh, "thanks", speak=False)

    # ---- family --------------------------------------------------------
    def _to_family(self, hh, text, sms=False):
        delivered = 0
        for chat_id in hh.get("family_chat_ids", []):
            try:
                self.tg.send_message(chat_id, text)
                delivered += 1
            except Exception:  # noqa: BLE001 - keep trying the others
                log.error("Family Telegram message failed for chat %s", chat_id, exc_info=True)
        if sms and self.sms:
            for phone in hh.get("family_phones", []):
                try:
                    self.sms.send(phone, text)
                    delivered += 1
                except Exception:  # noqa: BLE001
                    log.error("Family SMS failed", exc_info=True)
        return delivered

    def escalate(self, hh, minutes):
        text = t(hh["language"], "family_alert", name=hh["elder_name"], minutes=minutes)
        delivered = self._to_family(hh, text, sms=True)
        if delivered == 0:
            raise RuntimeError(f"Alert for household {hh['id']} reached nobody")

    def not_well(self, hh):
        """The elder said they are NOT ok or asked for help: tell the family right away."""
        lang = hh["language"]
        self._to_family(hh, t(lang, "family_not_well", name=hh["elder_name"]), sms=True)
        self.tg.send_message(hh["elder_chat_id"], t(lang, "help_coming", name=hh["elder_name"]))

    def family_ok(self, hh, time_text, after_alert):
        key = "family_ok_after_alert" if after_alert else "family_ok"
        self._to_family(hh, t(hh["language"], key, name=hh["elder_name"], time=time_text))

    # ---- linking -------------------------------------------------------
    def reply(self, chat_id, language, key, **values):
        self.tg.send_message(chat_id, t(language, key, **values))
