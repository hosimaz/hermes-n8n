"""A small n8n public-API client. Standard library only.

* Calls go to ``<N8N_URL>/api/v1/<path>`` with the ``X-N8N-API-KEY`` header.
* Redirects are never followed: urllib would replay the key header to wherever
  a redirect points, including another host.
* Reads are retried on rate limits, gateway errors and dropped connections. A
  write is retried on a rate limit (the server rejected it, nothing happened),
  and on other failures only when it carries an ``Idempotency-Key`` the server
  honours; otherwise it is reported as "may or may not have been applied",
  never retried blindly.
* A failure is always an exception, never an empty result, and the key never
  appears in an error message.
"""
from __future__ import annotations

import json
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional

VERSION = "2.1.1"
_MAX_RESPONSE = 32 * 1024 * 1024
_RETRY_STATUS = (429, 502, 503, 504)
_ATTEMPTS = 4


class N8nError(Exception):
    """An API call failed. ``status`` is the HTTP status (0 = no response)."""

    def __init__(self, message: str, status: int = 0, server_message: str = "", maybe_applied: bool = False):
        super().__init__(message)
        self.status = status
        self.server_message = server_message
        self.maybe_applied = maybe_applied


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise urllib.error.HTTPError(
            req.full_url, code,
            f"the server redirected to {newurl}; set the URL to the final address "
            "(redirects are not followed so the API key cannot leak)",
            headers, fp,
        )


def _opener(ca_file: Optional[str]):
    context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
    return urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=context))


class N8nClient:
    def __init__(self, url: str, api_key: str, *, timeout: float = 30.0, ca_file: Optional[str] = None,
                 sleep=None):
        self.url = url.rstrip("/")
        self._key = api_key
        self.timeout = timeout
        self._sleep = sleep
        self._opener = _opener(ca_file)

    def _wait(self, seconds: float) -> None:
        (self._sleep or time.sleep)(seconds)

    def _redact(self, text: str) -> str:
        # Real API keys are long; masking a very short value would garble every message.
        return text.replace(self._key, "***") if len(self._key) >= 8 else text

    def call(self, method: str, path: str, *, query: Optional[Dict[str, Any]] = None, body: Any = None,
             idempotency_key: str = "") -> Any:
        write = method != "GET"
        q = {k: v for k, v in (query or {}).items() if v is not None and v != ""}
        url = f"{self.url}/api/v1{path}" + (("?" + urllib.parse.urlencode(q)) if q else "")
        payload = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"X-N8N-API-KEY": self._key}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        last: Optional[N8nError] = None
        for attempt in range(_ATTEMPTS):
            try:
                return self._once(method, path, url, payload, headers)
            except N8nError as exc:
                last = exc
                retryable = exc.status in _RETRY_STATUS or exc.status == 0
                if write and exc.status != 429 and not (idempotency_key and retryable):
                    if exc.status == 0 or exc.status >= 500:
                        exc.maybe_applied = True
                        exc.args = (f"{exc} -- the change may or may not have been applied; "
                                    "check before trying again",)
                    raise
                if not retryable or attempt == _ATTEMPTS - 1:
                    if write and exc.status != 429 and (exc.status == 0 or exc.status >= 500):
                        exc.maybe_applied = True
                        exc.args = (f"{exc} -- the change may or may not have been applied; "
                                    "check before trying again",)
                    raise
                delay = getattr(exc, "retry_after", None) or min(8.0, 0.5 * 2 ** attempt)
                self._wait(delay + random.uniform(0, 0.25))
        raise last  # pragma: no cover

    def _once(self, method: str, path: str, url: str, payload: Optional[bytes], headers: Dict[str, str]) -> Any:
        request = urllib.request.Request(url, data=payload, method=method, headers={
            **headers,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"hermes-n8n/{VERSION}",
        })
        label = f"{method} {path}"
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read(_MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            raise self._http_error(label, exc) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise N8nError(self._redact(f"{label}: cannot reach {self.url}: {reason}")) from None
        if len(raw) > _MAX_RESPONSE:
            raise N8nError(f"{label}: the response is larger than {_MAX_RESPONSE // 1024 // 1024} MB")
        if not raw.strip():
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise N8nError(f"{label}: the server did not return JSON (is N8N_URL right?)", 200) from None

    def _http_error(self, label: str, exc: urllib.error.HTTPError) -> N8nError:
        message = ""
        try:
            body = json.loads(exc.read(64 * 1024).decode("utf-8", "replace"))
            message = str(body.get("message") or "") if isinstance(body, dict) else ""
        except Exception:
            message = ""
        message = message or str(exc.reason or "")
        hint = {
            401: " (the API key is invalid, expired or revoked)",
            403: " (this key's user or its scopes do not allow this)",
            404: " (not found, or not visible to this key's user)",
            429: " (rate limited)",
        }.get(exc.code, "")
        err = N8nError(self._redact(f"{label}: HTTP {exc.code} {message}{hint}"), exc.code,
                       self._redact(message))
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        if retry_after:
            try:
                err.retry_after = min(30.0, float(retry_after))  # type: ignore[attr-defined]
            except ValueError:
                pass
        return err

    def pages(self, path: str, query: Optional[Dict[str, Any]] = None, *, limit: int = 100,
              max_items: int = 10_000) -> Iterator[Dict[str, Any]]:
        """Every item of a cursor-paginated list."""
        cursor, seen = None, 0
        while True:
            data = self.call("GET", path, query={**(query or {}), "limit": limit, "cursor": cursor})
            items: List[Dict[str, Any]] = (data or {}).get("data") or []
            for item in items:
                yield item
                seen += 1
                if seen >= max_items:
                    return
            cursor = (data or {}).get("nextCursor")
            if not cursor or not items:
                return


def post_webhook(url: str, method: str, body: Any, *, timeout: float, ca_file: Optional[str] = None,
                 max_bytes: int = 1024 * 1024) -> Dict[str, Any]:
    """Call a workflow's webhook. Never sends the API key, never follows redirects,
    never retries (a webhook call is not idempotent)."""
    method = (method or "GET").upper()
    payload = None
    target = url
    if method in ("GET", "HEAD", "DELETE"):
        if body:
            target = url + "?" + urllib.parse.urlencode(
                {k: (v if isinstance(v, str) else json.dumps(v)) for k, v in dict(body).items()})
    else:
        payload = json.dumps(body if body is not None else {}).encode("utf-8")
    request = urllib.request.Request(target, data=payload, method=method, headers={
        "Content-Type": "application/json", "Accept": "application/json, text/plain, */*",
        "User-Agent": f"hermes-n8n/{VERSION}"})
    try:
        with _opener(ca_file).open(request, timeout=timeout) as response:
            status, ctype, raw = response.status, response.headers.get("Content-Type", ""), response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        status, ctype = exc.code, (exc.headers.get("Content-Type", "") if exc.headers else "")
        raw = exc.read(max_bytes + 1)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise N8nError(f"webhook: no response from {url}: {reason} -- the workflow may or may not have run; "
                       "check its executions before trying again", 0, maybe_applied=True) from None
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", "replace")
    data: Any = text
    if "json" in ctype:
        try:
            data = json.loads(text)
        except ValueError:
            pass
    return {"status": status, "body": data, "truncated": truncated}
