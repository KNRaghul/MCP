"""Shared fixtures: real stdio MCP sessions and live-Ollama gating."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import mcp_types as types
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
DUMMY_UPSTREAM = str(ROOT / "examples" / "dummy_upstream_server.py")
OLLAMA_URL = os.environ.get("LIVE_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("LIVE_OLLAMA_MODEL", "my-turbo-qwen")


@asynccontextmanager
async def stdio_session(args: list[str]) -> AsyncIterator[ClientSession]:
    """Spawn `python <args>` as a real stdio MCP server and yield an initialized session."""
    params = StdioServerParameters(command=PY, args=args, cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def text_of(result: types.CallToolResult) -> str:
    """Concatenate the text blocks of a tool result."""
    return "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))


def full_dump(result: types.CallToolResult) -> str:
    """Everything a client could see in a result (text + structured + meta), as one string."""
    return text_of(result) + json.dumps(result.model_dump(mode="json", by_alias=True))


def _ollama_models() -> set[str] | None:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=3) as resp:
            return {m["name"] for m in json.load(resp).get("models", [])}
    except Exception:
        return None


@pytest.fixture(scope="session")
def ollama_model() -> str:
    """Live Ollama model name; skips the test if Ollama or the model is unavailable."""
    if os.environ.get("SKIP_LIVE_OLLAMA") == "1":
        pytest.skip("SKIP_LIVE_OLLAMA=1")
    models = _ollama_models()
    if models is None:
        pytest.skip(f"Ollama not reachable at {OLLAMA_URL}")
    if OLLAMA_MODEL not in models and f"{OLLAMA_MODEL}:latest" not in models:
        pytest.skip(f"model {OLLAMA_MODEL!r} not installed (have {sorted(models)})")
    return OLLAMA_MODEL


def sentiment_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "sentiment": {"type": "string", "enum": ["positive", "negative", "neutral"]},
        },
        "required": ["sentiment"],
    }
