# Security policy

This plugin holds an API key for your automation server and lets an AI agent
change, publish and run workflows that act on real systems, so security reports
are taken seriously.

## Reporting a vulnerability

Please report privately through GitHub's
[security advisory form](../../security/advisories/new) for this repository
rather than in a public issue. Include what an attacker can do, the steps that
reproduce it, and the Hermes and n8n versions.

You should get an acknowledgement within a week. Fixes are released as a patch
version with a CHANGELOG entry that credits the reporter, unless you prefer not
to be named.

## Scope

In scope: anything that lets one Hermes profile use another profile's n8n
account; that exposes the API key (tool results, command lines, the agent's
shell environment, errors, logs, redirects, webhook calls); that reveals a
masked secret to the model or lets the agent move one; that bypasses the tag
allowlists, the version check, the draft rule or the publish and run switches;
or that makes the plugin call a host other than the configured server.

Out of scope: an agent with shell access reading its own key file; workflows
that use the credentials their n8n user may select (the agent's n8n user is the
boundary, see *Safe for production automations* in the README); and people who
can talk to the agent asking it to use the access it was given.
