"""Run Myriad FileGuard with ``python -m fileguard``."""

from __future__ import annotations

import argparse
import os
import sys

from . import __app_name__, __version__
from .api import run_server


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="myriad-fileguard",
        description=f"{__app_name__} — local-first duplicate and disk space analyser",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Loopback address only (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Local web UI port (default: 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser automatically")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args()

    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        run_server(host=args.host, port=args.port, open_browser=not args.no_browser)
    except OSError as exc:
        print(f"Could not start {__app_name__}: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
