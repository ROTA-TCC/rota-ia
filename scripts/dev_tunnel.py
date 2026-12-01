#!/usr/bin/env python3
"""Expõe o backend local via Cloudflare Quick Tunnel (apenas desenvolvimento).

Uso:
    python scripts/dev_tunnel.py --port 8000

Não faz parte do processo da API: o servidor não depende de túnel para subir.
"""

from __future__ import annotations

import argparse
import re
import shutil
import signal
import subprocess
import sys

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--cloudflared", default="cloudflared")
    args = parser.parse_args()

    binary = shutil.which(args.cloudflared)
    if binary is None:
        print(
            "cloudflared não encontrado. Instale em "
            "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/",
            file=sys.stderr,
        )
        return 1

    process = subprocess.Popen(
        [binary, "tunnel", "--url", f"http://127.0.0.1:{args.port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    stopping = False

    def _handle_signal(signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        process.terminate()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    announced = False
    try:
        assert process.stdout is not None
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if not announced and (match := URL_RE.search(line)):
                announced = True
                print(
                    f"\nURL pública : {match.group(0)}"
                    f"\nHealth      : {match.group(0)}/health"
                    f"\nPOIs        : {match.group(0)}/api/v1/pois"
                    "?lat=-23.5614&lon=-46.6559&radius_m=1500\n"
                )
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
    if stopping or process.returncode in (0, -signal.SIGTERM, -signal.SIGINT):
        return 0
    return process.returncode or 1


if __name__ == "__main__":
    raise SystemExit(main())
