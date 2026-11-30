# assistant-backend/routes/chat.py
from fastapi import APIRouter, HTTPException, Depends
from fastapi.concurrency import run_in_threadpool

from clerk_auth import AuthUser, require_user
from core.state import ChatRequest, ChatResponse, ConfirmActionRequest
from core.agent import run_assistant_agent, execute_confirmed_action
import db

router = APIRouter(prefix="/api/assistant", tags=["Chat"])


@router.post("/chat", response_model=ChatResponse)
async def chat_endpoint(req: ChatRequest, user: AuthUser = Depends(require_user)):
    """
    Main chat endpoint with thread context binding, guardrail protection, and MongoDB history persistence.
    The identity comes from the verified Clerk token, never from the request body.
    """
    user_id = user.user_id

    # 1. Resolve or Create Thread (only the owner's threads are visible)
    thread_id = req.thread_id
    thread = db.get_thread_by_id(thread_id, user_id) if thread_id else None

    if not thread:
        first_title = req.message[:32] + ("..." if len(req.message) > 32 else "")
        thread = db.create_thread(
            user_id=user_id,
            title=first_title,
            context_type=req.context_type or "global",
            trip_id=req.trip_id,
            trip_title=None
        )
        thread_id = thread["thread_id"]

    trip_id = thread.get("trip_id") or req.trip_id
    context_type = thread.get("context_type") or req.context_type or "global"

    # 2. Fetch conversation history from thread
    history_messages = db.get_thread_messages(thread_id, user_id)

    # 3. Run the agent loop off the event loop (LLM and HTTP calls are blocking)
    result = await run_in_threadpool(
        run_assistant_agent,
        user_message=req.message,
        thread_id=thread_id,
        user_id=user_id,
        trip_id=trip_id,
        context_type=context_type,
        token=user.token,
        conversation_history=history_messages
    )

    return ChatResponse(
        success=result.get("success", True),
        reply=result.get("reply", ""),
        thread_id=thread_id,
        chart_data=result.get("chart_data"),
        action_proposal=result.get("action_proposal"),
        options=result.get("options")
    )


@router.post("/confirm-action")
async def confirm_action_endpoint(req: ConfirmActionRequest, user: AuthUser = Depends(require_user)):
    """
    Human-in-the-loop gate. Executes (or cancels) the proposal the agent stored
    under `proposal_id`. The payload is read from the server, so the browser
    cannot alter it, and the atomic PENDING -> EXECUTING claim means a proposal
    runs at most once even if Confirm is clicked twice.
    """
    user_id = user.user_id
    if not req.proposal_id:
        raise HTTPException(status_code=400, detail="proposal_id is required. Please ask the assistant again.")

    if not req.confirmed:
        proposal = db.claim_proposal(req.proposal_id, user_id, new_status="CANCELLED")
        if not proposal:
            raise HTTPException(status_code=409, detail="This proposal was already handled or has expired.")
        db.finish_proposal(req.proposal_id, "CANCELLED")
        cancel_msg = "❌ Action cancelled by user."
        db.save_message(proposal["thread_id"], user_id, "ai", cancel_msg)
        return {"success": True, "message": cancel_msg}

    proposal = db.claim_proposal(req.proposal_id, user_id)
    if not proposal:
        raise HTTPException(status_code=409, detail="This proposal was already handled or has expired.")

    result = await run_in_threadpool(
        execute_confirmed_action,
        action_type=proposal["action_type"],
        action_payload=proposal.get("payload", {}),
        token=user.token
    )

    if "error" in result:
        db.finish_proposal(req.proposal_id, "FAILED", error=str(result["error"]))
        db.save_message(proposal["thread_id"], user_id, "ai", f"⚠️ Could not complete action: {result['error']}")
        return {"success": False, "error": result["error"]}

    db.finish_proposal(req.proposal_id, "CONFIRMED")
    success_msg = result.get("message") or f"✅ Successfully completed {proposal['action_type']}!"
    db.save_message(proposal["thread_id"], user_id, "ai", success_msg)
    return {"success": True, "message": success_msg, "result": result}
