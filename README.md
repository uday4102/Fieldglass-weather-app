# Fieldglass — Climate-ML Weather Prediction App

Predicts short-term weather using a machine-learning model trained on each
location's **historical climate data**, blended with a live forecast for
reliability. Built for farmers, travelers, and disaster-preparedness planning.

## How it works

1. **Global geocoding** — enter a city, town, district, state/province,
   country, postal code, or `latitude, longitude`; Open-Meteo's free
   geocoding API resolves place names and returns country/region suggestions
   when a name is ambiguous. Photon provides postal-code and spelling-variation
   fallbacks, and reverse-geocodes coordinate searches to a nearby place.
2. **Historical data** — the backend pulls ~2 years of daily historical
   weather (max/min temperature, rainfall, wind speed) for that location from
   the Open-Meteo Archive API.
3. **Feature engineering** — day-of-year is encoded cyclically (sin/cos) and
   lag/rolling-average features (1-day, 7-day, 30-day) capture recent trends.
4. **Model training** — a `RandomForestRegressor` (scikit-learn) is trained
   per variable (temp max, temp min, rainfall, wind).
5. **Prediction** — the model rolls forward day-by-day to produce a 7-day
   forecast, which is blended with Open-Meteo's own live short-range
   forecast for a more reliable final number.
6. **Risk + advisories** — simple threshold rules flag flood/storm/heatwave/
   frost risk and turn that into plain-language advice for farmers and
   travelers.
7. **Validation + confidence** — the backend evaluates the model on the
  latest 20% of historical records against a previous-day baseline and
  reports a per-day heuristic confidence score based on validation and
  agreement with the live forecast.
8. **Timely updates** — the page supports manual refresh and automatically
  refreshes 15 minutes after the latest forecast finishes loading. Use the
  notification control in the alerts banner to opt in to browser notifications;
  newly appearing high-risk forecast days are announced while the page is open.
9. **Provider resilience** — external requests use 4-second connection and
   12-second read timeouts, with one bounded retry for transient connection,
   timeout, rate-limit, and selected server failures. Successful geocoding and
   live forecasts are cached in memory by query or exact coordinates and
   forecast length; concurrent identical requests share the same lookup.

Weather lookup and forecast errors preserve the API's existing `error` message
and include a machine-readable `code`. A forecast refresh failure keeps the last
forecast visible and labels it as previous data. Successful geocoding is cached
for one hour and live forecasts for five minutes; the process-local cache is
limited to 256 entries. Historical-data failures continue to fall back to the
live forecast without claiming that the historical model is available.

No API key is required — Open-Meteo's endpoints are free for non-commercial use.

## Project structure

```
fieldglass-weather-app/
├── backend/
│   ├── app.py            # Flask API (also serves the frontend)
│   ├── ml_engine.py       # data fetching, feature engineering, ML model, rules
│   ├── test_app.py        # API and geocoding tests
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── script.js
├── .gitignore             # Keeps local credentials out of version control
└── README.md
```

## Setup

Requires Python 3.9+ and an internet connection (to reach the Open-Meteo
APIs and to train the model).

```bash
cd backend
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Start or restart Flask from the backend directory with `python app.py`, then
open **http://localhost:5000** in your browser. The Flask app serves both the
API (`/api/...`) and the frontend, so nothing else needs to run.

Run the backend tests with:

```bash
python -m unittest discover -s backend -p "test_app.py"
```

## API reference

### `GET /api/geocode?q=<place name, postal code, or coordinates>`
Returns candidate locations:
```json
{"results": [{"name": "Hyderabad", "admin1": "Telangana", "admin2": "Hyderabad", "country": "India", "lat": 17.38, "lon": 78.47}]}
```
Coordinate pairs may be separated by a comma, semicolon, or whitespace.
No API key is required for geocoding or weather forecasts.

### `GET /api/predict?lat=<lat>&lon=<lon>&name=<label>&days=<1-14, default 7>`
Returns the blended forecast:
```json
{
  "source": "blended (ML model + live forecast)",
  "location": {"name": "Hyderabad, Telangana, India", "lat": 17.38, "lon": 78.47},
  "days": [
    {
      "date": "2026-09-16",
      "temp_max_c": 33.2,
      "temp_min_c": 24.1,
      "precipitation_mm": 4.5,
      "windspeed_max_kmh": 18.3,
      "precipitation_probability": 35,
      "weather_code": 61,
      "wind_direction_degrees": 180,
      "confidence": {"score": 0.82, "level": "High"},
      "risk_level": "Low",
      "alerts": [],
      "farmer_advisory": ["..."],
      "traveler_advisory": ["..."]
    }
  ],
  "model_evaluation": {
    "available": true,
    "validation_days": 140,
    "baseline": "previous-day persistence",
    "overall_improvement_pct": 12.4
  },
  "confidence_note": "Heuristic score based on holdout error and agreement with the live forecast; it is not a guarantee."
}
```
The response also includes current conditions, local timezone, sunrise/sunset,
hourly temperature/precipitation probability/wind direction/UV index for the
next 24 hours, and daily weather codes, rain probability, and dominant wind
direction. Current and forecast timestamps are provided in the location's
local timezone.

## Notes & next steps

- Trained models are cached in memory per location (~2 decimal-degree
  precision) for 6 hours, so repeat searches near the same place don't
  retrain from scratch every time.
- Risk thresholds (heavy rain, storm wind, heatwave, frost) live in
  `RISK_THRESHOLDS` in `ml_engine.py` — tune these per region if needed.
- Validation is a chronological holdout comparison, not a production accuracy
  guarantee. Confidence is intentionally labeled heuristic.
- Browser notifications work only while the page is open and permission has
  been granted; they are not a substitute for official emergency alerts.
- To persist trained models across server restarts, swap the in-memory
  `_MODEL_CACHE` dict for `joblib.dump`/`joblib.load` to disk or a small
  database.
- For production, put this behind a proper WSGI server (gunicorn/uwsgi)
  instead of Flask's development server.
