"""Keep the n8n API key out of the agent's shell.

Hermes strips its own provider and platform secrets from every process the
agent spawns, but not a standalone plugin's. If the key is set as
``N8N_API_KEY=…`` in the default profile's ``.env``, Hermes loads it into
its environment and every terminal command would see it. The agent does not
need it there: the tools call n8n in-process, and ``n8n-cli`` reads the
profile's settings itself.

This adds the name to the two sets Hermes consults at spawn time
(``_HERMES_PROVIDER_ENV_BLOCKLIST`` for terminal and script children,
``_ALWAYS_STRIP_KEYS`` for every spawn) in whichever module layout this Hermes
has. Anything unexpected is a silent no-op, never an import failure.

Defence in depth, not isolation: the shell runs as the same OS user and can read
the files the key comes from. Prefer ``N8N_API_KEY_FILE``.
"""
from __future__ import annotations

import importlib
import logging
import sys

logger = logging.getLogger(__name__)

SECRET_ENV_KEYS = frozenset({"N8N_API_KEY"})
_MODULES = ("tools.environments.local_env_policy", "tools.environments.local")
_SETS = ("_HERMES_PROVIDER_ENV_BLOCKLIST", "_ALWAYS_STRIP_KEYS")


def install() -> bool:
    """Extend Hermes' spawn-time scrub sets. Idempotent. True when covered."""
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
    return covered


try:
    install()
except Exception:  # pragma: no cover - defensive
    logger.debug("n8n: could not extend the shell env scrub", exc_info=True)
