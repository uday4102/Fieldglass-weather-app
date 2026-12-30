

import math
import os

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
import requests

import ml_engine

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
CORS(app)


@app.route("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.route("/api/health")
def health():
    return jsonify({"status": "ok"})


def upstream_error(exc, service):
    if isinstance(exc, requests.Timeout):
        return jsonify({
            "error": f"The {service} service timed out. Please try again.",
            "code": "WEATHER_TIMEOUT",
        }), 504
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        if status == 429:
            return jsonify({
                "error": f"The {service} service is rate-limiting requests. Please wait and try again.",
                "code": "WEATHER_RATE_LIMITED",
            }), 429
        if status in (401, 403):
            return jsonify({
                "error": f"The {service} service rejected the request. Check its API configuration.",
                "code": "WEATHER_PROVIDER_AUTH_FAILED",
            }), 502
        if status >= 500:
            return jsonify({
                "error": f"The {service} service is temporarily unavailable. Please try again.",
                "code": "WEATHER_PROVIDER_ERROR",
            }), 502
    return jsonify({
        "error": f"The {service} service is unavailable. Check your connection and try again.",
        "code": "WEATHER_PROVIDER_UNAVAILABLE",
    }), 502


@app.route("/api/geocode")
def geocode():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "Missing query parameter 'q'.", "code": "INVALID_LOCATION"}), 400
    try:
        results = ml_engine.geocode(query)
    except ValueError as exc:
        return jsonify({"error": str(exc), "code": "INVALID_LOCATION"}), 400
    except requests.RequestException as exc:
        app.logger.warning("Geocoding service request failed for query %r: %s", query, exc)
        return upstream_error(exc, "Location search")
    except ml_engine.WeatherEngineError as exc:
        app.logger.warning("Geocoding service returned an error for query %r: %s", query, exc)
        return jsonify({"error": str(exc), "code": exc.code}), exc.status_code
    except Exception:  # noqa: BLE001
        app.logger.exception("Geocoding failed for query %r", query)
        return jsonify({"error": "Location search is temporarily unavailable. Please try again."}), 502
    if not results:
        return jsonify({
            "error": f"No locations found for '{query}'.",
            "code": "INVALID_LOCATION",
        }), 404
    return jsonify({"results": results})


@app.route("/api/predict")
def predict():
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    name = request.args.get("name", default="Selected location")
    days = request.args.get("days", default=7, type=int)
    days = max(1, min(days, 14))

    if lat is None or lon is None:
        return jsonify({
            "error": "Query parameters 'lat' and 'lon' are required.",
            "code": "INVALID_LOCATION",
        }), 400
    if not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        return jsonify({
            "error": "Latitude must be between -90 and 90 and longitude between -180 and 180.",
            "code": "INVALID_LOCATION",
        }), 400

    try:
        result = ml_engine.run_pipeline(lat, lon, n_days=days)
    except ml_engine.WeatherEngineError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), exc.status_code
    except requests.RequestException as exc:
        app.logger.warning("Weather service request failed for coordinates %s, %s: %s", lat, lon, exc)
        return upstream_error(exc, "Weather")
    except Exception:  # noqa: BLE001
        app.logger.exception("Prediction failed for coordinates %s, %s", lat, lon)
        return jsonify({"error": "Weather prediction is temporarily unavailable. Please try again."}), 502

    result["location"] = {"name": name, "lat": lat, "lon": lon}
    return jsonify(result)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
