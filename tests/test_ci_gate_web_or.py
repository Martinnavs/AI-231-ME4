from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "ci_gate_web_or", Path(__file__).resolve().parents[1] / "scripts" / "ci_gate.py"
)
assert _SPEC is not None and _SPEC.loader is not None
ci_gate = importlib.util.module_from_spec(_SPEC)
sys.modules["ci_gate_web_or"] = ci_gate
_SPEC.loader.exec_module(ci_gate)


def _reply(text: str, urls: tuple[str, ...] = ()) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": text,
                    "annotations": [{"url_citation": {"url": u}} for u in urls],
                }
            }
        ]
    }


def test_web_seam_uses_online_model_and_lists_sources() -> None:
    seen: list[dict] = []

    def post(payload: dict) -> dict:
        seen.append(payload)
        return _reply("SRP is 12.50.", ("https://a.example/x", "https://b.example/y"))

    web = ci_gate.make_openrouter_web("deepseek/m", "2026-12-04", post=post)
    out = asyncio.run(web("What is the SRP?"))
    assert out == "SRP is 12.50. Sources: a.example, b.example."
    assert seen[0]["model"] == "deepseek/m:online"
    assert "2026-12-04" in seen[0]["messages"][0]["content"]


def test_web_seam_failure_and_call_cap_return_none() -> None:
    def boom(payload: dict) -> dict:
        raise OSError("network")

    web = ci_gate.make_openrouter_web("m", "2026-12-04", post=boom)
    assert asyncio.run(web("q")) is None

    calls = {"n": 0}

    def ok(payload: dict) -> dict:
        calls["n"] += 1
        return _reply("fine")

    capped = ci_gate.make_openrouter_web("m", "2026-12-04", post=ok, max_calls=2)
    assert [asyncio.run(capped("q")) for _ in range(3)] == ["fine", "fine", None]
    assert calls["n"] == 2
