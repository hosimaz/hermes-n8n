# Changelog

Versions follow [SemVer](https://semver.org): a new tool or setting is a minor
version, a fix is a patch.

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
