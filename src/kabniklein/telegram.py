"""Minimal Telegram Bot API client using only the standard library."""
import json
import urllib.request
import uuid

API = "https://api.telegram.org/bot{token}/{method}"


class Telegram:
    def __init__(self, token, timeout=10):
        self.token = token
        self.timeout = timeout

    def _post(self, method, data, content_type):
        request = urllib.request.Request(
            API.format(token=self.token, method=method),
            data=data,
            headers={"Content-Type": content_type},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read())

    def call(self, method, payload):
        return self._post(method, json.dumps(payload).encode(), "application/json")

    def send_message(self, chat_id, text, buttons=None):
        payload = {"chat_id": chat_id, "text": text}
        if buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": label, "callback_data": data}] for label, data in buttons]
            }
        return self.call("sendMessage", payload)

    def send_audio(self, chat_id, audio, title):
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("chat_id", str(chat_id)), ("title", title), ("performer", "Angithi Alert")):
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            )
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="message.mp3"\r\n'
                "Content-Type: audio/mpeg\r\n\r\n"
            ).encode()
            + audio
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        return self._post("sendAudio", b"".join(parts), f"multipart/form-data; boundary={boundary}")

    def answer_callback(self, callback_id, text=""):
        return self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
