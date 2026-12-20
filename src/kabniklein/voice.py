"""Amazon Polly: read the advice aloud in Hindi, for drivers who listen rather than read charts."""
import base64
import re

from .errors import ServiceUnavailable

_client = None

# Only the neural voice being unavailable is worth a second try with the standard voice.
# Throttling or an outage would just fail twice (and bill twice).
_FALLBACK_CODES = {"EngineNotSupportedException", "LanguageNotSupportedException", "ValidationException"}

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_LETTER = re.compile(r"[^\W\d_]")


def is_hindi_advice(text):
    """/api/speak is public. To keep it from being used as a free general-purpose voice
    service, accept only text that is mostly Hindi, like the advice the page writes."""
    letters = _LETTER.findall(text)
    return bool(letters) and len(_DEVANAGARI.findall(text)) >= 0.6 * len(letters)


def _polly():
    global _client
    if _client is None:
        try:
            import boto3
        except ImportError as error:
            raise ServiceUnavailable("Hindi voice needs Amazon Polly, which isn't configured here.") from error
        _client = boto3.client("polly")
    return _client


def _code(error):
    response = getattr(error, "response", None)
    return response.get("Error", {}).get("Code") if isinstance(response, dict) else None


def synthesize_hindi(text):
    """Return MP3 bytes. Kajal (neural) speaks Hindi and Indian English, so place names work too."""
    client = _polly()
    try:
        response = client.synthesize_speech(Text=text, OutputFormat="mp3", VoiceId="Kajal",
                                            Engine="neural", LanguageCode="hi-IN")
    except Exception as error:  # noqa: BLE001
        if _code(error) not in _FALLBACK_CODES:
            raise ServiceUnavailable("The Hindi voice isn't available right now.") from error
        try:
            response = client.synthesize_speech(Text=text, OutputFormat="mp3", VoiceId="Aditi",
                                                Engine="standard", LanguageCode="hi-IN")
        except Exception as second:  # noqa: BLE001
            raise ServiceUnavailable("The Hindi voice isn't available right now.") from second
    return response["AudioStream"].read()


def speak_hindi(text):
    """Return base64 MP3 (kept for callers of the original API)."""
    return base64.b64encode(synthesize_hindi(text)).decode()
