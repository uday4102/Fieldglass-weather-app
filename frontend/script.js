const API_BASE = "";
const AUTO_REFRESH_INTERVAL_MS = 15 * 60 * 1000;
const WEATHER_API_TIMEOUT_MS = 90 * 1000;
const $ = (selector) => document.querySelector(selector);
const locationInput = $("#location-input");
const searchBtn = $("#search-btn");
const resultsList = $("#location-results");
const statusLine = $("#status-line");
const emptyState = $("#empty-state");
const loadingState = $("#loading-state");
const resultsSection = $("#results");
const searchButtonContent = searchBtn.innerHTML;
locationInput.placeholder = "City, region, country, postal code or lat, lon";
let selectedLocation = null;
let latest = null;
let chart = null;
let requestInFlight = false;
let activeRequestController = null;
let activeRequestId = 0;
let forecastView = "7";
let highlightedLocationIndex = -1;
let autoRefreshTimer = null;
let revealObserver = null;
window.getFieldglassWeatherContext = () => {
  if (!latest || !latest.location) return undefined;
  return {
    location: { name: latest.location.name },
    timezone: latest.timezone,
    source: latest.source,
    current: latest.current || {},
    days: latest.days || [],
    live_days: latest.live_days || [],
    model_days: latest.model_days || [],
  };
};
let notificationsEnabled = typeof Notification !== "undefined"
  && Notification.permission === "granted"
  && getNotificationPreference();

function addGeocodingAttribution() {
  const sourceNote = document.querySelector(".footer span:last-child");
  const attribution = document.createElement("a");
  attribution.href = "https://www.openstreetmap.org/copyright";
  attribution.target = "_blank";
  attribution.rel = "noopener noreferrer";
  attribution.textContent = "© OpenStreetMap contributors";
  sourceNote.append(" · Photon / ", attribution);
}

const ICON_PATHS = {
  "cloud-sun": '<path d="M17 18a5 5 0 0 0-4.9-4A7 7 0 1 0 5 20h12a4 4 0 0 0 0-8h-1"/><circle cx="18" cy="6" r="3"/><path d="M18 1v1M18 10v1M13 6h1M22 6h1M14.5 2.5l.7.7M20.8 8.8l.7.7"/>',
  "panel-left-close": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="m14 9-3 3 3 3M7 8v8"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  "layout-dashboard": '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  "map-pin": '<path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
  "chart-spline": '<path d="M3 3v18h18"/><path d="m6 16 4-5 3 3 5-7"/>',
  "brain-circuit": '<path d="M9 3a3 3 0 0 0-3 3v1a3 3 0 0 0-2 5 3 3 0 0 0 2 5v1a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3v-1a3 3 0 0 0 2-5 3 3 0 0 0-2-5V6a3 3 0 0 0-3-3Z"/><path d="M9 7v10M15 7v10M7 10h10M7 14h10M3 9H1M23 15h-2"/>',
  sprout: '<path d="M7 20h10M12 20V9M12 13c-5 0-7-3-7-7 4 0 7 2 7 7ZM12 11c0-5 3-8 8-8 0 5-3 8-8 8Z"/>',
  route: '<circle cx="6" cy="19" r="2"/><circle cx="18" cy="5" r="2"/><path d="M8 19h2a4 4 0 0 0 4-4v-4a4 4 0 0 1 4-4h0"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
  "arrow-right": '<path d="M5 12h14M13 6l6 6-6 6"/>',
  radar: '<circle cx="12" cy="12" r="9"/><path d="M12 12 18 6M12 3v3M3 12h3M12 21v-3M21 12h-3"/>',
  "refresh-cw": '<path d="M21 12a9 9 0 0 0-15.3-6.4L3 8M3 3v5h5M3 12a9 9 0 0 0 15.3 6.4L21 16M21 21v-5h-5"/>',
  sunrise: '<path d="M12 2v4M4.9 4.9l2.8 2.8M2 12h4M4.9 19.1l2.8-2.8M20 12h-4M17.1 7.7l-2.8-2.8M12 10a4 4 0 0 1 4 4H8a4 4 0 0 1 4-4ZM3 20h18"/>',
  sunset: '<path d="M12 2v4M4.9 4.9l2.8 2.8M2 12h4M20 12h-4M17.1 7.7l-2.8-2.8M12 10a4 4 0 0 1 4 4H8a4 4 0 0 1 4-4ZM3 20h18"/>',
  "more-horizontal": '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
  gauge: '<path d="M4 14a8 8 0 1 1 16 0M12 14l3-5M5 19h14"/>',
  droplets: '<path d="M12 3s6 6 6 11a6 6 0 0 1-12 0c0-5 6-11 6-11Z"/>',
  wind: '<path d="M3 8h10a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h8"/>',
  thermometer: '<path d="M14 14.8V5a2 2 0 0 0-4 0v9.8a4 4 0 1 0 4 0Z"/><path d="M12 6v9"/>',
  eye: '<path d="M2 12s3-6 10-6 10 6 10 6-3 6-10 6S2 12 2 12Z"/><circle cx="12" cy="12" r="2.5"/>',
  cloud: '<path d="M17 18a5 5 0 0 0-4.9-4A7 7 0 1 0 5 20h12a4 4 0 0 0 0-8"/>',
  sparkles: '<path d="m12 3-1.2 4.8L6 9l4.8 1.2L12 15l1.2-4.8L18 9l-4.8-1.2Z"/><path d="m19 15-.6 2.4L16 18l2.4.6L19 21l.6-2.4L22 18l-2.4-.6Z"/>',
  "shield-check": '<path d="m12 3 8 3v5c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-3Z"/><path d="m8 12 3 3 5-6"/>'
};
function icons() { document.querySelectorAll("i[data-lucide]").forEach((icon) => { const name = icon.dataset.lucide; const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"); svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("fill", "none"); svg.setAttribute("stroke", "currentColor"); svg.setAttribute("stroke-width", "2"); svg.setAttribute("stroke-linecap", "round"); svg.setAttribute("stroke-linejoin", "round"); svg.setAttribute("aria-hidden", "true"); svg.classList.add("icon-svg", ...icon.classList); svg.innerHTML = ICON_PATHS[name] || '<circle cx="12" cy="12" r="8"/>'; icon.replaceWith(svg); }); }
function setStatus(message, error = false) { statusLine.textContent = message || ""; statusLine.classList.toggle("error", error); }
function showState(state) { emptyState.hidden = state !== "empty"; loadingState.hidden = state !== "loading"; resultsSection.hidden = state !== "results"; }
function setSearchBusy(busy) { searchBtn.disabled = busy; searchBtn.innerHTML = busy ? '<span class="spinner spinner--button" aria-hidden="true"></span><span>Searching...</span>' : searchButtonContent; if (!busy) icons(); }
function beginRequest(clearPrevious = true) {
  if (activeRequestController) activeRequestController.abort();
  activeRequestController = new AbortController();
  activeRequestId += 1;
  requestInFlight = true;
  if (autoRefreshTimer !== null) window.clearTimeout(autoRefreshTimer);
  autoRefreshTimer = null;
  if (clearPrevious) {
    selectedLocation = null;
    latest = null;
    if (chart) chart.destroy();
    chart = null;
  }
  return { id: activeRequestId, controller: activeRequestController };
}
function isActiveRequest(request) { return request.id === activeRequestId; }
function finishRequest(request) {
  if (!isActiveRequest(request)) return;
  requestInFlight = false;
  setSearchBusy(false);
  locationInput.disabled = false;
  $("#refresh-btn").disabled = !selectedLocation;
  scheduleAutoRefresh();
}
function formatLocation(location) { return [...new Set([location.name, location.postcode, location.admin2, location.admin1, location.country].filter(Boolean))].join(", "); }
function clearSearchResults() {
  resultsList.replaceChildren();
  resultsList.hidden = true;
  locationInput.setAttribute("aria-expanded", "false");
  locationInput.removeAttribute("aria-activedescendant");
  highlightedLocationIndex = -1;
}
async function apiGet(path, signal) {
  const controller = new AbortController();
  const abortRequest = () => controller.abort();
  if (signal) signal.addEventListener("abort", abortRequest, { once: true });
  const timeout = window.setTimeout(abortRequest, WEATHER_API_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(API_BASE + path, { signal: controller.signal });
  } catch (error) {
    if (signal?.aborted) throw error;
    if (controller.signal.aborted) throw new Error("The weather service timed out. Please try again.");
    throw new Error("The weather service is unreachable. Check your connection and try again.");
  } finally {
    window.clearTimeout(timeout);
    if (signal) signal.removeEventListener("abort", abortRequest);
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "The weather service is temporarily unavailable. Please try again.");
  return data;
}
function number(value, unit = "") { return value === null || value === undefined || Number.isNaN(Number(value)) ? "Unavailable" : `${Number(value).toFixed(1)}${unit}`; }
function dateLabel(iso, index) { if (index === 0) return "Today"; return new Date(`${iso}T12:00:00Z`).toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" }); }
function providerLocalTime(value, options = { hour: "numeric" }) { const match = String(value || "").match(/T(\d{2}):(\d{2})/); if (!match) return "Unavailable"; const localTime = new Date(Date.UTC(2000, 0, 1, Number(match[1]), Number(match[2]))); return localTime.toLocaleTimeString(undefined, { ...options, timeZone: "UTC" }); }
function timeLabel(iso) { return providerLocalTime(iso); }
function windDirection(degrees) { if (degrees === null || degrees === undefined || !Number.isFinite(Number(degrees))) return "Unavailable"; return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(Number(degrees) / 45) % 8]; }
function weatherPictureClass(day) { if (day.weather_code !== null && day.weather_code !== undefined && Number.isFinite(Number(day.weather_code))) return currentPictureClass(Number(day.weather_code)); const rain = Number(day.precipitation_mm || 0); const wind = Number(day.windspeed_max_kmh || 0); if (wind >= 55) return "storm"; if (rain >= 8) return "rain"; if (rain >= 2) return "showers"; if (Number(day.temp_max_c || 0) >= 34) return "sun"; return "partly"; }
function currentPictureClass(code) { if (code === null || code === undefined || code === "" || !Number.isFinite(Number(code))) return "cloud"; const value = Number(code); if ([95, 96, 99].includes(value)) return "storm"; if ([51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82].includes(value)) return "rain"; if ([45, 48, 3].includes(value)) return "cloud"; if ([71, 73, 75, 77, 85, 86].includes(value)) return "snow"; if ([1, 2].includes(value)) return "partly"; if (value === 0) return "sun"; return "cloud"; }
function weatherIcon(day) { const context = (latest?.daily_context || []).find((item) => item.date === day.date); const weatherCode = day.weather_code ?? context?.weather_code; const type = weatherPictureClass({ ...day, weather_code: weatherCode }); return `<img class="weather-picture weather-picture--${type}" src="/weather-icons/${type === "showers" ? "rain" : type}.svg" alt="${weatherLabel(weatherCode)}" />`; }
function currentIcon(code) { const type = currentPictureClass(code); return `<img class="weather-picture weather-picture--${type}" src="/weather-icons/${type}.svg" alt="${weatherLabel(code)}" />`; }
function weatherLabel(code) { if (code === null || code === undefined || code === "" || !Number.isFinite(Number(code))) return "Conditions unavailable"; const value = Number(code); if (value === 0) return "Clear skies"; if (value === 1) return "Mainly clear"; if (value === 2) return "Partly cloudy"; if (value === 3) return "Overcast"; if ([45, 48].includes(value)) return "Fog"; if ([51, 53, 55].includes(value)) return "Drizzle"; if ([56, 57].includes(value)) return "Freezing drizzle"; if ([61, 63, 65].includes(value)) return "Rain"; if ([66, 67].includes(value)) return "Freezing rain"; if ([71, 73, 75, 77].includes(value)) return "Snow"; if ([80, 81, 82].includes(value)) return "Rain showers"; if ([85, 86].includes(value)) return "Snow showers"; if ([95, 96, 99].includes(value)) return "Thunderstorm"; return "Conditions unavailable"; }
function riskClass(level) { return `risk risk--${String(level || "Low").toLowerCase()}`; }
function getNotificationPreference() { try { return localStorage.getItem("fieldglass-weather-notifications") === "enabled"; } catch (error) { console.error("Could not read notification preference.", error); return false; } }
function saveNotificationPreference(enabled) { try { if (enabled) localStorage.setItem("fieldglass-weather-notifications", "enabled"); else localStorage.removeItem("fieldglass-weather-notifications"); return true; } catch (error) { console.error("Could not save notification preference.", error); return false; } }
function updateNotificationControl() { const button = $("#notifications-btn"); if (!button) return; const label = notificationsEnabled ? "Notifications on" : "Enable notifications"; button.querySelector("span").textContent = label; button.setAttribute("aria-pressed", String(notificationsEnabled)); button.disabled = typeof Notification === "undefined"; button.title = button.disabled ? "Browser notifications are not supported." : label; }
async function toggleNotifications() { if (typeof Notification === "undefined") { setStatus("This browser does not support weather notifications.", true); return; } if (notificationsEnabled) { notificationsEnabled = false; const saved = saveNotificationPreference(false); updateNotificationControl(); setStatus(saved ? "Weather notifications disabled." : "Weather notifications are off for this visit, but that preference could not be saved.", !saved); return; } let permission = Notification.permission; if (permission === "default") { try { permission = await Notification.requestPermission(); } catch (error) { console.error("Could not request browser notification permission.", error); setStatus("The browser could not request notification permission.", true); return; } } if (permission !== "granted") { setStatus("Notifications are blocked. Allow them in your browser's site settings to receive weather alerts.", true); return; } notificationsEnabled = true; const saved = saveNotificationPreference(true); updateNotificationControl(); setStatus(saved ? "Weather notifications enabled." : "Notifications are enabled for this visit, but that preference could not be saved.", !saved); }
function notifyNewHighRiskDays(data, previousDates) { if (typeof Notification === "undefined") return; if (Notification.permission !== "granted") { notificationsEnabled = false; saveNotificationPreference(false); updateNotificationControl(); return; } const locationName = data.location?.name || selectedLocation?.name || "Selected location"; for (const day of (data.days || []).filter((item) => item.risk_level === "High" && !previousDates.has(item.date))) { try { new Notification(`High weather risk · ${locationName}`, { body: `${day.date}: ${(day.alerts || []).join(". ") || "High-risk conditions are expected."}` }); } catch (error) { console.error("Could not display a weather notification.", error); setStatus("Forecast updated, but a browser notification could not be shown.", true); } } }
function scheduleAutoRefresh() { if (autoRefreshTimer !== null) window.clearTimeout(autoRefreshTimer); if (!selectedLocation) return; autoRefreshTimer = window.setTimeout(() => { autoRefreshTimer = null; if (!requestInFlight && resultsList.hidden && document.activeElement !== locationInput) { const request = beginRequest(false); setSearchBusy(true); loadForecast(selectedLocation, request).finally(() => finishRequest(request)); } else scheduleAutoRefresh(); }, AUTO_REFRESH_INTERVAL_MS); }

async function handleSearch() {
  const request = beginRequest();
  const query = locationInput.value.trim();
  clearSearchResults();
  if (!query) {
    showState("empty");
    setStatus("Enter a city, postal code or coordinates to begin.", true);
    finishRequest(request);
    return;
  }
  setSearchBusy(true);
  locationInput.disabled = false;
  $("#refresh-btn").disabled = true;
  showState("loading");
  setStatus("Searching for your location...");
  try {
    const data = await apiGet(`/api/geocode?q=${encodeURIComponent(query)}`, request.controller.signal);
    if (!isActiveRequest(request)) return;
    if (!Array.isArray(data.results) || data.results.length === 0) {
      showState("empty");
      setStatus(`Location not found: "${query}". Check the spelling or try adding a country.`, true);
      return;
    }
    if (data.results.length === 1) {
      locationInput.value = formatLocation(data.results[0]);
      await loadForecast(data.results[0], request);
    } else {
      showState("empty");
      renderLocations(data.results);
    }
  } catch (error) {
    if (!isActiveRequest(request) || error.name === "AbortError") return;
    showState("empty");
    const message = error.message.toLowerCase().includes("no locations found")
      ? `Location not found: "${query}". Check the spelling or try adding a country.`
      : error.message;
    setStatus(message, true);
  } finally {
    finishRequest(request);
  }
}
function renderLocations(locations) { highlightedLocationIndex = -1; resultsList.replaceChildren(); locations.forEach((location, index) => { const item = document.createElement("li"); item.id = `location-option-${index}`; item.setAttribute("role", "option"); item.setAttribute("aria-selected", "false"); item.textContent = formatLocation(location); item.dataset.index = index; item.tabIndex = -1; item.onclick = () => selectLocation(location); resultsList.appendChild(item); }); resultsList.hidden = false; locationInput.setAttribute("aria-expanded", "true"); locationInput.removeAttribute("aria-activedescendant"); setStatus("Several locations match. Select the country or region you want."); }
function selectLocation(location) { const request = beginRequest(); clearSearchResults(); locationInput.value = formatLocation(location); setSearchBusy(true); $("#refresh-btn").disabled = true; showState("loading"); loadForecast(location, request).finally(() => finishRequest(request)); }
function highlightLocation(index) { const items = [...resultsList.querySelectorAll("li")]; if (!items.length) return; highlightedLocationIndex = (index + items.length) % items.length; items.forEach((item, itemIndex) => { const selected = itemIndex === highlightedLocationIndex; item.classList.toggle("is-highlighted", selected); item.setAttribute("aria-selected", String(selected)); }); locationInput.setAttribute("aria-activedescendant", items[highlightedLocationIndex].id); items[highlightedLocationIndex].scrollIntoView({ block: "nearest" }); }
async function loadForecast(location, request) {
  const previousLocation = selectedLocation;
  const previousHighRiskDates = new Set((latest?.days || []).filter((day) => day.risk_level === "High").map((day) => day.date));
  const sameLocation = previousLocation
    && Number(previousLocation.lat) === Number(location.lat)
    && Number(previousLocation.lon) === Number(location.lon);
  selectedLocation = location;
  clearSearchResults();
  $("#refresh-btn").disabled = true;
  showState("loading");
  setStatus("Fetching live conditions and preparing your forecast...");
  try {
    const params = new URLSearchParams({ lat: location.lat, lon: location.lon, name: formatLocation(location), days: 7 });
    const forecast = await apiGet(`/api/predict?${params}`, request.controller.signal);
    if (!isActiveRequest(request)) return;
    if (sameLocation && notificationsEnabled) notifyNewHighRiskDays(forecast, previousHighRiskDates);
    forecast.location = { ...forecast.location, ...location, name: formatLocation(location) };
    latest = forecast;
    renderDashboard(latest);
    showState("results");
    observeRevealElements();
    setStatus("");
  } catch (error) {
    if (!isActiveRequest(request) || error.name === "AbortError") return;
    if (latest) {
      showState("results");
      const previousLocation = latest.location?.name || location.name;
      setStatus(`Showing the previous forecast for ${previousLocation}. Refresh failed: ${error.message} Use Refresh to retry.`, true);
    } else {
      selectedLocation = null;
      showState("empty");
      setStatus(error.message, true);
    }
  }
}
function renderDashboard(data) { const location = data.location || selectedLocation; $("#location-name").textContent = location.name; const timeOptions = { dateStyle: "full", timeStyle: "short" }; if (data.timezone) timeOptions.timeZone = data.timezone; $("#location-datetime").textContent = new Date().toLocaleString(undefined, timeOptions); $("#source-badge").textContent = `Source: ${data.source}`; $("#current-timezone").textContent = data.timezone || "Local time"; renderCurrent(data); renderDetails(data); renderAi(data); renderForecast(data.days || []); renderChart(data); renderStats(data.days || []); renderNotes(data.days || []); renderAlerts(data.days || []); const evaluation = data.model_evaluation; $("#forecast-quality").textContent = evaluation?.available ? `Model validation: ${evaluation.overall_improvement_pct}% average improvement over a previous-day baseline across ${evaluation.validation_days} historical days. Confidence is a heuristic, not a guarantee.` : data.confidence_note; icons(); }
function renderCurrent(data) { const current = data.current || {}; const context = (data.daily_context || [])[0] || {}; $("#current-icon").innerHTML = currentIcon(current.weather_code); $("#current-temp").textContent = number(current.temperature_2m, "°"); $("#current-summary").textContent = weatherLabel(current.weather_code); $("#feels-like").textContent = number(current.apparent_temperature, "°"); $("#cloud-cover").textContent = number(current.cloud_cover, "%"); $("#sunrise").textContent = providerLocalTime(context.sunrise, { hour: "2-digit", minute: "2-digit" }); $("#sunset").textContent = providerLocalTime(context.sunset, { hour: "2-digit", minute: "2-digit" }); }
function renderDetails(data) { const current = data.current || {}; const currentHour = data.hourly?.find((hour) => !current.time || hour.time >= current.time); const uvIndex = current.uv_index ?? currentHour?.uv_index ?? data.daily_context?.[0]?.uv_index_max; const visibilityKm = current.visibility === null || current.visibility === undefined ? null : current.visibility / 1000; const details = [["droplets", "Humidity", number(current.relative_humidity_2m, "%")], ["wind", "Wind speed", number(current.wind_speed_10m, " km/h")], ["wind", "Wind direction", windDirection(current.wind_direction_10m)], ["gauge", "Pressure", number(current.pressure_msl, " hPa")], ["thermometer", "Feels like", number(current.apparent_temperature, "°C")], ["eye", "Visibility", number(visibilityKm, " km")], ["cloud", "Cloud cover", number(current.cloud_cover, "%")], ["sunrise", "UV index", number(uvIndex)]]; $("#weather-details").innerHTML = details.map(([icon, label, value]) => `<div class="metric"><i data-lucide="${icon}"></i><span>${label}<b>${value}</b></span></div>`).join(""); }
function renderAi(data) { const tomorrow = data.days?.[1] || data.days?.[0]; $("#ai-temp").textContent = tomorrow ? number(tomorrow.temp_max_c, "°C") : "Unavailable"; const confidence = tomorrow?.confidence; const hasConfidence = confidence && Number.isFinite(Number(confidence.score)); const score = hasConfidence ? Math.round(Number(confidence.score) * 100) : 0; $("#ai-confidence").textContent = hasConfidence ? `${confidence.level} · ${score}%` : "Unavailable"; $("#confidence-progress").style.width = `${score}%`; $("#confidence-note").textContent = data.confidence_note || "Confidence depends on historical data and provider agreement."; }
function renderForecast(days) { const row = $("#forecast-row"); row.className = "forecast-row"; if (forecastView === "hourly") return renderHourly(latest.hourly || []); const shown = days.slice(0, Number(forecastView)); row.innerHTML = shown.map((day, index) => `<article class="day-card ${index === 0 ? "today" : ""}"><div class="day-card__date">${dateLabel(day.date, index)}</div><div class="day-card__icon">${weatherIcon(day)}</div><div class="day-card__temp">${number(day.temp_max_c, "°")} <small>/ ${number(day.temp_min_c, "°")}</small></div><div class="day-card__line">Rain ${number(day.precipitation_probability, "%")}</div><div class="day-card__line">💧 ${number(day.precipitation_mm, " mm")}</div><div class="day-card__line">💨 ${number(day.windspeed_max_kmh, " km/h")}</div><span class="${riskClass(day.risk_level)}">${day.risk_level || "Low"} risk</span></article>`).join(""); }
function renderHourly(hours) { const row = $("#forecast-row"); row.className = "hourly-grid"; const currentTime = latest?.current?.time; const upcomingHours = currentTime ? hours.filter((hour) => hour.time >= currentTime) : hours; const shownHours = upcomingHours.slice(0, 24); if (!shownHours.length) { row.innerHTML = `<article class="card"><p class="muted">Hourly forecast is currently unavailable for this location.</p></article>`; return; } row.innerHTML = shownHours.map((hour) => `<article class="day-card hour-card"><div class="day-card__date">${timeLabel(hour.time)}</div><div class="day-card__icon">${weatherIcon({ time: hour.time, weather_code: hour.weather_code, precipitation_mm: hour.precipitation_mm, windspeed_max_kmh: hour.wind_kmh, temp_max_c: hour.temperature_c })}</div><div class="day-card__temp">${number(hour.temperature_c, "°")}</div><div class="day-card__line">Rain ${number(hour.precipitation_probability, "%")}</div><div class="day-card__line">💨 ${number(hour.wind_kmh, " km/h")} ${windDirection(hour.wind_direction_degrees)}</div></article>`).join(""); }
function renderChart(data) { if (!window.Chart) return; const days = data.days || []; const live = data.live_days || []; const model = data.model_days || []; const labels = days.map((day, index) => dateLabel(day.date, index)); const blendedTemps = days.map((day) => day.temp_max_c); const liveTemps = live.map((day) => day.temp_max_c); const modelTemps = model.map((day) => day.temp_max_c); if (chart) chart.destroy(); chart = new Chart($("#temperature-chart"), { type: "line", data: { labels, datasets: [{ label: "Blended forecast", data: blendedTemps, borderColor: "#38cfff", backgroundColor: "rgba(56,207,255,.12)", fill: true, tension: .4 }, { label: "Live provider", data: liveTemps, borderColor: "#22c55e", tension: .4 }, { label: "AI model", data: modelTemps, borderColor: "#a78bfa", borderDash: [5, 4], tension: .4 }] }, options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { labels: { color: "#b8d7ff", usePointStyle: true } } }, scales: { x: { ticks: { color: "#8faac9" }, grid: { color: "rgba(184,215,255,.08)" } }, y: { ticks: { color: "#8faac9", callback: (value) => `${value}°` }, grid: { color: "rgba(184,215,255,.08)" } } } } }); }
function renderStats(days) { const average = (values) => values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null; const avgTemp = average(days.map((day) => (day.temp_max_c + day.temp_min_c) / 2)); const rain = days.reduce((sum, day) => sum + Number(day.precipitation_mm || 0), 0); const wind = average(days.map((day) => day.windspeed_max_kmh)); const risk = days.some((day) => day.risk_level === "High") ? "High" : days.some((day) => day.risk_level === "Moderate") ? "Moderate" : "Low"; $("#quick-stats").innerHTML = [["thermometer", "Average temperature", number(avgTemp, "°C")], ["droplets", "Total rainfall", number(rain, " mm")], ["wind", "Average wind", number(wind, " km/h")], ["shield-check", "Overall risk", risk]].map(([icon, label, value]) => `<div class="stat"><span class="stat__label"><i data-lucide="${icon}"></i>${label}</span><strong>${value}</strong></div>`).join(""); }
function renderNotes(days) { const farmer = [...new Set(days.flatMap((day) => day.farmer_advisory || []))]; const traveler = [...new Set(days.flatMap((day) => day.traveler_advisory || []))]; $("#farmer-notes").innerHTML = farmer.slice(0, 4).map((note) => `<li>${note}</li>`).join("") || "<li>No weather-based field suggestions are available.</li>"; $("#traveler-notes").innerHTML = traveler.slice(0, 4).map((note) => `<li>${note}</li>`).join("") || "<li>No weather-based travel suggestions are available.</li>"; }
function renderAlerts(days) { const alerts = [...new Set(days.flatMap((day) => day.alerts || []))]; $("#alert-count").textContent = alerts.length; const banner = $("#alert-banner"); banner.hidden = false; banner.classList.toggle("alert-banner--clear", !alerts.length); const summary = alerts.length ? `<span class="alert-banner__message"><strong>Weather alerts</strong> · ${alerts.join(" · ")}</span>` : `<span class="alert-banner__message"><span class="alert-check" aria-hidden="true">✓</span><span><strong>No significant weather alerts</strong><small>Conditions are below the configured risk thresholds.</small></span></span>`; banner.innerHTML = `${summary}<button id="notifications-btn" class="notification-toggle" type="button" aria-pressed="${notificationsEnabled}"><i data-lucide="bell"></i><span></span></button>`; $("#notifications-btn").onclick = toggleNotifications; updateNotificationControl(); }
function setView(view) { forecastView = view; document.querySelectorAll("[data-view]").forEach((button) => button.classList.toggle("active", button.dataset.view === view)); if (latest) renderForecast(latest.days || []); }
searchBtn.onclick = handleSearch; locationInput.onkeydown = (event) => { if (event.key === "ArrowDown") { event.preventDefault(); highlightLocation(highlightedLocationIndex + 1); } else if (event.key === "ArrowUp") { event.preventDefault(); highlightLocation(highlightedLocationIndex - 1); } else if (event.key === "Escape") { resultsList.hidden = true; highlightedLocationIndex = -1; } else if (event.key === "Enter") { const items = [...resultsList.querySelectorAll("li")]; if (!resultsList.hidden && highlightedLocationIndex >= 0 && items[highlightedLocationIndex]) items[highlightedLocationIndex].click(); else handleSearch(); } }; document.addEventListener("click", (event) => { if (!event.target.closest(".search-field")) { resultsList.hidden = true; highlightedLocationIndex = -1; } }); document.querySelectorAll(".chip").forEach((chip) => { chip.onclick = () => { locationInput.value = chip.dataset.example; handleSearch(); }; }); document.querySelectorAll("[data-view]").forEach((button) => { button.onclick = () => setView(button.dataset.view); }); $("#refresh-btn").onclick = () => { if (selectedLocation) { const request = beginRequest(false); setSearchBusy(true); loadForecast(selectedLocation, request).finally(() => finishRequest(request)); } }; $("#alerts-btn").onclick = () => { if (latest) $("#alert-banner").scrollIntoView({ behavior: "smooth", block: "center" }); }; $("#sidebar-toggle").onclick = () => { const sidebar = $("#sidebar"); const collapsed = sidebar.classList.toggle("collapsed"); sidebar.style.width = collapsed ? "76px" : ""; sidebar.querySelectorAll(".brand-mark>div,.nav__item span,.sidebar-footer span:last-child").forEach((element) => { element.style.display = collapsed ? "none" : ""; }); sidebar.querySelectorAll(".nav__item").forEach((item) => { item.style.justifyContent = collapsed ? "center" : ""; }); }; $("#mobile-menu").onclick = () => $("#sidebar").classList.toggle("open"); document.querySelectorAll(".nav__item").forEach((link) => { link.onclick = () => { document.querySelectorAll(".nav__item").forEach((item) => item.classList.remove("active")); link.classList.add("active"); $("#sidebar").classList.remove("open"); }; }); showState("empty"); $("#refresh-btn").disabled = true; addGeocodingAttribution(); icons();
locationInput.setAttribute("role", "combobox");
locationInput.setAttribute("aria-autocomplete", "list");
locationInput.setAttribute("aria-controls", "location-results");
locationInput.setAttribute("aria-expanded", "false");
resultsList.setAttribute("role", "listbox");
const mobileMenuButton = $("#mobile-menu");
const sidebar = $("#sidebar");
const sidebarBackdrop = $("#sidebar-backdrop");
let drawerScrollPosition = 0;
mobileMenuButton.setAttribute("aria-controls", "sidebar");
mobileMenuButton.setAttribute("aria-expanded", "false");
$("#sidebar-toggle").setAttribute("aria-expanded", "true");
locationInput.onkeydown = (event) => {
  if (event.key === "ArrowDown") {
    event.preventDefault();
    highlightLocation(highlightedLocationIndex + 1);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    highlightLocation(highlightedLocationIndex - 1);
  } else if (event.key === "Escape") {
    resultsList.hidden = true;
    locationInput.setAttribute("aria-expanded", "false");
    locationInput.removeAttribute("aria-activedescendant");
    highlightedLocationIndex = -1;
  } else if (event.key === "Enter") {
    const items = [...resultsList.querySelectorAll("li")];
    if (!resultsList.hidden && highlightedLocationIndex >= 0 && items[highlightedLocationIndex]) {
      items[highlightedLocationIndex].click();
    } else {
      handleSearch();
    }
  }
};
document.addEventListener("click", (event) => {
  if (!event.target.closest(".search-field")) {
    locationInput.setAttribute("aria-expanded", String(!resultsList.hidden));
    if (resultsList.hidden) locationInput.removeAttribute("aria-activedescendant");
  }
});
$("#sidebar-toggle").onclick = () => {
  const sidebar = $("#sidebar");
  const collapsed = sidebar.classList.toggle("collapsed");
  sidebar.style.width = collapsed ? "76px" : "";
  sidebar.querySelectorAll(".brand-mark>div,.nav__item span,.sidebar-footer span:last-child").forEach((element) => {
    element.style.display = collapsed ? "none" : "";
  });
  sidebar.querySelectorAll(".nav__item").forEach((item) => {
    item.style.justifyContent = collapsed ? "center" : "";
  });
  const toggle = $("#sidebar-toggle");
  toggle.setAttribute("aria-expanded", String(!collapsed));
  toggle.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
};
function setDrawerOpen(open) {
  const wasOpen = sidebar.classList.contains("open");
  if (open) drawerScrollPosition = window.scrollY;
  if (open) {
    const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth;
    document.body.style.setProperty("--drawer-scrollbar-width", `${scrollbarWidth}px`);
    document.body.style.position = "fixed";
    document.body.style.top = `-${drawerScrollPosition}px`;
    document.body.style.left = "0";
    document.body.style.right = "0";
  } else if (wasOpen) {
    document.body.style.removeProperty("--drawer-scrollbar-width");
    document.body.style.removeProperty("position");
    document.body.style.removeProperty("top");
    document.body.style.removeProperty("left");
    document.body.style.removeProperty("right");
  }
  sidebar.classList.toggle("open", open);
  document.body.classList.toggle("drawer-open", open);
  sidebarBackdrop.setAttribute("aria-hidden", String(!open));
  mobileMenuButton.setAttribute("aria-expanded", String(open));
  mobileMenuButton.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
  if (open) {
    sidebarBackdrop.removeAttribute("tabindex");
  } else {
    sidebarBackdrop.setAttribute("tabindex", "-1");
  }
  if (!open && wasOpen) {
    const previousScrollBehavior = document.documentElement.style.scrollBehavior;
    document.documentElement.style.scrollBehavior = "auto";
    window.scrollTo(0, drawerScrollPosition);
    document.documentElement.style.scrollBehavior = previousScrollBehavior;
  }
}
mobileMenuButton.onclick = () => setDrawerOpen(!sidebar.classList.contains("open"));
sidebarBackdrop.onclick = () => setDrawerOpen(false);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && sidebar.classList.contains("open")) setDrawerOpen(false);
});
window.addEventListener("resize", () => {
  if (!window.matchMedia("(max-width: 800px)").matches && sidebar.classList.contains("open")) {
    setDrawerOpen(false);
  }
});
document.querySelectorAll(".nav__item").forEach((link) => {
  link.onclick = () => {
    document.querySelectorAll(".nav__item").forEach((item) => item.classList.remove("active"));
    link.classList.add("active");
    setDrawerOpen(false);
  };
});
function observeRevealElements() {
  const targets = document.querySelectorAll(
    ".section-block, .dashboard-grid > .card, .ai-card, .note-card, .footer, " +
    "#results .location-bar, #results .hero-grid > .card"
  );
  if (!("IntersectionObserver" in window)) {
    targets.forEach((element) => element.classList.add("motion-visible"));
    return;
  }
  if (!revealObserver) {
    revealObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("motion-visible");
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.01, rootMargin: "0px 0px -24px 0px" });
  }
  targets.forEach((element) => {
    if (element.dataset.motionObserved || element.classList.contains("motion-visible")) return;
    element.dataset.motionObserved = "true";
    element.classList.add("motion-reveal");
    revealObserver.observe(element);
  });
}
observeRevealElements();