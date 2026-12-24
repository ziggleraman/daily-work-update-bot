"""Business rules shared by every store, so Slack, web and database always agree."""
from __future__ import annotations


def resolve_state(status: str, progress: int, new_status: str | None = None,
                  new_progress: int | None = None) -> tuple[str, int]:
    """Combine a status/progress change into a consistent (status, progress) pair.

    * progress is clamped to 0-100
    * choosing "done" sets progress to 100; reaching 100 % marks the task done
    * lowering a done task's progress re-opens it; progress on a "todo" task starts it
    * an explicitly chosen status (e.g. "blocked") is respected otherwise
    """
    if new_progress is not None:
        progress = max(0, min(100, int(new_progress)))
    explicit = new_status is not None
    if explicit:
        status = new_status
        if status == "done":
            progress = 100
        elif progress >= 100:
            status = "done"
    else:
        if progress >= 100:
            status = "done"
        elif status == "done":
            status = "in_progress"
        elif status == "todo" and progress > 0:
            status = "in_progress"
    return status, progress
