"""Which n8n account the active Hermes profile uses, and its settings.

Every Hermes profile has its own n8n account, read only through Hermes:

* **Settings** live in the profile's ``config.yaml`` under
  ``plugins.entries.n8n.settings``. ``plugin.yaml`` declares them as
  ``config_schema``, so the Desktop app shows them as a form. The plugin reads
  them with ``ctx.get_config``, which resolves the profile being served on every
  call, also on a gateway that serves several profiles.
* **The API key** is the secret ``N8N_API_KEY`` in the profile's ``.env`` (or a
  secret source such as a vault), read with ``agent.secret_scope.get_secret``:
  on a multiplexed gateway a profile only ever sees its own value.

Set them with ``hermes -p <profile> n8n setup``, or by hand::

    hermes -p ops config set plugins.entries.n8n.settings.url https://n8n.example.com
    hermes -p ops config set plugins.entries.n8n.settings.tags agent
    # and N8N_API_KEY in that profile's .env

A profile without its own ``url`` setting is "not configured".
"""
from __future__ import annotations

import ipaddress
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

PLUGIN_ID = "n8n"
SECRET_ENV = "N8N_API_KEY"
TOOL_MODES = ("all", "read", "off")
_TRUE = ("1", "true", "yes", "on")

# Mirrors plugin.yaml's config_schema (a test keeps the two identical).
SETTINGS: Dict[str, Dict[str, Any]] = {
    "url": {"type": "str", "default": "", "label": "n8n URL", "required": True,
            "description": "Base URL of the n8n server, e.g. https://n8n.example.com"},
    "tags": {"type": "str", "default": "", "label": "Readable workflow tags",
             "description": "Only workflows carrying one of these tags (comma-separated) may be read. "
                            "Empty: every workflow the key's n8n user can see."},
    "write_tags": {"type": "str", "default": "", "label": "Writable workflow tags",
                   "description": "Workflows with one of these tags may be changed, published or run. "
                                  "Empty: the readable tags."},
    "create_tag": {"type": "str", "default": "", "label": "Tag for new workflows",
                   "description": "Tag put on workflows the agent creates. Empty: the first writable tag."},
    "tools": {"type": "str", "default": "all", "choices": list(TOOL_MODES), "label": "Agent tools",
              "description": "all: read and change; read: read only; off: no tools."},
    "allow_publish": {"type": "bool", "default": True, "label": "Allow publishing",
                      "description": "Let the agent publish and unpublish workflows (make changes live)."},
    "allow_run": {"type": "bool", "default": True, "label": "Allow running",
                  "description": "Let the agent run workflows, call their webhooks, and retry or stop executions."},
    "webhook_url": {"type": "str", "default": "", "label": "Webhook base URL",
                    "description": "n8n's WEBHOOK_URL when it differs from the n8n URL."},
    "max_chars": {"type": "int", "default": 30000, "label": "Max characters",
                  "description": "Most characters of execution data or a webhook response returned at once."},
    "timeout": {"type": "int", "default": 30, "label": "Timeout (seconds)",
                "description": "Seconds per API call."},
    "ca_file": {"type": "str", "default": "", "label": "CA file",
                "description": "Absolute path to extra CA certificates (PEM) for a server with a private CA."},
    "allow_http": {"type": "bool", "default": False, "label": "Allow plain http",
                   "description": "Allow a plain-http URL that is not localhost (trusted private networks only)."},
    "audit_log": {"type": "bool", "default": True, "label": "Audit log",
                  "description": "Log every change, publish and run in the profile's plugin-data folder."},
    "api_key": {"type": "secret", "env": SECRET_ENV, "label": "API key",
                "description": "API key of the n8n user made for this agent (a member, not an owner)."},
}


class ConfigError(Exception):
    """The profile's n8n settings are missing or invalid. Safe to show."""


# --------------------------------------------------------------------------- #
# Hermes routes (bound in register(); replaceable in tests)
# --------------------------------------------------------------------------- #
_CTX: Any = None


def bind(ctx: Any) -> None:
    """Remember the plugin context, whose ``get_config`` reads this plugin's settings."""
    global _CTX
    _CTX = ctx


def _get_config(key: str) -> Any:
    getter = getattr(_CTX, "get_config", None)
    if not callable(getter):
        return None
    try:
        return getter(key, default=None)
    except Exception:  # pragma: no cover - defensive
        logger.debug("n8n: could not read setting %s", key, exc_info=True)
        return None


_OWN_SCOPES: Dict[str, Any] = {}
_OWN_SCOPE_TTL = 60.0  # seconds; a secret source can change without ``.env`` changing


def _routed_scope(secret_scope) -> Optional[Any]:
    """The scope Hermes bound, when it belongs to a profile OTHER than the process's own; else None.

    Hermes builds a routed profile's scope from that profile's files alone, so it is the answer. The
    scope it binds for the process's own (launch) profile on a gateway serving several profiles also
    carries the launch environment, so that profile's files are read directly instead. A Hermes that
    cannot say whose scope it is keeps the scope as the answer.
    """
    scope = secret_scope.current_secret_scope()
    if scope is None:
        return None
    try:
        import hermes_constants
        stamped = secret_scope.current_secret_scope_home()
        if not stamped:
            return None
        if Path(stamped).resolve() == Path(hermes_constants.get_process_hermes_home()).resolve():
            return None
    except Exception:
        pass
    return scope


def _own_scope(secret_scope, home: Path) -> Any:
    """``home``'s own secrets (``.env``, secret sources, managed values), built by Hermes and kept for a
    short time, or until its ``.env`` changes, so a tool call does not rebuild it for every read."""
    import time
    try:
        stat = (home / ".env").stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        stamp = (-1, -1)
    now = time.monotonic()
    cached = _OWN_SCOPES.get(str(home))
    if cached is not None and cached[0] == stamp and now - cached[1] < _OWN_SCOPE_TTL:
        return cached[2]
    scope = secret_scope.build_profile_secret_scope(home)
    _OWN_SCOPES[str(home)] = (stamp, now, scope)
    return scope


def get_secret(name: str) -> Optional[str]:
    """The active profile's OWN secret, through Hermes: its ``.env``, secret sources and managed values.

    Never the process environment. Hermes' ``get_secret`` falls back to ``os.environ`` for the profile a
    process serves as its own, so ``hermes -p echo n8n …`` run from a shell holding someone else's
    ``N8N_API_KEY`` would act as that account. A profile must never act as another account, so the
    plugin reads the profile's secret mapping itself: the scope Hermes installed for a routed profile, or, with
    none installed (a single-profile process such as ``hermes n8n`` in a terminal), a fresh build of
    the profile's own scope.

    On a gateway serving several profiles, a call with no scope installed belongs to no profile:
    like Hermes' own ``get_secret`` (which raises there), it gets nothing, unless a profile home is
    explicitly bound to the current context.
    """
    try:
        from agent import secret_scope
    except Exception:  # not running inside Hermes
        return None
    try:
        scope = _routed_scope(secret_scope)
        if scope is None:
            import hermes_constants
            if secret_scope.is_multiplex_active():
                home = hermes_constants.get_hermes_home_override()
                if not home:
                    return None  # no profile to speak for: never the gateway's default profile
            else:
                home = hermes_constants.get_hermes_home()
            scope = _own_scope(secret_scope, Path(home))
        value = scope.get(name)
    except Exception:  # pragma: no cover - defensive: no secret is better than a wrong one
        logger.debug("n8n: could not read the profile's secrets", exc_info=True)
        return None
    value = None if value is None else str(value).strip()
    return value or None


def profile_name() -> str:
    try:
        return str(getattr(_CTX, "profile_name", "") or "default")
    except Exception:  # pragma: no cover - defensive
        return "default"


def data_dir() -> Optional[Path]:
    """This plugin's data folder in the active profile (survives updates and removal)."""
    try:
        from plugins.plugin_storage import plugin_data_dir
    except Exception:
        return None
    try:
        return Path(plugin_data_dir(PLUGIN_ID))
    except Exception:  # pragma: no cover - defensive
        logger.debug("n8n: no plugin data dir", exc_info=True)
        return None


# --------------------------------------------------------------------------- #
# The account
# --------------------------------------------------------------------------- #
@dataclass
class Account:
    profile: str
    values: Dict[str, Any] = field(default_factory=dict)
    secret: Callable[[str], Optional[str]] = field(default=lambda name: get_secret(name))

    def get(self, key: str) -> str:
        value = self.values.get(key)
        if value is None:
            value = SETTINGS.get(key, {}).get("default", "")
        if isinstance(value, (list, tuple)):
            return ",".join(str(v) for v in value)
        return str(value).strip()

    def flag(self, key: str) -> bool:
        value = self.values.get(key)
        if value is None:
            return bool(SETTINGS[key]["default"])
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in _TRUE

    @property
    def url(self) -> str:
        return self.get("url").rstrip("/")

    @property
    def webhook_url(self) -> str:
        return (self.get("webhook_url") or self.url).rstrip("/")

    @property
    def tool_mode(self) -> str:
        mode = self.get("tools").lower()
        return mode if mode in TOOL_MODES else "all"

    @property
    def allow_publish(self) -> bool:
        """On unless switched off; never with ``tools`` read or off, also for ``hermes n8n`` in a shell."""
        return self.tool_mode == "all" and self.flag("allow_publish")

    @property
    def allow_run(self) -> bool:
        """On unless switched off; never with ``tools`` read or off, also for ``hermes n8n`` in a shell."""
        return self.tool_mode == "all" and self.flag("allow_run")

    @property
    def max_chars(self) -> int:
        return _int(self.get("max_chars"), 30_000, 2_000, 1_000_000)

    @property
    def timeout(self) -> float:
        return float(_int(self.get("timeout"), 30, 5, 300))

    @property
    def read_tags(self) -> List[str]:
        return _csv(self.get("tags"))

    @property
    def write_tags(self) -> List[str]:
        return _csv(self.get("write_tags")) or self.read_tags

    @property
    def create_tag(self) -> str:
        explicit = self.get("create_tag")
        if explicit:
            return explicit
        return self.write_tags[0] if self.write_tags else ""

    @property
    def audit_path(self) -> Optional[Path]:
        if not self.flag("audit_log"):
            return None
        folder = data_dir()
        return folder / "audit.log" if folder is not None else None

    @property
    def ca_file(self) -> Optional[str]:
        value = self.get("ca_file")
        return os.path.expanduser(value) if value else None

    @property
    def has_key(self) -> bool:
        return bool(self.secret(SECRET_ENV))

    def api_key(self) -> str:
        key = self.secret(SECRET_ENV)
        if not key:
            raise ConfigError(
                f"no n8n API key for the Hermes profile '{self.profile}': set {SECRET_ENV} in that profile's "
                "secrets (`hermes n8n setup`, or the plugin's settings in the Desktop app)")
        return key

    def validate(self) -> None:
        for name, url in (("url", self.url), ("webhook_url", self.webhook_url)):
            parsed = urlparse(url)
            if parsed.scheme not in ("https", "http") or not parsed.hostname:
                raise ConfigError(f"the n8n {name} setting must be an http(s) URL, got {url!r}")
            if parsed.scheme == "http" and not (_is_local(parsed.hostname) or self.flag("allow_http")):
                raise ConfigError(
                    f"the n8n {name} setting uses plain http, which would send data unencrypted. "
                    "Use https, or turn on allow_http for a trusted private network.")
        ca = self.ca_file
        if ca and not os.path.isabs(ca):
            raise ConfigError(f"the n8n ca_file setting must be an absolute path, got {ca!r}")
        create = self.create_tag
        if create and self.write_tags and create.lower() not in {t.lower() for t in self.write_tags}:
            raise ConfigError(
                f"create_tag {create!r} is not one of the writable tags ({', '.join(self.write_tags)}): "
                "the agent could not see the workflows it creates")


def _is_local(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _csv(value: str) -> List[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _int(value: str, default: int, lo: int, hi: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, number))


def resolve() -> Optional[Account]:
    """The active profile's account, or None when this profile has no n8n URL."""
    values = {key: _get_config(key) for key, spec in SETTINGS.items() if spec["type"] != "secret"}
    values = {k: v for k, v in values.items() if v is not None}
    if not str(values.get("url") or "").strip():
        return None
    return Account(profile_name(), values)


def require() -> Account:
    acct = resolve()
    if acct is None:
        raise ConfigError(not_configured_message())
    acct.validate()
    return acct


def not_configured_message() -> str:
    return (f"n8n is not configured for the Hermes profile '{profile_name()}'. Run `hermes n8n setup` in that "
            f"profile (or set plugins.entries.n8n.settings.url and {SECRET_ENV}).")
