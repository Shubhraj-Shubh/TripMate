# planner-backend/mcp_tools.py
"""
Grounding tools for the planner's specialists.

  web_search                Tavily search
  get_destination_weather   OpenWeather (falls back to Tavily)
  get_flights               AviationStack live flight schedules (falls back to Tavily)
  get_trains_between        RailRadar trains between two station codes (falls back to Tavily)
  get_bus_options           Tavily search for intercity buses
  get_local_transport       Tavily search for getting around the destination

Every tool returns plain text for the LLM and never raises, so one failing API
cannot break a specialist. Each call is a LangSmith "tool" span when tracing is on.
"""
import requests

from config import TAVILY_API_KEY, RAILRADAR_API_KEY, OPENWEATHER_API_KEY, AVIATION_STACK_API_KEY
from tracing import traceable


def _configured(key: str) -> bool:
    return bool(key) and not key.startswith("your_")


@traceable(run_type="tool", name="tavily_search")
def web_search(query: str) -> str:
    """Fast travel search through the Tavily API."""
    if _configured(TAVILY_API_KEY):
        try:
            res = requests.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": TAVILY_API_KEY,
                    "query": query,
                    "search_depth": "basic",
                    "include_answer": True,
                    "max_results": 4
                },
                timeout=8
            )
            if res.status_code == 200:
                data = res.json()
                parts = []
                if data.get("answer"):
                    parts.append(f"Summary: {data['answer']}")
                parts += [r.get("content", "") for r in data.get("results", [])[:3]]
                combined = "\n".join(p for p in parts if p)
                if combined.strip():
                    return combined
        except Exception:
            pass
    return f"No live search data available for: {query}."


@traceable(run_type="tool", name="openweather")
def get_destination_weather(destination: str) -> str:
    """Current weather from OpenWeather, otherwise a Tavily search."""
    if _configured(OPENWEATHER_API_KEY):
        try:
            geo_res = requests.get(
                "https://api.openweathermap.org/geo/1.0/direct",
                params={"q": destination, "limit": 1, "appid": OPENWEATHER_API_KEY},
                timeout=5
            )
            if geo_res.status_code == 200 and geo_res.json():
                geo = geo_res.json()[0]
                w_res = requests.get(
                    "https://api.openweathermap.org/data/2.5/weather",
                    params={"lat": geo["lat"], "lon": geo["lon"], "units": "metric", "appid": OPENWEATHER_API_KEY},
                    timeout=5
                )
                if w_res.status_code == 200:
                    w = w_res.json()
                    temp = w.get("main", {}).get("temp")
                    desc = w.get("weather", [{}])[0].get("description", "clear")
                    humidity = w.get("main", {}).get("humidity")
                    return f"Current weather in {destination}: {temp}°C, {desc}, humidity {humidity}%."
        except Exception:
            pass
    return web_search(f"current weather and seasonal temperature forecast in {destination}")


@traceable(run_type="tool", name="aviationstack_flights")
def get_flights(origin_iata: str, destination_iata: str, origin: str = "", destination: str = "") -> str:
    """Scheduled flights on a route from AviationStack; fares come from a Tavily search."""
    lines = []
    if _configured(AVIATION_STACK_API_KEY) and origin_iata and destination_iata:
        try:
            res = requests.get(
                "http://api.aviationstack.com/v1/flights",  # the free plan only allows http
                params={
                    "access_key": AVIATION_STACK_API_KEY,
                    "dep_iata": origin_iata.upper(),
                    "arr_iata": destination_iata.upper(),
                    "limit": 15
                },
                timeout=8
            )
            data = res.json() if res.status_code == 200 else {}
            if data.get("error"):
                lines.append(f"AviationStack notice: {data['error'].get('message', 'request failed')}")
            seen = set()
            for f in data.get("data", []) or []:
                airline = (f.get("airline") or {}).get("name") or "Unknown airline"
                number = (f.get("flight") or {}).get("iata") or (f.get("flight") or {}).get("number") or "?"
                if number in seen:
                    continue
                seen.add(number)
                dep = (f.get("departure") or {}).get("scheduled", "")[11:16]
                arr = (f.get("arrival") or {}).get("scheduled", "")[11:16]
                lines.append(f"- {airline} {number}: {origin_iata.upper()} {dep} -> {destination_iata.upper()} {arr}")
                if len(seen) >= 8:
                    break
            if seen:
                lines.insert(0, f"AviationStack live schedules {origin_iata.upper()} -> {destination_iata.upper()}:")
        except Exception:
            pass

    route = f"{origin or origin_iata} to {destination or destination_iata}"
    fares = web_search(f"cheapest flight fare in INR from {route}, airlines and flight duration")
    if not lines:
        lines.append(f"No live AviationStack schedules for {route}.")
    return "\n".join(lines) + f"\n\nFare research:\n{fares}"


@traceable(run_type="tool", name="railradar_trains")
def get_trains_between(from_code: str, to_code: str, origin: str = "", destination: str = "") -> str:
    """Direct trains between two Indian Railways station codes from RailRadar."""
    if _configured(RAILRADAR_API_KEY) and from_code and to_code:
        try:
            res = requests.get(
                f"https://api.railradar.in/v1/trains/between/{from_code.upper()}/{to_code.upper()}",
                headers={"Authorization": f"Bearer {RAILRADAR_API_KEY}"},
                params={"byCity": "true"},
                timeout=8
            )
            if res.status_code == 200:
                data = res.json().get("data", {})
                trains = data.get("trains", [])
                if trains:
                    out = [f"RailRadar direct trains {from_code.upper()} -> {to_code.upper()} ({data.get('count', len(trains))} found):"]
                    for t in trains[:8]:
                        train = t.get("train", {})
                        frm = t.get("from", {})
                        to = t.get("to", {})
                        out.append(
                            f"- {train.get('number')} {train.get('name')} ({train.get('type', '')}): "
                            f"{frm.get('code')} {frm.get('departure')} -> {to.get('code')} {to.get('arrival')}, "
                            f"{t.get('duration', '?')}, runs {', '.join(train.get('runDays', []) or [])}"
                        )
                    fares = web_search(f"train ticket fare sleeper 3AC 2AC {origin or from_code} to {destination or to_code}")
                    return "\n".join(out) + f"\n\nFare research:\n{fares}"
                return f"RailRadar: no direct train between {from_code.upper()} and {to_code.upper()}."
        except Exception:
            pass
    return web_search(f"trains from {origin or from_code} to {destination or to_code} IRCTC schedule and fares")


@traceable(run_type="tool", name="bus_search")
def get_bus_options(origin: str, destination: str) -> str:
    return web_search(f"intercity bus from {origin} to {destination} Volvo sleeper state RTC fare duration RedBus")


@traceable(run_type="tool", name="local_transport_search")
def get_local_transport(destination: str) -> str:
    return web_search(f"how to get around {destination}: local transport, cabs, scooter rental, auto prices")
