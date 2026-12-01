"""Laptop OCR model server package (ticket 311, S-1).

Implements ``docs/OCR-SERVICE-CONTRACT.md`` (v1.1) on top of the shared schema
module ``voice_agent.rag.ocr_protocol``: tesseract + RapidOCR behind a weighted
4-core gate, bearer auth on every route, in-memory only.
"""

from __future__ import annotations

__version__ = "0.1.0"
