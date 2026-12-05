"""n8n plugin for Hermes Agent.

Gives each Hermes profile its own n8n account: agent tools to inspect, edit,
publish and run workflows under a tag allowlist, with drafts instead of live
edits, version-checked saves, masked secrets, separate switches for going live
and for running, and an audit log; and ``n8n-cli`` for the agent's terminal and
its coding sub-agents.

Modules (standard library only):
  * ``plugin``      — ``register(ctx)``: tools, skill, ``hermes n8n …``
  * ``tools``       — the agent tools
  * ``ops``         — operations with the plugin's rules (shared by tools and CLI)
  * ``redact``      — masking secrets, and restoring them on write
  * ``client``      — the HTTP client (no redirects, safe retries)
  * ``account``     — which account the active profile uses
  * ``profile_env`` — reading a setting for the active Hermes profile
  * ``cli``         — ``n8n-cli``
  * ``env_scrub``   — keeps the API key out of the agent's shell
"""
from __future__ import annotations

try:  # keep N8N_API_KEY out of the agent's shell; never block loading
    from . import env_scrub as _env_scrub  # noqa: F401
except Exception:  # pragma: no cover
    pass

from .plugin import register  # noqa: E402,F401

__all__ = ["register"]
