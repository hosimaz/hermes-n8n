"""Two profiles, two accounts: through the tools AND through n8n-cli as a terminal
child would run it. Plus registration, the manifest and the install commands."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml
from conftest import api_key, make_profile, manual_wf, use

from hermes_n8n import plugin, tools

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "bin" / "n8n-cli"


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


def test_tools_use_each_profiles_own_key(fake, monkeypatch, clean_env):
    homes = setup_two(fake, clean_env)
    admin = fake.add_user("boss", "boss@example.test", owner=True)
    monkeypatch.setenv("N8N_URL", fake.url)   # the gateway's ambient account
    monkeypatch.setenv("N8N_API_KEY", admin)
    for name in ("alpha", "beta"):
        home, key = homes[name]
        fake.requests.clear()
        use(monkeypatch, home)
        out = json.loads(tools.n8n_list_workflows({}))
        assert [w["name"] for w in out["workflows"]] == [f"{name.capitalize()} flow"]
        assert keys_used(fake) == {key}

    gamma, _ = homes["gamma"]
    gamma.mkdir(parents=True)
    use(monkeypatch, gamma)
    fake.requests.clear()
    out = json.loads(tools.n8n_list_workflows({}))
    assert out["kind"] == "not_configured" and fake.requests == []
    assert not tools.read_available()


def run_cli(home, *args):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parents[2]), "HERMES_HOME": str(home),
           "N8N_URL": "http://127.0.0.1:1", "N8N_API_KEY": api_key("ambient")}
    return subprocess.run([sys.executable, str(CLI), *args], env=env, capture_output=True, text=True, timeout=60)


def test_cli_uses_the_profile_of_hermes_home(fake, clean_env):
    homes = setup_two(fake, clean_env)
    for name in ("alpha", "beta"):
        home, key = homes[name]
        fake.requests.clear()
        out = run_cli(home, "workflows")
        assert out.returncode == 0, out.stderr
        assert [w["name"] for w in json.loads(out.stdout)] == [f"{name.capitalize()} flow"]
        assert keys_used(fake) == {key} and key not in out.stdout + out.stderr

    gamma, _ = homes["gamma"]
    gamma.mkdir(parents=True)
    fake.requests.clear()
    out = run_cli(gamma, "workflows")
    assert out.returncode == 5 and "not configured" in out.stderr and fake.requests == []


def test_cli_round_trip(fake, clean_env, tmp_path):
    homes = setup_two(fake, clean_env)
    home, _ = homes["alpha"]
    src = tmp_path / "new.json"
    src.write_text(json.dumps(manual_wf("CLI flow", secret="x")))
    made = run_cli(home, "create", "--file", str(src))
    assert made.returncode == 0, made.stderr
    wid = json.loads(made.stdout)["id"]
    assert run_cli(home, "create", "--file", str(src)).returncode == 4      # duplicate

    wf_file = tmp_path / "wf.json"
    got = run_cli(home, "get", wid, "--out", str(wf_file))
    assert got.returncode == 0 and "nodes" not in json.loads(got.stdout)
    wf = json.loads(wf_file.read_text())
    wf["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] = "edited"
    wf_file.write_text(json.dumps(wf))
    assert run_cli(home, "update", wid, "--file", str(wf_file)).returncode == 0
    stale = run_cli(home, "update", wid, "--file", str(wf_file))           # same file, old version_id
    assert stale.returncode == 3
    assert run_cli(home, "run", wid).returncode == 4                         # running is off
    empty = tmp_path / "empty.json"
    empty.write_text("")
    assert run_cli(home, "update", wid, "--file", str(empty)).returncode == 4  # not JSON: refused, nothing saved
    assert fake.workflows[wid]["nodes"][1]["parameters"]["assignments"]["assignments"][0]["value"] == "edited"
    log = (home / "n8n" / "audit.log").read_text().splitlines()
    assert log and all(json.loads(line)["via"] == "cli" for line in log)


def test_register_and_manifest():
    class Ctx:
        def __init__(self):
            self.tools, self.skills, self.cli = {}, {}, {}

        def register_tool(self, **kw):
            self.tools[kw["name"]] = kw

        def register_skill(self, name, path, description=""):
            self.skills[name] = Path(path)

        def register_cli_command(self, **kw):
            self.cli[kw["name"]] = kw

    ctx = Ctx()
    plugin.register(ctx)
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "n8n" and manifest["kind"] == "standalone"
    assert sorted(manifest["provides_tools"]) == sorted(ctx.tools)
    assert all(kw["toolset"] == "n8n" and kw["schema"]["name"] == n for n, kw in ctx.tools.items())
    assert ctx.skills["n8n"].is_file() and "n8n" in ctx.cli
    from hermes_n8n import account

    assert {e["name"] for e in manifest["optional_env"]} == set(account.KEYS)
    assert (ROOT / "subagent-skills" / "n8n" / "SKILL.md").read_text().startswith("---\nname: n8n-workflows\n")

    class Bare:
        pass

    plugin.register(Bare())  # an older Hermes without these hooks must not break


def test_install_cli_and_subagent_skill(tmp_path):
    assert plugin.cmd_install_cli(tmp_path / "bin") == 0
    assert (tmp_path / "bin" / "n8n-cli").resolve() == CLI.resolve()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 0
    assert (tmp_path / "skills" / "n8n-workflows" / "SKILL.md").is_file()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 0  # ours: replaced


def test_install_subagent_skill_leaves_a_foreign_skill_alone(tmp_path):
    other = tmp_path / "skills" / "n8n-workflows"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: n8n-workflows\n---\nsomeone else's\n")
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 1
    assert "someone else's" in (other / "SKILL.md").read_text()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"], force=True) == 0
    assert "source: hermes-n8n" in (other / "SKILL.md").read_text()
