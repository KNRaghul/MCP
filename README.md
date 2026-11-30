# MCP Suite: three production MCP servers for Claude + local LLM workflows

[![CI](https://github.com/KNRaghul/mcp-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/KNRaghul/mcp-suite/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![MCP SDK 2.x](https://img.shields.io/badge/mcp-2.x-purple)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
![mypy strict](https://img.shields.io/badge/mypy-strict-2a6db2)

A Python monorepo with three [Model Context Protocol](https://modelcontextprotocol.io) servers
built on the official `mcp` Python SDK (2.x). They plug into **Claude Desktop**, **Claude Code**,
**local Ollama / vLLM setups** and **your own Python MCP clients**, over `stdio` (default) or
`streamable-http`.

| Server | One-line purpose | Package |
|---|---|---|
| **Auto-Healer Proxy** | Wraps any stdio MCP server and deterministically repairs malformed tool calls (key typos, stringified numbers, enum casing); compresses verbose errors to one line; restarts a crashed upstream; passes resources/prompts through; logs telemetry. | [`servers/auto_healer`](servers/auto_healer/README.md) |
| **Privacy Handoff Bridge** | Shared SQLite working memory for handing a task between Claude and a local model; `local_only` data is replaced by reversible tokens like `[HOST_1]` for the cloud side; secret-looking "public" text is auto-protected; optional encryption at rest. | [`servers/privacy_handoff`](servers/privacy_handoff/README.md) |
| **Local Batch Queue** | Probes RAM/VRAM/Ollama, computes a safe concurrency cap, runs JSON-Schema-verified batch inference with retries + deterministic fallback; crash-safe JSONL with resume, progress updates and background jobs. | [`servers/local_batch`](servers/local_batch/README.md) |

## Architecture

```mermaid
flowchart LR
    subgraph Cloud["Cloud LLM"]
        Claude["Claude Desktop / Claude Code"]
    end
    subgraph Local["Local machine"]
        Agent["Local agent<br/>(Ollama / vLLM / Python client)"]
        Ollama[("Ollama / vLLM<br/>inference server")]
        Upstream["Any upstream stdio MCP server<br/>(filesystem, git, DB, ...)"]

        subgraph Suite["MCP Suite"]
            Healer["MCP 1: auto_healer<br/>fuzzy keys · type coercion · enum fix<br/>1-line errors · telemetry"]
            HandoffC["MCP 2: privacy_handoff<br/>--mode cloud (redacted)"]
            HandoffL["MCP 2: privacy_handoff<br/>--mode local (unredacted)"]
            Batch["MCP 3: local_batch<br/>capacity probe · semaphore<br/>schema-verified retries"]
        end

        HDB[("handoff.db<br/>tasks · items · token_map")]
        TDB[("auto_healer.db<br/>telemetry")]
        JSONL[("batches/*.jsonl<br/>full results")]
    end

    Claude -- "tools/call" --> Healer
    Agent -- "sloppy tools/call" --> Healer
    Healer -- "repaired call" --> Upstream
    Healer --- TDB

    Claude <-- "[HOST_1] tokens only" --> HandoffC
    Agent <-- "real values" --> HandoffL
    HandoffC --- HDB
    HandoffL --- HDB

    Claude -- "run_verified_batch<br/>(summary + path back)" --> Batch
    Batch -- "bounded concurrency" --> Ollama
    Batch --- JSONL
```

**A typical loop:** Claude plans in cloud mode against `privacy_handoff` and sees `[HOST_1]`
instead of `db-prod-01.corp.internal`. It hands bulk extraction to `local_batch`, which runs it on
Ollama without OOM and returns only a summary. A local agent picks the task up in local mode with
real values, calls tools through `auto_healer` (which fixes small-model tool-call mistakes), and
writes findings back, tagging sensitive ones `local_only`.

## Quickstart

```bash
git clone https://github.com/KNRaghul/mcp-suite.git && cd mcp-suite

# uv (recommended); add ",encryption" to the extras for HANDOFF_KEY support outside dev
uv venv --python 3.11 .venv && uv pip install -e ".[dev]"
# or pip
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# Try each server from Python (real stdio subprocesses)
.venv/bin/python examples/auto_healer_client.py
.venv/bin/python examples/privacy_handoff_client.py
.venv/bin/python examples/local_batch_client.py qwen3:4b      # needs Ollama running
```

Register all three with Claude Code (absolute paths; adjust to your checkout):

```bash
REPO=$(pwd)
claude mcp add healer -- $REPO/.venv/bin/mcp-auto-healer -- npx -y @modelcontextprotocol/server-filesystem $HOME
claude mcp add handoff -e HANDOFF_MODE=cloud -- $REPO/.venv/bin/mcp-privacy-handoff
claude mcp add local-batch -- $REPO/.venv/bin/mcp-local-batch --default-model qwen3:4b
```

Every server also runs over HTTP for Docker or microservices. Off loopback, protect it with
a bearer token:

```bash
export MCP_AUTH_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
mcp-local-batch --transport streamable-http --host 0.0.0.0 --port 8103   # endpoint: /mcp
claude mcp add --transport http local-batch http://127.0.0.1:8103/mcp \
  --header "Authorization: Bearer $MCP_AUTH_TOKEN"
```

### Docker

```bash
docker build -t mcp-suite .
docker run --rm -p 8103:8103 -e MCP_AUTH_TOKEN=change-me \
  -e LOCAL_BATCH_BASE_URL=http://host.docker.internal:11434 mcp-suite mcp-local-batch
docker run --rm -p 8102:8102 -e MCP_AUTH_TOKEN=change-me -v handoff:/data \
  mcp-suite mcp-privacy-handoff --mode cloud
```

The image runs each server over streamable HTTP on its default port, as a non-root user,
with data in the `/data` volume. On Linux, add `--add-host=host.docker.internal:host-gateway`
to reach Ollama on the host.

## Comparison

| | Auto-Healer | Privacy Handoff | Local Batch |
|---|---|---|---|
| **Problem solved** | Small models break tool calls; verbose errors waste turns | Cloud models must not see secrets, but need shared task context | Bulk local inference OOMs and returns invalid JSON |
| **SDK layer** | Low-level `Server` (dynamic, proxied tool list) | `MCPServer` (FastMCP successor) | `MCPServer` |
| **Persistence** | SQLite telemetry | SQLite (WAL, shared by 2 processes) | JSONL artifacts |
| **Determinism** | Same args → same repairs | Same value → same token, forever | Same schema → same validation/fallback |
| **Talks to** | Any upstream stdio MCP server | Nothing external | Ollama `/api/*` or OpenAI-compatible `/v1` |
| **Default HTTP port** | 8101 | 8102 | 8103 |
| **Resilience** | Restarts a crashed upstream; never replays a call | WAL + `BEGIN IMMEDIATE`; idempotent writes | Rows persisted as they finish; resume; background jobs |
| **Key env vars** | `HEALER_DB`, `HEALER_MODEL_ID`, `HEALER_UPSTREAM`, `HEALER_TELEMETRY_DAYS` | `HANDOFF_MODE`, `HANDOFF_DB`, `HANDOFF_KEY`, `HANDOFF_SCRUB_VARIANTS` | `LOCAL_BATCH_MODEL`, `LOCAL_BATCH_BASE_URL`, `LOCAL_BATCH_BACKEND` |

Data lives in `$MCP_SUITE_HOME` (default `~/.local/share/mcp-suite/`) unless overridden per server.
`MCP_AUTH_TOKEN` (or `--auth-token`) applies to every server's HTTP transport.

## Engineering guarantees

* **stdio purity.** No server writes to stdout. Logs go to stderr via `logging`, and lint rule
  `T20` bans `print` in `servers/` and `shared/`. At runtime, `shared/transport.py` moves the
  JSON-RPC wire to a private file descriptor and points fd 1 and `sys.stdout` at stderr for the
  rest of the process, so a stray `print()` inside a dependency cannot corrupt the protocol.
  `scripts/verify_stdio.py` checks this byte by byte, and a negative control proves the check
  can detect pollution.
* **Dual transport.** `--transport stdio|streamable-http --host --port` on every server, with
  optional bearer-token auth for HTTP. A non-loopback bind without a token logs a warning, and
  `privacy_handoff --mode local` refuses to start that way.
* **No mocks in production code.** Persistence is real SQLite, schema checks use real `jsonschema`,
  and hardware probing uses real `psutil`, `nvidia-smi` and Ollama `/api/ps`.
* **Typed.** `mypy --strict` is clean, and every tool has full annotations and an LLM-oriented
  docstring.

## Layout

```text
.
├── pyproject.toml
├── shared/            log.py (stderr logging) · db.py (SQLite/WAL helper) · transport.py (stdio guard + HTTP + auth)
├── servers/
│   ├── auto_healer/       repair.py · errors.py · telemetry.py · upstream.py · proxy.py · __main__.py
│   ├── privacy_handoff/   store.py · crypto.py · server.py · __main__.py
│   └── local_batch/       capacity.py · backends.py · batch.py · server.py · __main__.py
├── examples/          dummy_upstream_server.py + one client script per server
├── scripts/           verify_stdio.py (live protocol audit) · stdout_tap.py
├── tests/             unit, integration, live-Ollama and transport tests
├── Dockerfile         one image, all three servers over HTTP
└── .github/           CI, issue/PR templates, Dependabot
```

## Validation

```bash
.venv/bin/ruff check .
.venv/bin/mypy servers/ shared/
.venv/bin/pytest -v                       # live Ollama tests skip if Ollama/model is absent
SKIP_LIVE_OLLAMA=1 .venv/bin/pytest       # force-skip live inference tests
LIVE_OLLAMA_MODEL=qwen3:4b .venv/bin/pytest -m live_ollama
.venv/bin/python scripts/verify_stdio.py  # live stdio handshake + stdout audit for all servers
```

## Contributing

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks and
engineering rules. Everyone taking part is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in
[SECURITY.md](SECURITY.md). Release notes are in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) © 2026 KNRaghul
