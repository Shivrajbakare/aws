"""Observed weather: airport METAR reports, parsed from the raw report text.

Sources (verified December 2026):
- Iowa Environmental Mesonet (IEM) ASOS/METAR archive, primary. It has years of history and
  returns the raw METAR. Its `vsby` column is in miles (0.06 mi for a reported "0100" m), so we
  parse metres from the raw report instead. IEM throttles to about 1 request per second per IP.
- aviationweather.gov Data API, fallback for recent hours. It keeps the last 30 days, allows 100
  requests per minute, returns the raw METAR (`rawOb`) and when it was received (`receiptTime`).

Nothing here invents a value: a report without a readable visibility is kept, flagged
`no_visibility`, and excluded from scoring."""
import csv
import datetime as dt
import http.client
import io
import json
import re
import time
import urllib.parse

from .errors import ServiceUnavailable

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
AWC_URL = "https://aviationweather.gov/api/data/metar"
USER_AGENT = "kab-niklein-validation/1.0 (hackathon project)"
MILE_M = 1609.344
TEN_KM = 10000

# Quality-control flags that make a report unusable for scoring. Others are informational.
EXCLUDING_FLAGS = {"no_visibility", "time_mismatch", "unparseable"}

_WIND = re.compile(r"^(VRB|\d{3})(\d{2,3})(G\d{2,3})?(KT|MPS|KMH)$")
_VARIABLE = re.compile(r"^\d{3}V\d{3}$")
_METRIC_VIS = re.compile(r"^(\d{4})(NDV)?$")
_STATUTE_VIS = re.compile(r"^(M|P)?(\d+)?(?:(\d)/(\d{1,2}))?SM$")
_TEMP = re.compile(r"^(M?\d{2})/(M?\d{2})?$")
_WX = re.compile(r"^(\+|-|VC)?(MI|PR|BC|DR|BL|SH|TS|FZ)?((DZ|RA|SN|SG|IC|PL|GR|GS|UP|BR|FG|FU|VA|DU|SA|HZ|PY|PO|SQ|FC|SS|DS)+)$")
_TIME = re.compile(r"^(\d{2})(\d{2})(\d{2})Z$")
_TREND = {"NOSIG", "BECMG", "TEMPO", "RMK"}
OBSCURATION = ("FG", "BR", "HZ", "FU", "DU", "SA")


def _celsius(token):
    return -int(token[1:]) if token.startswith("M") else int(token)


def parse_metar(raw):
    """Parse the parts of a METAR we use. Returns a dict; values missing from the report are None.
    Only the observation part is read, never the trend (BECMG/TEMPO) or remarks."""
    out = {"type": "METAR", "corrected": False, "station": None, "day": None, "hour": None, "minute": None,
           "visibility_m": None, "visibility_ge": False, "visibility_from": None, "wx": [],
           "temperature_c": None, "dew_point_c": None, "wind_kmh": None}
    tokens = (raw or "").split()
    if not tokens:
        return out
    i = 0
    if tokens[0] in ("METAR", "SPECI"):
        out["type"] = tokens[0]
        i = 1
    if i < len(tokens) and tokens[i] == "COR":
        out["corrected"], i = True, i + 1
    if i < len(tokens):
        out["station"], i = tokens[i], i + 1
    if i < len(tokens) and _TIME.match(tokens[i]):
        d, h, m = _TIME.match(tokens[i]).groups()
        out.update(day=int(d), hour=int(h), minute=int(m))
        i += 1
    pending_whole = None
    for token in tokens[i:]:
        if token in _TREND:
            break
        if token in ("COR", "AUTO"):
            out["corrected"] = out["corrected"] or token == "COR"
            continue
        wind = _WIND.match(token)
        if wind and out["wind_kmh"] is None:
            speed = int(wind.group(2))
            out["wind_kmh"] = round(speed * {"KT": 1.852, "MPS": 3.6, "KMH": 1.0}[wind.group(4)], 1)
            continue
        if _VARIABLE.match(token):
            continue
        if token == "CAVOK" and out["visibility_m"] is None:
            out.update(visibility_m=TEN_KM, visibility_ge=True, visibility_from="cavok")
            continue
        metric = _METRIC_VIS.match(token)
        if metric and out["visibility_m"] is None:
            metres = int(metric.group(1))
            out.update(visibility_m=TEN_KM if metres >= 9999 else metres, visibility_ge=metres >= 9999,
                       visibility_from="metar_m")
            continue
        if token.isdigit() and len(token) == 1 and out["visibility_m"] is None:
            pending_whole = int(token)  # "1 1/2SM"
            continue
        statute = _STATUTE_VIS.match(token)
        if statute and out["visibility_m"] is None:
            prefix, whole, num, den = statute.groups()
            miles = float(whole or 0) + (int(num) / int(den) if num else 0) + (pending_whole or 0)
            metres = round(miles * MILE_M)
            out.update(visibility_m=min(metres, TEN_KM), visibility_ge=prefix == "P" or metres >= TEN_KM,
                       visibility_from="metar_sm")
            continue
        temp = _TEMP.match(token)
        if temp and out["temperature_c"] is None:
            out["temperature_c"] = _celsius(temp.group(1))
            out["dew_point_c"] = _celsius(temp.group(2)) if temp.group(2) else None
            continue
        wx = _WX.match(token)
        if wx:
            out["wx"].append(token)
        pending_whole = None
    return out


def _quality_flags(rec, parsed, obs_time):
    flags = []
    if rec["visibility_m"] is None:
        flags.append("no_visibility")
    if parsed["hour"] is not None and (parsed["day"], parsed["hour"], parsed["minute"]) != (obs_time.day, obs_time.hour, obs_time.minute):
        flags.append("time_mismatch")
    if rec["visibility_ge"]:
        flags.append("vis_ge_10km")
    wx = " ".join(rec["wx"])
    if "FG" in wx and rec["visibility_m"] is not None and rec["visibility_m"] >= 1000 and not any(
            w.startswith(("MI", "BC", "PR", "VC")) for w in rec["wx"]):
        flags.append("fog_reported_with_vis_ge_1km")
    if rec["visibility_m"] is not None and rec["visibility_m"] < 1000 and not any(o in wx for o in OBSCURATION + ("RA", "SN", "DZ", "TS")):
        flags.append("low_vis_without_obscuration_code")
    if rec["temperature_c"] is not None and rec["dew_point_c"] is not None and rec["dew_point_c"] > rec["temperature_c"]:
        flags.append("dew_point_above_temperature")
    return flags


def make_record(station, obs_time, raw, source, retrieved_at, receipt_time=None, source_vis_m=None):
    """One normalised observation. obs_time: aware UTC datetime from the source's own timestamp."""
    parsed = parse_metar(raw)
    rec = {
        "station": station,
        "obs_time": obs_time.strftime("%Y-%m-%dT%H:%MZ"),
        "type": parsed["type"],
        "corrected": parsed["corrected"],
        "visibility_m": parsed["visibility_m"],
        "visibility_ge": parsed["visibility_ge"],
        "visibility_from": parsed["visibility_from"],
        "wx": parsed["wx"],
        "temperature_c": parsed["temperature_c"],
        "dew_point_c": parsed["dew_point_c"],
        "wind_kmh": parsed["wind_kmh"],
        "raw": raw,
        "source": source,
        "retrieved_at": retrieved_at,
        "receipt_time": receipt_time,
    }
    flags = _quality_flags(rec, parsed, obs_time)
    if parsed["station"] and parsed["station"] != station:
        flags.append("unparseable")
    if source_vis_m is not None and rec["visibility_m"] is not None and not rec["visibility_ge"]:
        if abs(source_vis_m - rec["visibility_m"]) > max(100, 0.25 * rec["visibility_m"]):
            flags.append("source_visibility_disagrees")
    rec["qc"] = flags
    rec["usable"] = not (set(flags) & EXCLUDING_FLAGS)
    return rec


def _http(url, timeout=25, attempts=2):
    """GET a URL as text. Uses http.client, not urllib: urllib always sends "Connection: close",
    and IEM then cuts its streamed CSV off after about 3 seconds (verified December 2026)."""
    parts = urllib.parse.urlsplit(url)
    for attempt in range(attempts):
        connection = http.client.HTTPSConnection(parts.netloc, timeout=timeout)
        try:
            connection.request("GET", f"{parts.path}?{parts.query}", headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
            response = connection.getresponse()
            body = response.read()
            if response.status != 200:
                raise ServiceUnavailable(f"HTTP {response.status}")
            return body.decode("utf-8", errors="replace")
        except Exception as error:  # noqa: BLE001 - network errors and cut-off responses alike
            if attempt + 1 < attempts:
                time.sleep(2 * (attempt + 1))  # IEM throttles to ~1 request/s per IP
                continue
            raise ServiceUnavailable("The METAR archive did not answer.") from error
        finally:
            connection.close()
    raise ServiceUnavailable("The METAR archive did not answer.")  # pragma: no cover


def _utc_now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iem_csv(text, retrieved_at):
    """IEM `onlycomma` CSV with columns station, valid (UTC), vsby, metar."""
    records = []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "metar" not in reader.fieldnames or "valid" not in reader.fieldnames:
        raise ServiceUnavailable("The METAR archive sent an unexpected format.")
    for row in reader:
        try:
            obs_time = dt.datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
        except (KeyError, ValueError, TypeError):
            continue
        raw = (row.get("metar") or "").strip()
        if not raw or raw == "M":
            continue
        vsby = row.get("vsby")
        try:
            source_vis = round(float(vsby) * MILE_M) if vsby not in (None, "", "M", "T") else None
        except ValueError:
            source_vis = None
        records.append(make_record(row.get("station", ""), obs_time, raw, "iem", retrieved_at, source_vis_m=source_vis))
    return records


def fetch_iem(stations, start, end, attempts=2):
    """All METAR and SPECI reports between two aware UTC datetimes."""
    params = [("station", s) for s in stations] + [
        ("data", "metar"), ("data", "vsby"), ("tz", "Etc/UTC"), ("format", "onlycomma"),
        ("missing", "M"), ("trace", "T"), ("report_type", "3"), ("report_type", "4"),
        ("year1", start.year), ("month1", start.month), ("day1", start.day),
        ("year2", (end + dt.timedelta(days=1)).year), ("month2", (end + dt.timedelta(days=1)).month),
        ("day2", (end + dt.timedelta(days=1)).day),
    ]
    text = _http(f"{IEM_URL}?{urllib.parse.urlencode(params)}", timeout=60, attempts=attempts)
    records = parse_iem_csv(text, _utc_now_iso())
    lo, hi = start.strftime("%Y-%m-%dT%H:%MZ"), end.strftime("%Y-%m-%dT%H:%MZ")
    return [r for r in records if lo <= r["obs_time"] <= hi]


def parse_awc_json(text, retrieved_at):
    try:
        items = json.loads(text)
    except ValueError as error:
        raise ServiceUnavailable("aviationweather.gov sent a response we could not read.") from error
    if not isinstance(items, list):
        raise ServiceUnavailable("aviationweather.gov sent an unexpected format.")
    records = []
    for item in items:
        try:
            obs_time = dt.datetime.strptime(item["reportTime"][:16], "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
            raw = item["rawOb"].strip()
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        visib = item.get("visib")
        source_vis = None
        if isinstance(visib, (int, float)):
            source_vis = round(visib * MILE_M)
        records.append(make_record(item.get("icaoId", ""), obs_time, raw, "aviationweather.gov", retrieved_at,
                                   receipt_time=item.get("receiptTime"), source_vis_m=source_vis))
    return records


def fetch_awc(stations, hours=36):
    query = urllib.parse.urlencode({"ids": ",".join(stations), "format": "json", "hours": hours})
    return parse_awc_json(_http(f"{AWC_URL}?{query}"), _utc_now_iso())


def fetch_recent(stations, hours=36, now=None):
    """Recent reports: IEM first, aviationweather.gov if IEM fails. Returns (records, source)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    try:
        return fetch_iem(stations, now - dt.timedelta(hours=hours), now), "iem"
    except ServiceUnavailable:
        return fetch_awc(stations, hours), "aviationweather.gov"


def _rank(rec):
    """Which of two reports for the same station and time to keep: usable first, then a
    correction (COR), then the earliest retrieved (archived records are never rewritten otherwise)."""
    return (rec["usable"], rec["corrected"])


def merge(existing, incoming):
    """Deduplicate on (station, time, type). Returns (merged list sorted by time, changed?)."""
    by_key = {(r["station"], r["obs_time"], r["type"]): r for r in existing}
    changed = False
    for rec in incoming:
        key = (rec["station"], rec["obs_time"], rec["type"])
        old = by_key.get(key)
        if old is None or _rank(rec) > _rank(old):
            by_key[key] = rec
            changed = True
    return sorted(by_key.values(), key=lambda r: (r["obs_time"], r["type"])), changed


MATCH_WINDOW_MIN = 20


def match_hour(records, valid_time):
    """The report that stands for the weather at a forecast's valid hour (aware UTC): the usable
    report closest in time within +-20 minutes, routine METAR preferred over SPECI at equal distance.
    None when there is no such report (a missing observation, never a 'clear' one)."""
    best, best_key = None, None
    for rec in records:
        if not rec["usable"]:
            continue
        obs = dt.datetime.strptime(rec["obs_time"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
        gap = abs((obs - valid_time).total_seconds()) / 60
        if gap > MATCH_WINDOW_MIN:
            continue
        key = (gap, rec["type"] != "METAR", not rec["corrected"])
        if best_key is None or key < best_key:
            best, best_key = rec, key
    return best
