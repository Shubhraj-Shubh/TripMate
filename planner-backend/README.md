# ✈️ AI Planner Backend - Multi-Agent Itinerary Orchestrator

FastAPI & **LangGraph** multi-agent microservice that generates multi-day travel itineraries with real-time flight logistics, Indian Railways train schedules, intercity bus fares, hotel recommendations, and weather forecasts.

---

## 📂 Folder Structure

```
planner-backend/
├── app.py          # FastAPI REST endpoints (/api/travel, /api/travel/approve, /api/travel/saved)
├── graph.py        # LangGraph StateGraph compiled with in-memory checkpointer
├── nodes.py        # Specialist agent nodes (Questionnaire, Supervisor, Flight/Transit, Hotel, Weather, Budget, Itinerary)
├── mcp_tools.py    # Travel tool integrations (Tavily, AviationStack, RailRadar, OpenWeather)
├── state.py        # TypedDict AgentState & TripConstraints
├── reducer.py      # Trace item creation & Markdown text cleaner
├── db.py           # MongoDB persistence for drafts (planner_sessions) & published plans (saveditineraries)
├── config.py       # API keys & model fallback configuration
└── .env.example    # Environment template
```

---

## 🤖 Multi-Agent Specialist Team

```
               ┌───────────────────────┐
               │    Supervisor Node    │
               │ (Strict Constraints)  │
               └───────────┬───────────┘
                           │
      ┌────────────┬───────┴───────┬────────────┐
      ▼            ▼               ▼            ▼
┌───────────┐┌───────────┐   ┌───────────┐┌───────────┐
│  Transit  ││   Hotel   │   │  Weather  ││  Budget   │
│Specialist ││Specialist │   │Specialist ││Specialist │
└─────┬─────┘└─────┬─────┘   └─────┬─────┘└─────┬─────┘
      │            │               │            │
      └────────────┴───────┬───────┴────────────┘
                           ▼
               ┌───────────────────────┐
               │  Itinerary Synthesis  │
               │ (Day-by-Day Schedule) │
               └───────────────────────┘
```

---

## 🚀 Setup & Local Development

1. Install dependencies:
   ```bash
   pip install fastapi uvicorn google-genai langgraph langchain-core pymongo python-dotenv requests
   ```
2. Configure `.env`:
   ```env
   PORT=8001
   MONGO_URI=mongodb+srv://...
   GEMINI_API_KEY=AIzaSy...
   TAVILY_API_KEY=tvly-dev-...
   RAILRADAR_API_KEY=rg_...
   OPENWEATHER_API_KEY=...
   ```
3. Run server:
   ```bash
   python app.py
   ```


## How the graph works

```
START -> guardrail -> supervisor --+--> flight_agent  (transit sub-graph, see below)
           |                       +--> hotel_agent
           +-> END (not travel)    +--> weather_agent
                                   +--> budget_agent
                                   +--> itinerary_agent
                                            | fan-in
                                     human_approval (draft)
                                            |
                                     review_gate  <- interrupt(), waits for the user
                                      approved | feedback
                                     final_agent | -> supervisor (re-plan)
```

* **Parallel fan-out:** `route_after_supervisor` returns a list of nodes, so all selected
  specialists run in one superstep. `execution_trace` uses `operator.add`, so parallel
  branches append instead of overwriting.
* **Transit sub-graph** (`transit_graph.py`): a second supervisor routes to four transit
  specialists in parallel: flights (AviationStack schedules + Tavily fares), trains
  (RailRadar `/v1/trains/between/{from}/{to}`, Tavily fallback), intercity buses and local
  commute (Tavily). One LLM call routes and resolves IATA / station codes, one synthesises.
* **Human in the loop:** `review_gate` calls LangGraph `interrupt()`. `POST /api/travel/approve`
  resumes the paused run with `Command(resume=...)`. With `MONGO_URI` set the checkpointer is
  `MongoDBSaver`, so a draft waiting for review survives restarts.
* **Auth:** every endpoint verifies the Clerk session JWT (`clerk_auth.py`) and takes the user
  id from it. Saved plans are always scoped to that user.
* **LangSmith:** set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`.
  LangGraph traces every node; Gemini calls and travel APIs appear as child `llm` / `tool` spans.
