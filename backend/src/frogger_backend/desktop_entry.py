"""Standalone entrypoint for the Frogger desktop backend sidecar (PyInstaller / CLI)."""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Frogger Desktop Backend Sidecar")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8420)
    parser.add_argument("--llama-port", type=int, default=8080)
    parser.add_argument("--sd-port", type=int, default=8082)
    parser.add_argument("--bin-dir", default="")
    parser.add_argument("--desktop-mode", action="store_true")
    parser.add_argument("--allow-lan", action="store_true")
    args = parser.parse_args()

    os.environ["FROGGER_DESKTOP_MODE"] = "1" if args.desktop_mode else "0"
    os.environ["FROGGER_BIND_HOST"] = args.host
    os.environ["FROGGER_PORT"] = str(args.port)
    os.environ["FROGGER_LLAMA_URL"] = f"http://127.0.0.1:{args.llama_port}"
    os.environ["FROGGER_SD_URL"] = f"http://127.0.0.1:{args.sd_port}"
    if args.bin_dir:
        os.environ["FROGGER_BIN_DIR"] = args.bin_dir
    if args.allow_lan:
        os.environ["FROGGER_ALLOW_LAN"] = "1"

    from frogger_backend.core.config import reset_config_cache

    reset_config_cache()

    # Direct app object import ensures PyInstaller traces all backend dependencies cleanly.
    from frogger_backend.app import app as frogger_app

    uvicorn.run(
        frogger_app,
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
