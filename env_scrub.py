"""Keep the n8n API key out of the agent's shell (best effort).

Hermes strips its own provider and platform secrets from every process the
agent spawns, but has no public way for a standalone plugin to add its own. In
a single-profile process Hermes loads the profile's ``.env`` into its
environment, so without this every terminal command would see ``N8N_API_KEY``.
The agent does not need it there: the tools call n8n in-process, and
``hermes n8n …`` reads the key through Hermes.

This adds the name to the sets Hermes consults at spawn time
(``_HERMES_PROVIDER_ENV_BLOCKLIST`` for terminal and script children,
``_ALWAYS_STRIP_KEYS`` / ``_ALWAYS_STRIP_FOLDED`` for every spawn, including
sub-agents that inherit credentials) in whichever module layout this Hermes
has. Anything unexpected is a silent no-op, never an import failure;
``covered()`` reports whether it took effect, and ``n8n_status`` warns when it
did not (for example when the plugin runs in a separate plugin host process,
``plugins.isolation: host``, where it cannot reach the agent's spawn code).

Defence in depth, not isolation: the shell runs as the same OS user and can read
the profile's files.
"""
from __future__ import annotations

import importlib
import logging
import os
import sys
from typing import Optional

logger = logging.getLogger(__name__)

SECRET_ENV_KEYS = frozenset({"N8N_API_KEY"})
_MODULES = ("tools.environments.local_env_policy", "tools.environments.local")
_SETS = ("_HERMES_PROVIDER_ENV_BLOCKLIST", "_ALWAYS_STRIP_KEYS", "_ALWAYS_STRIP_FOLDED")
_HOST_PROCESS_ENV = "HERMES_PLUGIN_HOST_PROCESS"
_COVERED: Optional[bool] = None


def install() -> bool:
    """Extend Hermes' spawn-time scrub sets. Idempotent. True when covered."""
    global _COVERED
    if os.environ.get(_HOST_PROCESS_ENV):
        _COVERED = False  # a plugin host is not the process that spawns the agent's commands
        return False
    covered = False
    for module_name in _MODULES:
        module = sys.modules.get(module_name)
        if module is None:
            try:
                module = importlib.import_module(module_name)
            except Exception:
                continue
        for attr in _SETS:
            current = getattr(module, attr, None)
            if not isinstance(current, (frozenset, set)):
                continue
            if not SECRET_ENV_KEYS <= current:
                setattr(module, attr, frozenset(current) | SECRET_ENV_KEYS)
            covered = True
    _COVERED = covered
    return covered


def covered() -> Optional[bool]:
    """True when the key is stripped from spawned commands, False when it could not be, None outside Hermes."""
    if _COVERED is False and "tools" not in sys.modules and not os.environ.get(_HOST_PROCESS_ENV):
        return None  # not running inside Hermes (tests, imports)
    return _COVERED


try:
    install()
except Exception:  # pragma: no cover - defensive
    logger.debug("n8n: could not extend the shell env scrub", exc_info=True)
