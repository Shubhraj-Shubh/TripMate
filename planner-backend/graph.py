# planner-backend/graph.py
"""
Planner graph

  START -> guardrail -> supervisor ──┬─> flight_agent (transit sub-graph: 4 specialists)
             │                       ├─> hotel_agent
             └─> END (not travel)    ├─> weather_agent
                                     ├─> budget_agent
                                     └─> itinerary_agent
                                              │ fan-in
                                       human_approval (compile draft)
                                              │
                                       review_gate  <- interrupt(): waits for the user
                                        │        │
                              approved  │        │ feedback
                                        v        └──────> supervisor (re-plan with feedback)
                                   final_agent -> END

The paused run lives in the checkpointer. With MONGO_URI set it is MongoDB, so a
draft survives restarts and works across several server instances; otherwise an
in-memory saver is used (fine for local development).
"""
import logging

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver

from config import MONGO_URI
from state import AgentState
import runtime
from nodes import (
    guardrail_node,
    supervisor_node,
    flight_node,
    hotel_node,
    weather_node,
    budget_node,
    itinerary_node,
    human_approval_node,
    review_gate_node,
    final_agent_node
)

log = logging.getLogger("planner.graph")
SPECIALISTS = ["flight_agent", "hotel_agent", "weather_agent", "budget_agent", "itinerary_agent"]


def route_guardrail(state: AgentState) -> str:
    """Rejected queries end here, before any specialist spends tokens."""
    if state.get("error") in ("IRRELEVANT_QUERY", "INVALID_DESTINATION"):
        return END
    return "supervisor"


def route_after_supervisor(state: AgentState) -> list:
    """Fan-out: every selected specialist runs in parallel in the same superstep."""
    if runtime.is_cancelled(state.get("thread_id")):
        return [END]
    selected = state.get("selected_agents", [])
    routes = [name for name in SPECIALISTS if name in selected]
    return routes or ["itinerary_agent", "budget_agent"]


def route_after_review(state: AgentState) -> str:
    return "final_agent" if state.get("approved") else "supervisor"


builder = StateGraph(AgentState)
builder.add_node("guardrail", guardrail_node)
builder.add_node("supervisor", supervisor_node)
builder.add_node("flight_agent", flight_node)
builder.add_node("hotel_agent", hotel_node)
builder.add_node("weather_agent", weather_node)
builder.add_node("budget_agent", budget_node)
builder.add_node("itinerary_agent", itinerary_node)
builder.add_node("human_approval", human_approval_node)
builder.add_node("review_gate", review_gate_node)
builder.add_node("final_agent", final_agent_node)

builder.add_edge(START, "guardrail")
builder.add_conditional_edges("guardrail", route_guardrail, ["supervisor", END])
builder.add_conditional_edges("supervisor", route_after_supervisor, SPECIALISTS + [END])
for specialist in SPECIALISTS:
    builder.add_edge(specialist, "human_approval")   # fan-in
builder.add_edge("human_approval", "review_gate")
builder.add_conditional_edges("review_gate", route_after_review, ["final_agent", "supervisor"])
builder.add_edge("final_agent", END)


def _make_checkpointer():
    if MONGO_URI:
        try:
            from pymongo import MongoClient
            from langgraph.checkpoint.mongodb import MongoDBSaver
            client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
            client.admin.command("ping")
            log.info("planner: using MongoDB checkpointer")
            return MongoDBSaver(
                client,
                db_name="test",
                checkpoint_collection_name="planner_checkpoints",
                writes_collection_name="planner_checkpoint_writes",
            )
        except Exception as exc:
            log.warning("planner: MongoDB checkpointer unavailable (%s), using MemorySaver", exc)
    return MemorySaver()


checkpointer = _make_checkpointer()
travel_graph = builder.compile(checkpointer=checkpointer)
