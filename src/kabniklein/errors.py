"""Errors shared by the modules that call outside services."""


class ServiceUnavailable(Exception):
    """Amazon Location, Amazon Polly or Open-Meteo failed or is not reachable.
    Not the user's fault: the API answers 503 with this message."""
