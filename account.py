"""Which n8n account the active Hermes profile uses, and its settings.

Every Hermes profile has its own n8n account, in that profile's ``.env``::

    N8N_URL=https://n8n.example.com
    N8N_API_KEY_FILE=n8n/api-key        # relative to the profile's folder
    N8N_TAGS=agent                      # optional: only workflows with one of these tags

All ``N8N_*`` values come from ONE source, never a mix:

1. the profile's secret scope, when the runtime installs one (authoritative);
2. the profile's own ``HERMES_HOME/.env``, when it sets ``N8N_URL``;
3. the process environment, for the **default profile only**.

A named profile without its own ``N8N_URL`` is "not configured": it never falls
back to the environment, which belongs to whichever profile started the
gateway. ``n8n-cli`` applies the same rule from the agent's terminal, where
Hermes sets ``HERMES_HOME`` to the profile being served.

Standard library only: this module also runs outside Hermes (the CLI).
"""
from __future__ import annotations

import ipaddress
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from . import profile_env

URL = "N8N_URL"
KEYS = (
    "N8N_URL",
    "N8N_API_KEY",
    "N8N_API_KEY_FILE",
    "N8N_WEBHOOK_URL",
    "N8N_CA_FILE",
    "N8N_ALLOW_HTTP",
    "N8N_TAGS",
    "N8N_WRITE_TAGS",
    "N8N_CREATE_TAG",
    "N8N_TOOLS",
    "N8N_ALLOW_PUBLISH",
    "N8N_ALLOW_RUN",
    "N8N_MAX_CHARS",
    "N8N_TIMEOUT",
    "N8N_AUDIT_LOG",
)
TOOL_MODES = ("all", "read", "off")
_TRUE = ("1", "true", "yes", "on")


class ConfigError(Exception):
    """The profile's n8n settings are missing or invalid. Safe to show."""


@dataclass
class Account:
    home: Path
    source: str
    values: Dict[str, str] = field(default_factory=dict)

    def get(self, key: str, default: str = "") -> str:
        value = self.values.get(key)
        return default if value is None else str(value).strip()

    def flag(self, key: str, default: bool) -> bool:
        value = self.get(key)
        return default if value == "" else value.lower() in _TRUE

    @property
    def url(self) -> str:
        return self.get(URL).rstrip("/")

    @property
    def webhook_url(self) -> str:
        return (self.get("N8N_WEBHOOK_URL") or self.url).rstrip("/")

    @property
    def tool_mode(self) -> str:
        mode = self.get("N8N_TOOLS", "all").lower()
        return mode if mode in TOOL_MODES else "all"

    @property
    def allow_publish(self) -> bool:
        return self.flag("N8N_ALLOW_PUBLISH", False)

    @property
    def allow_run(self) -> bool:
        return self.flag("N8N_ALLOW_RUN", False)

    @property
    def max_chars(self) -> int:
        return _int(self.get("N8N_MAX_CHARS"), 30_000, 2_000, 1_000_000)

    @property
    def timeout(self) -> float:
        return float(_int(self.get("N8N_TIMEOUT"), 30, 5, 300))

    @property
    def read_tags(self) -> List[str]:
        return _csv(self.get("N8N_TAGS"))

    @property
    def write_tags(self) -> List[str]:
        return _csv(self.get("N8N_WRITE_TAGS")) or self.read_tags

    @property
    def create_tag(self) -> str:
        explicit = self.get("N8N_CREATE_TAG")
        if explicit:
            return explicit
        return self.write_tags[0] if self.write_tags else ""

    @property
    def audit_path(self) -> Optional[Path]:
        value = self.get("N8N_AUDIT_LOG", "n8n/audit.log")
        if value.lower() in ("off", "false", "0", "none"):
            return None
        return resolve_path(self.home, value)

    @property
    def ca_file(self) -> Optional[str]:
        value = self.get("N8N_CA_FILE")
        return str(resolve_path(self.home, value)) if value else None

    @property
    def key_storage(self) -> str:
        if self.get("N8N_API_KEY_FILE"):
            return "file"
        return "value" if self.get("N8N_API_KEY") else "missing"

    def api_key(self) -> str:
        """The API key: N8N_API_KEY_FILE (preferred) or N8N_API_KEY."""
        path_value = self.get("N8N_API_KEY_FILE")
        if path_value:
            path = resolve_path(self.home, path_value)
            try:
                mode = path.stat().st_mode
                text = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise ConfigError(f"cannot read N8N_API_KEY_FILE {path}: {exc.strerror}") from None
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise ConfigError(f"{path} is readable by other users; run: chmod 600 {path}")
            if not text:
                raise ConfigError(f"{path} is empty")
            return text
        key = self.get("N8N_API_KEY")
        if not key:
            raise ConfigError(f"missing N8N_API_KEY_FILE or N8N_API_KEY ({self.source})")
        return key

    def validate(self) -> None:
        for name, url in (("N8N_URL", self.url), ("N8N_WEBHOOK_URL", self.webhook_url)):
            parsed = urlparse(url)
            if parsed.scheme not in ("https", "http") or not parsed.hostname:
                raise ConfigError(f"{name} must be an http(s) URL, got {url!r}")
            if parsed.scheme == "http" and not (_is_local(parsed.hostname) or self.flag("N8N_ALLOW_HTTP", False)):
                raise ConfigError(
                    f"{name} uses plain http, which would send data unencrypted. "
                    "Use https, or set N8N_ALLOW_HTTP=true for a trusted private network."
                )
        create = self.create_tag
        if create and self.write_tags and create.lower() not in {t.lower() for t in self.write_tags}:
            raise ConfigError(
                f"N8N_CREATE_TAG {create!r} is not one of N8N_WRITE_TAGS ({', '.join(self.write_tags)}): "
                "the agent could not see the workflows it creates"
            )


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


def resolve_path(home: Path, value: str) -> Path:
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else home / path


def default_home() -> Path:
    return Path.home() / ".hermes"


def active_home() -> Path:
    return profile_env.hermes_home() or default_home()


def is_default_home(home: Path) -> bool:
    try:
        return home.expanduser().resolve() == default_home().resolve()
    except OSError:  # pragma: no cover - defensive
        return home.expanduser() == default_home()


def resolve() -> Optional[Account]:
    """The active profile's account, or None when this profile has none."""
    home = active_home()

    scoped: Dict[str, str] = {}
    authoritative = False
    for key in KEYS:
        value, auth = profile_env.scoped(key)
        authoritative = authoritative or auth
        if value is not None:
            scoped[key] = value
    if authoritative:
        if not (scoped.get(URL) or "").strip():
            return None
        return Account(home, "profile secret scope", scoped)

    file_values = profile_env.dotenv()
    if (file_values.get(URL) or "").strip():
        return Account(home, str(home / ".env"), {k: file_values[k] for k in KEYS if k in file_values})

    if is_default_home(home) and (os.environ.get(URL) or "").strip():
        return Account(home, "process environment", {k: os.environ[k] for k in KEYS if k in os.environ})
    return None


def require() -> Account:
    acct = resolve()
    if acct is None:
        raise ConfigError(not_configured_message())
    acct.validate()
    return acct


def not_configured_message(home: Optional[Path] = None) -> str:
    home = home or active_home()
    return (
        "n8n is not configured for this Hermes profile. Set N8N_URL and "
        f"N8N_API_KEY_FILE (or N8N_API_KEY) in {home / '.env'}, "
        "or run `hermes n8n setup`."
    )
