# Contributing

Thanks for helping. Bug reports, fixes and well-scoped features are welcome.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on
  the approach.
- **Zero core edits, documented routes only.** The plugin talks to Hermes through
  the plugin API (`ctx.register_tool`, `ctx.register_skill`,
  `ctx.register_cli_command`, `ctx.get_config`/`ctx.set_config`), reads its key
  with `agent.secret_scope.get_secret` and keeps data in `plugin_data_dir()`. It
  never reads `.env` or other credential files itself. The one exception is
  `env_scrub.py` (see its docstring), which must stay a silent no-op when Hermes
  changes.
- **The key and masked secrets stay out of everything.** No tool result, log line, error,
  command-line argument or child environment may carry the API key.
- **Standard library only.** The plugin runs in Hermes' environment; add no
  dependencies.
- **One account per profile.** Settings come from `ctx.get_config` and the key
  from `get_secret`, at call time, so a gateway serving several profiles gives
  each call the served profile's values. Never cache them across calls, and never
  read a source shared by all profiles.

## Running the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

Before a release, also run Hermes' own checks against a Hermes install (the same
ones the plugin catalog runs):

```bash
hermes plugins validate /path/to/hermes-n8n
hermes plugins doctor /path/to/hermes-n8n --ci
```

The suite never touches the network: `tests/conftest.py` runs a fake n8n that models behaviour verified on real servers (1.x, 2.x, 3.x). When you change how the plugin talks to n8n, check the real behaviour first and update the fake to match.

Every behaviour change needs a test. A bug fix starts with a test that fails
without it.

## Pull requests

- Keep each PR to one change, and describe the user-visible effect.
- By contributing you agree that your contribution is licensed under the
  GNU General Public License v3.0 only, like the rest of the project.
- Add an entry to `CHANGELOG.md` and bump `version:` in `plugin.yaml` and
  `VERSION` in `client.py` (and the skills' front matter if they changed).
- Never commit real server URLs, API keys or user names: use
  `n8n.example.com`, `alice`, `bob` and obviously fake ids.

## Security issues

Please don't open a public issue; see [SECURITY.md](SECURITY.md).
