"""
ml_engine.py
------------
Core machine-learning + data pipeline for the weather prediction app.

Data source: Open-Meteo (https://open-meteo.com/) - free, no API key required.
  - Geocoding API     : resolve a place name to latitude/longitude
  - Archive API       : historical daily weather (used to TRAIN the ML model)
  - Forecast API      : live short-term forecast (used as a comparison / blend
                         signal so the app returns the most reliable numbers)

Pipeline:
  1. geocode()            -> turn "Hyderabad" into (lat, lon)
  2. fetch_historical()   -> ~2 years of daily weather for that location
  3. engineer_features()  -> cyclical day-of-year encoding + rolling lags
  4. train_models()       -> one RandomForestRegressor per target variable
  5. fetch_live_forecast()-> Open-Meteo's own 7-day forecast for comparison
  6. predict_next_days()  -> ML model's own 7-day prediction
  7. blend_predictions()  -> weighted combination of ML + live forecast
  8. disaster_risk() / advisories() -> rule-based interpretation layer
"""

import copy
import logging
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Optional

import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
POSTAL_GEOCODE_URL = "https://photon.komoot.io/api/"
REVERSE_GEOCODE_URL = "https://photon.komoot.io/reverse"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

DAILY_VARS = [
    "temperature_2m_max",
    "temperature_2m_min",
    "precipitation_sum",
    "windspeed_10m_max",
]

DAILY_CONTEXT_VARS = ["weather_code", "sunrise", "sunset"]
HOURLY_VARS = [
    "temperature_2m",
    "precipitation",
    "precipitation_probability",
    "windspeed_10m",
    "wind_direction_10m",
    "uv_index",
    "weather_code",
]

LIVE_DAILY_VARS = DAILY_VARS + [
    "weather_code",
    "sunrise",
    "sunset",
    "precipitation_probability_max",
    "wind_direction_10m_dominant",
    "uv_index_max",
]

TARGETS = DAILY_VARS  # we train one model per one of these

# Simple in-memory cache so we don't retrain on every single request.
# Keyed by rounded (lat, lon); value = (timestamp, models, history_df)
_MODEL_CACHE = {}
CACHE_TTL_SECONDS = 60 * 60 * 6  # 6 hours
GEOCODE_CACHE_TTL_SECONDS = 60 * 60
FORECAST_CACHE_TTL_SECONDS = 5 * 60
REQUEST_TIMEOUT = (4, 12)
REQUEST_RETRIES = 1
MAX_RETRY_AFTER_SECONDS = 5
MAX_REQUEST_CACHE_ENTRIES = 256

_REQUEST_CACHE = OrderedDict()
_REQUEST_CACHE_INFLIGHT = {}
_REQUEST_CACHE_LOCK = threading.Lock()


class WeatherEngineError(Exception):
    def __init__(self, message: str, status_code: int = 422, code: str = "WEATHER_ERROR"):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def _request_with_retries(url: str, **kwargs):
    """Make a bounded provider request, retrying only transient failures."""
    kwargs.setdefault("timeout", REQUEST_TIMEOUT)
    for attempt in range(REQUEST_RETRIES + 1):
        try:
            response = requests.get(url, **kwargs)
        except (requests.Timeout, requests.ConnectionError):
            if attempt >= REQUEST_RETRIES:
                raise
            time.sleep(min(0.25 * (2 ** attempt), 1))
            continue

        if response.status_code == 429 or response.status_code in (500, 502, 503, 504):
            if attempt < REQUEST_RETRIES:
                delay = min(0.25 * (2 ** attempt), 1)
                retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
                time.sleep(max(delay, retry_after))
                continue
        return response

    raise RuntimeError("Provider retry loop ended unexpectedly.")


def _retry_after_seconds(value: Optional[str]) -> float:
    if not value:
        return 0
    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return 0
    return min(max(seconds, 0), MAX_RETRY_AFTER_SECONDS)


def _decode_response(response, service: str) -> dict:
    try:
        payload = response.json()
    except ValueError as exc:
        raise WeatherEngineError(
            f"The {service} service returned an invalid response.",
            status_code=502,
            code="PROVIDER_INVALID_RESPONSE",
        ) from exc
    if not isinstance(payload, dict):
        raise WeatherEngineError(
            f"The {service} service returned an invalid response.",
            status_code=502,
            code="PROVIDER_INVALID_RESPONSE",
        )
    return payload


def _get_cached_value(key, ttl_seconds: int, loader):
    now = time.monotonic()
    with _REQUEST_CACHE_LOCK:
        cached = _REQUEST_CACHE.get(key)
        if cached and cached[0] > now:
            _REQUEST_CACHE.move_to_end(key)
            return copy.deepcopy(cached[1])
        pending = _REQUEST_CACHE_INFLIGHT.get(key)
        is_owner = pending is None
        if is_owner:
            pending = {"event": threading.Event(), "value": None, "error": None}
            _REQUEST_CACHE_INFLIGHT[key] = pending

    if not is_owner:
        pending["event"].wait()
        if pending["error"] is not None:
            raise pending["error"]
        return copy.deepcopy(pending["value"])

    try:
        value = loader()
    except Exception as exc:
        with _REQUEST_CACHE_LOCK:
            pending["error"] = exc
            _REQUEST_CACHE_INFLIGHT.pop(key, None)
            pending["event"].set()
        raise

    with _REQUEST_CACHE_LOCK:
        pending["value"] = copy.deepcopy(value)
        _REQUEST_CACHE[key] = (time.monotonic() + ttl_seconds, pending["value"])
        _REQUEST_CACHE.move_to_end(key)
        while len(_REQUEST_CACHE) > MAX_REQUEST_CACHE_ENTRIES:
            _REQUEST_CACHE.popitem(last=False)
        _REQUEST_CACHE_INFLIGHT.pop(key, None)
        pending["event"].set()
    return copy.deepcopy(value)


def parse_coordinates(query: str):
    """Recognize a latitude/longitude pair entered instead of a place name."""
    match = re.fullmatch(
        r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*[,;\s]\s*"
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*",
        query,
    )
    if not match:
        return None

    lat, lon = map(float, match.groups())
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("Latitude must be between -90 and 90 and longitude between -180 and 180.")
    return lat, lon


def geocode(query: str, count: int = 5):
    """Resolve a free-text place name to a list of candidate locations."""
    normalized_query = " ".join(query.casefold().split())
    return _get_cached_value(
        ("geocode", normalized_query, count),
        GEOCODE_CACHE_TTL_SECONDS,
        lambda: _geocode_uncached(query, count),
    )


def _geocode_uncached(query: str, count: int = 5):
    coordinates = parse_coordinates(query)
    if coordinates:
        lat, lon = coordinates
        try:
            location = _reverse_geocode(lat, lon)
        except (requests.RequestException, ValueError) as exc:
            logging.warning("Reverse geocoding failed for coordinates %s, %s: %s", lat, lon, exc)
            location = None
        location = location or {
            "name": f"{lat:.4f}, {lon:.4f}",
            "admin1": None,
            "admin2": None,
            "country": None,
        }
        return [{**location, "lat": lat, "lon": lon}]

    query_parts = [part.strip() for part in query.split(",") if part.strip()]
    if any(character.isdigit() for character in query):
        postal_results = _geocode_postal_code(query)
        if postal_results:
            return _filter_geocode_results(postal_results, query_parts, match_name=False)
        if query_parts and query_parts[0].isdigit():
            return []

    results = _geocode_results(query, count)
    if not results and len(query_parts) > 1:
        results = _geocode_results(query_parts[0], count)
    if not results:
        results = _geocode_photon_places(query, count)
        return _filter_geocode_results(results, query_parts)
    results = [
        {
            "name": r.get("name"),
            "admin1": r.get("admin1"),
            "admin2": r.get("admin2"),
            "country": r.get("country"),
            "lat": r.get("latitude"),
            "lon": r.get("longitude"),
        }
        for r in results
    ]
    return _filter_geocode_results(results, query_parts)


def _filter_geocode_results(results: list, query_parts: list, match_name: bool = True) -> list:
    if not results or not query_parts:
        return results

    if match_name:
        requested_name = _normalize_place_name(query_parts[0])
        exact_name_results = [
            result for result in results
            if _normalize_place_name(result.get("name") or "") == requested_name
        ]
        if exact_name_results:
            results = exact_name_results

    for part in query_parts[1:]:
        qualifier = _normalize_place_name(part)
        results = [
            result for result in results
            if any(
                _normalize_place_name(result.get(field) or "") == qualifier
                for field in ("country", "admin1", "admin2")
            )
        ]
        if not results:
            break
    return results


def _geocode_postal_code(query: str) -> list:
    return _geocode_photon(query, limit=20, postal_only=True)


def _reverse_geocode(lat: float, lon: float) -> Optional[dict]:
    response = _request_with_retries(
        REVERSE_GEOCODE_URL,
        params={"lat": lat, "lon": lon, "lang": "en"},
        headers={"User-Agent": "Fieldglass Weather App/1.0"},
    )
    response.raise_for_status()
    features = (_decode_response(response, "Location search").get("features") or [])
    if not features:
        return None
    properties = features[0].get("properties", {})
    return {
        "name": properties.get("city") or properties.get("locality") or properties.get("name"),
        "admin1": properties.get("state"),
        "admin2": properties.get("district") or properties.get("county"),
        "country": properties.get("country"),
        "postcode": properties.get("postcode"),
    }


def _geocode_photon_places(query: str, count: int) -> list:
    return _geocode_photon(query, limit=count)


def _geocode_photon(query: str, limit: int, postal_only: bool = False) -> list:
    response = _request_with_retries(
        POSTAL_GEOCODE_URL,
        params={"q": query, "limit": limit, "lang": "en"},
        headers={"User-Agent": "Fieldglass Weather App/1.0"},
    )
    response.raise_for_status()
    features = (_decode_response(response, "Location search").get("features") or [])
    if postal_only:
        postal_features = [
            feature for feature in features
            if _matches_postal_code(feature.get("properties", {}), query)
        ]
        features = postal_features
    else:
        features = [
            feature for feature in features
            if feature.get("properties", {}).get("osm_key") == "place"
            and feature.get("properties", {}).get("osm_value")
            in {"city", "town", "village", "hamlet", "suburb", "municipality", "quarter", "locality"}
        ]
    if not features:
        return []

    results = []
    seen = set()
    for feature in features:
        properties = feature.get("properties", {})
        coordinates = feature.get("geometry", {}).get("coordinates") or []
        if len(coordinates) < 2:
            continue
        longitude, latitude = coordinates[:2]
        if postal_only:
            postcode = properties.get("postcode") or properties.get("name") or ""
            key = ("postal", " ".join(str(postcode).casefold().split()), properties.get("country"))
        else:
            key = (round(latitude, 2), round(longitude, 2), properties.get("country"))
        if key in seen:
            continue
        seen.add(key)
        results.append({
            "name": properties.get("city") or properties.get("locality") or properties.get("name"),
            "admin1": properties.get("state"),
            "admin2": properties.get("district") or properties.get("county"),
            "country": properties.get("country"),
            "postcode": properties.get("postcode") or (
                properties.get("name") if properties.get("osm_value") == "postcode" else None
            ),
            "lat": latitude,
            "lon": longitude,
        })
    return results


def _matches_postal_code(properties: dict, query: str) -> bool:
    postal_query = query.split(",", maxsplit=1)[0].strip().casefold()
    candidates = [properties.get("postcode")]
    if properties.get("osm_value") == "postcode":
        candidates.append(properties.get("name"))
    return any(
        candidate
        and postal_query == " ".join(str(candidate).casefold().split())
        for candidate in candidates
    )


def _geocode_results(query: str, count: int) -> list:
    resp = _request_with_retries(
        GEOCODE_URL,
        params={"name": query, "count": count, "language": "en", "format": "json"},
    )
    resp.raise_for_status()
    data = _decode_response(resp, "Location search")
    if data.get("error"):
        raise WeatherEngineError(
            data.get("reason") or "The location search could not be completed.",
            status_code=502,
            code="LOCATION_SEARCH_FAILED",
        )
    return data.get("results") or []


def _normalize_place_name(value: str) -> str:
    normalized = " ".join(value.casefold().split())
    if normalized.startswith("the "):
        normalized = normalized[4:]
    return {
        "usa": "united states",
        "us": "united states",
        "uk": "united kingdom",
        "uae": "united arab emirates",
    }.get(normalized, normalized)


def fetch_historical(lat: float, lon: float, days_back: int = 730) -> pd.DataFrame:
    """Pull daily historical weather for the last `days_back` days."""
    end = date.today() - timedelta(days=2)  # archive API has a short reporting lag
    start = end - timedelta(days=days_back)

    resp = _request_with_retries(
        ARCHIVE_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "daily": ",".join(DAILY_VARS),
            "timezone": "auto",
        },
    )
    resp.raise_for_status()
    payload = _decode_response(resp, "Historical weather")

    if "daily" not in payload:
        raise WeatherEngineError(
            "Historical weather data unavailable for this location.",
            status_code=502,
            code="NO_HISTORICAL_DATA",
        )

    df = pd.DataFrame(payload["daily"])
    df["time"] = pd.to_datetime(df["time"])
    df = df.dropna(subset=TARGETS, how="all").reset_index(drop=True)
    return df


def fetch_live_forecast(lat: float, lon: float, days: int = 7) -> dict[str, Any]:
    """Pull Open-Meteo's own short-term forecast, used as a reliability check
    alongside the model trained on historical data."""
    cache_key = ("forecast", float(lat), float(lon), int(days))
    return _get_cached_value(
        cache_key,
        FORECAST_CACHE_TTL_SECONDS,
        lambda: _fetch_live_forecast_uncached(lat, lon, days),
    )


def _fetch_live_forecast_uncached(lat: float, lon: float, days: int) -> dict[str, Any]:
    resp = _request_with_retries(
        FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "current": ",".join([
                "temperature_2m",
                "relative_humidity_2m",
                "apparent_temperature",
                "pressure_msl",
                "wind_speed_10m",
                "wind_direction_10m",
                "cloud_cover",
                "visibility",
                "weather_code",
                "is_day",
            ]),
            "hourly": ",".join(HOURLY_VARS),
            "daily": ",".join(LIVE_DAILY_VARS),
            "forecast_days": days,
            "timezone": "auto",
        },
    )
    resp.raise_for_status()
    payload = _decode_response(resp, "Weather")
    if payload.get("error"):
        raise WeatherEngineError(
            payload.get("reason") or "Live weather data is unavailable for this location.",
            status_code=502,
            code="WEATHER_PROVIDER_ERROR",
        )
    if not payload.get("current") or not payload.get("hourly", {}).get("time") or not payload.get("daily", {}).get("time"):
        raise WeatherEngineError(
            "The weather service returned incomplete forecast data for this location.",
            status_code=502,
            code="NO_FORECAST_DATA",
        )
    if len(payload["hourly"]["time"]) < 24 or len(payload["daily"]["time"]) < days:
        raise WeatherEngineError(
            "The weather service returned fewer forecast hours or days than requested.",
            status_code=502,
            code="NO_FORECAST_DATA",
        )
    df = pd.DataFrame(payload["daily"])
    df["time"] = pd.to_datetime(df["time"])
    return {
        "daily": df,
        "current": payload.get("current", {}),
        "hourly": payload.get("hourly", {}),
        "timezone": payload.get("timezone", "UTC"),
    }


def engineer_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add seasonal + trend features the model can learn from."""
    out = df.copy()
    doy = out["time"].dt.dayofyear
    out["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    out["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    out["month"] = out["time"].dt.month

    for col in TARGETS:
        out[f"{col}_lag1"] = out[col].shift(1)
        out[f"{col}_roll7"] = out[col].rolling(7, min_periods=1).mean()
        out[f"{col}_roll30"] = out[col].rolling(30, min_periods=1).mean()

    out = out.dropna().reset_index(drop=True)
    return out


FEATURE_COLS = ["doy_sin", "doy_cos", "month"] + [
    f"{c}_{suffix}" for c in TARGETS for suffix in ("lag1", "roll7", "roll30")
]


def train_models(feat_df: pd.DataFrame) -> dict:
    """Train one RandomForestRegressor per target variable."""
    models = {}
    X = feat_df[FEATURE_COLS]
    for target in TARGETS:
        model = _new_model()
        y = feat_df[target]
        model.fit(X, y)
        models[target] = model
    return models


def _new_model() -> RandomForestRegressor:
    return RandomForestRegressor(
        n_estimators=200,
        max_depth=10,
        min_samples_leaf=3,
        random_state=42,
        n_jobs=-1,
    )


def evaluate_models(feat_df: pd.DataFrame) -> dict:
    """Evaluate the model on the latest 20% against a persistence baseline."""
    split_index = max(60, int(len(feat_df) * 0.8))
    if split_index >= len(feat_df):
        return {"available": False, "reason": "Not enough data for holdout validation."}

    train_df = feat_df.iloc[:split_index]
    test_df = feat_df.iloc[split_index:]
    metrics = {}

    for target in TARGETS:
        model = _new_model()
        model.fit(train_df[FEATURE_COLS], train_df[target])
        predictions = model.predict(test_df[FEATURE_COLS])
        model_mae = mean_absolute_error(test_df[target], predictions)
        baseline_mae = mean_absolute_error(test_df[target], test_df[f"{target}_lag1"])
        improvement_pct = ((baseline_mae - model_mae) / baseline_mae * 100) if baseline_mae else 0.0
        metrics[target] = {
            "model_mae": round(float(model_mae), 2),
            "baseline_mae": round(float(baseline_mae), 2),
            "improvement_pct": round(float(improvement_pct), 1),
        }

    overall_improvement = np.mean([metric["improvement_pct"] for metric in metrics.values()])
    return {
        "available": True,
        "validation_days": len(test_df),
        "baseline": "previous-day persistence",
        "metrics": metrics,
        "overall_improvement_pct": round(float(overall_improvement), 1),
    }


def predict_next_days(
    models: dict,
    feat_df: pd.DataFrame,
    n_days: int = 7,
    start_date: Optional[pd.Timestamp] = None,
) -> pd.DataFrame:
    """Roll the trained models forward day-by-day to build an n-day forecast."""
    history = feat_df.copy()
    last_date = history["time"].max()
    predictions = []

    for step in range(n_days):
        next_date = (
            pd.Timestamp(start_date) + timedelta(days=step)
            if start_date is not None
            else last_date + timedelta(days=step + 1)
        )
        doy = next_date.dayofyear if hasattr(next_date, "dayofyear") else next_date.timetuple().tm_yday

        row = {
            "doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "doy_cos": np.cos(2 * np.pi * doy / 365.25),
            "month": next_date.month,
        }
        for col in TARGETS:
            recent = history[col].tail(30)
            row[f"{col}_lag1"] = history[col].iloc[-1]
            row[f"{col}_roll7"] = recent.tail(7).mean()
            row[f"{col}_roll30"] = recent.mean()

        X_next = pd.DataFrame([row])[FEATURE_COLS]
        pred_row = {"time": next_date}
        for target, model in models.items():
            pred_row[target] = float(model.predict(X_next)[0])
        predictions.append(pred_row)

        # append prediction to history so the next step can use it as a lag feature
        history = pd.concat([history, pd.DataFrame([{**pred_row}])], ignore_index=True, sort=False)

    return pd.DataFrame(predictions)


def blend_predictions(ml_df: pd.DataFrame, live_df: pd.DataFrame, ml_weight: float = 0.35) -> pd.DataFrame:
    """Combine the ML model's forecast with Open-Meteo's own live forecast.
    Live short-range numerical weather forecasts are generally more accurate
    day-to-day, but the ML model adds a historical-climate-pattern signal, so
    we blend rather than fully replacing one with the other."""
    merged = ml_df.merge(live_df, on="time", suffixes=("_ml", "_live"), how="inner")
    blended = pd.DataFrame({"time": merged["time"]})
    for col in TARGETS:
        ml_col, live_col = f"{col}_ml", f"{col}_live"
        blended[col] = merged[live_col] * (1 - ml_weight) + merged[ml_col] * ml_weight
    return blended


def forecast_confidence(ml_day: dict, live_day: Optional[dict], evaluation: dict) -> dict:
    """Return a heuristic confidence score from validation and source agreement."""
    improvement = evaluation.get("overall_improvement_pct", 0) if evaluation.get("available") else 0
    validation_score = float(np.clip(0.5 + improvement / 200, 0, 1))

    if live_day is None:
        score = validation_score
    else:
        scales = {
            "temperature_2m_max": 10,
            "temperature_2m_min": 10,
            "precipitation_sum": 20,
            "windspeed_10m_max": 30,
        }
        agreement = []
        for target, scale in scales.items():
            difference = abs(float(ml_day[target]) - float(live_day[target]))
            agreement.append(1 - min(difference / scale, 1))
        score = (validation_score + float(np.mean(agreement))) / 2

    score = round(float(score), 2)
    level = "High" if score >= 0.75 else "Moderate" if score >= 0.5 else "Low"
    return {"score": score, "level": level}


RISK_THRESHOLDS = {
    "heavy_rain_mm": 40,
    "flood_rain_mm": 70,
    "storm_wind_kmh": 55,
    "heatwave_c": 42,
    "frost_c": 3,
}


def disaster_risk(day: dict) -> dict:
    """Rule-based risk classification for a single predicted day."""
    alerts = []
    level = "Low"

    rain = day.get("precipitation_sum", 0) or 0
    wind = day.get("windspeed_10m_max", 0) or 0
    tmax = day.get("temperature_2m_max", 0) or 0
    tmin = day.get("temperature_2m_min", 0) or 0

    if rain >= RISK_THRESHOLDS["flood_rain_mm"]:
        alerts.append("Flood risk - very heavy rainfall expected")
        level = "High"
    elif rain >= RISK_THRESHOLDS["heavy_rain_mm"]:
        alerts.append("Heavy rain expected")
        level = "Moderate" if level == "Low" else level

    if wind >= RISK_THRESHOLDS["storm_wind_kmh"]:
        alerts.append("Storm risk - damaging winds expected")
        level = "High"

    if tmax >= RISK_THRESHOLDS["heatwave_c"]:
        alerts.append("Heatwave conditions expected")
        level = "High"

    if tmin <= RISK_THRESHOLDS["frost_c"]:
        alerts.append("Frost risk - protect sensitive crops")
        level = "Moderate" if level == "Low" else level

    return {"level": level, "alerts": alerts}


def advisories(day: dict, risk: dict) -> dict:
    """Plain-language guidance for the two main audiences."""
    rain = day.get("precipitation_sum", 0) or 0
    wind = day.get("windspeed_10m_max", 0) or 0
    tmax = day.get("temperature_2m_max", 0) or 0
    tmin = day.get("temperature_2m_min", 0) or 0

    farmer_tips = []
    traveler_tips = []

    if rain >= RISK_THRESHOLDS["heavy_rain_mm"]:
        farmer_tips.append("Delay irrigation and pesticide spraying; ensure field drainage is clear.")
        traveler_tips.append("Expect road delays and possible waterlogging; carry rain gear.")
    elif rain < 2:
        farmer_tips.append("Dry conditions - plan irrigation for water-sensitive crops.")
        traveler_tips.append("Good visibility expected; fine for outdoor travel plans.")
    else:
        farmer_tips.append("Light rain expected - generally favorable for most standing crops.")
        traveler_tips.append("Carry a light rain layer, otherwise normal travel conditions.")

    if wind >= RISK_THRESHOLDS["storm_wind_kmh"]:
        farmer_tips.append("Secure loose structures, greenhouse covers, and young saplings.")
        traveler_tips.append("Avoid coastal, boat, or high-altitude travel until winds ease.")

    if tmax >= RISK_THRESHOLDS["heatwave_c"]:
        farmer_tips.append("Irrigate during cooler hours and shade heat-sensitive crops/livestock.")
        traveler_tips.append("Stay hydrated, avoid midday travel, watch for heat exhaustion.")

    if tmin <= RISK_THRESHOLDS["frost_c"]:
        farmer_tips.append("Use frost covers or smoke/wind machines to protect sensitive crops overnight.")
        traveler_tips.append("Expect cold mornings; allow extra time for foggy or icy roads.")

    if not risk["alerts"]:
        farmer_tips.append("No major weather threats - normal field operations can proceed.")
        traveler_tips.append("Conditions look stable and safe for planned travel.")

    return {"farmer": farmer_tips, "traveler": traveler_tips}


def run_pipeline(lat: float, lon: float, n_days: int = 7) -> dict:
    """Build the live forecast and blend in historical ML when available."""
    live_forecast = fetch_live_forecast(lat, lon, days=n_days)
    cache_key = (round(lat, 2), round(lon, 2))
    cached = _MODEL_CACHE.get(cache_key)
    now = time.time()
    models = feat_df = evaluation = None
    model_unavailable_reason = None

    if cached and now - cached["ts"] < CACHE_TTL_SECONDS:
        models, feat_df, evaluation = cached["models"], cached["feat_df"], cached["evaluation"]
    else:
        try:
            history = fetch_historical(lat, lon)
            feat_df = engineer_features(history)
            if len(feat_df) < 60:
                raise WeatherEngineError("Not enough historical data for the local model.")
            evaluation = evaluate_models(feat_df)
            models = train_models(feat_df)
            _MODEL_CACHE[cache_key] = {
                "ts": now,
                "models": models,
                "feat_df": feat_df,
                "evaluation": evaluation,
            }
        except WeatherEngineError as exc:
            model_unavailable_reason = str(exc)
        except requests.RequestException as exc:
            logging.warning("Historical weather unavailable at %s, %s: %s", lat, lon, exc)
            model_unavailable_reason = "Historical climate data is unavailable."

    live_daily = live_forecast["daily"]
    ml_forecast = None
    if models is not None and feat_df is not None and evaluation is not None:
        forecast_start = live_daily["time"].min()
        ml_forecast = predict_next_days(models, feat_df, n_days=n_days, start_date=forecast_start)
        blended = blend_predictions(ml_forecast, live_daily, ml_weight=0.35)
        source = "blended (ML model + live forecast)"
    else:
        blended = live_daily[["time"] + DAILY_VARS].copy()
        evaluation = {"available": False, "reason": model_unavailable_reason}
        source = "Open-Meteo live forecast (historical model unavailable)"

    days_out = []
    for _, row in blended.iterrows():
        day = row.to_dict()
        matching_live = live_daily[live_daily["time"] == row["time"]]
        live_day = matching_live.iloc[0].to_dict() if not matching_live.empty else {}
        confidence = {"score": None, "level": "Unavailable"}
        if ml_forecast is not None:
            ml_day = ml_forecast[ml_forecast["time"] == row["time"]].iloc[0].to_dict()
            confidence = forecast_confidence(ml_day, live_day, evaluation)
        day["time"] = pd.Timestamp(day["time"]).strftime("%Y-%m-%d")
        for col in TARGETS:
            day[col] = round(float(day[col]), 1)
        risk = disaster_risk(day)
        advice = advisories(day, risk)
        days_out.append({
            "date": day["time"],
            "temp_max_c": day["temperature_2m_max"],
            "temp_min_c": day["temperature_2m_min"],
            "precipitation_mm": day["precipitation_sum"],
            "windspeed_max_kmh": day["windspeed_10m_max"],
            "precipitation_probability": _finite_number(live_day.get("precipitation_probability_max")),
            "weather_code": _finite_number(live_day.get("weather_code")),
            "wind_direction_degrees": _finite_number(live_day.get("wind_direction_10m_dominant")),
            "confidence": confidence,
            "risk_level": risk["level"],
            "alerts": risk["alerts"],
            "farmer_advisory": advice["farmer"],
            "traveler_advisory": advice["traveler"],
        })

    response = {
        "source": source,
        "model_evaluation": evaluation,
        "confidence_note": (
            f"Using live forecast only: {model_unavailable_reason}"
            if model_unavailable_reason
            else "Heuristic score based on holdout error and agreement with the live forecast; it is not a guarantee."
        ),
        "days": days_out,
    }

    response["current"] = live_forecast["current"]
    response["timezone"] = live_forecast["timezone"]
    response["hourly"] = _serialize_hourly(live_forecast["hourly"])
    response["daily_context"] = _serialize_daily_context(live_daily)
    response["live_days"] = [
        {
            "date": pd.Timestamp(row["time"]).strftime("%Y-%m-%d"),
            "temp_max_c": round(float(row["temperature_2m_max"]), 1),
            "temp_min_c": round(float(row["temperature_2m_min"]), 1),
        }
        for _, row in live_daily.iterrows()
    ]
    response["model_days"] = [] if ml_forecast is None else [
        {
            "date": pd.Timestamp(row["time"]).strftime("%Y-%m-%d"),
            "temp_max_c": round(float(row["temperature_2m_max"]), 1),
            "temp_min_c": round(float(row["temperature_2m_min"]), 1),
        }
        for _, row in ml_forecast.iterrows()
    ]

    return response


def _serialize_hourly(hourly: dict) -> list:
    """Return the provider's hourly forecast in a compact UI-safe shape."""
    times = hourly.get("time", [])
    rows = []
    for index, timestamp in enumerate(times):
        rows.append({
            "time": timestamp,
            "temperature_c": _number_at(hourly, "temperature_2m", index),
            "precipitation_mm": _number_at(hourly, "precipitation", index),
            "precipitation_probability": _number_at(hourly, "precipitation_probability", index),
            "wind_kmh": _number_at(hourly, "windspeed_10m", index),
            "wind_direction_degrees": _number_at(hourly, "wind_direction_10m", index),
            "uv_index": _number_at(hourly, "uv_index", index),
            "weather_code": _number_at(hourly, "weather_code", index),
        })
    return rows


def _number_at(payload: dict, key: str, index: int):
    values = payload.get(key, [])
    return values[index] if index < len(values) else None


def _finite_number(value):
    if value is None or pd.isna(value):
        return None
    return float(value)


def _serialize_daily_context(daily: pd.DataFrame) -> list:
    return [
        {
            "date": pd.Timestamp(row["time"]).strftime("%Y-%m-%d"),
            "weather_code": row.get("weather_code"),
            "sunrise": row.get("sunrise"),
            "sunset": row.get("sunset"),
            "uv_index_max": _finite_number(row.get("uv_index_max")),
            "precipitation_probability": _finite_number(row.get("precipitation_probability_max")),
            "wind_direction_degrees": _finite_number(row.get("wind_direction_10m_dominant")),
        }
        for _, row in daily.iterrows()
    ]
