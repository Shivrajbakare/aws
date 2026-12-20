"""Amazon Polly: read the advice aloud in Hindi, for drivers who listen rather than read charts."""
import base64

_client = None


def speak_hindi(text):
    """Return base64 MP3. Kajal (neural) speaks Hindi and Indian English, so place names work too."""
    global _client
    if _client is None:
        import boto3

        _client = boto3.client("polly")
    try:
        response = _client.synthesize_speech(Text=text, OutputFormat="mp3", VoiceId="Kajal",
                                             Engine="neural", LanguageCode="hi-IN")
    except Exception:  # noqa: BLE001 - fall back to the standard voice
        response = _client.synthesize_speech(Text=text, OutputFormat="mp3", VoiceId="Aditi",
                                             Engine="standard", LanguageCode="hi-IN")
    return base64.b64encode(response["AudioStream"].read()).decode()
