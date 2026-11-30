# planner-backend/app.py
import asyncio
import uuid
from typing import Optional, List, Dict, Any

from fastapi import FastAPI, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from langchain_core.messages import HumanMessage
from langgraph.types import Command

from config import PORT
from clerk_auth import AuthUser, require_user
from graph import travel_graph
from nodes import questionnaire_node, guardrail_node
from state import AgentState
from tracing import run_config, tracing_enabled
import db
import runtime

app = FastAPI(title="TripMate AI Travel Planner API", version="3.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class TravelRequest(BaseModel):
    message: str
    thread_id: Optional[str] = None
    answers: Optional[Dict[str, str]] = None


class ApprovalRequest(BaseModel):
    thread_id: str
    approved: Optional[bool] = False
    feedback: Optional[str] = ""
    trip_constraints: Optional[Dict[str, Any]] = None


class CancelRequest(BaseModel):
    thread_id: str


class SavePlanRequest(BaseModel):
    planId: Optional[str] = None
    title: Optional[str] = "AI Travel Plan"
    destination: Optional[str] = "Destination"
    duration: Optional[str] = "4 Days"
    groupSize: Optional[str] = "Solo/Group"
    budget: Optional[str] = "Moderate"
    itinerary: str
    selectedAgents: Optional[List[str]] = []
    version: Optional[int] = 1
    status: Optional[str] = "finalized"
    revisionFeedback: Optional[str] = ""


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "planner-backend",
        "port": PORT,
        "mongo_connected": db.db is not None,
        "checkpointer": type(travel_graph.checkpointer).__name__,
        "langsmith_tracing": tracing_enabled(),
        "features": ["langgraph_supervisor", "transit_subgraph", "interrupt_hitl", "clerk_auth"]
    }


def _snapshot(thread_id: str):
    try:
        return travel_graph.get_state({"configurable": {"thread_id": thread_id}})
    except Exception:
        return None


def _pending_review(snapshot) -> bool:
    return bool(snapshot and snapshot.next and "review_gate" in snapshot.next)


def _plan_response(thread_id: str, values: Dict[str, Any], requires_approval: bool) -> Dict[str, Any]:
    answer = values.get("final_response") or "Draft travel plan generated successfully."
    return {
        "success": True,
        "thread_id": thread_id,
        "answer": answer,
        "itinerary": answer,
        "approved": not requires_approval,
        "requires_approval": requires_approval,
        "revision_count": values.get("revision_count", 0),
        "selected_agents": values.get("selected_agents", []),
        "supervisor_reasoning": values.get("supervisor_reasoning", ""),
        "trip_constraints": values.get("trip_constraints", {}),
        "execution_trace": values.get("execution_trace", []),
        "flight_results": values.get("flight_results", ""),
        "hotel_results": values.get("hotel_results", ""),
        "weather_results": values.get("weather_results", ""),
        "budget_results": values.get("budget_results", "")
    }


@app.post("/api/travel/questionnaire")
async def check_questionnaire(req: TravelRequest, user: AuthUser = Depends(require_user)):
    """Guardrail, then clarifying questions for whatever the request leaves out."""
    user_msg = req.message.strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    state: AgentState = {"messages": [HumanMessage(content=user_msg)], "execution_trace": []}
    guard = await asyncio.to_thread(guardrail_node, state)
    if guard.get("error"):
        return {
            "success": True,
            "is_travel_related": False,
            "needs_clarification": False,
            "guardrail_message": guard.get("final_response", "Please enter a valid destination name or travel query.")
        }

    res = await asyncio.to_thread(questionnaire_node, state)
    return {
        "success": True,
        "is_travel_related": True,
        "needs_clarification": res.get("needs_clarification", False),
        "questions": res.get("clarifying_questions", []),
        "assumptions": res.get("trip_constraints", {}).get("assumptions_made", []),
        "detected_destination": res.get("trip_constraints", {}).get("destination", "")
    }


@app.post("/api/travel")
async def generate_plan(req: TravelRequest, user: AuthUser = Depends(require_user)):
    """Runs the multi-agent graph until it pauses at the review gate (interrupt)."""
    user_msg = req.message.strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    # Every plan gets a thread of its own. A client-chosen id is accepted only if it
    # is unused, so a new plan can never append to an old run's messages and trace.
    thread_id = req.thread_id or str(uuid.uuid4())
    existing = _snapshot(thread_id)
    if existing and existing.values:
        thread_id = str(uuid.uuid4())
    runtime.clear(thread_id)

    initial_state: AgentState = {
        "messages": [HumanMessage(content=user_msg)],
        "thread_id": thread_id,
        "owner_id": user.user_id,
        "execution_trace": [],
        "trip_constraints": {},
        "selected_agents": [],
        "revision_count": 0
    }
    config = run_config(thread_id, user.user_id, "plan-trip")

    try:
        await asyncio.to_thread(travel_graph.invoke, initial_state, config)
    except Exception as e:
        return {"success": False, "thread_id": thread_id, "error": f"Graph execution notice: {e}"}

    if runtime.is_cancelled(thread_id):
        runtime.clear(thread_id)
        return {"success": False, "cancelled": True, "error": "Plan generation was cancelled by user."}

    snapshot = _snapshot(thread_id)
    values = dict(snapshot.values) if snapshot else {}
    if values.get("error") in ("IRRELEVANT_QUERY", "INVALID_DESTINATION") or not _pending_review(snapshot):
        return {
            "success": False,
            "is_travel_related": False,
            "error": values.get("final_response", "Please provide a valid travel destination.")
        }

    db.save_session_state(thread_id, values)  # mirror for the in-memory checkpointer case
    return _plan_response(thread_id, values, requires_approval=True)


def _restore_from_mirror(thread_id: str, user_id: str) -> bool:
    """Only needed with MemorySaver after a restart: rebuild the paused run from the
    Mongo mirror so the review gate can be resumed. Returns True on success."""
    saved = db.get_session_state(thread_id)
    if not saved or saved.get("owner_id") != user_id:
        return False
    values = dict(saved)
    values["messages"] = [HumanMessage(content=str(m)) for m in values.get("messages", [])]
    values.pop("execution_trace", None)  # re-added below, would otherwise be duplicated
    config = {"configurable": {"thread_id": thread_id}}
    travel_graph.update_state(config, values, as_node="human_approval")
    travel_graph.update_state(config, {"execution_trace": saved.get("execution_trace", [])}, as_node="human_approval")
    return _pending_review(_snapshot(thread_id))


@app.post("/api/travel/approve")
async def process_approval(req: ApprovalRequest, user: AuthUser = Depends(require_user)):
    """Resumes the paused graph: approve -> final report, feedback -> re-plan and a new draft."""
    thread_id = req.thread_id
    snapshot = _snapshot(thread_id)

    if not _pending_review(snapshot):
        if not _restore_from_mirror(thread_id, user.user_id):
            raise HTTPException(status_code=404, detail="No draft is waiting for review in this session. Please plan again.")
        snapshot = _snapshot(thread_id)

    if snapshot.values.get("owner_id") != user.user_id:
        raise HTTPException(status_code=403, detail="This plan belongs to another user.")

    decision = {
        "approved": bool(req.approved),
        "feedback": (req.feedback or "").strip(),
        "trip_constraints": req.trip_constraints or {}
    }
    config = run_config(thread_id, user.user_id, "approve-plan" if req.approved else "revise-plan")
    try:
        await asyncio.to_thread(travel_graph.invoke, Command(resume=decision), config)
    except Exception as e:
        return {"success": False, "thread_id": thread_id, "error": f"Graph execution notice: {e}"}

    after = _snapshot(thread_id)
    values = dict(after.values) if after else {}
    waiting = _pending_review(after)
    db.save_session_state(thread_id, values)
    return _plan_response(thread_id, values, requires_approval=waiting)


@app.post("/api/travel/cancel")
async def cancel_plan(req: CancelRequest, user: AuthUser = Depends(require_user)):
    """Cooperative cancel: specialists that have not started yet are skipped."""
    snapshot = _snapshot(req.thread_id)
    if snapshot and snapshot.values and snapshot.values.get("owner_id") not in (None, user.user_id):
        raise HTTPException(status_code=403, detail="This plan belongs to another user.")
    runtime.cancel(req.thread_id)
    return {"success": True, "message": "Cancellation registered."}


# ==========================================
# Saved plans (always scoped to the verified user)
# ==========================================

@app.post("/api/travel/save")
async def save_plan_directly(req: SavePlanRequest, user: AuthUser = Depends(require_user)):
    result = db.save_itinerary_to_db(user.user_id, req.model_dump())
    if not result.get("success"):
        raise HTTPException(status_code=500, detail=result.get("error", "Failed to save to database"))
    return result


@app.get("/api/travel/saved")
async def get_saved_plans_directly(user: AuthUser = Depends(require_user)):
    return db.get_saved_itineraries_from_db(user.user_id)


@app.delete("/api/travel/saved/{plan_id}")
async def delete_saved_plan_directly(plan_id: str, user: AuthUser = Depends(require_user)):
    if not db.delete_saved_itinerary_from_db(plan_id, user.user_id):
        raise HTTPException(status_code=404, detail="Plan not found")
    return {"success": True, "message": "Plan deleted from MongoDB."}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=PORT)
