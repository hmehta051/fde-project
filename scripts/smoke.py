"""Black-box check of the delivery contract against a running server.

    python scripts/smoke.py                      # boots uvicorn locally on a free port, then checks it
    python scripts/smoke.py --url https://...    # checks an already-running deployment

With OPENROUTER_API_KEY and MODEL_ID configured this is a true end-to-end run; without them the
service must still honour the contract (it degrades to a staff handoff), and this script says so.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRACTICE = {
    "Advait": (
        "stu_c5641acbb19dab5107ae5b75",
        "If I pay my next EMI 3 days late, will I be charged a late fee?",
    ),
    "Saanvi": (
        "stu_1a0b40b4b27c7afae9b3da25",
        "What do I need to get my certificate, and how am I doing on evaluations?",
    ),
    "Kabeer": ("stu_7a986e742a1536020a04d292", "When is my next live class?"),
}
ACTIONS = {"answered", "clarify", "handoff"}


def call(url: str, body: dict | None = None, timeout: float = 35.0) -> tuple[int, dict, float]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.load(response), time.monotonic() - started
    except urllib.error.HTTPError as error:
        return error.code, json.load(error), time.monotonic() - started


@contextmanager
def local_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "samadhan.main:app", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                call(f"{url}/healthz", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise SystemExit("server did not start")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def check(url: str) -> int:
    failures = 0

    def expect(ok: bool, label: str) -> None:
        nonlocal failures
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")
        failures += not ok

    status, health, _ = call(f"{url}/healthz")
    print(f"healthz: {health}")
    expect(status == 200, "GET /healthz is 200")
    if not health.get("llm_configured"):
        print(
            "  note: no OPENROUTER_API_KEY/MODEL_ID: replies below are the contract-safe fallback, not model answers"
        )

    for name, (token, message) in PRACTICE.items():
        status, body, seconds = call(
            f"{url}/ask", {"student_token": token, "conversation_id": f"smoke-{name}", "message": message}
        )
        print(f"{name}: [{body.get('action')}] {body.get('reply', '')[:110]!r} ({seconds:.1f}s)")
        expect(status == 200, f"{name}: HTTP 200")
        expect(set(body) == {"reply", "action", "handoff_summary"}, f"{name}: exact contract keys")
        expect(body.get("action") in ACTIONS, f"{name}: action is one of {sorted(ACTIONS)}")
        expect(bool(body.get("reply")), f"{name}: non-empty reply")
        expect(
            bool(body.get("handoff_summary")) == (body.get("action") == "handoff"),
            f"{name}: summary iff handoff",
        )
        expect(seconds < 30, f"{name}: answered within 30 s")

    status, body, _ = call(
        f"{url}/ask", {"student_token": "stu_invalid", "conversation_id": "x", "message": "hi"}
    )
    expect(status == 401 and body.get("action") in ACTIONS, "invalid token: 401 with a contract-shaped body")
    print("RESULT:", "all checks passed" if not failures else f"{failures} check(s) failed")
    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="base URL of a running service (default: start one locally)")
    args = parser.parse_args()
    if args.url:
        raise SystemExit(check(args.url.rstrip("/")))
    with local_server() as url:
        raise SystemExit(check(url))


if __name__ == "__main__":
    main()
