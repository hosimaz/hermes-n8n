"""Read settings for the ACTIVE Hermes profile.

Several agents can share one host as Hermes profiles (``hermes profile create
<name>``), each with its own ``HERMES_HOME`` holding its own ``config.yaml`` and
``.env``. One gateway process can serve all of them, so ``os.environ`` is
process-wide and names whichever profile launched it: reading credentials from
it would hand every profile the same account.

Three rungs, in order:

1. **The active profile's secret scope**, when the runtime installs one (a
   multiplexed gateway serving a secondary profile). An installed scope is
   **authoritative**: a miss yields nothing rather than borrowing another
   profile's ambient value.
2. **The active profile's ``HERMES_HOME/.env``**: ``~/.hermes/.env`` for the
   default profile, ``~/.hermes/profiles/<name>/.env`` for a named one.
3. **The ambient process environment**, as ``os.getenv`` would.

``account.resolve()`` builds on these and adds the stricter rule for the
credentials themselves (one source for the whole account; the ambient rung only
for the default profile).

Resolution only ever READS: nothing is written into ``os.environ``.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

__all__ = ["resolve", "profile_scoped", "invalidate_cache", "hermes_home", "dotenv", "scoped"]


# --------------------------------------------------------------------------- #
# Rung 1 — the runtime's profile secret scope
# --------------------------------------------------------------------------- #
def _scoped(name: str) -> Tuple[Optional[str], bool]:
    """``(value, authoritative)``. When authoritative the caller must not fall through."""
    try:
        from agent.secret_scope import current_secret_scope
    except Exception:  # no secret-scope machinery (older runtime / standalone)
        return None, False

    try:
        installed = current_secret_scope() is not None
    except Exception:  # pragma: no cover - defensive
        installed = False

    # The runtime's own wrapper already encodes the default-profile carve-out.
    try:
        from gateway.platforms._shared import get_scoped_secret

        value = get_scoped_secret(name, None)
        return (None if value is None else str(value)), installed
    except Exception:
        pass

    try:
        from agent.secret_scope import UnscopedSecretError, get_secret
    except Exception:  # pragma: no cover - defensive
        return None, False

    try:
        value = get_secret(name, None)
    except UnscopedSecretError:
        # The default profile constructs unscoped under multiplexing; there
        # os.environ is its own value, so let rung 3 answer.
        return None, False
    except Exception:  # pragma: no cover - defensive
        return None, False
    return (None if value is None else str(value)), installed


# --------------------------------------------------------------------------- #
# Rung 2 — the active profile's HERMES_HOME/.env
# --------------------------------------------------------------------------- #
_CACHE: Dict[str, Tuple[float, int, Dict[str, str]]] = {}


def invalidate_cache() -> None:
    """Drop the parsed ``.env`` cache (tests; a hot credential rotation)."""
    _CACHE.clear()


def _hermes_home() -> Optional[Path]:
    """The ACTIVE profile's home.

    ``get_hermes_home()`` honours the per-turn contextvar override the
    multiplexer sets, so it beats reading ``HERMES_HOME`` from ``os.environ``
    (which names the launching profile, not the served one).
    """
    try:
        from hermes_constants import get_hermes_home

        home = get_hermes_home()
        if home:
            return Path(home)
    except Exception:
        pass
    raw = (os.environ.get("HERMES_HOME") or "").strip()
    if raw:
        return Path(raw).expanduser()
    default = Path.home() / ".hermes"
    return default if default.is_dir() else None


def _parse(text: str) -> Dict[str, str]:
    """``KEY=value`` lines, ``export`` prefix allowed, surrounding quotes stripped.

    Inline ``#`` is NOT treated as a comment: it is legal inside a token.
    """
    out: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def _dotenv() -> Dict[str, str]:
    """Parsed ``HERMES_HOME/.env`` for the active profile, mtime+size cached."""
    home = _hermes_home()
    if home is None:
        return {}
    path = home / ".env"
    try:
        stat = path.stat()
    except OSError:
        return {}

    key = str(path)
    cached = _CACHE.get(key)
    if cached is not None and cached[0] == stat.st_mtime and cached[1] == stat.st_size:
        return cached[2]

    try:
        from agent.secret_scope import load_env_file

        data = dict(load_env_file(path) or {})
    except Exception:
        try:
            data = _parse(path.read_text(encoding="utf-8-sig"))
        except Exception:  # pragma: no cover - unreadable file
            logger.debug("n8n: could not read %s", path, exc_info=True)
            data = {}

    _CACHE[key] = (stat.st_mtime, stat.st_size, data)
    return data


# --------------------------------------------------------------------------- #
# Public
# --------------------------------------------------------------------------- #
def resolve(name: str) -> Optional[str]:
    """The active profile's value for ``name``, or None when nothing defines it."""
    if not name:
        return None

    value, authoritative = _scoped(name)
    if authoritative:
        return value  # the scope is the whole answer; no ambient fallthrough
    if value is not None:
        return value

    from_file = _dotenv().get(name)
    if from_file is not None:
        return from_file

    return os.environ.get(name)


def profile_scoped() -> bool:
    """True inside a MULTIPLEXED secondary profile's scope.

    The guard for "must not mutate process-global state": ``os.environ`` writes
    are first-writer-wins, so a write made while serving one profile would pin
    that profile's setting for every other profile the process serves. The
    default profile runs unscoped even under multiplexing and keeps the legacy
    behaviour.
    """
    try:
        from agent.secret_scope import current_secret_scope, is_multiplex_active

        return bool(is_multiplex_active() and current_secret_scope() is not None)
    except Exception:
        return False


# Public names used by ``config``.
hermes_home = _hermes_home
dotenv = _dotenv
scoped = _scoped
