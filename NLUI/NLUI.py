#!/usr/bin/env python3
"""NLUI — the multi-provider voice interface.

Run this file to open the NLUI web interface:

    python NLUI.py

It starts a local FastAPI server, hands it the Voice Matrix providers, and
opens the React interface in your browser. Providers that need no API key
(Pocket TTS, Piper, Edge TTS) work straight away; providers that do
(ElevenLabs, Gemini) show up as needing setup and can be
configured from the Setup panel. Everything is written to
``NLUI/tts_config.json`` next to this file.

    python NLUI.py --no-browser          start the server without opening a tab
    python NLUI.py --port 8765           bind a different port
    python NLUI.py --provider edge-tts   choose the provider the UI opens with
    python NLUI.py --list                print every provider and its status
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ENGINE_DIR = ROOT / "Vocal Synthesis Engine — TTS"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import engine_paths  # noqa: E402,F401  (adds both engine module directories to sys.path)

from tts_config import CONFIG_PATH, ensure_config  # noqa: E402
from tts_providers import registry  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="NLUI.py",
        description="Voice Matrix interface: choose between local and online text-to-speech services.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=7860, help="Port (default: 7860)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser tab")
    parser.add_argument("--provider", help="Provider id the interface opens with")
    parser.add_argument("--list", action="store_true", help="List providers and exit")
    parser.add_argument(
        "--dev-origin",
        default="http://localhost:8443",
        help="Extra CORS origin for the dashboard dev server (default: http://localhost:8443)",
    )
    return parser.parse_args()


def print_providers() -> None:
    default_id = registry.default_provider_id()
    print(f"NLUI config: {CONFIG_PATH}\n")
    for payload in registry.list_providers():
        status = "ready" if payload["ready"] else f"needs setup — {payload['missing']}"
        marker = "*" if payload["id"] == default_id else " "
        tags = ", ".join(payload["tags"])
        print(f"{marker} {payload['id']:<14} {payload['label']:<24} [{tags}]  {status}")
    print("\n* = default provider. Set an API key from the Setup panel in the interface.")


def main() -> int:
    args = parse_args()
    ensure_config()

    if args.list:
        print_providers()
        return 0

    if args.provider:
        from tts_config import set_default_provider

        set_default_provider(args.provider)

    try:
        import uvicorn
    except ModuleNotFoundError:
        print(
            "The web server dependency is missing. Install it with:\n"
            "    python -m pip install fastapi uvicorn",
            file=sys.stderr,
        )
        return 1

    url = f"http://{'localhost' if args.host in {'127.0.0.1', '0.0.0.0'} else args.host}:{args.port}/"

    # Load the default offline provider in the background; the interface is
    # usable immediately and simply reports when the model is ready.
    threading.Thread(target=registry.warm_up, name="nlui-warmup", daemon=True).start()

    print("NLUI — Voice Matrix interface")
    print(f"  config   {CONFIG_PATH}")
    print(f"  address  {url}")
    print("  stop     Ctrl+C\n")
    for payload in registry.list_providers():
        if payload["ready"]:
            continue
        print(f"  note: {payload['label']} — {payload['missing']}")
    print()

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    # Run the server in a child process started from this same interpreter, so
    # the uvicorn worker is always the .venv Python rather than whatever
    # `python` happens to resolve to. `--app-dir` is what lets the engine folder
    # keep its spaces and em dash: it is a search path, not a module name.
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "server:app",
        "--app-dir",
        str(ENGINE_DIR),
        "--host",
        args.host,
        "--port",
        str(args.port),
        "--reload",
    ]
    # Tell the app which interface it is bound to (reported by the security
    # policy; every API call needs a signed-in user either way).
    environment = dict(os.environ, NLUI_DEV_ORIGIN=args.dev_origin, SHADOW_BIND_HOST=args.host)
    try:
        subprocess.run(command, env=environment, check=False)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())