"""Plugin registration: agent tools, the skill, and ``hermes n8n …``."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
from pathlib import Path

from . import account
from .tools import SCHEMAS, TOOLS, TOOLSET

PLUGIN_DIR = Path(__file__).resolve().parent
SKILL_PATH = PLUGIN_DIR / "skills" / "n8n" / "SKILL.md"
SUBAGENT_SKILL_DIR = PLUGIN_DIR / "subagent-skills" / "n8n"
SUBAGENT_SKILL_NAME = "n8n-workflows"
CLI_PATH = PLUGIN_DIR / "bin" / "n8n-cli"


def _register_tools(ctx) -> None:
    register_tool = getattr(ctx, "register_tool", None)
    if not callable(register_tool):
        return
    for name, handler, available, emoji in TOOLS:
        schema = SCHEMAS[name]
        try:
            register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler, check_fn=available,
                          description=schema["description"], emoji=emoji)
        except Exception:  # one tool failing must not take the others down
            pass


def _register_skill(ctx) -> None:
    register_skill = getattr(ctx, "register_skill", None)
    if callable(register_skill) and SKILL_PATH.exists():
        try:
            register_skill(name="n8n", path=SKILL_PATH,
                           description="Work with the team's n8n automations safely: inspect, edit, publish, run.")
        except Exception:
            pass


def _register_cli(ctx) -> None:
    register_cli_command = getattr(ctx, "register_cli_command", None)
    if callable(register_cli_command):
        try:
            register_cli_command(name="n8n", help="Set up and check this profile's n8n account",
                                 setup_fn=register_cli, handler_fn=dispatch,
                                 description="Each Hermes profile has its own n8n account. "
                                             "Use `hermes -p <profile> n8n …` for a named profile.")
        except Exception:
            pass


def register(ctx) -> None:
    _register_tools(ctx)
    _register_skill(ctx)
    _register_cli(ctx)


# --------------------------------------------------------------------------- #
# hermes n8n …
# --------------------------------------------------------------------------- #
def register_cli(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="n8n_command")
    st = sub.add_parser("status", help="Show this profile's account and test the key")
    st.add_argument("--json", action="store_true")
    sub.add_parser("setup", help="Configure this profile's n8n account")
    ic = sub.add_parser("install-cli", help="Put n8n-cli on PATH")
    ic.add_argument("--bin-dir", default=str(Path.home() / ".local" / "bin"))
    sk = sub.add_parser("install-subagent-skill",
                        help="Copy the sub-agent skill (n8n-cli usage) for Claude Code / Codex")
    sk.add_argument("--dest", action="append",
                    help="skills folder (repeatable; default ~/.claude/skills)")
    sk.add_argument("--force", action="store_true", help="replace an n8n-workflows skill this plugin did not install")


def dispatch(args: argparse.Namespace) -> int:
    cmd = getattr(args, "n8n_command", None) or "status"
    if cmd == "setup":
        rc = cmd_setup()
    elif cmd == "install-cli":
        rc = cmd_install_cli(Path(args.bin_dir))
    elif cmd == "install-subagent-skill":
        rc = cmd_install_subagent_skill([Path(d) for d in (args.dest or [str(Path.home() / ".claude" / "skills")])],
                                        force=getattr(args, "force", False))
    else:
        rc = cmd_status(getattr(args, "json", False))
    if rc:
        sys.exit(rc)  # Hermes ignores a plugin command's return value
    return rc


def cmd_status(as_json: bool = False) -> int:
    from .cli import run

    return run(["status"] + (["--json"] if as_json else []))


def _save_env(home: Path, key: str, value: str) -> None:
    try:
        from hermes_cli.config import save_env_value  # type: ignore

        save_env_value(key, value)
        return
    except Exception:
        pass
    path = home / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(f"{key}=") or stripped.startswith(f"export {key}="):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    home.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def _write_private(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    os.chmod(path, 0o600)


def cmd_setup() -> int:
    home = account.active_home()
    print(f"n8n account for the Hermes profile at {home}")
    print("Use an n8n MEMBER user made for this agent (not an owner or admin), and an API key with")
    print("only the scopes it needs (Settings -> n8n API -> Create an API key; `hermes n8n status`")
    print("lists them after setup).\n")
    url = input("n8n URL (e.g. https://n8n.example.com): ").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        print("The URL must start with https://", file=sys.stderr)
        return 1
    key = getpass.getpass("API key: ").strip()
    if not key:
        print("An API key is required.", file=sys.stderr)
        return 1
    tags = input("Only workflows with one of these tags (comma-separated; empty = all its user can see): ").strip()
    _write_private(home / "n8n" / "api-key", key + "\n")
    _save_env(home, "N8N_URL", url)
    _save_env(home, "N8N_API_KEY_FILE", "n8n/api-key")
    if tags:
        _save_env(home, "N8N_TAGS", tags)
    print("\nPublishing and running stay off until you set N8N_ALLOW_PUBLISH=true / N8N_ALLOW_RUN=true.")
    print(f"Saved. The key is in {home / 'n8n' / 'api-key'} (readable only by you). Testing...\n")
    from . import profile_env

    profile_env.invalidate_cache()
    return cmd_status()


def cmd_install_cli(bin_dir: Path) -> int:
    bin_dir = bin_dir.expanduser()
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / "n8n-cli"
    if link.is_symlink() or link.exists():
        link.unlink()
    os.chmod(CLI_PATH, 0o755)
    link.symlink_to(CLI_PATH)
    print(f"{link} -> {CLI_PATH}")
    if shutil.which("n8n-cli") is None:
        print(f"Note: {bin_dir} is not on PATH yet.")
    print("One install serves every profile: n8n-cli uses the account of the profile ($HERMES_HOME) "
          "it runs under.")
    return 0


def cmd_install_subagent_skill(dests, force: bool = False) -> int:
    for dest in dests:
        target = dest.expanduser() / SUBAGENT_SKILL_NAME
        if target.exists():
            ours = "source: hermes-n8n" in (target / "SKILL.md").read_text(encoding="utf-8", errors="replace") \
                if (target / "SKILL.md").exists() else False
            if not ours and not force:
                print(f"{target} exists and was not installed by this plugin; leaving it alone "
                      "(re-run with --force to replace it)", file=sys.stderr)
                return 1
            shutil.rmtree(target)
        shutil.copytree(SUBAGENT_SKILL_DIR, target)
        print(f"installed {target}")
    return 0


def _print_json(data) -> None:  # pragma: no cover - convenience
    print(json.dumps(data, indent=2))
