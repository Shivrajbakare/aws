"""Open-Meteo client (free, no API key for non-commercial use). Weather data by Open-Meteo.com, CC BY 4.0."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .errors import ServiceUnavailable

FIELDS = "visibility,temperature_2m,dew_point_2m,wind_speed_10m"
REQUIRED = ("time",) + tuple(FIELDS.split(","))
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HISTORICAL_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"

# The API Lambda has a 30 s budget that also covers Amazon Location calls, so a slow
# Open-Meteo must fail fast: two attempts of at most TIMEOUT_S each, with a short pause.
TIMEOUT_S = 9
RETRY_PAUSE_S = 1.5


class ForecastUnavailable(ServiceUnavailable):
    """Open-Meteo did not answer, rate-limited us, or answered with something unusable."""


def _retryable(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code == 429 or error.code >= 500
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError))


def _get(url, params, timeout=TIMEOUT_S, attempts=2):
    query = urllib.parse.urlencode(params, safe=",")
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "kab-niklein-hackathon"})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read())
            return data if isinstance(data, list) else [data]
        except ValueError as error:  # invalid JSON
            raise ForecastUnavailable("Open-Meteo sent a response we could not read.") from error
        except Exception as error:  # noqa: BLE001 - classified below
            if attempt + 1 < attempts and _retryable(error):
                time.sleep(RETRY_PAUSE_S * (attempt + 1))
                continue
            if isinstance(error, urllib.error.HTTPError) and error.code == 429:
                raise ForecastUnavailable("The weather service is busy (rate limit). Try again in a few minutes.") from error
            raise ForecastUnavailable("The weather service did not answer. Try again in a minute.") from error
    raise ForecastUnavailable("The weather service did not answer.")  # pragma: no cover - loop always returns/raises


def validate(locations, expected):
    """Every location must carry every field, with one value per hour. A short or ragged
    response would otherwise attach one stretch's weather to another stretch of road."""
    if not isinstance(locations, list) or len(locations) != expected:
        raise ForecastUnavailable(f"Expected forecasts for {expected} points, got {len(locations) if isinstance(locations, list) else 0}.")
    hourly_list = []
    length = None
    for loc in locations:
        hourly = loc.get("hourly") if isinstance(loc, dict) else None
        if not isinstance(hourly, dict) or any(not isinstance(hourly.get(k), list) for k in REQUIRED):
            raise ForecastUnavailable("The weather forecast is missing fields.")
        n = len(hourly["time"])
        if n == 0 or any(len(hourly[k]) != n for k in REQUIRED) or (length is not None and n != length):
            raise ForecastUnavailable("The weather forecast has uneven hourly series.")
        length = n
        hourly_list.append(hourly)
    return hourly_list


def _points(corridor):
    segments = corridor["segments"]
    return {
        "latitude": ",".join(str(s["lat"]) for s in segments),
        "longitude": ",".join(str(s["lon"]) for s in segments),
        "hourly": FIELDS,
        "timezone": "Asia/Kolkata",
    }


def forecast(corridor, days=3):
    """Hourly forecast for every segment, starting today 00:00 IST."""
    data = _get(FORECAST_URL, {**_points(corridor), "forecast_days": days})
    return validate(data, len(corridor["segments"]))


def historical_forecast(corridor, start_date, end_date):
    """What the forecast models said at the time, for replaying a past fog morning."""
    params = {**_points(corridor), "start_date": start_date, "end_date": end_date}
    return validate(_get(HISTORICAL_URL, params, timeout=60), len(corridor["segments"]))
