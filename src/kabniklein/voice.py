"""Amazon Polly text-to-speech, so elders who can't read well can listen instead."""
import logging

log = logging.getLogger(__name__)

LANGUAGE_CODES = {"hi": "hi-IN", "en": "en-IN"}


class PollyVoice:
    def __init__(self, voice_id="Kajal"):
        self.voice_id = voice_id
        self._client = None

    @property
    def client(self):
        if self._client is None:
            import boto3

            self._client = boto3.client("polly")
        return self._client

    def synth(self, text, language):
        """Return MP3 bytes. Tries the neural voice, then falls back to the standard Aditi voice."""
        attempts = [(self.voice_id, "neural"), ("Aditi", "standard")]
        for voice_id, engine in attempts:
            try:
                response = self.client.synthesize_speech(
                    Text=text,
                    OutputFormat="mp3",
                    VoiceId=voice_id,
                    Engine=engine,
                    LanguageCode=LANGUAGE_CODES.get(language, "hi-IN"),
                )
                return response["AudioStream"].read()
            except Exception:  # noqa: BLE001 - try the next voice
                log.warning("Polly failed with voice=%s engine=%s", voice_id, engine, exc_info=True)
        return None
