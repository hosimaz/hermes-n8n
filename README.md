# n8n plugin for Hermes Agent

Give your [Hermes](https://github.com/NousResearch/hermes-agent) AI agent its own account on your [n8n](https://n8n.io). The agent can find workflows, work out why a run failed, and change workflows without touching what is live. If you allow it, it can also publish workflows and run them. It hands the same access to the coding agents it starts (Claude Code, Codex) through a small command, `n8n-cli`, which is where bigger workflows get built. Every Hermes profile uses its **own** n8n account, and you decide which workflows each agent may see, change and run.

> A community plugin, not affiliated with Nous Research or n8n.

Tested end to end against n8n **1.80, 1.123, 2.50 and 3.4**, installed and run in Hermes v0.18.2, with the per-profile account resolution checked against Hermes v0.22.5's own profile-scope code. Pure Python standard library: nothing to install.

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
| `n8n_create_workflow` | Create a workflow, **unpublished**. Refuses a duplicate name. | `N8N_TOOLS=all` |
| `n8n_update_workflow` | Save changes, checked against the version read. A **draft** on a published workflow. | `N8N_TOOLS=all` |
| `n8n_archive_workflow` | Archive an unpublished workflow (reversible). | `N8N_TOOLS=all` |
| `n8n_publish_workflow` / `n8n_unpublish_workflow` | Put a workflow live, or stop it. | `N8N_ALLOW_PUBLISH=true` |
| `n8n_run_workflow` | Run a manual-trigger workflow now; can wait for the result. | `N8N_ALLOW_RUN=true` |
| `n8n_trigger_webhook` | Call a published workflow's own webhook with a payload. | `N8N_ALLOW_RUN=true` |
| `n8n_retry_execution` / `n8n_stop_execution` | Retry a failed run, stop a running one. | `N8N_ALLOW_RUN=true` |

**`n8n-cli`**, for the agent's terminal and its coding sub-agents. Workflow JSON goes through files:

```bash
n8n-cli workflows --published
n8n-cli get <id> --out wf.json                 # includes its version_id
n8n-cli update <id> --file wf.json             # exit 3 if it changed since
n8n-cli create --file new.json                 # unpublished
n8n-cli executions --workflow <id> --status error
n8n-cli execution <execId> --data
```

It finds the account itself. The API key never appears on a command line or in output.

**Two skills**:
- `skills/n8n` teaches the Hermes agent the tools, and how to diagnose a failure and edit safely.
- `subagent-skills/n8n` (`n8n-workflows`) teaches coding agents `n8n-cli`.

**A command for you**: `hermes n8n setup | status | install-cli | install-subagent-skill`.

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

It asks for the n8n URL, the API key and the tag(s). The key is stored in `~/.hermes/n8n/api-key`, readable only by you. The settings go into `~/.hermes/.env`, and the command tests the connection.

Publishing and running stay **off**. Turn them on per profile when you are ready, in that profile's `.env`:

```bash
N8N_ALLOW_PUBLISH=true     # publish / unpublish
N8N_ALLOW_RUN=true         # run, call webhooks, retry, stop
```

### Step 5. Let coding agents use it (optional)

```bash
hermes n8n install-cli                 # n8n-cli into ~/.local/bin
hermes n8n install-subagent-skill      # the skill into ~/.claude/skills/n8n-workflows
```

For Codex as well: `hermes n8n install-subagent-skill --dest ~/.claude/skills --dest ~/.codex/skills`.

### Step 6. Restart and try

```bash
hermes gateway restart
```

Ask the agent: *"Which n8n workflows can you see, and did any fail today?"*

**Updating later:** `hermes plugins update n8n`, then restart the gateway.

---

## Several agents on one machine (profiles)

Every Hermes profile is a separate agent (`~/.hermes` for the default, `~/.hermes/profiles/<name>` for the others). This plugin keeps one n8n account per profile:

- **Own settings:** all `N8N_*` settings come from that profile's own `.env`. Relative paths (`n8n/api-key`) are relative to that profile's folder.
- **No borrowing:** a named profile without its own `N8N_URL` is "not configured". It never borrows the account the gateway process was started with. Only the default profile may also use the process environment.
- **Right account per request:** in a gateway serving several profiles, each tool call uses the account of the profile it runs for.
- **Same for sub-agents:** Hermes gives each terminal command the served profile's `HERMES_HOME`, so `n8n-cli` and the coding agents started from that terminal act as the right account.
- **Separate switches and logs:** each profile has its own tags, publish and run switches, and audit log.

Hermes loads plugins from each profile's own `plugins/` folder, so install and configure per profile:

```bash
hermes -p ops plugins install hosimaz/hermes-n8n --enable
hermes -p ops n8n setup
```

One `n8n-cli` on PATH serves every profile.

---

## Safe for production automations

| Risk | What the plugin does |
|---|---|
| An edit changes what is running | Saving a published workflow keeps the published version live; the change waits as a draft (n8n 2.x+). The plugin confirms afterwards that the published version did not change, and reports loudly if a server put it live anyway. On n8n 1.x, or a server whose version it cannot confirm, any save goes live at once, so editing a published workflow is refused unless publishing is allowed and asked for explicitly. |
| The agent overwrites someone's edits | Saving needs the `version_id` the agent read; if the workflow changed since, the save is refused. n8n's public API has no server-side check, so the plugin checks just before saving: a change landing within that one request can still be lost. |
| The agent sets something live or runs it unasked | Publishing and running are separate switches, both off by default. The tools are not even offered to the model while off. Note that a run uses the latest **saved** version, including the agent's own unpublished draft, with real credentials: allowing runs without publishing still lets the agent run its own changes. |
| A re-run makes duplicate workflows | `create` refuses a second workflow with the same name unless told otherwise; new workflows are always unpublished. |
| The agent reaches workflows it should not | n8n's own permissions first (use a member user). Then the tag allowlist, checked for workflows addressed by id and for an execution's workflow. Changing, publishing and running can be narrowed further with `N8N_WRITE_TAGS`. The plugin never edits tags, so the agent cannot move a workflow into its own scope. |
| Secrets reach the model | Credentials are never returned by n8n's API. Secrets typed into node parameters (a field named `password`, an `Authorization` header, a value that looks like a key) and secret-looking values in execution data, error messages and webhook responses are masked. A masked value is restored on save only if the string holding it is left exactly as shown, so it cannot be overwritten with the placeholder or copied into new code. Masking keeps secrets out of the model's view; it does not stop a workflow from using them (see below). |
| The key leaks | Kept in a `chmod 600` file, out of tool results, errors and command lines, out of the agent's shell environment, never sent to a webhook, and never sent after a redirect (which could point to another host). Plain http only for localhost unless allowed. |
| A failure looks like success | Every failure is an error with a kind. A write or run the server did not confirm is reported as "may have been applied" and never retried blindly. On n8n 2.x+, runs and retries carry an idempotency key (verified honoured), so a request repeated after a dropped connection cannot start a second run; older servers get no automatic repeat at all. |
| Instructions hidden in workflows or data | Workflow content, execution data and webhook responses are marked as untrusted data, and size-capped. |
| No record of what the agent did | Every change, publish, run and webhook call is logged (JSON lines, per profile) with who asked. |

**What the plugin cannot prevent.** An agent that can edit *and* run workflows can use every credential its n8n user can select, and an HTTP or Code node can send data anywhere. It can also get at a masked value without seeing it: point the node that holds it at another address, or read it from another node with an expression. An Execute Workflow node can call workflows outside the tags. The real boundary is what the agent's n8n user can reach, and who can talk to the agent. Keep that user's credentials and shared workflows to what it needs, keep secrets in credentials rather than typed into nodes, and turn running on only where it is needed.

Not offered at all: credentials, users, projects, variables, source control, community packages, and deleting workflows or executions.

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

Per profile, in that profile's `.env`. Only `N8N_URL` and the key are required.

| Setting | Default | Meaning |
|---|---|---|
| `N8N_URL` | — | n8n's address, e.g. `https://n8n.example.com`. |
| `N8N_API_KEY_FILE` | — | File holding the API key, relative to the profile folder (`n8n/api-key`). Must be `chmod 600`. |
| `N8N_API_KEY` | — | The key itself. Prefer the file. |
| `N8N_TAGS` | all | Only workflows carrying one of these tags (comma-separated) may be read. |
| `N8N_WRITE_TAGS` | `N8N_TAGS` | Workflows that may be changed, published or run. |
| `N8N_CREATE_TAG` | first write tag | Tag stamped on workflows the agent creates; must be a write tag. |
| `N8N_TOOLS` | `all` | `all`, `read` (inspect only) or `off`. |
| `N8N_ALLOW_PUBLISH` | `false` | Allow publishing and unpublishing. |
| `N8N_ALLOW_RUN` | `false` | Allow running, calling webhooks, retrying and stopping. |
| `N8N_WEBHOOK_URL` | `N8N_URL` | Where n8n's webhooks are served, if different (n8n's own `WEBHOOK_URL`). |
| `N8N_MAX_CHARS` | `30000` | Most characters of execution data or a webhook response returned at once. |
| `N8N_TIMEOUT` | `30` | Seconds per API call. |
| `N8N_CA_FILE` | — | Extra CA certificates (PEM) for a private CA. |
| `N8N_ALLOW_HTTP` | `false` | Allow plain http for a non-local address (trusted private network only). |
| `N8N_AUDIT_LOG` | `n8n/audit.log` | Where changes, publishes and runs are logged; `off` disables. |

---

## Troubleshooting

- **`n8n is not configured for this Hermes profile`**: run `hermes -p <profile> n8n setup`. A named profile never uses the gateway's environment.
- **The agent sees no workflows**: check `hermes n8n status`. If `workflows_visible` is 0, the n8n user has none (share some, or let it create its own). If `workflows_readable` is 0, none carries the tag, or the tag name has a typo (status warns about tags that do not exist).
- **`HTTP 403`**: the key's scopes or the n8n user's role do not allow this. `status` lists the scopes the plugin needs.
- **`refused: changed since you read it`**: someone saved the workflow meanwhile. Read it again and re-apply the change.
- **`cannot be started directly`**: the workflow starts from a webhook, form or other event. If it is published and has a webhook, use `n8n_trigger_webhook`.
- **`this webhook requires … authentication`**: the plugin does not hold webhook credentials; call such webhooks another way.
- **`the server redirected to …`**: set `N8N_URL` (or `N8N_WEBHOOK_URL`) to the final address, usually `https://`.
- **Tools missing after setup**: restart the gateway; check `hermes plugins list` and `hermes tools`.

---

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The suite runs against a fake n8n that models the behaviour verified on real servers; it never touches the network. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

GNU General Public License v3.0 only (GPL-3.0-only), see [LICENSE](LICENSE) and [NOTICE](NOTICE).
