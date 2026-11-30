# planner-backend/runtime.py
# Threads the user asked to cancel. Specialists check this before doing work,
# so a cancelled run stops calling LLMs and APIs at the next node boundary.
_cancelled = set()


def cancel(thread_id: str) -> None:
    if thread_id:
        _cancelled.add(thread_id)


def clear(thread_id: str) -> None:
    _cancelled.discard(thread_id)


def is_cancelled(thread_id: str) -> bool:
    return bool(thread_id) and thread_id in _cancelled
