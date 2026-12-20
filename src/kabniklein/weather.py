"""Open-Meteo client (free, no API key for non-commercial use). Weather data by Open-Meteo.com, CC BY 4.0."""
import json
import urllib.parse
import urllib.request

FIELDS = "visibility,temperature_2m,dew_point_2m,wind_speed_10m"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HISTORICAL_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"


def _get(url, params, timeout=30):
    query = urllib.parse.urlencode(params, safe=",")
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": "kab-niklein-hackathon"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read())
    return data if isinstance(data, list) else [data]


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
    return [loc["hourly"] for loc in _get(FORECAST_URL, {**_points(corridor), "forecast_days": days})]


def historical_forecast(corridor, start_date, end_date):
    """What the forecast models said at the time, for replaying a past fog morning."""
    params = {**_points(corridor), "start_date": start_date, "end_date": end_date}
    return [loc["hourly"] for loc in _get(HISTORICAL_URL, params)]
