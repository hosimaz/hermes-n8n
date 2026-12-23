"""n8n plugin for Hermes Agent: registration.

Gives each Hermes profile its own n8n account: agent tools to inspect, edit,
publish and run workflows under a tag allowlist, with drafts instead of live
edits, version-checked saves, masked secrets, separate switches for going live
and for running, and an audit log; and ``hermes n8n …`` for the operator and for
the agent's coding sub-agents.

Modules (standard library only):
  * ``schemas``   — what the model reads about each tool
  * ``tools``     — the tool handlers
  * ``ops``       — operations with the plugin's rules (shared by tools and CLI)
  * ``redact``    — masking secrets, and restoring them on write
  * ``client``    — the HTTP client (no redirects, safe retries)
  * ``account``   — the active profile's settings and key, through Hermes
  * ``cli``       — ``hermes n8n …``
  * ``env_scrub`` — keeps the API key out of the agent's shell
  * ``old_instructions`` — points the agent here when an older skill uses that key
"""
from __future__ import annotations

import functools
import logging
from pathlib import Path
from typing import Any, Callable

try:  # keep N8N_API_KEY out of the agent's shell; never block loading
    from . import env_scrub as _env_scrub  # noqa: F401
except Exception:  # pragma: no cover
    pass

from . import account, cli, old_instructions, ops  # noqa: E402
from .schemas import SCHEMAS  # noqa: E402
from .tools import TOOLS, TOOLSET  # noqa: E402

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent
SKILL_PATH = PLUGIN_DIR / "skills" / "n8n" / "SKILL.md"


def _with_session(handler: Callable[..., str]) -> Callable[..., str]:
    """Record the Hermes session of each call for the audit log."""

    @functools.wraps(handler)
    def call(args: Any, **kwargs: Any) -> str:
        token = ops.set_session(str(kwargs.get("session_id") or ""))
        try:
            return handler(args, **kwargs)
        finally:
            ops._SESSION.reset(token)

    return call


def register(ctx: Any) -> None:
    account.bind(ctx)
    try:
        old_instructions.register(ctx)
    except Exception:  # a missing note must not cost the tools
        logger.warning("n8n: could not register the note for older skills", exc_info=True)
    for name, handler, available, emoji in TOOLS:
        schema = SCHEMAS[name]
        try:
            ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=_with_session(handler),
                              check_fn=available, description=schema["description"], emoji=emoji)
        except Exception:  # one tool failing must not take the others down
            logger.warning("n8n: could not register %s", name, exc_info=True)
    if SKILL_PATH.exists():
        ctx.register_skill("n8n", SKILL_PATH,
                           description="Work with the team's n8n automations safely: inspect, edit, publish, run.")
    ctx.register_cli_command(
        name="n8n", help="This profile's n8n account: setup, status, and workflow commands for sub-agents",
        setup_fn=cli.build_parser, handler_fn=cli.handle,
        description="Each Hermes profile has its own n8n account. Use `hermes -p <profile> n8n …` for a "
                    "named profile.")


__all__ = ["register"]
