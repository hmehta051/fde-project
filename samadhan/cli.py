"""Developer CLI.

python -m samadhan.cli ask     --token stu_... "When is my next EMI?"   # full pipeline (needs the LLM key)
python -m samadhan.cli context --token stu_...                          # print the facts the model would see
python -m samadhan.cli chat    --token stu_...                          # interactive multi-turn conversation
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid

from .api import build_agent
from .config import Settings
from .facts import build_facts
from .models import AskRequest
from .timeutil import now_ist


async def _ask(token: str, messages: list[str], conversation_id: str) -> None:
    agent, _ = build_agent(Settings.from_env())
    try:
        for message in messages:
            response = await agent.ask(
                AskRequest(student_token=token, conversation_id=conversation_id, message=message)
            )
            print(json.dumps(response.model_dump(mode="json"), ensure_ascii=False, indent=2))
    finally:
        await agent.aclose()


async def _chat(token: str) -> None:
    conversation_id = f"cli-{uuid.uuid4().hex[:8]}"
    agent, _ = build_agent(Settings.from_env())
    try:
        while True:
            try:
                message = (await asyncio.to_thread(input, "you> ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not message:
                continue
            response = await agent.ask(
                AskRequest(student_token=token, conversation_id=conversation_id, message=message)
            )
            print(f"[{response.action.value}] {response.reply}")
            if response.handoff_summary:
                print(f"  handoff_summary: {response.handoff_summary}")
    finally:
        await agent.aclose()


async def _context(token: str) -> None:
    settings = Settings.from_env()
    _, api = build_agent(settings)
    try:
        session = await api.session(token)
        snapshot = await api.snapshot(token, session)
        print(json.dumps(build_facts(snapshot, now_ist()), ensure_ascii=False, indent=2))
    finally:
        await api.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="samadhan.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("ask", "context", "chat"):
        command = sub.add_parser(name)
        command.add_argument("--token", required=True, help="student token (stu_...)")
        if name == "ask":
            command.add_argument("--conversation", default=f"cli-{uuid.uuid4().hex[:8]}")
            command.add_argument("message", nargs="+", help="one or more messages, sent in order")
    args = parser.parse_args()
    if args.command == "ask":
        asyncio.run(_ask(args.token, args.message, args.conversation))
    elif args.command == "chat":
        asyncio.run(_chat(args.token))
    else:
        asyncio.run(_context(args.token))


if __name__ == "__main__":
    main()
