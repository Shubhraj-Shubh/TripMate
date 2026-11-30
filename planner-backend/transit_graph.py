# planner-backend/transit_graph.py
"""
Transit sub-graph: a second-level LangGraph supervisor that routes to four
transit specialists in parallel.

    transit_supervisor ──┬─> flight_specialist  (AviationStack + Tavily fares)
                         ├─> rail_specialist    (RailRadar, Tavily fallback)
                         ├─> bus_specialist     (Tavily)
                         └─> local_specialist   (Tavily)
                                   │ fan-in
                             transit_synthesizer (one Gemini call)

The supervisor makes one LLM call to decide which modes make sense (e.g. no
trains to Bali) and to resolve IATA airport codes and Indian Railways station
codes. The specialists only call their APIs, so a full transit run costs two
LLM calls. The main planner graph runs this sub-graph inside `flight_agent`.
"""
import operator
from typing import Annotated, Any, Dict, List, TypedDict

from langgraph.graph import StateGraph, START, END

from llm import call_gemini, extract_json
from mcp_tools import get_flights, get_trains_between, get_bus_options, get_local_transport
from reducer import create_trace_item, clean_markdown_text

ALL_MODES = ["flights", "trains", "buses", "local"]

# Used when the LLM is unavailable: (IATA airport, Indian Railways station code)
KNOWN_CODES = {
    "delhi": ("DEL", "NDLS"), "new delhi": ("DEL", "NDLS"), "mumbai": ("BOM", "CSMT"),
    "bengaluru": ("BLR", "SBC"), "bangalore": ("BLR", "SBC"), "kolkata": ("CCU", "HWH"),
    "chennai": ("MAA", "MAS"), "hyderabad": ("HYD", "SC"), "goa": ("GOI", "MAO"),
    "jaipur": ("JAI", "JP"), "pune": ("PNQ", "PUNE"), "ahmedabad": ("AMD", "ADI"),
    "kochi": ("COK", "ERS"), "varanasi": ("VNS", "BSB"), "lucknow": ("LKO", "LKO"),
    "amritsar": ("ATQ", "ASR"), "udaipur": ("UDR", "UDZ"), "manali": ("KUU", ""),
    "shimla": ("", "SML"), "kharagpur": ("", "KGP"), "bhubaneswar": ("BBI", "BBS"),
}


def _merge(a: Dict[str, str], b: Dict[str, str]) -> Dict[str, str]:
    return {**(a or {}), **(b or {})}


class TransitState(TypedDict, total=False):
    origin: str
    destination: str
    budget: str
    request_text: str
    modes: List[str]
    codes: Dict[str, str]
    reasoning: str
    results: Annotated[Dict[str, str], _merge]          # parallel specialists write distinct keys
    trace: Annotated[List[Dict[str, Any]], operator.add]
    report: str


def _known(place: str, index: int) -> str:
    return KNOWN_CODES.get((place or "").strip().lower(), ("", ""))[index]


def transit_supervisor(state: TransitState) -> dict:
    origin = state.get("origin") or ""
    destination = state.get("destination") or ""
    text = (state.get("request_text") or "").lower()

    prompt = f"""
You route transit research for a trip. Origin: "{origin or 'unknown'}". Destination: "{destination}".
User request (may contain constraints): "{state.get('request_text', '')}"

Decide which of these modes are useful: "flights", "trains", "buses", "local".
- "trains" and "buses" only if both places are in India (or a realistic overland route exists).
- Skip "flights" if the places are close (< 300 km) or the user says no flights.
- Always keep "local" (getting around the destination).
Resolve codes ("" if unknown or not applicable):
- IATA code of the main airport serving each place
- Indian Railways station code of the main station for each place

Respond in JSON only:
{{"modes": ["flights", "trains", "buses", "local"],
  "origin_iata": "", "destination_iata": "",
  "origin_station": "", "destination_station": "",
  "reasoning": "one sentence"}}
"""
    data = extract_json(call_gemini(prompt))
    modes = [m for m in data.get("modes", []) if m in ALL_MODES] or list(ALL_MODES)

    # Hard rules from the user's own words win over the model
    if "no flight" in text or "without flight" in text:
        modes = [m for m in modes if m != "flights"]
    if "no train" in text:
        modes = [m for m in modes if m != "trains"]
    if "no bus" in text:
        modes = [m for m in modes if m != "buses"]
    if not origin:  # nothing to route from: only local transport is meaningful
        modes = [m for m in modes if m == "local"] or ["local"]
    if "local" not in modes:
        modes.append("local")

    codes = {
        "origin_iata": (data.get("origin_iata") or _known(origin, 0)).upper(),
        "destination_iata": (data.get("destination_iata") or _known(destination, 0)).upper(),
        "origin_station": (data.get("origin_station") or _known(origin, 1)).upper(),
        "destination_station": (data.get("destination_station") or _known(destination, 1)).upper(),
    }
    reasoning = data.get("reasoning") or f"Researching {', '.join(modes)} for {origin or '?'} -> {destination}."
    return {
        "modes": modes,
        "codes": codes,
        "reasoning": reasoning,
        "trace": create_trace_item("transit_supervisor", "completed", f"Routed to {', '.join(modes)} specialists"),
    }


def route_transit(state: TransitState) -> List[str]:
    return [f"{m}_specialist" for m in state.get("modes", ["local"])]


def flights_specialist(state: TransitState) -> dict:
    codes = state.get("codes", {})
    text = get_flights(codes.get("origin_iata", ""), codes.get("destination_iata", ""),
                       state.get("origin", ""), state.get("destination", ""))
    return {"results": {"flights": text},
            "trace": create_trace_item("flight_specialist", "completed", "AviationStack schedules + fare search")}


def trains_specialist(state: TransitState) -> dict:
    codes = state.get("codes", {})
    text = get_trains_between(codes.get("origin_station", ""), codes.get("destination_station", ""),
                              state.get("origin", ""), state.get("destination", ""))
    return {"results": {"trains": text},
            "trace": create_trace_item("rail_specialist", "completed", "RailRadar trains between stations")}


def buses_specialist(state: TransitState) -> dict:
    text = get_bus_options(state.get("origin", ""), state.get("destination", ""))
    return {"results": {"buses": text},
            "trace": create_trace_item("bus_specialist", "completed", "Intercity bus search")}


def local_specialist(state: TransitState) -> dict:
    text = get_local_transport(state.get("destination", ""))
    return {"results": {"local": text},
            "trace": create_trace_item("local_specialist", "completed", "Local commute search")}


def transit_synthesizer(state: TransitState) -> dict:
    results = state.get("results", {})
    sections = {
        "flights": "### ✈️ Flights & Airports",
        "trains": "### 🚆 Trains (Indian Railways)",
        "buses": "### 🚌 Intercity Buses & Road Trips",
        "local": "### 🛵 Local Commute & Rental Tips",
    }
    research = "\n\n".join(f"{sections[k]} (research)\n{v}" for k, v in results.items() if k in sections)
    headings = "\n".join(sections[k] for k in ALL_MODES if k in results)
    prompt = f"""
You are the Transit & Transportation Specialist.
Write a Markdown transport section for a trip from {state.get('origin') or 'the traveller’s city'} to {state.get('destination')}
on a {state.get('budget') or 'moderate'} budget. Use only these headings, in this order:
{headings}

Use the research below. Quote real flight numbers, train numbers and timings when they appear in it,
give fare ranges in INR (₹), and say clearly when a mode was not available.

{research}
"""
    report = clean_markdown_text(call_gemini(prompt, "You are an expert travel logistics specialist."))
    return {"report": report,
            "trace": create_trace_item("transit_synthesizer", "completed", f"Combined {len(results)} transit specialists")}


_builder = StateGraph(TransitState)
_builder.add_node("transit_supervisor", transit_supervisor)
_builder.add_node("flights_specialist", flights_specialist)
_builder.add_node("trains_specialist", trains_specialist)
_builder.add_node("buses_specialist", buses_specialist)
_builder.add_node("local_specialist", local_specialist)
_builder.add_node("transit_synthesizer", transit_synthesizer)
_builder.add_edge(START, "transit_supervisor")
_builder.add_conditional_edges("transit_supervisor", route_transit,
                               ["flights_specialist", "trains_specialist", "buses_specialist", "local_specialist"])
for _node in ["flights_specialist", "trains_specialist", "buses_specialist", "local_specialist"]:
    _builder.add_edge(_node, "transit_synthesizer")
_builder.add_edge("transit_synthesizer", END)

transit_graph = _builder.compile()
