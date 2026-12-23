"""``hermes n8n …``: this profile's n8n account, from a shell.

For the operator (``setup``, ``status``) and for the agent's terminal and the
coding sub-agents it starts (Claude Code, Codex, …), which is where non-trivial
workflows get written. It runs inside Hermes, so the account is the one of the
profile it runs under (``hermes -p <profile> n8n …``, or the profile whose
terminal runs it), read the same way as the tools read it. The key never appears
on a command line, in output or in errors. Workflow JSON goes in and out through
files.

Exit codes: 0 ok · 1 n8n/API error · 2 usage · 3 the workflow changed since you
read it · 4 not allowed by this agent's settings · 5 not configured.
"""
from __future__ import annotations

import argparse
import getpass
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import account
from .client import VERSION, N8nError
from .ops import IF_EXISTS, ConflictError, N8n, PolicyError

EXIT_ERROR, EXIT_USAGE, EXIT_CONFLICT, EXIT_POLICY, EXIT_CONFIG = 1, 2, 3, 4, 5
PLUGIN_DIR = Path(__file__).resolve().parent
SUBAGENT_SKILL_DIR = PLUGIN_DIR / "subagent-skills" / "n8n"
SUBAGENT_SKILL_NAME = "n8n-workflows"
_MARKER = "source: hermes-n8n"


def _emit(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n")


def _read_json(path: str) -> Any:
    """JSON from a file, or from stdin with '-'. Never read stdin implicitly."""
    text = sys.stdin.read() if path == "-" else Path(path).expanduser().read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise PolicyError(f"{path}: not valid JSON ({exc})") from None


def build_parser(p: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    """The ``hermes n8n`` command tree (on ``p``, or a standalone parser for tests)."""
    p = p or argparse.ArgumentParser(prog="hermes n8n")
    p.description = "n8n for this Hermes profile. Use `hermes -p <profile> n8n …` for another profile."
    p.epilog = "Exit codes: 0 ok, 1 error, 2 usage, 3 changed since read, 4 not allowed, 5 not configured."
    sub = p.add_subparsers(dest="n8n_command")

    sub.add_parser("setup", help="configure this profile's n8n account (asks for the URL, key and tags)")
    s = sub.add_parser("install-subagent-skill",
                       help="copy the sub-agent skill (these commands) for Claude Code / Codex")
    s.add_argument("--dest", action="append", help="skills folder (repeatable; default ~/.claude/skills)")
    s.add_argument("--force", action="store_true",
                   help="replace an n8n-workflows skill this plugin did not install")

    s = sub.add_parser("status", help="account, server, tags, switches and warnings; tests the key")
    s.add_argument("--json", action="store_true")
    sub.add_parser("version")

    s = sub.add_parser("workflows", help="workflows this agent may read")
    s.add_argument("--name", help="only names containing this")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--published", action="store_true")
    g.add_argument("--unpublished", action="store_true")

    s = sub.add_parser("get", help="a workflow as JSON (to stdout, or --out FILE)")
    s.add_argument("id")
    s.add_argument("--out", help="write the workflow JSON here and print its summary")

    s = sub.add_parser("create", help="create an unpublished workflow from a JSON file (name, nodes, connections)")
    s.add_argument("--file", required=True, help="workflow JSON ('-' = stdin)")
    s.add_argument("--name", help="overrides the file's name")
    s.add_argument("--if-exists", choices=IF_EXISTS, default="error")

    s = sub.add_parser("update", help="save a workflow from a JSON file (as written by get --out, edited)")
    s.add_argument("id")
    s.add_argument("--file", required=True, help="workflow JSON ('-' = stdin)")
    s.add_argument("--base-version", help="the version_id you read (default: the file's version_id)")
    s.add_argument("--publish", action="store_true", help="also put it live (needs allow_publish)")

    s = sub.add_parser("publish", help="publish a workflow (needs allow_publish)")
    s.add_argument("id")
    s.add_argument("--version", help="a specific version id")
    s = sub.add_parser("unpublish", help="unpublish a workflow (needs allow_publish)")
    s.add_argument("id")
    s = sub.add_parser("archive", help="archive an unpublished workflow")
    s.add_argument("id")

    s = sub.add_parser("executions", help="recent executions")
    s.add_argument("--workflow")
    s.add_argument("--status")
    s.add_argument("--limit", type=int, default=20)

    s = sub.add_parser("execution", help="one execution")
    s.add_argument("id")
    s.add_argument("--data", action="store_true", help="include node output items (masked, capped)")

    s = sub.add_parser("run", help="run a workflow from its manual trigger (needs allow_run)")
    s.add_argument("id")
    s.add_argument("--node", help="the end node to run up to")
    s.add_argument("--wait", type=int, default=0, help="seconds to wait for the result (max 120)")

    s = sub.add_parser("webhook", help="call a published workflow's webhook (needs allow_run)")
    s.add_argument("id")
    s.add_argument("--payload-file", help="JSON payload ('-' = stdin)")
    s.add_argument("--node", help="which webhook node, if there are several")

    s = sub.add_parser("retry", help="retry an execution (needs allow_run)")
    s.add_argument("id")
    s.add_argument("--latest", action="store_true", help="use the current saved workflow")
    s = sub.add_parser("stop", help="stop an execution (needs allow_run)")
    s.add_argument("id")
    return p


def run_args(args: argparse.Namespace) -> int:
    cmd = getattr(args, "n8n_command", None) or "status"
    args.cmd = cmd
    if not hasattr(args, "json"):
        args.json = False
    if cmd == "version":
        print(VERSION)
        return 0
    if cmd == "setup":
        return cmd_setup()
    if cmd == "install-subagent-skill":
        dests = [Path(d) for d in (args.dest or [str(Path.home() / ".claude" / "skills")])]
        return cmd_install_subagent_skill(dests, force=args.force)
    try:
        o = N8n(account.require(), via="cli")
        return _dispatch(o, args)
    except account.ConfigError as exc:
        print(f"hermes n8n: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except PolicyError as exc:
        print(f"hermes n8n: not allowed: {exc}", file=sys.stderr)
        return EXIT_POLICY
    except ConflictError as exc:
        print(f"hermes n8n: {exc}", file=sys.stderr)
        return EXIT_CONFLICT
    except N8nError as exc:
        print(f"hermes n8n: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"hermes n8n: {exc}", file=sys.stderr)
        return EXIT_ERROR


def run(argv: Optional[List[str]] = None) -> int:
    """Parse and run (tests)."""
    return run_args(build_parser().parse_args(argv))


def handle(args: argparse.Namespace) -> None:
    """``hermes n8n`` entry point. Hermes ignores a command's return value, so exit with it."""
    rc = run_args(args)
    if rc:
        sys.exit(rc)


def _workflow_fields(data: Any) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise PolicyError("the file must hold a workflow JSON object")
    return data


def _dispatch(o: N8n, a: argparse.Namespace) -> int:
    if a.cmd == "status":
        st = o.status()
        if a.json:
            _emit(st)
        else:
            for k, v in st.items():
                if isinstance(v, list):
                    v = "\n" + "\n".join(f"  - {i}" for i in v) if k == "warnings" else ", ".join(map(str, v))
                print(f"{k + ':':22} {v}")
    elif a.cmd == "workflows":
        active = True if a.published else (False if a.unpublished else None)
        _emit(o.list_workflows(a.name or "", active))
    elif a.cmd == "get":
        wf = o.get_workflow(a.id)
        if a.out:
            Path(a.out).expanduser().write_text(json.dumps(wf, ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8")
            _emit({k: v for k, v in wf.items() if k not in ("nodes", "connections", "settings")} |
                  {"file": str(Path(a.out).expanduser())})
        else:
            _emit(wf)
    elif a.cmd == "create":
        wf = _workflow_fields(_read_json(a.file))
        _emit(o.create_workflow(a.name or wf.get("name") or "", wf.get("nodes") or [], wf.get("connections") or {},
                                wf.get("settings"), a.if_exists))
    elif a.cmd == "update":
        wf = _workflow_fields(_read_json(a.file))
        base = a.base_version or wf.get("version_id") or wf.get("versionId") or ""
        _emit(o.update_workflow(a.id, str(base), wf.get("name"), wf.get("nodes"), wf.get("connections"),
                                wf.get("settings"), a.publish))
    elif a.cmd == "publish":
        _emit(o.publish(a.id, a.version or ""))
    elif a.cmd == "unpublish":
        _emit(o.unpublish(a.id))
    elif a.cmd == "archive":
        _emit(o.archive(a.id))
    elif a.cmd == "executions":
        _emit(o.list_executions(a.workflow or "", a.status or "", a.limit))
    elif a.cmd == "execution":
        _emit(o.get_execution(a.id, a.data))
    elif a.cmd == "run":
        _emit(o.run(a.id, a.node or "", a.wait))
    elif a.cmd == "webhook":
        payload = _read_json(a.payload_file) if a.payload_file else None
        _emit(o.trigger_webhook(a.id, payload, a.node or ""))
    elif a.cmd == "retry":
        _emit(o.retry(a.id, a.latest))
    elif a.cmd == "stop":
        _emit(o.stop(a.id))
    return 0


# --------------------------------------------------------------------------- #
# setup
# --------------------------------------------------------------------------- #
def _save_secret(name: str, value: str) -> bool:
    """Store a secret in the active profile's .env with Hermes' own writer."""
    try:
        from hermes_cli.config import save_env_value
    except Exception:
        return False
    try:
        save_env_value(name, value)
        return True
    except Exception as exc:
        print(f"could not save {name}: {exc}", file=sys.stderr)
        return False


def cmd_setup() -> int:
    ctx = account._CTX
    if ctx is None or not callable(getattr(ctx, "set_config", None)):
        print("hermes n8n setup must run inside Hermes (`hermes [-p <profile>] n8n setup`).", file=sys.stderr)
        return EXIT_CONFIG
    print(f"n8n account for the Hermes profile '{account.profile_name()}'")
    print("Use an n8n MEMBER user made for this agent (not an owner or admin), and an API key with only")
    print("the scopes it needs (n8n: Settings -> n8n API -> Create an API key; `hermes n8n status` lists")
    print("them after setup).\n")
    url = input("n8n URL (e.g. https://n8n.example.com): ").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        print("The URL must start with https://", file=sys.stderr)
        return EXIT_USAGE
    key = getpass.getpass("API key (input hidden; empty keeps the current one): ").strip()
    tags = input("Only workflows with one of these tags (comma-separated; empty = all its user can see): ").strip()
    ctx.set_config("url", url)
    ctx.set_config("tags", tags)
    if key and not _save_secret(account.SECRET_ENV, key):
        print(f"\nSet {account.SECRET_ENV} in this profile's .env yourself (or in the Desktop app's plugin "
              "settings); it was not saved.", file=sys.stderr)
        return EXIT_CONFIG
    if not key and not account.get_secret(account.SECRET_ENV):
        print(f"No API key yet: set {account.SECRET_ENV} before using the plugin.", file=sys.stderr)
        return EXIT_CONFIG
    print("\nSaved: settings in plugins.entries.n8n.settings, the key as N8N_API_KEY in this profile's .env.")
    print("The agent may publish and run workflows. To turn either off:")
    print("  hermes config set plugins.entries.n8n.settings.allow_publish false")
    print("  hermes config set plugins.entries.n8n.settings.allow_run false")
    print("Testing...\n")
    return run(["status"])


def cmd_install_subagent_skill(dests: List[Path], force: bool = False) -> int:
    for dest in dests:
        target = dest.expanduser() / SUBAGENT_SKILL_NAME
        if target.exists():
            skill = target / "SKILL.md"
            ours = skill.exists() and _MARKER in skill.read_text(encoding="utf-8", errors="replace")
            if not ours and not force:
                print(f"{target} exists and was not installed by this plugin; leaving it alone "
                      "(re-run with --force to replace it)", file=sys.stderr)
                return EXIT_ERROR
            shutil.rmtree(target)
        shutil.copytree(SUBAGENT_SKILL_DIR, target)
        print(f"installed {target}")
    return 0
