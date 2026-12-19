#!/usr/bin/env python3
"""
npc_maker administration from the command line.

    python3 manage.py probe host.docker.internal 5001   # can npc_maker reach it?
    python3 manage.py backends               # check KOBOLD_URL

In the container:

    podman exec npc_maker python3 manage.py backends

Accounts are jp-auth's (N2_PLAN.md D-1). The first admin and a forgotten admin password are set
there, in its container:

    podman exec -it jp-auth python -m bifrost.auth.server create-admin NAME
    podman exec -it jp-auth python -m bifrost.auth.server reset-password NAME
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent


def probe(host: str, port: int) -> int:
    """
    Can this container open a TCP connection to ``host:port``? Tells "nothing
    listens there, as seen from here" apart from a backend that answers badly.
    """
    import socket

    try:
        addresses = sorted({info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    except OSError as exc:
        print(f"{host}: name does not resolve here ({exc})")
        return 1
    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as exc:
        print(f"{host} ({', '.join(addresses)}) port {port}: NOT reachable — {exc}")
        if "refused" in str(exc).lower():
            print("  Something answers at that address but nothing listens on the port —\n"
                  "  often a backend listening on 127.0.0.1 only. See INSTALL.md,\n"
                  "  \"Whimsy cannot reach KoboldCPP\".")
        return 1
    print(f"{host} ({', '.join(addresses)}) port {port}: reachable")
    return 0


def backends() -> int:
    """Ask each configured backend the question Whimsy's status dot asks."""
    import json
    import urllib.request

    checks = [
        ("KoboldCPP", os.getenv("KOBOLD_URL", "http://koboldcpp:5001"), "/api/v1/model", True),
        # Optional: without it KoboldCPP classifies emotions (services/emotion.py).
        ("Fortuna", os.getenv("FORTUNA_URL", "http://fortuna:8009"), "/health", False),
    ]
    failed = False
    for label, base, path, required in checks:
        if not base:
            print(f"{label:<9} off (no URL set)")
            failed = failed or required
            continue
        url = base.rstrip("/") + path
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                body = response.read(4096).decode("utf-8", "replace")
            detail = ""
            if path == "/api/v1/model":
                detail = " — model " + str(json.loads(body).get("result", "?"))
            print(f"{label:<9} {base}: OK{detail}")
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            print(f"{label:<9} {base}: NOT reachable — {exc}")
            parts = urlsplit(base)
            if parts.hostname:
                print(f"          try: python3 manage.py probe {parts.hostname} {parts.port or 80}")
            failed = failed or required
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manage.py", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    probe_cmd = commands.add_parser("probe", help="check this container can reach host:port")
    probe_cmd.add_argument("host")
    probe_cmd.add_argument("port", type=int)
    commands.add_parser("backends", help="check KOBOLD_URL answers")
    args = parser.parse_args(argv)
    if args.command == "probe":
        return probe(args.host, args.port)
    return backends()


if __name__ == "__main__":
    sys.exit(main())
