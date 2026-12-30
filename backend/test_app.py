import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import requests

import app as weather_app
import ml_engine


class WeatherApiTests(unittest.TestCase):
    def setUp(self):
        ml_engine._REQUEST_CACHE.clear()
        self.client = weather_app.app.test_client()

    def test_chat_endpoint_no_longer_accepts_requests(self):
        response = self.client.post("/api/chat", json={"messages": []})

        self.assertEqual(response.status_code, 405)
        self.assertNotIn("POST", response.headers["Allow"])

    def test_geocode_accepts_coordinates_without_external_lookup(self):
        with patch.object(ml_engine, "_reverse_geocode", return_value=None):
            response = self.client.get("/api/geocode?q=17.3850%2C%2078.4867")

        self.assertEqual(response.status_code, 200)
        location = response.get_json()["results"][0]
        self.assertEqual(location["lat"], 17.385)
        self.assertEqual(location["lon"], 78.4867)
        self.assertIsNone(location["country"])

    def test_coordinates_include_reverse_geocoded_location_details(self):
        reverse_result = {
            "name": "Tokyo",
            "admin1": "Tokyo",
            "admin2": "Suginami",
            "country": "Japan",
        }
        with patch.object(ml_engine, "_reverse_geocode", return_value=reverse_result):
            response = self.client.get("/api/geocode?q=35.6762%2C%20139.6503")

        location = response.get_json()["results"][0]
        self.assertEqual(location["name"], "Tokyo")
        self.assertEqual(location["country"], "Japan")
        self.assertEqual(location["lat"], 35.6762)
        self.assertEqual(location["lon"], 139.6503)

    def test_coordinate_search_survives_reverse_geocoding_timeout(self):
        with patch.object(ml_engine, "_reverse_geocode", side_effect=requests.Timeout):
            response = self.client.get("/api/geocode?q=35.0%2C%20139.0")

        self.assertEqual(response.status_code, 200)
        location = response.get_json()["results"][0]
        self.assertEqual(location["name"], "35.0000, 139.0000")
        self.assertEqual(location["lat"], 35.0)
        self.assertEqual(location["lon"], 139.0)

    def test_geocode_rejects_out_of_range_coordinates(self):
        response = self.client.get("/api/geocode?q=91%2C%20181")

        self.assertEqual(response.status_code, 400)
        self.assertIn("Latitude must be", response.get_json()["error"])

    def test_postal_code_geocoder_returns_locality_and_coordinates(self):
        response = requests.Response()
        response.status_code = 200
        response._content = b'{"features":[{"properties":{"osm_value":"postcode","name":"SW1A 1AA","city":"London","state":"England","district":"Westminster","country":"United Kingdom"},"geometry":{"coordinates":[-0.1418,51.5013]}},{"properties":{"osm_value":"postcode","name":"SW1A 1AA","city":"London","state":"England","district":"Westminster","country":"United Kingdom"},"geometry":{"coordinates":[-0.1420,51.5015]}},{"properties":{"osm_value":"postcode","name":"SW1A 1AA","city":"Sydney","state":"New South Wales","district":"Sydney","country":"Australia"},"geometry":{"coordinates":[151.2,-33.8]}}]}'
        with patch.object(ml_engine.requests, "get", return_value=response):
            results = ml_engine.geocode("SW1A 1AA")

        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["name"], "London")
        self.assertEqual(results[0]["postcode"], "SW1A 1AA")
        self.assertEqual(results[0]["country"], "United Kingdom")
        self.assertEqual(results[0]["lat"], 51.5013)
        self.assertEqual(results[0]["lon"], -0.1418)

    def test_unmatched_numeric_postal_code_does_not_use_fuzzy_place_results(self):
        with patch.object(ml_engine, "_geocode_postal_code", return_value=[]):
            with patch.object(ml_engine, "_geocode_results") as place_lookup:
                results = ml_engine.geocode("999999999")

        self.assertEqual(results, [])
        place_lookup.assert_not_called()

    def test_qualified_location_filters_exact_name_and_all_regions(self):
        matches = [
            {"name": "Springfield", "admin1": "Massachusetts", "admin2": "Hampden", "country": "United States", "latitude": 42.1, "longitude": -72.6},
            {"name": "Springfield", "admin1": "Illinois", "admin2": "Sangamon", "country": "United States", "latitude": 39.8, "longitude": -89.6},
            {"name": "Springfield Hill", "admin1": "Massachusetts", "admin2": "Hampden", "country": "United States", "latitude": 42.12, "longitude": -72.7},
        ]
        with patch.object(ml_engine, "_geocode_results", side_effect=[[], matches]):
            results = ml_engine.geocode("Springfield, Massachusetts, United States")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Springfield")
        self.assertEqual(results[0]["admin1"], "Massachusetts")

    def test_unqualified_same_name_search_keeps_ambiguous_candidates(self):
        matches = [
            {"name": "Springfield", "admin1": "Illinois", "admin2": "Sangamon", "country": "United States", "latitude": 39.8, "longitude": -89.6},
            {"name": "Springfield", "admin1": "Missouri", "admin2": "Greene", "country": "United States", "latitude": 37.2, "longitude": -93.3},
        ]
        with patch.object(ml_engine, "_geocode_results", return_value=matches):
            results = ml_engine.geocode("Springfield")

        self.assertEqual(len(results), 2)
        self.assertEqual({result["admin1"] for result in results}, {"Illinois", "Missouri"})

    def test_spelling_fallback_uses_photon_when_open_meteo_has_no_match(self):
        photon_results = [{
            "name": "Amsterdam",
            "admin1": "North Holland",
            "admin2": None,
            "country": "Netherlands",
            "lat": 52.3731,
            "lon": 4.8925,
        }]
        with patch.object(ml_engine, "_geocode_results", return_value=[]):
            with patch.object(ml_engine, "_geocode_photon_places", return_value=photon_results) as photon_lookup:
                results = ml_engine.geocode("Amsderdam")

        photon_lookup.assert_called_once_with("Amsderdam", 5)
        self.assertEqual(results[0]["name"], "Amsterdam")

    def test_empty_and_unmatched_searches_have_clear_errors(self):
        empty_response = self.client.get("/api/geocode?q=")
        with patch.object(ml_engine, "geocode", return_value=[]):
            missing_response = self.client.get("/api/geocode?q=not-a-real-place")

        self.assertEqual(empty_response.status_code, 400)
        self.assertEqual(missing_response.status_code, 404)
        self.assertEqual(missing_response.get_json()["code"], "INVALID_LOCATION")
        self.assertIn("No locations found", missing_response.get_json()["error"])

    def test_geocode_includes_region_fields_for_ambiguous_matches(self):
        matches = [
            {"name": "Springfield", "admin1": "Illinois", "admin2": "Sangamon County", "country": "United States", "lat": 39.8, "lon": -89.6},
            {"name": "Springfield", "admin1": "Missouri", "admin2": "Greene County", "country": "United States", "lat": 37.2, "lon": -93.3},
        ]
        with patch.object(ml_engine, "geocode", return_value=matches):
            response = self.client.get("/api/geocode?q=Springfield")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.get_json()["results"]), 2)
        self.assertNotEqual(
            response.get_json()["results"][0]["admin1"],
            response.get_json()["results"][1]["admin1"],
        )

    def test_geocode_timeout_is_reported_as_gateway_timeout(self):
        with patch.object(ml_engine, "geocode", side_effect=requests.Timeout):
            response = self.client.get("/api/geocode?q=London")

        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.get_json()["code"], "WEATHER_TIMEOUT")
        self.assertIn("timed out", response.get_json()["error"])

    def test_provider_timeout_retries_once_with_explicit_connect_and_read_limits(self):
        response = Mock(status_code=200, headers={})
        with patch.object(ml_engine.requests, "get", side_effect=[requests.Timeout(), response]) as get:
            with patch.object(ml_engine.time, "sleep") as sleep:
                result = ml_engine._request_with_retries("https://weather.test")

        self.assertIs(result, response)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["timeout"], (4, 12))
        sleep.assert_called_once_with(0.25)

    def test_connect_and_read_timeouts_are_retried_and_exhaustion_is_bounded(self):
        for timeout_error in (requests.ConnectTimeout, requests.ReadTimeout):
            with self.subTest(timeout_error=timeout_error.__name__):
                response = Mock(status_code=200, headers={})
                with patch.object(
                    ml_engine.requests,
                    "get",
                    side_effect=[timeout_error("slow provider"), response],
                ) as get:
                    with patch.object(ml_engine.time, "sleep"):
                        self.assertIs(
                            ml_engine._request_with_retries("https://weather.test"),
                            response,
                        )
                self.assertEqual(get.call_count, 2)

        with patch.object(
            ml_engine.requests,
            "get",
            side_effect=[requests.ReadTimeout(), requests.ReadTimeout()],
        ) as get:
            with patch.object(ml_engine.time, "sleep"):
                with self.assertRaises(requests.ReadTimeout):
                    ml_engine._request_with_retries("https://weather.test")
        self.assertEqual(get.call_count, 2)

    def test_rate_limit_retry_honors_retry_after_but_is_bounded(self):
        rate_limited = Mock(status_code=429, headers={"Retry-After": "120"})
        success = Mock(status_code=200, headers={})
        with patch.object(ml_engine.requests, "get", side_effect=[rate_limited, success]) as get:
            with patch.object(ml_engine.time, "sleep") as sleep:
                result = ml_engine._request_with_retries("https://weather.test")

        self.assertIs(result, success)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(5)

    def test_provider_server_error_is_retried_once(self):
        first_failure = Mock(status_code=503, headers={})
        second_failure = Mock(status_code=503, headers={})
        with patch.object(
            ml_engine.requests,
            "get",
            side_effect=[first_failure, second_failure],
        ) as get:
            with patch.object(ml_engine.time, "sleep") as sleep:
                response = ml_engine._request_with_retries("https://weather.test")

        self.assertIs(response, second_failure)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(0.25)

    def test_provider_authentication_failure_is_not_retried(self):
        unauthorized = Mock(status_code=401, headers={})
        with patch.object(ml_engine.requests, "get", return_value=unauthorized) as get:
            result = ml_engine._request_with_retries("https://weather.test")

        self.assertIs(result, unauthorized)
        get.assert_called_once()

    def test_geocode_cache_reuses_normalized_query(self):
        matches = [{"name": "Hyderabad", "lat": 17.38, "lon": 78.48}]
        with patch.object(ml_engine, "_geocode_uncached", return_value=matches) as lookup:
            first = ml_engine.geocode(" Hyderabad ")
            second = ml_engine.geocode("hyderabad")

        self.assertEqual(first, matches)
        self.assertEqual(second, matches)
        lookup.assert_called_once()

    def test_concurrent_identical_cache_misses_share_one_request(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def loader():
            calls.append(True)
            started.set()
            release.wait(timeout=2)
            return {"weather": "clear"}

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(ml_engine._get_cached_value, ("single-flight",), 60, loader)
            self.assertTrue(started.wait(timeout=1))
            second = executor.submit(ml_engine._get_cached_value, ("single-flight",), 60, loader)
            release.set()
            self.assertEqual(first.result(timeout=2), {"weather": "clear"})
            self.assertEqual(second.result(timeout=2), {"weather": "clear"})

        self.assertEqual(len(calls), 1)

    def test_forecast_cache_includes_location_and_requested_days(self):
        def response_for(days):
            response = Mock(status_code=200, headers={})
            response.json.return_value = {
                "current": {"temperature_2m": 20},
                "hourly": {"time": [f"2026-10-15T{hour:02}:00" for hour in range(24)]},
                "daily": {"time": [f"2026-10-{15 + index}" for index in range(days)]},
            }
            return response

        with patch.object(
            ml_engine.requests,
            "get",
            side_effect=lambda _url, **kwargs: response_for(kwargs["params"]["forecast_days"]),
        ) as get:
            two_days = ml_engine.fetch_live_forecast(17.385, 78.4867, days=2)
            cached_two_days = ml_engine.fetch_live_forecast(17.385, 78.4867, days=2)
            three_days = ml_engine.fetch_live_forecast(17.385, 78.4867, days=3)
            two_days_elsewhere = ml_engine.fetch_live_forecast(17.386, 78.4867, days=2)

        self.assertEqual(get.call_count, 3)
        self.assertEqual(len(two_days["daily"]), 2)
        self.assertEqual(len(cached_two_days["daily"]), 2)
        self.assertEqual(len(three_days["daily"]), 3)
        self.assertEqual(len(two_days_elsewhere["daily"]), 2)

    def test_malformed_and_empty_forecasts_have_distinct_errors(self):
        malformed = Mock(status_code=200, headers={})
        malformed.json.side_effect = ValueError("invalid json")
        with patch.object(ml_engine.requests, "get", return_value=malformed):
            with self.assertRaises(ml_engine.WeatherEngineError) as error:
                ml_engine._fetch_live_forecast_uncached(1, 2, 7)
        self.assertEqual(error.exception.code, "PROVIDER_INVALID_RESPONSE")

        empty = Mock(status_code=200, headers={})
        empty.json.return_value = {
            "current": {},
            "hourly": {"time": []},
            "daily": {"time": []},
        }
        with patch.object(ml_engine.requests, "get", return_value=empty):
            with self.assertRaises(ml_engine.WeatherEngineError) as error:
                ml_engine._fetch_live_forecast_uncached(1, 2, 7)
        self.assertEqual(error.exception.code, "NO_FORECAST_DATA")

    def test_predict_passes_coordinates_and_location_to_pipeline(self):
        forecast = {"days": [{"date": "2026-10-07"}], "hourly": [], "current": {}}
        with patch.object(ml_engine, "run_pipeline", return_value=forecast) as run_pipeline:
            response = self.client.get(
                "/api/predict?lat=35.68&lon=139.69&name=Tokyo%2C%20Japan&days=7"
            )

        self.assertEqual(response.status_code, 200)
        run_pipeline.assert_called_once_with(35.68, 139.69, n_days=7)
        self.assertEqual(response.get_json()["location"]["name"], "Tokyo, Japan")

    def test_weather_read_timeout_is_reported_as_gateway_timeout(self):
        with patch.object(ml_engine, "run_pipeline", side_effect=requests.ReadTimeout):
            response = self.client.get("/api/predict?lat=51.5&lon=-0.1")

        self.assertEqual(response.status_code, 504)
        self.assertEqual(response.get_json()["code"], "WEATHER_TIMEOUT")

    def test_weather_rate_limit_is_reported_clearly(self):
        upstream_response = requests.Response()
        upstream_response.status_code = 429
        error = requests.HTTPError(response=upstream_response)
        with patch.object(ml_engine, "run_pipeline", side_effect=error):
            response = self.client.get("/api/predict?lat=51.5&lon=-0.1")

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.get_json()["code"], "WEATHER_RATE_LIMITED")
        self.assertIn("rate-limiting", response.get_json()["error"])

    def test_weather_provider_auth_failure_is_reported_safely(self):
        upstream_response = requests.Response()
        upstream_response.status_code = 401
        upstream_response._content = b"provider response containing sensitive details"
        error = requests.HTTPError(response=upstream_response)
        with patch.object(ml_engine, "run_pipeline", side_effect=error):
            response = self.client.get("/api/predict?lat=51.5&lon=-0.1")

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.get_json()["code"], "WEATHER_PROVIDER_AUTH_FAILED")
        self.assertNotIn("sensitive details", response.get_data(as_text=True))

