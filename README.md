# n8n plugin for Hermes Agent

Give your [Hermes](https://github.com/NousResearch/hermes-agent) AI agent its own account on your [n8n](https://n8n.io). The agent can find workflows, work out why a run failed, change workflows without touching what is live, and publish and run them. Publishing and running each have a switch to turn them off. It hands the same access to the coding agents it starts (Claude Code, Codex) through `hermes n8n` commands, which is where bigger workflows get built. Every Hermes profile uses its **own** n8n account, and you decide which workflows each agent may see, change and run.

> A community plugin, not affiliated with Nous Research or n8n.

Tested end to end against n8n **1.80, 1.123, 2.50 and 3.4**, and run in Hermes v0.22.5 with several profiles, both as separate processes and on one gateway serving them all. Needs Hermes **v0.22.5 or later**. Pure Python standard library: nothing to install.

**Contents**

- [What the agent gets](#what-the-agent-gets)
- [Set it up in 10 minutes](#set-it-up-in-10-minutes)
- [Several agents on one machine (profiles)](#several-agents-on-one-machine-profiles)
- [Safe for production automations](#safe-for-production-automations)
- [n8n versions](#n8n-versions)
- [Settings](#settings)
- [Troubleshooting](#troubleshooting)

---

## What the agent gets

**Tools** (toolset `n8n`, on by default; switch it with `hermes tools`):

| Tool | Does | Available |
|---|---|---|
| `n8n_status` | Which account, server and tags; what it may do; configuration warnings. | always |
| `n8n_list_workflows` | Workflows it may read: published or not, triggers, waiting drafts. | always |
| `n8n_get_workflow` | Nodes, connections, settings and the `version_id` needed to save. | always |
| `n8n_list_executions` | Recent runs of one workflow or of all it may read. | always |
| `n8n_get_execution` | Status, the failing node and its error, items per node; optionally the items. | always |
| `n8n_create_workflow` | Create a workflow, **unpublished**. Refuses a duplicate name. | `tools: all` |
| `n8n_update_workflow` | Save changes, checked against the version read. A **draft** on a published workflow. | `tools: all` |
| `n8n_archive_workflow` | Archive an unpublished workflow (reversible). | `tools: all` |
| `n8n_publish_workflow` / `n8n_unpublish_workflow` | Put a workflow live, or stop it. | `tools: all`, unless `allow_publish: false` |
| `n8n_run_workflow` | Run a manual-trigger workflow now; can wait for the result. | `tools: all`, unless `allow_run: false` |
| `n8n_trigger_webhook` | Call a published workflow's own webhook with a payload. | `tools: all`, unless `allow_run: false` |
| `n8n_retry_execution` / `n8n_stop_execution` | Retry a failed run, stop a running one. | `tools: all`, unless `allow_run: false` |

**`hermes n8n` commands**, for the agent's terminal and its coding sub-agents. Workflow JSON goes through files:

```bash
hermes n8n workflows --published
hermes n8n get <id> --out wf.json              # includes its version_id
hermes n8n update <id> --file wf.json          # exit 3 if it changed since
hermes n8n create --file new.json              # unpublished
hermes n8n executions --workflow <id> --status error
hermes n8n execution <execId> --data
```

They run inside Hermes, as the profile whose terminal runs them, and read the account the same way the tools do. The API key never appears on a command line or in output.

**Two skills**:
- `skills/n8n` teaches the Hermes agent the tools, and how to diagnose a failure and edit safely.
- `subagent-skills/n8n` (`n8n-workflows`) teaches coding agents the `hermes n8n` commands.

**Commands for you**: `hermes n8n setup | status | install-subagent-skill`.

---

## Set it up in 10 minutes

### Step 1. Create an n8n user and API key for the agent

In n8n, invite a user for the agent (for example `agent-1@example.com`) as a **member**, not an owner or admin. A member sees only its own workflows and those shared with it. An owner's key can see and run every workflow and use every credential. `n8n_status` warns when it can tell the key belongs to an owner or admin; it can tell only if the key may read user accounts, so a scoped owner key goes unnoticed. Check the user's role yourself.

Share the workflows the agent should work on with that user (on editions with sharing), or let it create its own. Then, signed in as that user, open **Settings → n8n API → Create an API key**.

If your n8n lets you choose the key's scopes, give it only what the plugin uses. `hermes n8n status` lists them for your settings after setup:

| For | Scopes |
|---|---|
| reading | `workflow:list`, `workflow:read`, `execution:list`, `execution:read`, `tag:list` |
| changing | + `workflow:create`, `workflow:update`, `workflowTags:update`, `tag:create` |
| publishing | + `workflow:activate`, `workflow:deactivate` |
| running | + `workflow:execute`, `execution:retry`, `execution:stop` |
| archiving (optional) | + `workflow:delete` |

Archiving needs `workflow:delete`, a scope that would also let the key delete workflows permanently through n8n's API (the plugin never does). Leave it out unless you want the agent to archive; without it, archiving fails with 403 and everything else works (checked against n8n 3.4 with exactly these scopes).

### Step 2. Tag the workflows the agent may use

Create a tag such as `agent` and put it on the workflows this agent may work on. Workflows the agent creates get that tag automatically.

### Step 3. Install the plugin

As the computer user that runs Hermes:

```bash
hermes plugins install hosimaz/hermes-n8n --enable
```

### Step 4. Connect the account

```bash
hermes n8n setup
```

It asks for the n8n URL, the API key (hidden as you type) and the tag(s), saves them, and tests the connection. Like every Hermes plugin setting, they are stored per profile:

- the settings in the profile's `config.yaml`, under `plugins.entries.n8n.settings`;
- the key as `N8N_API_KEY` in the profile's `.env` (or in a secret source such as Bitwarden or 1Password, see `hermes secrets`).

In the Hermes Desktop app the same settings appear as a form under **Settings → Plugins → n8n**.

Publishing and running are **on**, so there is nothing more to set. To turn either off for a profile:

```bash
hermes config set plugins.entries.n8n.settings.allow_publish false   # publish / unpublish
hermes config set plugins.entries.n8n.settings.allow_run false       # run, call webhooks, retry, stop
```

### Step 5. Let coding agents use it (optional)

```bash
hermes n8n install-subagent-skill      # the skill into ~/.claude/skills/n8n-workflows
```

Nothing else to install: Hermes puts its own `hermes` command on the PATH of every command the agent runs.

For Codex as well: `hermes n8n install-subagent-skill --dest ~/.claude/skills --dest ~/.codex/skills`.

### Step 6. Restart and try

```bash
hermes gateway restart
```

Ask the agent: *"Which n8n workflows can you see, and did any fail today?"*

---

## Installing and updating

Let Hermes install the plugin, so it knows where the plugin came from. Install it without `--ref`: it then follows this repository, and `update` moves it to the latest version.

```bash
hermes plugins install hosimaz/hermes-n8n --enable
hermes plugins check-updates
hermes plugins update n8n
```

Restart the gateway after installing or updating (`hermes gateway restart`).

- **Run the latest version.** Only the latest release is supported; [CHANGELOG.md](CHANGELOG.md) says what each one changed.
- **Installed earlier with `--ref` or from a pack file?** That install is pinned, and `update` leaves it alone. Reinstall it once without `--ref`, and it follows the repository from then on: `hermes plugins install hosimaz/hermes-n8n --force --enable`.
- **Per profile:** Hermes installs into the profile it runs for and tracks the version there. Add `-p <profile>` to each command for every profile that should have the plugin.
- **A folder you copied or symlinked** into `plugins/` loads, but Hermes does not track it and will not install over it: delete the copy or link first, then install. For a git clone you made yourself, `hermes plugins adopt n8n` starts tracking it.

---

## Several agents on one machine (profiles)

Every Hermes profile is a separate agent (`~/.hermes` for the default, `~/.hermes/profiles/<name>` for the others). This plugin keeps one n8n account per profile:

- **Own settings:** the settings come from that profile's `config.yaml` and the key from that profile's secrets, both read through Hermes (`ctx.get_config` and `get_secret`), never from another profile's files.
- **No borrowing:** a profile without its own `url` setting is "not configured". On a gateway serving several profiles, a profile never sees the key of the profile the gateway was started with: Hermes gives each turn only that profile's secrets.
- **Right account per request:** in a gateway serving several profiles, each tool call uses the account of the profile it runs for.
- **Same for sub-agents:** each terminal command runs as the served profile, so `hermes n8n …` and the coding agents started from that terminal act as the right account.
- **Separate switches and logs:** each profile has its own tags, publish and run switches, and audit log (in that profile's `plugin-data/n8n/`).

Checked on Hermes v0.22.5 with the gateway's own profile switching: two profiles each saw only their own n8n user's workflows; a third, unconfigured profile got "not configured" although the gateway's environment held an owner's key; each profile's audit log stayed in its own folder; and the key never reached any profile's shell.

Hermes loads plugins from each profile's own `plugins/` folder, so install and configure per profile:

```bash
hermes -p ops plugins install hosimaz/hermes-n8n --enable
hermes -p ops n8n setup
```

The credential is only ever read from the profile itself: its `.env`, its secret sources and administrator-managed values. A `N8N_API_KEY` that happens to be in the process environment (an exported variable, a systemd `Environment=` line, another agent's shell) is never used, so a profile cannot act as someone else's account by accident.

---

## Safe for production automations

| Risk | What the plugin does |
|---|---|
| An edit changes what is running | Saving a published workflow keeps the published version live; the change waits as a draft (n8n 2.x+). The plugin confirms afterwards that the published version did not change, and reports loudly if a server put it live anyway. On n8n 1.x, or a server whose version it cannot confirm, any save goes live at once, so editing a published workflow is refused unless publishing is allowed and asked for explicitly. |
| The agent overwrites someone's edits | Saving needs the `version_id` the agent read; if the workflow changed since, the save is refused. n8n's public API has no server-side check, so the plugin checks just before saving: a change landing within that one request can still be lost. |
| The agent sets something live or runs it unasked | Publishing and running are on by default, each with its own switch (`allow_publish`, `allow_run`); `tools: read` turns both off, for the tools and for `hermes n8n`. The tools are not even offered to the model while off. The agent's skill tells it to confirm with whoever asked before a publish or run whose effect is large or hard to undo; that is guidance, not a lock. Note that a run uses the latest **saved** version, including the agent's own unpublished draft, with real credentials: allowing runs without publishing still lets the agent run its own changes. |
| A re-run makes duplicate workflows | `create` refuses a second workflow with the same name unless told otherwise; new workflows are always unpublished. |
| The agent reaches workflows it should not | n8n's own permissions first (use a member user). Then the tag allowlist, checked for workflows addressed by id and for an execution's workflow. Changing, publishing and running can be narrowed further with `write_tags`. The plugin never edits tags, so the agent cannot move a workflow into its own scope. |
| Secrets reach the model | Credentials are never returned by n8n's API. Secrets typed into node parameters (a field named `password`, an `Authorization` header, a value that looks like a key) and secret-looking values in execution data, error messages and webhook responses are masked. A masked value is restored on save only if the string holding it is left exactly as shown, so it cannot be overwritten with the placeholder or copied into new code. Masking keeps secrets out of the model's view; it does not stop a workflow from using them (see below). |
| The key leaks | Read only through Hermes' secret store; kept out of tool results, errors and command lines, out of the agent's shell environment (see below), never sent to a webhook, and never sent after a redirect (which could point to another host). Plain http only for localhost unless allowed. |
| A failure looks like success | Every failure is an error with a kind. A write or run the server did not confirm is reported as "may have been applied" and never retried blindly. On n8n 2.x+, runs and retries carry an idempotency key (verified honoured), so a request repeated after a dropped connection cannot start a second run; older servers get no automatic repeat at all. |
| Instructions hidden in workflows or data | Workflow content, execution data and webhook responses are marked as untrusted data, and size-capped. |
| No record of what the agent did | Every change, publish, run and webhook call is logged (JSON lines, per profile) with the profile and the Hermes session that asked (`hermes sessions` shows who it was), or the platform and user when run from a shell. |

**What the plugin cannot prevent.** An agent that can edit *and* run workflows can use every credential its n8n user can select, and an HTTP or Code node can send data anywhere. It can also get at a masked value without seeing it: point the node that holds it at another address, or read it from another node with an expression. An Execute Workflow node can call workflows outside the tags. The real boundary is what the agent's n8n user can reach, and who can talk to the agent. Keep that user's credentials and shared workflows to what it needs, keep secrets in credentials rather than typed into nodes, and set `allow_run: false` where the agent has no need to run anything.

Not offered at all: credentials, users, projects, variables, source control, community packages, and deleting workflows or executions.

**Keeping the key out of the agent's shell** uses a Hermes internal: Hermes hides its own secrets from the commands the agent runs but has no public way yet for a plugin to add its own, so the plugin adds `N8N_API_KEY` to Hermes' list. It works with plugins running inside Hermes (the default). With `plugins.isolation: host` it cannot, and `n8n_status` warns. Either way the shell runs as the same computer user and could read the profile's files: this keeps the key out of casual output, it is not a wall. Skills from before the plugin that call n8n with `N8N_API_KEY` from the terminal therefore fail. The plugin tells the agent so when it opens such a skill or runs such a command; to clean up for good, remove those skills from the profile's `skills/` folder, or point them at the `n8n_*` tools.

**On a gateway serving several profiles** this list is shared by the whole gateway: once any profile loads the plugin, the names are hidden from every profile's shell, including the one that started the gateway. If that profile still has tools that read them from the environment (for example `curl`-based skills using the gateway's own credentials), set `HERMES_PLUGINS_SHELL_SCRUB=off` in the gateway's environment *before* enabling the plugin (with systemd, a drop-in such as `~/.config/systemd/user/hermes-gateway.service.d/20-plugins.conf` containing `[Service]` and `Environment=HERMES_PLUGINS_SHELL_SCRUB=off`, then `systemctl --user daemon-reload` and a gateway restart). The status tool then says the secrets are not hidden. A profile served by such a gateway never had its own secrets in the process environment, so this changes nothing for it; it only stops hiding the gateway's own.

---

## n8n versions

| | 1.80 | 1.123 | 2.50, 3.4 |
|---|---|---|---|
| Read workflows and executions, create, edit unpublished workflows, call a webhook | ✓ | ✓ | ✓ |
| Edit a published workflow | refused (any save goes live); `publish=true` saves and goes live | same as 1.80 | saved as a draft |
| Publish / unpublish | ✓ | ✓ | ✓ (also a chosen version) |
| List running executions | not in the API | ✓ | ✓ |
| Retry an execution | not in the API | ✓ | ✓ (idempotent) |
| Run a manual-trigger workflow, stop an execution, archive | not in the API | not in the API | ✓ |

Every cell was checked against that version in Docker with a member user's key. Where the API lacks something, the plugin says so instead of failing obscurely. It detects the behaviour itself: a server whose version it cannot confirm is treated like 1.x, so an edit is never assumed to be a draft. Releases older than 1.80 are untested. On a save, n8n may normalise default settings (for example it drops `executionTimeout: -1`, which means the same as leaving it unset); workflows made in the editor, their pinned test data and trigger state survive the plugin's read-edit-save unchanged.

---

## Settings

Per profile, under `plugins.entries.n8n.settings` in that profile's `config.yaml` (`hermes [-p <profile>] config set plugins.entries.n8n.settings.<name> <value>`, or the Desktop app's plugin settings). Only `url` and the key are required.

| Setting | Default | Meaning |
|---|---|---|
| `url` | — | n8n's address, e.g. `https://n8n.example.com`. |
| `tags` | all | Only workflows carrying one of these tags (comma-separated) may be read. |
| `write_tags` | `tags` | Workflows that may be changed, published or run. |
| `create_tag` | first write tag | Tag stamped on workflows the agent creates; must be a write tag. |
| `tools` | `all` | `all`, `read` (inspect only) or `off`. |
| `allow_publish` | `true` | Allow publishing and unpublishing (needs `tools: all`). |
| `allow_run` | `true` | Allow running, calling webhooks, retrying and stopping (needs `tools: all`). |
| `webhook_url` | `url` | Where n8n's webhooks are served, if different (n8n's own `WEBHOOK_URL`). |
| `max_chars` | `30000` | Most characters of execution data or a webhook response returned at once. |
| `timeout` | `30` | Seconds per API call. |
| `ca_file` | — | Absolute path to extra CA certificates (PEM) for a private CA. |
| `allow_http` | `false` | Allow plain http for a non-local address (trusted private network only). |
| `audit_log` | `true` | Log changes, publishes and runs to `plugin-data/n8n/audit.log` in the profile's folder. |

The key is the secret `N8N_API_KEY`, in the profile's `.env` or a Hermes secret source.

**Upgrading from 1.x:** settings moved from `N8N_*` lines in `.env` to `config.yaml`, and the key file is gone. Run `hermes [-p <profile>] n8n setup` once per profile, then delete the old `N8N_*` lines and `n8n/api-key`. `n8n-cli` became `hermes n8n`.

---

## Troubleshooting

- **`n8n is not configured for the Hermes profile '…'`**: run `hermes -p <profile> n8n setup` for that profile.
- **`no n8n API key for the Hermes profile '…'`**: the URL is set but `N8N_API_KEY` is not; `hermes -p <profile> n8n setup` (leave the other answers as they were).
- **The agent sees no workflows**: check `hermes n8n status`. If `workflows_visible` is 0, the n8n user has none (share some, or let it create its own). If `workflows_readable` is 0, none carries the tag, or the tag name has a typo (status warns about tags that do not exist).
- **`HTTP 403`**: the key's scopes or the n8n user's role do not allow this. `status` lists the scopes the plugin needs.
- **`refused: changed since you read it`**: someone saved the workflow meanwhile. Read it again and re-apply the change.
- **`cannot be started directly`**: the workflow starts from a webhook, form or other event. If it is published and has a webhook, use `n8n_trigger_webhook`.
- **`this webhook requires … authentication`**: the plugin does not hold webhook credentials; call such webhooks another way.
- **`the server redirected to …`**: set `url` (or `webhook_url`) to the final address, usually `https://`.
- **Tools missing after setup**: restart the gateway; check `hermes plugins list` and `hermes tools`.

---

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
hermes plugins validate . && hermes plugins doctor . --ci    # Hermes' own checks
```

The suite runs against a fake n8n that models the behaviour verified on real servers, and a stand-in for Hermes' per-profile settings and secrets; it never touches the network. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

GNU General Public License v3.0 only (GPL-3.0-only), see [LICENSE](LICENSE) and [NOTICE](NOTICE).
