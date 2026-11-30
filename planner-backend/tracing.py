# planner-backend/tracing.py
"""
LangSmith tracing.

LangGraph already sends a trace for every graph run and node once these are set
in the environment (see .env.example):
    LANGSMITH_TRACING=true
    LANGSMITH_API_KEY=lsv2_...
    LANGSMITH_PROJECT=tripmate-planner

`traceable` adds child spans for things LangGraph cannot see on its own: the raw
Gemini calls (google-genai is not a LangChain model) and the external travel
APIs. Without the `langsmith` package or the env vars it is a no-op.
"""
import os

try:
    from langsmith import traceable as _traceable
except ImportError:  # tracing is optional
    _traceable = None


def tracing_enabled() -> bool:
    flag = os.getenv("LANGSMITH_TRACING", os.getenv("LANGCHAIN_TRACING_V2", "")).lower()
    return _traceable is not None and flag == "true"


def traceable(*args, **kwargs):
    if _traceable is not None:
        return _traceable(*args, **kwargs)

    def decorate(fn):
        return fn
    if args and callable(args[0]) and len(args) == 1 and not kwargs:
        return args[0]
    return decorate


def run_config(thread_id: str, user_id: str, run_name: str) -> dict:
    """Graph config with the metadata that makes runs easy to find in LangSmith."""
    return {
        "configurable": {"thread_id": thread_id},
        "run_name": run_name,
        "tags": ["tripmate", "planner"],
        "metadata": {"thread_id": thread_id, "user_id": user_id},
    }
