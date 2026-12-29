"""Keep what a copilot turn read, so its answer can be checked against it (the offline eval and the daily self-test)."""
from __future__ import annotations

from app.ai import copilot_tools

RECORDED = frozenset(copilot_tools.TOOL_NAMES) | {"owner_context"}


class RecordingEvidence:
    """Wraps an evidence object and keeps every tool read the turn makes (name, arguments, result), including the owner
    context, so the graders can check the answer's figures against what the model was actually shown. The turn's side
    reads (a review's images, a week's exit lessons) pass through unrecorded: the model is not shown them as results."""

    def __init__(self, inner):
        self._inner = inner
        self.calls: list[dict] = []

    @property
    def label(self) -> str:
        return getattr(self._inner, "label", "")

    def __getattr__(self, name: str):
        value = getattr(self._inner, name)
        if not callable(value) or name not in RECORDED:
            return value

        def wrapped(*args, **kwargs):
            call = {"name": name, "args": kwargs if kwargs else list(args)}
            try:
                result = value(*args, **kwargs)
            except Exception as exc:
                self.calls.append({**call, "error": type(exc).__name__})
                raise
            self.calls.append({**call, "result": result})
            return result

        return wrapped
