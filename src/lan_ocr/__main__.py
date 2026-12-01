"""CLI entrypoint for the laptop OCR model server (ticket 311, S-1).

Usage (the stack wires it in scripts/stack/up.sh):

    python -m lan_ocr --host <cable address or 127.0.0.1> --port 8797

Auth: the ONE shared LAN token -- ``$LAN_SPEECH_TOKEN`` or
``~/.config/lan_speech_token`` (0600 enforced). The server binds one address
(never 0.0.0.0/::), serves GET /v1/health and POST /v1/ocr with bearer auth on
every route, and stops cleanly on SIGTERM/SIGINT.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import signal
import sys
import threading
from collections.abc import Sequence

from lan_ocr.engines import RapidOcrEngine, TesseractEngine
from lan_ocr.server import OcrServer, load_token
from voice_agent.rag.ocr_protocol import PORT_OCR

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("lan_ocr")


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lan_ocr")
    ap.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (default: 127.0.0.1; production: the cable address). "
        "0.0.0.0 and :: are refused.",
    )
    ap.add_argument("--port", type=int, default=PORT_OCR, help="Bind port (default: 8797)")
    args = ap.parse_args(argv)

    try:
        token = load_token(os.environ.get("LAN_SPEECH_TOKEN"))
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    tesseract = TesseractEngine()
    rapidocr = RapidOcrEngine()
    if rapidocr.available:
        try:
            rapidocr.start()
        except Exception:
            logger.warning("rapidocr pool failed to start; serving without it", exc_info=True)

    engines = {"tesseract": tesseract, "rapidocr": rapidocr}
    try:
        server = OcrServer(token=token, engines=engines, host=args.host, port=args.port)
        server.start()
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        rapidocr.stop()
        return 1

    host, port = server.address
    print(
        f"ocr server on http://{host}:{port}/v1/health "
        f"(tesseract: {'up' if tesseract.available else 'missing'}, "
        f"rapidocr: {'up' if rapidocr.available else 'missing'})",
        flush=True,
    )

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            signal.signal(sig, lambda *_: stop.set())

    stop.wait()
    logger.info("shutting down the ocr server")
    server.stop()
    rapidocr.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
