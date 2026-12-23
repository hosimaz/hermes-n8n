"""Tool schemas: what the model reads to decide when and how to call each tool."""
from __future__ import annotations

from typing import Any, Dict, List

from .ops import IF_EXISTS


def _schema(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}


_S = {"type": "string"}
_WF = {"type": "string", "description": "Workflow id."}
_EX = {"type": "string", "description": "Execution id."}
_NODES = {"type": "array", "items": {"type": "object"},
          "description": "n8n nodes (id, name, type, typeVersion, position, parameters, credentials)."}
_CONN = {"type": "object", "description": "n8n connections, keyed by source node name."}
_SETTINGS = {"type": "object", "description": "Workflow settings; omit to keep them."}

SCHEMAS = {
    "n8n_status": _schema(
        "n8n_status", "Which n8n account, server and workflow tags this agent uses, what it may do, and any "
        "configuration warnings; tests the key."
        " N8N_API_KEY is empty in the terminal: even if a skill says to call n8n with it, use "
        "these tools, or `hermes n8n …` in the terminal.", {}, []),
    "n8n_list_workflows": _schema(
        "n8n_list_workflows", "The workflows this agent may read: id, name, published or not, triggers, tags.",
        {"name": {"type": "string", "description": "Only names containing this."},
         "published": {"type": "boolean", "description": "Only published (true) or unpublished (false)."}}, []),
    "n8n_get_workflow": _schema(
        "n8n_get_workflow", "A workflow's nodes, connections and settings, with its version_id (needed to update "
        "it). Secret-looking values show as a placeholder.", {"id": _WF}, ["id"]),
    "n8n_list_executions": _schema(
        "n8n_list_executions", "Recent executions (runs), newest first, of one workflow or of all this agent may "
        "read.", {"workflow_id": _WF,
                  "status": {"type": "string", "enum": ["success", "error", "running", "waiting", "canceled",
                                                        "crashed", "new"]},
                  "limit": {"type": "integer", "description": "1-100, default 20."}}, []),
    "n8n_get_execution": _schema(
        "n8n_get_execution", "One execution: status, error and failing node, and per node how many items it "
        "produced. include_data adds the items (masked and size-capped).",
        {"id": _EX, "include_data": {"type": "boolean"}}, ["id"]),
    "n8n_create_workflow": _schema(
        "n8n_create_workflow", "Create a workflow, unpublished (nothing runs until it is published). Refuses a "
        "second workflow with the same name unless if_exists='new'. Use credentials for secrets, never typed-in "
        "values.",
        {"name": _S, "nodes": _NODES, "connections": _CONN, "settings": _SETTINGS,
         "if_exists": {"type": "string", "enum": list(IF_EXISTS)}}, ["name", "nodes", "connections"]),
    "n8n_update_workflow": _schema(
        "n8n_update_workflow", "Change a workflow: send the full nodes/connections (as read with n8n_get_workflow, "
        "edited) and base_version_id = the version_id you read; refused if it changed since. On a published "
        "workflow the change is saved as a draft and the published version keeps running.",
        {"id": _WF, "base_version_id": _S, "name": _S, "nodes": _NODES, "connections": _CONN,
         "settings": _SETTINGS,
         "publish": {"type": "boolean", "description": "Also put this version live (only if publishing is "
                                                       "allowed)."}}, ["id", "base_version_id"]),
    "n8n_archive_workflow": _schema(
        "n8n_archive_workflow", "Archive an unpublished workflow (reversible in n8n).", {"id": _WF}, ["id"]),
    "n8n_publish_workflow": _schema(
        "n8n_publish_workflow", "Publish a workflow: its triggers go live (schedules fire, webhooks listen). "
        "Optionally a specific version_id.", {"id": _WF, "version_id": _S}, ["id"]),
    "n8n_unpublish_workflow": _schema(
        "n8n_unpublish_workflow", "Unpublish a workflow: its triggers stop.", {"id": _WF}, ["id"]),
    "n8n_run_workflow": _schema(
        "n8n_run_workflow", "Run a workflow now (latest saved version) from its manual trigger, up to node (needed "
        "when it has several end nodes). This takes real actions. wait_seconds (max 120) waits for the result.",
        {"id": _WF, "node": _S, "wait_seconds": {"type": "integer"}}, ["id"]),
    "n8n_trigger_webhook": _schema(
        "n8n_trigger_webhook", "Call a published workflow's own webhook with a JSON payload and return its "
        "response. This takes real actions.", {"id": _WF, "payload": {"type": "object"}, "node": _S}, ["id"]),
    "n8n_retry_execution": _schema(
        "n8n_retry_execution", "Retry a failed execution (same input). use_latest_version runs the current saved "
        "workflow instead of the one that failed.", {"id": _EX, "use_latest_version": {"type": "boolean"}},
        ["id"]),
    "n8n_stop_execution": _schema(
        "n8n_stop_execution", "Stop a running or waiting execution.", {"id": _EX}, ["id"]),
}
