"""Masking secrets in workflows and execution data, and restoring them on write.

n8n keeps credentials apart (the API never returns them), but people also type
keys straight into node parameters (an Authorization header, a Set field named
``password``), and execution data holds whatever flowed through a run. Before
any of that reaches the model, string values are replaced with ``PLACEHOLDER``
when:

* their key looks secret (password, token, api key, authorization, cookie…);
* they are the ``value`` of a name/value pair whose ``name`` looks secret
  (HTTP headers, query parameters, Set-node fields);
* the value itself looks like a credential (a JWT, ``Bearer …``, common
  provider key prefixes, a private-key block).

A secret-looking key hides the whole value; a secret-looking value hides only
the matching part, so an error message or a Code node stays readable around it.
Expressions (``={{ … }}``) under a secret-looking key are references, not
secrets, and stay visible.

``restore`` puts the original values back into a workflow the agent sends to
``update``. A string holding ``PLACEHOLDER`` is restored only if it is exactly
what the agent was shown for the same node and path (unchanged); anything else
is refused. So an edit can never overwrite a real secret with the placeholder
text, never move a hidden secret somewhere new (say, into code that sends it
out), and the agent can never set a secret it was not shown.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

PLACEHOLDER = "[hidden by hermes-n8n]"

_SECRET_WORDS = ("password", "passwd", "passphrase", "secret", "token", "apikey", "accesskey", "privatekey",
                 "authorization", "cookie", "bearer", "signature", "sessionid", "clientsecret", "credential")
_NOT_SECRET_KEYS = {"authentication", "genericauthtype", "nodecredentialtype", "credentialtype", "tokentype",
                    "sendcredentials", "authenticationmethod", "credentialid", "credentialsid"}
_VALUE_PATTERNS = [
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),        # JWT
    re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}"),                 # auth header value
    re.compile(r"\b(sk|pk|rk)[-_](live|test|proj|ant)?[-_]?[A-Za-z0-9]{16,}"),            # sk-…, pk_live_…
    re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}"),                   # GitHub
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                                         # Slack
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                                                    # AWS key id
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),                                                # Google API key
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]


def _norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def secret_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    k = _norm(key)
    if not k or k in _NOT_SECRET_KEYS:
        return False
    return any(word in k for word in _SECRET_WORDS)


def mask_text(value: str) -> Tuple[str, int]:
    """Hide only the secret-looking parts of a string."""
    count = 0
    for pattern in _VALUE_PATTERNS:
        value, n = pattern.subn(PLACEHOLDER, value)
        count += n
    return value, count


def _maskable(value: Any) -> bool:
    return isinstance(value, str) and value != "" and not value.startswith("=")


def mask(data: Any, *, under_secret_key: bool = False) -> Tuple[Any, int]:
    """A masked copy of ``data`` and how many values were hidden."""
    count = 0

    def walk(node: Any, hide: bool) -> Any:
        nonlocal count
        if isinstance(node, dict):
            pair_secret = secret_key(node.get("name")) and "value" in node
            out = {}
            for k, v in node.items():
                child_hide = hide or secret_key(k) or (pair_secret and k == "value")
                out[k] = walk(v, child_hide)
            return out
        if isinstance(node, list):
            return [walk(v, hide) for v in node]
        if isinstance(node, str):
            if hide and _maskable(node):
                count += 1
                return PLACEHOLDER
            if PLACEHOLDER not in node:
                masked, n = mask_text(node)
                count += n
                return masked
        return node

    return walk(data, under_secret_key), count


def mask_workflow(wf: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Mask node parameters (the only place a workflow holds typed-in values)."""
    total = 0
    nodes = []
    for node in wf.get("nodes") or []:
        node = dict(node)
        if "parameters" in node:
            node["parameters"], n = mask(node["parameters"])
            total += n
        nodes.append(node)
    return {**wf, "nodes": nodes}, total


class RestoreError(Exception):
    pass


def _lookup(data: Any, path: List[Any]) -> Tuple[bool, Any]:
    for step in path:
        if isinstance(data, dict) and step in data:
            data = data[step]
        elif isinstance(data, list) and isinstance(step, int) and 0 <= step < len(data):
            data = data[step]
        else:
            return False, None
    return True, data


def restore_workflow(new_nodes: List[Dict[str, Any]], current_nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Put back the values hidden by ``mask_workflow``. Nodes are matched by id,
    then by name; a placeholder with no original at the same path is refused."""
    by_id = {n.get("id"): n for n in current_nodes if n.get("id")}
    by_name = {n.get("name"): n for n in current_nodes if n.get("name")}

    def fix(node_label: str, value: Any, original: Optional[Dict[str, Any]], path: List[Any]) -> Any:
        if isinstance(value, dict):
            return {k: fix(node_label, v, original, path + [k]) for k, v in value.items()}
        if isinstance(value, list):
            return [fix(node_label, v, original, path + [i]) for i, v in enumerate(value)]
        if isinstance(value, str) and PLACEHOLDER in value:
            where = "/".join(str(p) for p in path)
            found, orig = _lookup(original, path) if original is not None else (False, None)
            if not found or not isinstance(orig, str):
                raise RestoreError(f"node {node_label!r}, {where}: a hidden value can only stay where it was "
                                   "(same node, same field). To use a secret, select an n8n credential "
                                   "instead of typing it into the workflow.")
            if value != _shown(path, orig, original):
                raise RestoreError(f"node {node_label!r}, {where}: this field holds a hidden value, so it can only "
                                   "be kept exactly as you read it or replaced entirely (without the placeholder). "
                                   "Move the secret into an n8n credential to edit around it.")
            return orig
        return value

    out = []
    for node in new_nodes:
        original = by_id.get(node.get("id")) or by_name.get(node.get("name"))
        label = str(node.get("name") or node.get("id") or "?")
        fixed = dict(node)
        for key in list(fixed.keys()):
            if key in ("credentials",):
                continue
            fixed[key] = fix(label, fixed[key], original, [key])
        out.append(fixed)
    return out


def _shown(path: List[Any], orig: str, node: Optional[Dict[str, Any]]) -> str:
    """What the agent was shown for the string at ``path`` in ``node``."""
    masked_node, _ = mask_workflow({"nodes": [node]}) if node is not None else ({"nodes": [{}]}, 0)
    found, shown = _lookup(masked_node["nodes"][0], path)
    return shown if found and isinstance(shown, str) else orig


def contains_placeholder(data: Any) -> bool:
    if isinstance(data, dict):
        return any(contains_placeholder(v) for v in data.values())
    if isinstance(data, list):
        return any(contains_placeholder(v) for v in data)
    return isinstance(data, str) and PLACEHOLDER in data
