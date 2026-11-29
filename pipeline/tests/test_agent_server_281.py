"""Ticket 281 (L1B): after a docs miss, doc_context (the wholedoc lane's whole-file
retrieval) is hidden from the agent turn, like ticket 244's five document tools -
otherwise the Gemini turn that follows a miss could re-answer from an unchecked
doc_context. Offline: a scripted agent records the hide() sets; no relay, no web."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from voice_pipeline.agent_server import DOC_MISS_HIDDEN_TOOLS, AgentServer
from voice_pipeline.ask_documents import DocResult


class _HideRecordingAgent:
    """A scripted agent that records every hide() call (the 244 pattern, with a spy)."""

    def __init__(self, text: str = "The capital is Lima.") -> None:
        self.text = text
        self.hidden: list[frozenset[str]] = []
        self.tap = SimpleNamespace(usage={"requests": 0, "prompt": 0, "completion": 0, "cached": 0})

    async def ask(
        self, messages: Any, *, reset: bool, on_text: Any = None, **_: Any
    ) -> dict[str, Any]:
        if on_text:
            await on_text(self.text)
        return {"status": "ok", "text": self.text, "cancelled": False}

    def hide(self, names: frozenset[str]) -> None:
        self.hidden.append(names)


def test_doc_context_is_in_the_docs_miss_hidden_tools() -> None:
    # the ticket-244 five document tools, plus doc_context (ticket 281)
    assert {
        "search_docs",
        "file_context",
        "docs_catalog",
        "docs_enumerate",
        "docs_status",
    } <= DOC_MISS_HIDDEN_TOOLS
    assert "doc_context" in DOC_MISS_HIDDEN_TOOLS


async def test_docs_miss_turn_hides_doc_context(tmp_path: Path) -> None:
    agent = _HideRecordingAgent()
    server = AgentServer(agent, [], tmp_path / "281.jsonl")

    async def on_text(_text: str) -> None:
        pass

    result = await server._docs_miss_turn(
        DocResult("none"),
        0.1,
        "Is the Denver rate in my files?",
        [{"role": "user", "content": "Is the Denver rate in my files?"}],
        on_text,
        None,
        None,
    )
    assert result["status"] == "ok"
    # the document tools were hidden around the miss turn, doc_context among them
    assert agent.hidden, "hide() must be called around the docs-miss turn"
    assert DOC_MISS_HIDDEN_TOOLS in agent.hidden
    assert any("doc_context" in h for h in agent.hidden), (
        "doc_context must be hidden on the docs-miss turn"
    )
    # and the base tool set is restored after the turn
    assert agent.hidden[-1] == frozenset()
