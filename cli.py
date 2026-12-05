"""``n8n-cli``: the n8n account of the active Hermes profile, from a shell.

For the agent's terminal and the coding sub-agents it starts (Claude Code,
Codex, …), which is where non-trivial workflows get written. The account is
the one ``$HERMES_HOME`` belongs to; the key is read from that profile's
settings and never appears on a command line, in output or in errors. Workflow
JSON goes in and out through files.

Exit codes: 0 ok · 1 n8n/API error · 2 usage · 3 the workflow changed since you
read it · 4 not allowed by this agent's settings · 5 not configured.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import account
from .client import VERSION, N8nError
from .ops import IF_EXISTS, ConflictError, N8n, PolicyError

EXIT_ERROR, EXIT_USAGE, EXIT_CONFLICT, EXIT_POLICY, EXIT_CONFIG = 1, 2, 3, 4, 5


def _emit(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n")


def _read_json(path: str) -> Any:
    """JSON from a file, or from stdin with '-'. Never read stdin implicitly."""
    text = sys.stdin.read() if path == "-" else Path(path).expanduser().read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise PolicyError(f"{path}: not valid JSON ({exc})") from None


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="n8n-cli",
        description="n8n for this Hermes profile (the account of $HERMES_HOME).",
        epilog="Exit codes: 0 ok, 1 error, 2 usage, 3 changed since read, 4 not allowed, 5 not configured.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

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
    s.add_argument("--publish", action="store_true", help="also put it live (needs N8N_ALLOW_PUBLISH)")

    s = sub.add_parser("publish", help="publish a workflow (needs N8N_ALLOW_PUBLISH)")
    s.add_argument("id")
    s.add_argument("--version", help="a specific version id")
    s = sub.add_parser("unpublish", help="unpublish a workflow (needs N8N_ALLOW_PUBLISH)")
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

    s = sub.add_parser("run", help="run a workflow from its manual trigger (needs N8N_ALLOW_RUN)")
    s.add_argument("id")
    s.add_argument("--node", help="the end node to run up to")
    s.add_argument("--wait", type=int, default=0, help="seconds to wait for the result (max 120)")

    s = sub.add_parser("webhook", help="call a published workflow's webhook (needs N8N_ALLOW_RUN)")
    s.add_argument("id")
    s.add_argument("--payload-file", help="JSON payload ('-' = stdin)")
    s.add_argument("--node", help="which webhook node, if there are several")

    s = sub.add_parser("retry", help="retry an execution (needs N8N_ALLOW_RUN)")
    s.add_argument("id")
    s.add_argument("--latest", action="store_true", help="use the current saved workflow")
    s = sub.add_parser("stop", help="stop an execution (needs N8N_ALLOW_RUN)")
    s.add_argument("id")
    return p


def run(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "version":
        print(VERSION)
        return 0
    try:
        o = N8n(account.require(), via="cli")
        return _dispatch(o, args)
    except account.ConfigError as exc:
        print(f"n8n-cli: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except PolicyError as exc:
        print(f"n8n-cli: not allowed: {exc}", file=sys.stderr)
        return EXIT_POLICY
    except ConflictError as exc:
        print(f"n8n-cli: {exc}", file=sys.stderr)
        return EXIT_CONFLICT
    except N8nError as exc:
        print(f"n8n-cli: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"n8n-cli: {exc}", file=sys.stderr)
        return EXIT_ERROR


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


def main() -> None:
    sys.exit(run())
