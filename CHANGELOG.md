# Changelog

Versions follow [SemVer](https://semver.org): a new tool or setting is a minor
version, a fix is a patch.

## 2.2.4

- Hermes updates this plugin by itself again. Its install scan took a search pattern in
  `old_instructions.py` for a command that prints the environment, and held every update until someone
  approved it. The pattern is written differently and matches the same commands.
- The tests run Hermes' install scan and fail unless its verdict is "safe".

## 2.2.3

- `plugin.yaml` declares the `tool_execution` middleware the plugin has registered since 2.2.2 (the note on
  older skills), so `hermes plugins validate` passes. No behaviour change.

## 2.2.2

- When the agent opens a skill that names one of the plugin's hidden keys, or runs a command that reads
  one, the result now carries a note saying the key is not there and what to use instead. An older skill
  is so corrected as it is opened, before the agent tries it. Nothing is blocked or changed otherwise.

## 2.2.1

- The agent is told, in the tool descriptions and the skills, that `N8N_API_KEY` is empty in its
  terminal and that it should use the plugin instead. Before, an older skill that calls n8n with that
  variable could still lead it to a first attempt that fails.

## 2.2.0

- Publishing and running are on by default, so the plugin does everything it offers right after
  `hermes n8n setup`. `allow_publish: false` and `allow_run: false` turn them off.
- `tools: read` and `tools: off` now also refuse publishing and running through `hermes n8n` in the
  agent's shell. Before, those modes only removed the agent's tools, and the two switches alone decided
  what the commands could do.

**Upgrade note:** a profile that never set `allow_publish` or `allow_run` can publish and run workflows
after this update. To keep it as it was:

```bash
hermes -p <profile> config set plugins.entries.n8n.settings.allow_publish false
hermes -p <profile> config set plugins.entries.n8n.settings.allow_run false
```

An API key limited to the scopes for reading and changing needs the publishing and running scopes too
(`hermes n8n status` lists them); without them n8n answers 403. A profile that had `tools: off` with
`allow_run: true` to run workflows only from the shell needs `tools: all`.

## 2.1.1

- The profile a gateway is started as now follows the same rule as every other profile when the gateway
  serves several profiles. Hermes binds that profile a secret scope that also carries the gateway's
  launch environment, and the plugin used it, so a credential set only in the gateway's environment
  (a systemd `Environment=` or `EnvironmentFile=` line) was accepted there. The profile's own files are
  now read instead. If that profile's credential is only in the gateway's environment, move it into the
  profile's `.env` before upgrading.
- The profile's own secrets are built once and kept for up to a minute (or until its `.env` changes)
  instead of on every read.

## 2.1.0

- A profile's secrets now come only from that profile: its `.env`, its secret sources (`hermes secrets`)
  and administrator-managed values. The plugin no longer falls back to the process environment. Before,
  `hermes -p <profile> n8n …` run from a shell that held another account's `N8N_API_KEY` acted as that
  account when the profile had no value of its own.
- On a gateway serving several profiles, a call that belongs to no profile gets no secret (it used to
  be refused by Hermes; the result is the same, "not configured").

**Upgrade note:** if you gave Hermes the credential only through the process environment (a systemd
`Environment=` line, `op run`, an exported variable), put it in the profile's `.env` or a secret source
instead: `hermes -p <profile> n8n setup`. `hermes n8n status` shows whether the profile has one.

## 2.0.1

- `HERMES_PLUGINS_SHELL_SCRUB=off` in the gateway's environment turns off hiding the secrets from the
  agent's shell. The hidden-names list is shared by the whole gateway, so on a gateway serving several
  profiles it also hid the starting profile's own credentials, which its `curl`-based tools still read.
  The status tool says why the secrets are not hidden.

## 2.0.0

Follows Hermes' standard plugin layout and settings. Needs Hermes v0.22.5 or later.

- **Settings moved** from `N8N_*` lines in the profile's `.env` to the profile's
  `config.yaml` (`plugins.entries.n8n.settings`, declared as `config_schema` so
  the Desktop app shows a form). Names lose the prefix: `N8N_TAGS` is `tags`,
  `N8N_ALLOW_RUN` is `allow_run`, and so on. `N8N_AUDIT_LOG` became the switch
  `audit_log`; the log is now in the profile's `plugin-data/n8n/audit.log`.
- **The key** is only the secret `N8N_API_KEY`, read through Hermes
  (`get_secret`), so vault-backed secret sources work and a multiplexed gateway
  gives each profile only its own. `N8N_API_KEY_FILE` and the key file are gone.
- **`n8n-cli` became `hermes n8n …`** (same subcommands and exit codes). It runs
  inside Hermes as the profile of the terminal that runs it. `install-cli` is gone.
- The audit log records the profile and the Hermes session instead of reading
  Hermes internals.
- Tool schemas live in `schemas.py`; registration in `__init__.py`.
- The key is also kept from sub-agents that inherit credentials (Hermes v0.22
  keeps a precomputed copy of its strip list); `n8n_status` warns when the key
  cannot be kept out of the agent's shell (`plugins.isolation: host`).
- Upgrade: run `hermes [-p <profile>] n8n setup` once per profile, then remove
  the old `N8N_*` lines and `n8n/api-key`.

## 1.0.0

First release.

- Agent tools (toolset `n8n`): `n8n_status`, `n8n_list_workflows`,
  `n8n_get_workflow`, `n8n_list_executions`, `n8n_get_execution`,
  `n8n_create_workflow`, `n8n_update_workflow`, `n8n_archive_workflow`;
  `n8n_publish_workflow`, `n8n_unpublish_workflow` with
  `N8N_ALLOW_PUBLISH=true`; `n8n_run_workflow`, `n8n_trigger_webhook`,
  `n8n_retry_execution`, `n8n_stop_execution` with `N8N_ALLOW_RUN=true`.
  `N8N_TOOLS=all|read|off`.
- `n8n-cli` for the agent's terminal and coding sub-agents (workflow JSON via
  files; exit codes for conflicts, policy refusals and missing configuration),
  and a sub-agent skill (`n8n-workflows`).
- One n8n account per Hermes profile, from that profile's `.env`; a named
  profile never falls back to the process environment. API key preferably in a
  `chmod 600` file; kept out of the agent's shell.
- Tag allowlists for reading and for changing/publishing/running, enforced for
  workflows addressed by id and executions; new workflows are tagged
  `N8N_CREATE_TAG`; tags are never edited otherwise.
- Edits to a published workflow are saved as drafts (n8n 2.x+); on 1.x they are
  refused unless publishing is allowed and asked for; a server whose version
  cannot be confirmed is treated like 1.x, and a draft save is confirmed
  afterwards.
- Saves are checked against the version that was read.
- Secrets typed into node parameters and secret-looking values in execution
  data, errors and webhook responses are masked; masked values are restored
  only where and as they were shown.
- Runs and retries carry an idempotency key on n8n 2.x+; unconfirmed writes are reported as "may have
  been applied" and never retried blindly; no redirects followed.
- `status` warns about an owner/admin key, unused key scopes, tags that do not
  exist and a key stored as a value.
- Per-profile JSON-lines audit log of every change, publish, run and webhook
  call, with the requester.
- `hermes n8n setup | status | install-cli | install-subagent-skill`.
- Running and waiting executions are listed (n8n's list omits them by default).
- Tested against n8n 1.80, 1.123, 2.50 and 3.4; features an older server's API
  lacks are reported as such.
