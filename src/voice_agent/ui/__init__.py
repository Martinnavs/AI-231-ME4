"""Lightweight LAN Upload UI package (ticket 441)."""

from __future__ import annotations

from voice_agent.ui.upload_server import create_server, default_ingest_fn, main

__all__ = ["create_server", "default_ingest_fn", "main"]
