"""Tiered-privacy cross-LLM handoff bridge (MCPServer / FastMCP-style tools).

Run one process per side against the same SQLite file:
    cloud side (Claude):        python -m servers.privacy_handoff --mode cloud
    local side (Ollama/Python): python -m servers.privacy_handoff --mode local

`resolve_token` is only registered in local mode, so a cloud client never even sees it.
"""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from servers.privacy_handoff.store import (
    HandoffError,
    HandoffStore,
    Mode,
    Section,
    TaskStatus,
    Tier,
    find_sensitive,
)

__version__ = "0.2.0"


def build_server(store: HandoffStore, mode: Mode) -> MCPServer:
    """Create the handoff server bound to `store`, rendering everything for `mode`."""
    privacy_note = (
        "CLOUD mode: local_only values are replaced by tokens like [HOST_1]; reference them "
        "verbatim and never guess their contents."
        if mode == "cloud"
        else "LOCAL mode: you see real, unredacted values. Tag anything sensitive local_only."
    )
    server = MCPServer(
        f"privacy-handoff-{mode}",
        version=__version__,
        instructions=(
            "Shared working memory for handing a task between a cloud LLM and a local LLM. "
            "A task envelope holds a goal plus verified_facts, rejected_hypotheses, "
            f"git_diff_refs and next_steps. {privacy_note}"
        ),
    )

    @server.tool()
    def create_or_update_task(
        goal: Annotated[str | None, Field(description="Task goal. Required when creating.")] = None,
        task_id: Annotated[
            str | None, Field(description="Existing id to update; omit to create a new task.")
        ] = None,
        goal_tier: Annotated[
            Tier | None, Field(description="'local_only' hides the goal from cloud models.")
        ] = None,
        status: Annotated[TaskStatus | None, Field(description="open, blocked or done.")] = None,
    ) -> dict[str, Any]:
        """Create a task envelope, or update its goal/status. Returns the envelope as this side sees it.

        A goal that looks sensitive (email, IP, internal host, key...) is stored local_only.
        """
        # Scan before writing: once stored local_only, the goal itself becomes a token.
        sensitive = find_sensitive(store.scrub(goal) or "") if goal else None
        try:
            tid = store.upsert_task(
                task_id=task_id, goal=goal, goal_tier=goal_tier, status=status, actor=mode
            )
            envelope = store.render(tid, mode)
        except HandoffError as exc:
            raise ToolError(str(exc)) from exc
        if sensitive and goal_tier != "local_only" and envelope["goal_tier"] == "local_only":
            envelope["goal_tier_auto_upgraded"] = True
            envelope["upgrade_reason"] = f"looks like it contains: {sensitive[1]}"
        return envelope

    @server.tool()
    def add_task_fact(
        task_id: Annotated[str, Field(description="Task to add to.")],
        section: Annotated[
            Section,
            Field(description="verified_facts, rejected_hypotheses, git_diff_refs or next_steps."),
        ],
        value: Annotated[str, Field(description="The fact, hypothesis, diff ref or step text.")],
        tier: Annotated[
            Tier, Field(description="'public' or 'local_only' (hostnames, secrets, table names).")
        ] = "public",
        kind: Annotated[
            str | None,
            Field(description="Token label for local_only values, e.g. HOST, SECRET, TABLE."),
        ] = None,
        label: Annotated[
            str | None,
            Field(description="Public description shown next to a token, e.g. 'prod DB host'."),
        ] = None,
    ) -> dict[str, Any]:
        """Add one item to a task section. Re-adding the same value is a no-op; tiers only tighten.

        A 'public' value that still looks sensitive after known secrets are tokenized
        (email, IP, internal hostname, API key, JWT, password=...) is stored local_only;
        the result says so in tier_auto_upgraded / upgrade_reason.
        """
        try:
            result = store.add_item(
                task_id=task_id,
                section=section,
                value=value,
                tier=tier,
                kind=kind,
                label=label,
                actor=mode,
            )
        except HandoffError as exc:
            raise ToolError(str(exc)) from exc
        shown = result["token"] if result["tier"] == "local_only" else value.strip()
        if mode == "cloud" and result["tier"] == "public":
            shown = store.scrub(shown)
        return {
            "task_id": task_id,
            "section": section,
            "item_id": result["item_id"],
            "created": result["created"],
            "tier": result["tier"],
            "tier_kept_stricter": result["tier_kept_stricter"],
            "tier_auto_upgraded": result["tier_auto_upgraded"],
            "upgrade_reason": result["upgrade_reason"],
            "value": shown,
        }

    @server.tool()
    def remove_task_fact(
        task_id: Annotated[str, Field(description="Task the item belongs to.")],
        item_id: Annotated[int, Field(ge=1, description="Item id from get_handoff_state.")],
    ) -> dict[str, Any]:
        """Delete one item (fact, hypothesis, diff ref or step) added by mistake.

        The value's privacy token is kept, so it stays redacted everywhere for the cloud.
        """
        try:
            removed = store.remove_item(task_id=task_id, item_id=item_id, actor=mode)
        except HandoffError as exc:
            raise ToolError(str(exc)) from exc
        if removed["tier"] == "local_only":
            value = removed["token"] if mode == "cloud" else removed["value"]
        else:
            value = store.scrub(removed["value"]) if mode == "cloud" else removed["value"]
        return {
            "task_id": task_id,
            "removed": True,
            "item_id": item_id,
            "section": removed["section"],
            "tier": removed["tier"],
            "value": value,
        }

    @server.tool()
    def get_handoff_state(
        task_id: Annotated[str, Field(description="Task to read.")],
    ) -> dict[str, Any]:
        """Read the full task envelope (goal, facts, rejected hypotheses, diff refs, next steps)."""
        try:
            return store.render(task_id, mode)
        except HandoffError as exc:
            raise ToolError(str(exc)) from exc

    @server.tool()
    def list_tasks(
        status: Annotated[TaskStatus | None, Field(description="Filter by status.")] = None,
        limit: Annotated[int, Field(ge=1, le=500, description="Max tasks to return.")] = 50,
    ) -> dict[str, Any]:
        """List tasks, most recently updated first, with per-section item counts."""
        return {"mode": mode, "tasks": store.list_tasks(mode, status, limit)}

    if mode == "local":

        @server.tool()
        def resolve_token(
            token: Annotated[str, Field(description="A token such as [HOST_1].")],
        ) -> dict[str, Any]:
            """Return the real value behind a privacy token. Local mode only."""
            resolved = store.resolve(token)
            if resolved is None:
                raise ToolError(f"Unknown token {token!r}")
            return resolved

    return server
