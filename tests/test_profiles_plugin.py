"""Profiles, registration, the manifest and `hermes n8n`.

Each profile's settings and key come from Hermes (FakeHermes here): through the
tools AND through the `hermes n8n` commands, which run inside Hermes too."""
from __future__ import annotations

import json
from pathlib import Path

import conftest
import pytest
import yaml
from conftest import make_profile, manual_wf, use

import hermes_n8n
from hermes_n8n import account, cli, tools

ROOT = Path(__file__).resolve().parent.parent


def setup_two(fake, clean_env):
    ka = fake.add_user("alpha", "alpha@example.test")
    kb = fake.add_user("beta", "beta@example.test")
    fake.add_workflow("alpha", manual_wf("Alpha flow", tags=["agent"]))
    fake.add_workflow("beta", manual_wf("Beta flow", tags=["agent"]))
    root = clean_env / ".hermes" / "profiles"
    return {"alpha": (make_profile(root / "alpha", fake.url, ka), ka),
            "beta": (make_profile(root / "beta", fake.url, kb), kb),
            "gamma": (root / "gamma", None)}


def keys_used(fake):
    return {r[2] for r in fake.requests}


def test_tools_use_each_profiles_own_account(fake, monkeypatch, clean_env):
    homes = setup_two(fake, clean_env)
    admin = fake.add_user("boss", "boss@example.test", owner=True)
    monkeypatch.setenv("N8N_URL", fake.url)  # process environment: never read by the plugin
    monkeypatch.setenv("N8N_API_KEY", admin)
    for name in ("alpha", "beta"):
        home, key = homes[name]
        fake.requests.clear()
        use(monkeypatch, home)
        out = json.loads(tools.n8n_list_workflows({}))
        assert [w["name"] for w in out["workflows"]] == [f"{name.capitalize()} flow"]
        assert keys_used(fake) == {key}

    use(monkeypatch, homes["gamma"][0])
    fake.requests.clear()
    out = json.loads(tools.n8n_list_workflows({}))
    assert out["kind"] == "not_configured" and "'gamma'" in out["error"] and fake.requests == []
    assert not tools.read_available() and not tools.status_available()


def test_a_profile_with_a_url_but_no_key(fake, monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes" / "profiles" / "half", fake.url, "")
    use(monkeypatch, home)
    assert tools.status_available() and not tools.read_available()
    out = json.loads(tools.n8n_status({}))
    assert out["kind"] == "not_configured" and "N8N_API_KEY" in out["error"] and "'half'" in out["error"]


def test_settings_come_typed_or_as_strings(fake, monkeypatch, clean_env):
    key = fake.add_user("u", "u@example.test")
    home = make_profile(clean_env / ".hermes" / "profiles" / "t", fake.url, key)
    use(monkeypatch, home)
    conftest.hermes().settings["t"].update(allow_run=True, allow_publish=False, tags=["agent", "reports"], max_chars=50000)
    acct = account.require()
    assert acct.allow_run and not acct.allow_publish and acct.read_tags == ["agent", "reports"] and acct.max_chars == 50000
    conftest.hermes().settings["t"].update(allow_run="false", allow_publish="true", tags="agent")
    acct = account.require()
    assert not acct.allow_run and acct.read_tags == ["agent"] and acct.allow_publish


def run_cli(capsys, *args):
    rc = cli.run(list(args))
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_uses_the_profile_it_runs_under(fake, monkeypatch, clean_env, capsys):
    homes = setup_two(fake, clean_env)
    for name in ("alpha", "beta"):
        home, key = homes[name]
        use(monkeypatch, home)
        fake.requests.clear()
        rc, out, err = run_cli(capsys, "workflows")
        assert rc == 0, err
        assert [w["name"] for w in json.loads(out)] == [f"{name.capitalize()} flow"]
        assert keys_used(fake) == {key} and key not in out + err
    use(monkeypatch, homes["gamma"][0])
    fake.requests.clear()
    rc, out, err = run_cli(capsys, "workflows")
    assert rc == 5 and "not configured" in err and fake.requests == []


def test_cli_round_trip(fake, monkeypatch, clean_env, tmp_path, capsys):
    homes = setup_two(fake, clean_env)
    home, _ = homes["alpha"]
    use(monkeypatch, home)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    src = tmp_path / "new.json"
    src.write_text(json.dumps(manual_wf("CLI flow", secret="x")))
    rc, out, err = run_cli(capsys, "create", "--file", str(src))
    assert rc == 0, err
    wid = json.loads(out)["id"]
    assert run_cli(capsys, "create", "--file", str(src))[0] == 4  # duplicate

    wf_file = tmp_path / "wf.json"
    rc, out, _ = run_cli(capsys, "get", wid, "--out", str(wf_file))
    assert rc == 0 and "nodes" not in json.loads(out)
    wf = json.loads(wf_file.read_text())
    wf["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] = "edited"
    wf_file.write_text(json.dumps(wf))
    assert run_cli(capsys, "update", wid, "--file", str(wf_file))[0] == 0
    assert run_cli(capsys, "update", wid, "--file", str(wf_file))[0] == 3   # same file, old version_id
    settings = conftest.hermes().settings["alpha"]
    settings["allow_run"] = False
    assert run_cli(capsys, "run", wid)[0] == 4                               # running is off
    del settings["allow_run"]
    settings["tools"] = "read"
    assert run_cli(capsys, "run", wid)[0] == 4                               # read only: also in the shell
    del settings["tools"]
    assert run_cli(capsys, "run", wid)[0] == 0                               # on by default
    empty = tmp_path / "empty.json"
    empty.write_text("")
    assert run_cli(capsys, "update", wid, "--file", str(empty))[0] == 4     # not JSON: refused
    assert fake.workflows[wid]["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] == "edited"
    log = [json.loads(line) for line in (home / "plugin-data" / "n8n" / "audit.log").read_text().splitlines()]
    assert log and all(e["via"] == "cli" and e["by"] == {"profile": "alpha", "platform": "slack"} for e in log)


def test_cli_exits_with_its_code(fake, monkeypatch, clean_env):
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "none")
    with pytest.raises(SystemExit) as info:
        cli.handle(cli.build_parser().parse_args(["workflows"]))
    assert info.value.code == 5


class Ctx(conftest.FakeHermes):
    def __init__(self, root):
        super().__init__(root)
        self.tools, self.skills, self.cli = {}, {}, {}

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw

    def register_skill(self, name, path, description=""):
        self.skills[name] = Path(path)

    def register_cli_command(self, **kw):
        self.cli[kw["name"]] = kw


def test_register_and_manifest(tmp_path):
    ctx = Ctx(tmp_path)
    hermes_n8n.register(ctx)
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "n8n" and manifest["kind"] == "standalone"
    assert manifest["manifest_version"] == 2 and manifest["requires_hermes"].startswith(">=")
    assert sorted(manifest["provides_tools"]) == sorted(ctx.tools)
    assert manifest["config_schema"] == account.SETTINGS
    assert all(kw["toolset"] == "n8n" and kw["schema"]["name"] == n for n, kw in ctx.tools.items())
    assert ctx.skills["n8n"].is_file() and "n8n" in ctx.cli
    assert (ROOT / "subagent-skills" / "n8n" / "SKILL.md").read_text().startswith("---\nname: n8n-workflows\n")
    assert account._CTX is ctx
    parser = __import__("argparse").ArgumentParser()
    ctx.cli["n8n"]["setup_fn"](parser)
    assert parser.parse_args(["get", "12", "--out", "x.json"]).n8n_command == "get"


def test_handlers_record_the_session(fake, monkeypatch, clean_env):
    fake_hermes = conftest.hermes()
    ctx = Ctx(clean_env)
    hermes_n8n.register(ctx)
    account.bind(fake_hermes)
    key = fake.add_user("u", "u@example.test")
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "ops", fake.url, key))
    handler = ctx.tools["n8n_create_workflow"]["handler"]
    out = json.loads(handler({"name": "S", "nodes": manual_wf("S")["nodes"], "connections": {}},
                             task_id="t", session_id="sess-42"))
    assert out.get("id"), out
    entry = json.loads((clean_env / ".hermes" / "profiles" / "ops" / "plugin-data" / "n8n" / "audit.log")
                       .read_text().splitlines()[-1])
    assert entry["by"] == {"profile": "ops", "session": "sess-42"}


def test_setup_saves_settings_and_the_key(fake, monkeypatch, clean_env, capsys):
    key = fake.add_user("u", "u@example.test")
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "new")
    answers = iter([fake.url, "agent"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": key)
    saved = {}

    def save(name, value):
        saved[name] = value
        conftest.hermes().secrets.setdefault("new", {})[name] = value
        return True

    monkeypatch.setattr(cli, "_save_secret", save)
    fake.tag("agent")
    assert cli.cmd_setup() == 0
    assert conftest.hermes().settings["new"] == {"url": fake.url, "tags": "agent"}
    assert saved == {"N8N_API_KEY": key}
    out = capsys.readouterr().out
    assert key not in out and "allow_publish" in out


def test_install_subagent_skill(tmp_path):
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 0
    assert (tmp_path / "skills" / "n8n-workflows" / "SKILL.md").is_file()
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 0  # ours: replaced


def test_install_subagent_skill_leaves_a_foreign_skill_alone(tmp_path):
    other = tmp_path / "skills" / "n8n-workflows"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: n8n-workflows\n---\nsomeone else's\n")
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 1
    assert "someone else's" in (other / "SKILL.md").read_text()
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"], force=True) == 0
    assert "source: hermes-n8n" in (other / "SKILL.md").read_text()
