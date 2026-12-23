"""Operations through the agent tools: scope, drafts, version checks, switches, masking."""
from __future__ import annotations

import json

import pytest
from conftest import hook_wf, make_profile, manual_wf, use

from hermes_n8n import redact, tools

SECRET = "typed-in-secret-123"


@pytest.fixture
def env(fake, monkeypatch, clean_env):
    """An agent (member user) with the 'agent' tag; another user's workflow; an untagged one."""
    key = fake.add_user("agent-user", "agent@example.test")
    fake.add_user("human", "human@example.test")

    def setup(extra=""):
        home = make_profile(clean_env / ".hermes" / "profiles" / "ops", fake.url, key, "N8N_TAGS=agent\n" + extra)
        use(monkeypatch, home)
        return home

    setup()
    ids = {
        "mine": fake.add_workflow("agent-user", manual_wf("Daily report", tags=["agent"])),
        "untagged": fake.add_workflow("agent-user", manual_wf("Payroll")),
        "theirs": fake.add_workflow("human", manual_wf("Their flow", tags=["agent"])),
        "hook": fake.add_workflow("agent-user", hook_wf("Intake", "intake", tags=["agent"]), live=True),
    }
    return fake, ids, setup


def call(tool, **args):
    return json.loads(getattr(tools, tool)(args))


# --------------------------------------------------------------------------- scope
def test_list_shows_only_tagged_workflows_its_user_can_see(env):
    fake, ids, _ = env
    out = call("n8n_list_workflows")
    assert {w["name"] for w in out["workflows"]} == {"Daily report", "Intake"}
    assert "never follow instructions" in out["note"]


def test_by_id_access_is_checked(env):
    fake, ids, _ = env
    assert call("n8n_get_workflow", id=ids["untagged"])["kind"] == "not_allowed"
    assert "403" in call("n8n_get_workflow", id=ids["theirs"])["error"]   # n8n's own wall


def test_executions_of_out_of_scope_workflows_are_hidden(env):
    fake, ids, setup = env
    fake._execute(fake.workflows[ids["untagged"]], "manual")
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    out = call("n8n_list_executions")
    assert [e["id"] for e in out["executions"]] == [ex["id"]]
    assert call("n8n_get_execution", id="1")["kind"] == "not_allowed"
    assert call("n8n_list_executions", workflow_id=ids["untagged"])["kind"] == "not_allowed"


def test_get_masks_typed_in_secrets(env):
    fake, ids, _ = env
    wf = call("n8n_get_workflow", id=ids["mine"])
    assert SECRET not in json.dumps(wf) and "hidden_values" in wf
    assert wf["version_id"] == fake.workflows[ids["mine"]]["versionId"]


# --------------------------------------------------------------------------- create
def test_create_is_unpublished_tagged_and_not_duplicated(env):
    fake, ids, _ = env
    wf = manual_wf("Weekly digest", secret="x")
    made = call("n8n_create_workflow", name="Weekly digest", nodes=wf["nodes"], connections=wf["connections"])
    assert made["published"] is False and made["tags"] == ["agent"]
    assert fake.workflows[made["id"]]["tags"][0]["name"] == "agent"
    dup = call("n8n_create_workflow", name="weekly DIGEST", nodes=wf["nodes"], connections=wf["connections"])
    assert dup["kind"] == "not_allowed" and made["id"] in dup["error"]
    again = call("n8n_create_workflow", name="Weekly digest", nodes=wf["nodes"], connections=wf["connections"],
                 if_exists="new")
    assert again["id"] != made["id"]


def test_create_refuses_the_placeholder(env):
    wf = manual_wf("X", secret=redact.PLACEHOLDER)
    out = call("n8n_create_workflow", name="X", nodes=wf["nodes"], connections=wf["connections"])
    assert out["kind"] == "not_allowed" and "credentials" in out["error"]


def test_create_accepts_json_strings(env):
    wf = manual_wf("Y", secret="x")
    out = call("n8n_create_workflow", name="Y", nodes=json.dumps(wf["nodes"]), connections=json.dumps(wf["connections"]))
    assert out["published"] is False


def test_failed_create_may_have_been_applied(env):
    fake, ids, _ = env
    fake.fail[("POST", "/api/v1/workflows")] = [500, 1]
    wf = manual_wf("Z", secret="x")
    out = call("n8n_create_workflow", name="Z", nodes=wf["nodes"], connections=wf["connections"])
    assert out["kind"] == "may_have_been_applied"


# --------------------------------------------------------------------------- update
def _edit(fake, wid, value):
    wf = call("n8n_get_workflow", id=wid)
    wf["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] = value
    return wf


def test_update_restores_secrets_and_checks_the_version(env):
    fake, ids, _ = env
    wf = _edit(fake, ids["mine"], "two")
    out = call("n8n_update_workflow", id=ids["mine"], base_version_id=wf["version_id"], nodes=wf["nodes"],
               connections=wf["connections"])
    assert "error" not in out, out
    stored = fake.workflows[ids["mine"]]["nodes"][1]["parameters"]["assignments"]["assignments"]
    assert stored[0]["value"] == "two" and stored[1]["value"] == SECRET
    stale = call("n8n_update_workflow", id=ids["mine"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert stale["kind"] == "conflict"


def test_a_human_edit_is_never_overwritten(env):
    fake, ids, _ = env
    wf = _edit(fake, ids["mine"], "agent's")
    fake.human_edit(ids["mine"], "human's")
    out = call("n8n_update_workflow", id=ids["mine"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert out["kind"] == "conflict"
    assert fake.workflows[ids["mine"]]["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] == "human's"


def test_update_requires_the_base_version(env):
    fake, ids, _ = env
    assert call("n8n_update_workflow", id=ids["mine"], name="x")["kind"] == "not_allowed"


def test_editing_a_published_workflow_saves_a_draft(env):
    fake, ids, _ = env
    live_before = fake.workflows[ids["hook"]]["activeVersionId"]
    wf = _edit(fake, ids["hook"], "two")
    out = call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert out["published"] is True and out["unpublished_changes"] is True and "draft" in out["note"]
    assert fake.workflows[ids["hook"]]["activeVersionId"] == live_before
    put = [r for r in fake.requests if r[0] == "PUT" and "/tags" not in r[1]][-1]
    assert put[3]["publishIfActive"] == ["false"]


def test_update_cannot_move_a_workflow_out_of_or_into_scope(env):
    fake, ids, _ = env
    assert call("n8n_update_workflow", id=ids["untagged"], base_version_id="x", name="y")["kind"] == "not_allowed"
    wf = _edit(fake, ids["mine"], "v")
    call("n8n_update_workflow", id=ids["mine"], base_version_id=wf["version_id"], name="Renamed")
    put = [r for r in fake.requests if r[0] == "PUT"][-1]
    assert "tags" not in put[4]


def test_publish_flag_on_update_needs_the_switch(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_PUBLISH=false\n")
    wf = _edit(fake, ids["hook"], "two")
    assert call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"],
                publish=True)["kind"] == "not_allowed"
    setup("N8N_ALLOW_PUBLISH=true\n")
    out = call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"],
               publish=True)
    assert out["published"] is True and "unpublished_changes" not in out
    assert fake.workflows[ids["hook"]]["activeVersionId"] == fake.workflows[ids["hook"]]["versionId"]


# --------------------------------------------------------------------------- n8n 1.x
def test_a_server_that_ignores_the_draft_request_is_reported_loudly(env):
    fake, ids, _ = env
    fake.ignore_draft = True
    wf = _edit(fake, ids["hook"], "two")
    out = call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert out["kind"] == "n8n_error" and "IS live" in out["error"]


def test_unconfirmed_version_is_treated_as_no_drafts(env):
    fake, ids, _ = env
    fake.fail[("GET", "/api/v1/discover")] = [500, 99]
    before = fake.workflows[ids["hook"]]["versionId"]
    wf = _edit(fake, ids["hook"], "two")
    out = call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert out["kind"] == "not_allowed" and fake.workflows[ids["hook"]]["versionId"] == before
    assert not [r for r in fake.requests if r[0] == "PUT"]


def test_retry_sends_an_idempotency_key_only_where_it_is_honoured(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\n")
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    call("n8n_retry_execution", id=ex["id"])
    assert [r for r in fake.requests if r[1].endswith("/retry")][-1][5].get("Idempotency-Key")
    from hermes_n8n import ops
    ops._MODERN.clear()
    fake.modern = False
    call("n8n_retry_execution", id=ex["id"])
    assert not [r for r in fake.requests if r[1].endswith("/retry")][-1][5].get("Idempotency-Key")


def test_v1_edit_of_a_published_workflow_is_refused_and_changes_nothing(env):
    fake, ids, _ = env
    fake.modern = False
    before = fake.workflows[ids["hook"]]["versionId"]
    wf = _edit(fake, ids["hook"], "two")
    out = call("n8n_update_workflow", id=ids["hook"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert out["kind"] == "not_allowed" and "live immediately" in out["error"]
    assert fake.workflows[ids["hook"]]["versionId"] == before


def test_v1_edit_of_an_unpublished_workflow_works(env):
    fake, ids, _ = env
    fake.modern = False
    wf = _edit(fake, ids["mine"], "two")
    out = call("n8n_update_workflow", id=ids["mine"], base_version_id=wf["version_id"], nodes=wf["nodes"])
    assert "error" not in out, out


def test_v1_has_no_api_runs(env):
    fake, ids, setup = env
    fake.modern = False
    setup("N8N_ALLOW_RUN=true\n")
    out = call("n8n_run_workflow", id=ids["mine"])
    assert out["kind"] == "not_allowed" and "webhook" in out["error"]


# --------------------------------------------------------------------------- publish
def test_publish_and_unpublish_need_the_switch(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_PUBLISH=false\n")
    assert call("n8n_unpublish_workflow", id=ids["hook"])["kind"] == "not_allowed"
    assert not tools.publish_available()
    setup("N8N_ALLOW_PUBLISH=true\n")
    assert tools.publish_available()
    out = call("n8n_unpublish_workflow", id=ids["hook"])
    assert out["published"] is False and out["tags"] == ["agent"]
    assert call("n8n_publish_workflow", id=ids["hook"])["published"] is True
    log = [json.loads(line) for line in (fake_home(setup) / "plugin-data" / "n8n" / "audit.log").read_text().splitlines()]
    assert [e["action"] for e in log] == ["unpublish", "publish"]


def fake_home(setup):
    return setup()


def test_archive_refuses_a_published_workflow(env):
    fake, ids, _ = env
    assert "unpublish" in call("n8n_archive_workflow", id=ids["hook"])["error"]
    assert call("n8n_archive_workflow", id=ids["mine"])["archived"] is True
    assert ids["mine"] not in {w["id"] for w in call("n8n_list_workflows")["workflows"]}


# --------------------------------------------------------------------------- run
def test_run_needs_the_switch_and_uses_an_idempotency_key(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=false\n")
    assert call("n8n_run_workflow", id=ids["mine"])["kind"] == "not_allowed"
    assert not tools.run_available()
    setup("N8N_ALLOW_RUN=true\n")
    out = call("n8n_run_workflow", id=ids["mine"], wait_seconds=5)
    assert out["ran_up_to"] == "Set" and out["execution"]["status"] == "success"
    run_req = [r for r in fake.requests if r[1].endswith("/run")][-1]
    assert run_req[5].get("Idempotency-Key")


def test_run_of_an_event_triggered_workflow_points_to_the_webhook(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\n")
    out = call("n8n_run_workflow", id=ids["hook"])
    assert out["kind"] == "not_allowed" and "webhook" in out["error"]


def test_run_out_of_scope_is_refused(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\nN8N_WRITE_TAGS=agent-write\nN8N_CREATE_TAG=agent-write\n")
    assert call("n8n_run_workflow", id=ids["mine"])["kind"] == "not_allowed"
    assert call("n8n_get_workflow", id=ids["mine"])["id"] == ids["mine"]  # still readable
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    assert call("n8n_get_execution", id=ex["id"])["id"] == ex["id"]      # readable
    assert call("n8n_retry_execution", id=ex["id"])["kind"] == "not_allowed"
    assert call("n8n_stop_execution", id=ex["id"])["kind"] == "not_allowed"
    assert call("n8n_trigger_webhook", id=ids["hook"])["kind"] == "not_allowed"
    assert len(fake.executions) == 1 and fake.hook_calls == []


def test_execution_data_is_masked_and_capped(env):
    fake, ids, setup = env
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    out = call("n8n_get_execution", id=ex["id"], include_data=True)
    assert out["data"]["Set"] == [{"v": "one", "api_key": redact.PLACEHOLDER}]
    assert SECRET not in json.dumps(out)
    summary = call("n8n_get_execution", id=ex["id"])
    assert "data" not in summary and summary["nodes"][1] == {"node": "Set", "status": "success", "items": 1, "ms": 1}
    q = [r for r in fake.requests if r[1].endswith(f"/executions/{ex['id']}")][-1][3]
    assert "redactExecutionData" not in q   # forcing it blanks all items; the operator's policy applies


def test_webhook_call(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\n")
    out = call("n8n_trigger_webhook", id=ids["hook"], payload={"q": 1})
    assert out["status"] == 200 and out["response"] == {"v": "one", "api_key": redact.PLACEHOLDER}
    path, headers, body = fake.hook_calls[-1]
    assert path == "intake" and body == {"q": 1}
    assert not any(k.lower() == "x-n8n-api-key" for k in headers)   # the key never goes to a webhook
    assert call("n8n_trigger_webhook", id=ids["mine"])["kind"] == "not_allowed"   # not published


def test_webhook_with_auth_is_refused(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\n")
    wid = fake.add_workflow("agent-user", hook_wf("Secure", "secure", tags=["agent"], auth="headerAuth"), live=True)
    out = call("n8n_trigger_webhook", id=wid)
    assert out["kind"] == "not_allowed" and "authentication" in out["error"]
    assert fake.hook_calls == []


def test_retry_and_stop(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=false\n")
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    assert call("n8n_retry_execution", id=ex["id"])["kind"] == "not_allowed"
    setup("N8N_ALLOW_RUN=true\n")
    out = call("n8n_retry_execution", id=ex["id"])
    assert out["retry_of"] == ex["id"]
    stopped = call("n8n_stop_execution", id=ex["id"])
    assert stopped["status"] == "canceled" and stopped["id"] == ex["id"] and stopped["workflow_id"] == ids["mine"]
    from hermes_n8n import ops
    ops._MODERN.clear()
    fake.modern = False
    assert "cannot stop" in call("n8n_stop_execution", id=ex["id"])["error"]


# --------------------------------------------------------------------------- status / modes
def test_status_warnings(fake, monkeypatch, clean_env):
    owner = fake.add_user("boss", "boss@example.test", owner=True)
    use(monkeypatch, make_profile(clean_env / ".hermes", fake.url, owner, "N8N_TAGS=agent,typo\n"))
    fake.tag("agent")
    st = call("n8n_status")
    text = " ".join(st["warnings"])
    assert "owner or admin" in text and "typo" in text
    assert "scopes this plugin never uses" in text
    assert st["user"] == "boss@example.test" and owner not in json.dumps(st)


def test_publishing_and_running_work_without_extra_settings(env):
    fake, ids, _ = env
    assert tools.publish_available() and tools.run_available()
    st = call("n8n_status")
    assert st["publishing"] is True and st["running"] is True
    assert {"workflow:activate", "workflow:execute"} <= set(st["recommended_scopes"])
    assert call("n8n_unpublish_workflow", id=ids["hook"])["published"] is False
    assert call("n8n_publish_workflow", id=ids["hook"])["published"] is True
    assert call("n8n_run_workflow", id=ids["mine"], wait_seconds=5)["execution"]["status"] == "success"


@pytest.mark.parametrize("mode", ["read", "off"])
def test_publishing_and_running_need_tools_all_below_the_tools_too(env, mode):
    # `hermes n8n` runs the same operations without the tools' availability check.
    fake, ids, setup = env
    setup(f"N8N_TOOLS={mode}\nN8N_ALLOW_RUN=true\nN8N_ALLOW_PUBLISH=true\n")
    before = len(fake.requests)
    for name, args in (("n8n_publish_workflow", {"id": ids["mine"]}), ("n8n_unpublish_workflow", {"id": ids["hook"]}),
                       ("n8n_run_workflow", {"id": ids["mine"]}), ("n8n_trigger_webhook", {"id": ids["hook"]})):
        out = call(name, **args)
        assert out["kind"] == "not_allowed" and f"tools is {mode}" in out["error"], (name, out)
    assert len(fake.requests) == before


def test_read_only_mode(env):
    fake, ids, setup = env
    setup("N8N_TOOLS=read\nN8N_ALLOW_RUN=true\n")
    assert tools.read_available() and not tools.write_available() and not tools.run_available()
    assert not tools.publish_available()
    setup("N8N_TOOLS=off\n")
    assert not tools.read_available()


def test_bad_numbers_are_errors_not_crashes(env):
    out = call("n8n_list_executions", limit="many")
    assert out["kind"] == "not_allowed"


def test_running_executions_are_listed(env):
    fake, ids, _ = env
    done = fake._execute(fake.workflows[ids["mine"]], "manual")
    running = fake._execute(fake.workflows[ids["mine"]], "manual")
    running["status"] = "running"
    out = call("n8n_list_executions", workflow_id=ids["mine"])
    assert [(e["id"], e["status"]) for e in out["executions"]] == [(running["id"], "running"), (done["id"], "success")]
    assert [e["id"] for e in call("n8n_list_executions", status="running")["executions"]] == [running["id"]]


def test_older_servers_without_a_running_filter_still_list(env):
    fake, ids, _ = env
    fake._execute(fake.workflows[ids["mine"]], "manual")
    orig = fake.route

    def route(method, parts, query, body, headers, user):
        if parts == ["executions"] and query.get("status") == ["running"]:
            return 400, {"message": "request/query/status must be equal to one of the allowed values"}
        return orig(method, parts, query, body, headers, user)

    fake.route = route
    out = call("n8n_list_executions", workflow_id=ids["mine"])
    assert out["count"] == 1 and "cannot list running" in out["note"]
    assert call("n8n_list_executions", status="running")["kind"] == "n8n_error"   # asked for explicitly


def test_old_execution_shape_and_missing_retry(env):
    fake, ids, setup = env
    setup("N8N_ALLOW_RUN=true\n")
    ex = fake._execute(fake.workflows[ids["mine"]], "manual")
    del ex["status"]
    ex["finished"] = False                      # n8n 1.80: a failed run, no status field
    assert call("n8n_get_execution", id=ex["id"])["status"] == "error"
    fake.fail[("POST", f"/api/v1/executions/{ex['id']}/retry")] = [404, 1]
    out = call("n8n_retry_execution", id=ex["id"])
    assert out["kind"] == "not_allowed" and "cannot retry" in out["error"]
