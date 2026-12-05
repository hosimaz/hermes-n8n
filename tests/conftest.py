"""Fixtures: the plugin bound as ``hermes_n8n``, clean env, and a fake n8n.

The fake models the behaviour verified on real n8n 1.123, 2.50 and 3.4
(see the README's "n8n versions" section): member keys see only their own workflows,
PUT refuses ``versionId``/``tags`` in the body, ``publishIfActive=false`` keeps
the published version on 2.x+ and is an unknown parameter on 1.x, ``/run``
honours ``Idempotency-Key`` and refuses event-triggered workflows with 409.

No network and no Hermes install needed. This directory has no ``__init__.py``
on purpose, so it can never shadow the plugin package.
"""
from __future__ import annotations

import base64
import copy
import importlib.util
import json
import os
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = "hermes_n8n"


def _bind():
    if PKG in sys.modules:
        return sys.modules[PKG]
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    spec.loader.exec_module(mod)
    return mod


_bind()


def api_key(user_id: str) -> str:
    """A key shaped like n8n's (a JWT whose subject is the user id)."""
    body = base64.urlsafe_b64encode(json.dumps({"sub": user_id, "aud": "public-api"}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{body}.sig-{user_id}"


def manual_wf(name, value="one", secret="typed-in-secret-123", tags=()):
    return {"name": name, "tags": list(tags), "nodes": [
        {"id": "t1", "name": "Start", "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1, "position": [0, 0],
         "parameters": {}},
        {"id": "s1", "name": "Set", "type": "n8n-nodes-base.set", "typeVersion": 3.4, "position": [300, 0],
         "parameters": {"assignments": {"assignments": [
             {"id": "a1", "name": "v", "value": value, "type": "string"},
             {"id": "a2", "name": "api_key", "value": secret, "type": "string"}]}}}],
        "connections": {"Start": {"main": [[{"node": "Set", "type": "main", "index": 0}]]}},
        "settings": {"executionOrder": "v1"}}


def hook_wf(name, path, value="one", tags=(), auth="none"):
    wf = manual_wf(name, value, tags=tags)
    wf["nodes"][0] = {"id": "w1", "name": "Hook", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
                      "position": [0, 0], "webhookId": path,
                      "parameters": {"path": path, "httpMethod": "POST", "responseMode": "lastNode",
                                     "authentication": auth}}
    wf["connections"] = {"Hook": {"main": [[{"node": "Set", "type": "main", "index": 0}]]}}
    return wf


class FakeN8n:
    def __init__(self):
        self.users = {}         # key -> {"id", "email", "owner"}
        self.requests = []      # (method, path, key, query, body, headers)
        self.workflows = {}
        self.executions = {}
        self.tags = {}          # id -> name
        self.modern = True      # False: n8n 1.x behaviour
        self.ignore_draft = False  # True: a server that silently ignores publishIfActive
        self.fail = {}          # (method, path-prefix) -> [status, count]
        self.redirect_to = None
        self.idempotency = {}
        self.hook_calls = []    # (path, headers, body)
        self._exec_seq = 0
        self.url = ""

    # ------------------------------------------------------------- setup
    def add_user(self, user_id, email, owner=False):
        key = api_key(user_id)
        self.users[key] = {"id": user_id, "email": email, "owner": owner}
        return key

    def tag(self, name):
        for tid, tname in self.tags.items():
            if tname.lower() == name.lower():
                return tid
        tid = "tag" + uuid.uuid4().hex[:8]
        self.tags[tid] = name
        return tid

    def add_workflow(self, owner_id, wf, live=False):
        wid = uuid.uuid4().hex[:16]
        stored = copy.deepcopy(wf)
        stored.update({"id": wid, "owner": owner_id, "versionId": str(uuid.uuid4()), "isArchived": False,
                       "updatedAt": "2026-01-01T00:00:00Z",
                       "tags": [{"id": self.tag(t), "name": t} for t in wf.get("tags", [])]})
        stored["activeVersionId"] = None
        stored["versions"] = {stored["versionId"]: copy.deepcopy({k: stored[k] for k in ("nodes", "connections")})}
        self.workflows[wid] = stored
        if live:
            stored["activeVersionId"] = stored["versionId"]
        return wid

    def human_edit(self, wid, value):
        wf = self.workflows[wid]
        wf["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] = value
        self._new_version(wf, publish=bool(wf["activeVersionId"]))

    def _new_version(self, wf, publish):
        wf["versionId"] = str(uuid.uuid4())
        wf["versions"][wf["versionId"]] = copy.deepcopy({k: wf[k] for k in ("nodes", "connections")})
        if publish:
            wf["activeVersionId"] = wf["versionId"]

    # ------------------------------------------------------------- views
    def view(self, wf):
        out = {k: copy.deepcopy(v) for k, v in wf.items() if k not in ("owner", "versions")}
        out["active"] = bool(wf["activeVersionId"])
        if wf["activeVersionId"]:
            out["activeVersion"] = copy.deepcopy(wf["versions"][wf["activeVersionId"]])
        out["shared"] = [{"projectId": "p-" + wf["owner"]}]
        out["pinData"] = None
        return out

    def visible(self, user):
        return [w for w in self.workflows.values() if user["owner"] or w["owner"] == user["id"]]

    def _wf(self, user, wid):
        wf = self.workflows.get(wid)
        if wf is None:
            return None, (404, {"message": "Not Found"})
        if not (user["owner"] or wf["owner"] == user["id"]):
            return None, (403, {"message": "Forbidden"})
        return wf, None

    @staticmethod
    def page(items, query):
        limit = int(query.get("limit", ["100"])[0])
        start = int(query.get("cursor", ["0"])[0] or 0)
        chunk = items[start:start + limit]
        nxt = str(start + limit) if start + limit < len(items) else None
        return 200, {"data": chunk, "nextCursor": nxt}

    # ------------------------------------------------------------- dispatch
    def handle(self, method, raw_path, key, body, headers):
        parsed = urlparse(raw_path)
        path, query = parsed.path, parse_qs(parsed.query)
        self.requests.append((method, path, key, query, body, headers))
        if path.startswith("/webhook/"):
            return self.webhook(path[len("/webhook/"):], method, body, headers)
        for (m, prefix), spec in list(self.fail.items()):
            if m == method and path.startswith(prefix) and spec[1] > 0:
                spec[1] -= 1
                return spec[0], {"message": "boom"}
        user = self.users.get(key)
        if user is None:
            return 401, {"message": "unauthorized"}
        p = path[len("/api/v1"):]
        parts = [x for x in p.split("/") if x]
        try:
            return self.route(method, parts, query, body, headers, user)
        except KeyError:
            return 404, {"message": "not found"}

    def route(self, method, parts, query, body, headers, user):
        if parts == ["discover"]:
            if not self.modern:
                return 404, {"message": "not found"}
            return 200, {"data": {"scopes": ["workflow:list", "credential:create", "user:list"], "resources": {}}}
        if parts[:1] == ["users"]:
            return (200, {"id": user["id"], "email": user["email"]}) if user["owner"] else (403, {"message": "Forbidden"})
        if parts == ["tags"]:
            if method == "GET":
                return self.page([{"id": i, "name": n} for i, n in self.tags.items()], query)
            if any(n.lower() == body["name"].lower() for n in self.tags.values()):
                return 409, {"message": "Tag already exists"}
            tid = self.tag(body["name"])
            return 201, {"id": tid, "name": body["name"]}
        if parts == ["workflows"]:
            if method == "GET":
                items = [self.view(w) for w in self.visible(user)]
                if "active" in query:
                    want = query["active"][0] == "true"
                    items = [w for w in items if w["active"] == want]
                return self.page(items, query)
            wf = {k: body[k] for k in ("name", "nodes", "connections", "settings")}
            wf["tags"] = []
            wid = self.add_workflow(user["id"], wf)
            return 200, self.view(self.workflows[wid])
        if parts[0] == "workflows":
            wf, err = self._wf(user, parts[1])
            if err:
                return err
            rest = parts[2:]
            if not rest and method == "GET":
                return 200, self.view(wf)
            if not rest and method == "PUT":
                return self.put(wf, query, body)
            if rest == ["tags"]:
                wf["tags"] = [{"id": t["id"], "name": self.tags[t["id"]]} for t in body]
                return 200, wf["tags"]
            if rest == ["activate"] or rest == ["publish"]:
                if not self.modern and rest == ["publish"]:
                    return 405, {"message": "POST method not allowed"}
                if not any("rigger" in n["type"] or n["type"].endswith("webhook") for n in wf["nodes"]
                           if n["type"] != "n8n-nodes-base.manualTrigger"):
                    return 400, {"message": "Workflow cannot be activated because it has no trigger node."}
                wf["activeVersionId"] = (body or {}).get("versionId") or wf["versionId"]
                return 200, {k: v for k, v in self.view(wf).items() if k != "tags"}
            if rest == ["deactivate"]:
                wf["activeVersionId"] = None
                return 200, {k: v for k, v in self.view(wf).items() if k != "tags"}
            if rest == ["archive"]:
                if not self.modern:
                    return 405, {"message": "POST method not allowed"}
                wf["isArchived"] = True
                return 200, self.view(wf)
            if rest == ["run"]:
                return self.run(wf, body, headers)
        if parts == ["executions"]:
            items = sorted(self.executions.values(), key=lambda e: -int(e["id"]))
            items = [e for e in items if self.workflows[e["workflowId"]]["owner"] == user["id"] or user["owner"]]
            if "workflowId" in query:
                items = [e for e in items if e["workflowId"] == query["workflowId"][0]]
            if "status" in query:
                items = [e for e in items if e["status"] == query["status"][0]]
            else:  # like n8n: running executions only when asked for
                items = [e for e in items if e["status"] != "running"]
            return self.page([self.exec_view(e, False) for e in items], query)
        if parts[0] == "executions":
            ex = self.executions.get(parts[1])
            if ex is None:
                return 404, {"message": "Not Found"}
            if parts[2:] == ["retry"]:
                return 200, self.exec_view(self._execute(self.workflows[ex["workflowId"]], "retry", ex["id"]), True)
            if parts[2:] == ["stop"]:
                if not self.modern:
                    return 404, {"message": "not found"}
                ex["status"] = "canceled"
                return 200, {"status": "canceled", "mode": ex["mode"], "startedAt": ex["startedAt"],
                             "stoppedAt": ex["stoppedAt"]}   # like n8n: no ids in the response
            return 200, self.exec_view(ex, query.get("includeData", ["false"])[0] == "true")
        return 404, {"message": "not found"}

    def put(self, wf, query, body):
        if "publishIfActive" in query and not self.modern:
            return 400, {"message": "Unknown query parameter 'publishIfActive'"}
        for ro in ("versionId", "tags", "id", "active"):
            if ro in body:
                return 400, {"message": f"request/body/{ro} is read-only"}
        if "settings" not in body:
            return 400, {"message": "request/body must have required property 'settings'"}
        for k in ("name", "nodes", "connections", "settings"):
            wf[k] = copy.deepcopy(body[k])
        draft = query.get("publishIfActive", ["true"])[0] == "false" and not self.ignore_draft
        self._new_version(wf, publish=bool(wf["activeVersionId"]) and not draft)
        return 200, self.view(wf)

    def run(self, wf, body, headers):
        if not self.modern:
            return 405, {"message": "POST method not allowed"}
        if set(body) != {"runData", "destinationNode"}:
            return 400, {"message": "bad body"}
        if any(n["type"].endswith("webhook") for n in wf["nodes"]):
            return 409, {"message": "The run data does not reach the destination node from a trigger, and the "
                                    "trigger needs an external event to start."}
        key = headers.get("Idempotency-Key")
        if key and key in self.idempotency:
            return 200, {"executionId": self.idempotency[key]}
        ex = self._execute(wf, "manual")
        if key:
            self.idempotency[key] = ex["id"]
        return 200, {"executionId": ex["id"]}

    def _execute(self, wf, mode, retry_of=None, nodes=None):
        self._exec_seq += 1
        nodes = nodes or wf["nodes"]
        run_data = {}
        for n in nodes:
            if n["type"].endswith(".set"):
                fields = {a["name"]: a["value"] for a in n["parameters"]["assignments"]["assignments"]}
                run_data[n["name"]] = [{"executionStatus": "success", "executionTime": 1,
                                        "data": {"main": [[{"json": fields}]]}}]
            else:
                run_data[n["name"]] = [{"executionStatus": "success", "executionTime": 0,
                                        "data": {"main": [[{"json": {}}]]}}]
        ex = {"id": str(self._exec_seq), "workflowId": wf["id"], "status": "success", "mode": mode,
              "finished": True, "startedAt": "2026-01-01T00:00:00Z", "stoppedAt": "2026-01-01T00:00:01Z",
              "retryOf": retry_of, "data": {"resultData": {"runData": run_data, "lastNodeExecuted": nodes[-1]["name"]}},
              "workflowData": {"nodes": copy.deepcopy(nodes)}}
        self.executions[ex["id"]] = ex
        return ex

    def exec_view(self, ex, data):
        out = {k: copy.deepcopy(v) for k, v in ex.items() if k not in ("data", "workflowData")}
        if data:
            out["data"] = copy.deepcopy(ex["data"])
            out["workflowData"] = copy.deepcopy(ex["workflowData"])
        return out

    def webhook(self, path, method, body, headers):
        self.hook_calls.append((path, headers, body))
        for wf in self.workflows.values():
            if not wf["activeVersionId"]:
                continue
            live = wf["versions"][wf["activeVersionId"]]
            for n in live["nodes"]:
                if n["type"].endswith("webhook") and n["parameters"]["path"] == path:
                    ex = self._execute(wf, "webhook", nodes=live["nodes"])
                    return 200, ex["data"]["resultData"]["runData"]["Set"][0]["data"]["main"][0][0]["json"]
        return 404, {"message": "The requested webhook is not registered."}


@pytest.fixture
def fake():
    state = FakeN8n()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _do(self, method):
            if state.redirect_to:
                self.send_response(302)
                self.send_header("Location", state.redirect_to)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                body = None
            status, payload = state.handle(method, self.path, self.headers.get("X-N8N-API-KEY"), body,
                                           dict(self.headers))
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._do("GET")

        def do_POST(self):
            self._do("POST")

        def do_PUT(self):
            self._do("PUT")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    state.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield state
    httpd.shutdown()


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    """Retries back off without waiting; capability detection starts fresh."""
    from hermes_n8n import client, ops

    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    monkeypatch.setattr(ops.time, "sleep", lambda s: None)
    ops._MODERN.clear()
    yield


class FakeHermes:
    """Stands in for Hermes: per-profile settings (config.yaml ``plugins.entries.n8n.settings``),
    per-profile secrets (``.env``), plugin data folders, and which profile is being served."""

    def __init__(self, root: Path):
        self.root = root
        self.settings = {}
        self.secrets = {}
        self.active = "default"

    @property
    def profile_name(self):
        return self.active

    def home(self, name):
        return self.root / ".hermes" if name == "default" else self.root / ".hermes" / "profiles" / name

    def get_config(self, key, default=None):
        return self.settings.get(self.active, {}).get(key, default)

    def set_config(self, key, value):
        self.settings.setdefault(self.active, {})[key] = value

    def get_secret(self, name):
        return self.secrets.get(self.active, {}).get(name)

    def data_dir(self):
        path = self.home(self.active) / "plugin-data" / "n8n"
        path.mkdir(parents=True, exist_ok=True)
        return path


def hermes() -> FakeHermes:
    """The FakeHermes bound to the plugin for the running test."""
    from hermes_n8n import account

    return account._CTX


def _profile(home: Path) -> str:
    return "default" if home.name == ".hermes" else home.name


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """A fresh FakeHermes bound to the plugin; no N8N_* or session variables around."""
    for key in list(os.environ):
        if key.startswith("N8N_") or key == "HERMES_HOME" or key.startswith("HERMES_SESSION_"):
            monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    (home / ".hermes").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    from hermes_n8n import account

    fake_hermes = FakeHermes(home)
    account.bind(fake_hermes)
    monkeypatch.setattr(account, "get_secret", lambda name: account._CTX.get_secret(name))
    monkeypatch.setattr(account, "data_dir", lambda: account._CTX.data_dir())
    yield home
    account.bind(None)


def settings_from(extra: str) -> dict:
    """``N8N_ALLOW_RUN=true`` style lines (the old .env names) as plugin settings."""
    out = {}
    for line in extra.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()[len("N8N_"):].lower()] = v.strip()
    return out


def make_profile(home: Path, url: str, key: str, extra: str = "") -> Path:
    """Configure the profile whose home is ``home`` (its name is the folder name)."""
    name = _profile(home)
    home.mkdir(parents=True, exist_ok=True)
    hermes().settings[name] = {"url": url, **settings_from(extra)}
    if key:
        hermes().secrets[name] = {"N8N_API_KEY": key}
    return home


def use(monkeypatch, home: Path):
    """Serve the profile whose home is ``home``."""
    hermes().active = _profile(home)
