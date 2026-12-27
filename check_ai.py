"""Show what the model decides for a few messages (uses your OpenAI key)."""
import asyncio
import os
import sys

from dotenv import load_dotenv

load_dotenv()
from app.intent import decide  # noqa: E402

if not os.getenv("OPENAI_API_KEY"):
    raise SystemExit("Set OPENAI_API_KEY in .env")


async def main():
    for text in sys.argv[1:] or ["after office on tuesday works", "ತುೇಸದಾಯ ೧೦:೪೫ಾಮ",
                                 "paisa online de dunga", "who are you?"]:
        print(text, "->", await decide({"brand": "Demo", "reason_code": "CUSTOMER_NOT_REACHABLE"}, text))


asyncio.run(main())
