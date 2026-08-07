"""AgentMemories Add/Search contract over the existing memory kernel.

The official evaluator sends message batches to Add and later asks Search for
ranked memory evidence. This module only translates that wire contract; storage,
index construction, retrieval, and user isolation remain in the existing kernel.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_CORE_DIR = _REPOSITORY_ROOT / "bootstrap" / "core"
_SRC_DIR = _REPOSITORY_ROOT / "src"
for import_root in (_CORE_DIR, _SRC_DIR):
    import_path = str(import_root)
    while import_path in sys.path:
        sys.path.remove(import_path)
    sys.path.insert(0, import_path)

from profiles import OFFLINE, load_config  # noqa: E402
from server import Server  # noqa: E402

_TENANT_ID = "agentmemories-evaluation"
_DEFAULT_TOP_K = 100
_DEFAULT_MAX_TOP_K = 100
_DEFAULT_MAX_BODY_BYTES = 64 * 1024 * 1024


class CompetitionError(Exception):
    """An expected HTTP contract error."""

    def __init__(self, status: int, message: str, *, kind: str = "BadRequest") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.kind = kind


def _required_string(payload: dict[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CompetitionError(400, f"{field} must be a non-empty string")
    return value


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _role_content(role: str, content: str) -> str:
    canonical_role = role.strip().lower()
    prefix = f"[{canonical_role}]:"
    if content.lstrip().lower().startswith(prefix):
        return content
    return f"{prefix} {content}"


def _timestamp_iso(value: Any, index: int) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CompetitionError(400, f"messages[{index}].timestamp must be Unix milliseconds")
    try:
        return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        raise CompetitionError(
            400, f"messages[{index}].timestamp is outside the supported range"
        ) from None


def _fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class CompetitionService:
    """Synchronous Add/Search adapter with retry-safe request IDs.

    Requests are dispatched directly to the kernel, matching the original HTTP
    surface's ``ThreadingHTTPServer`` concurrency behavior.
    """

    def __init__(self, native_server: Server) -> None:
        self._native = native_server
        self._completed_adds: dict[str, tuple[str, dict[str, Any]]] = {}
        competition = native_server.config.settings.get("competition", {})
        if not isinstance(competition, dict):
            competition = {}
        self._add_infer = _truthy(competition.get("add_infer", False))
        self._add_middle = _truthy(competition.get("add_middle", False))
        if self._add_middle and not self._add_infer:
            raise ValueError("competition.add_middle requires competition.add_infer")
        self._canonicalize_roles = _truthy(competition.get("canonicalize_roles", False))
        self._max_top_k = int(competition.get("max_top_k", _DEFAULT_MAX_TOP_K))
        if self._max_top_k < 1:
            raise ValueError("competition.max_top_k must be positive")

    @property
    def profile(self) -> str:
        return self._native.config.profile

    @classmethod
    def build_configured(
        cls,
        layers: list[dict[str, Any]] | None = None,
    ) -> "CompetitionService":
        """Build the competition adapter from layers stacked on ``OFFLINE``."""
        return cls(Server.build(load_config([OFFLINE, *(layers or [])])))

    @classmethod
    def build_offline(cls) -> "CompetitionService":
        return cls.build_configured()

    def add(self, payload: dict[str, Any]) -> dict[str, Any]:
        request_id = _required_string(payload, "request_id")
        user_id = _required_string(payload, "user_id")
        session_id = _required_string(payload, "session_id")
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            raise CompetitionError(400, "messages must be a non-empty array")

        items: list[dict[str, Any]] = []
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                raise CompetitionError(400, f"messages[{index}] must be an object")
            role = _required_string(message, "role")
            content = _required_string(message, "content")
            timestamp = message.get("timestamp")
            occurred_at = _timestamp_iso(timestamp, index)
            memory_content = _role_content(role, content) if self._canonicalize_roles else content
            metadata = {
                "request_id": request_id,
                "session_id": session_id,
                "role": role,
                "timestamp": timestamp,
                "message_index": index,
            }
            if self._add_infer:
                write_id = f"{request_id}:{index}"
                metadata.update(
                    {
                        "infer": "true",
                        **({"middle": "true"} if self._add_middle else {}),
                        "write_id": write_id,
                        "seed_key": f"{user_id}/{session_id}/{write_id}",
                        "observation_date": occurred_at[:10] if occurred_at else "",
                    }
                )
            item = {
                "content": memory_content,
                "sequence": index,
                "idempotency_key": f"{request_id}:{index}",
                "metadata": metadata,
            }
            if occurred_at is not None:
                item["occurred_at"] = occurred_at
            items.append(item)

        payload_fingerprint = _fingerprint(payload)
        response = {
            "success": True,
            "request_id": request_id,
            "user_id": user_id,
            "session_id": session_id,
        }

        completed = self._completed_adds.get(request_id)
        if completed is not None:
            previous_fingerprint, previous_response = completed
            if previous_fingerprint != payload_fingerprint:
                raise CompetitionError(
                    409,
                    "request_id was already used with a different Add payload",
                    kind="Conflict",
                )
            return dict(previous_response)

        status, body = self._native.dispatch(
            "batch_add",
            {
                "defaults": {
                    "tenant_id": _TENANT_ID,
                    "scope": user_id,
                    "stream_id": session_id,
                    "metadata": {
                        "request_id": request_id,
                        "session_id": session_id,
                    },
                },
                "items": items,
                "continue_on_error": False,
            },
        )
        outcomes = body.get("outcomes", []) if isinstance(body, dict) else []
        if status != 200 or len(outcomes) != len(items) or any(
            not item.get("ok") for item in outcomes if isinstance(item, dict)
        ):
            message = body.get("message") or body.get("error") or "native Add failed"
            raise CompetitionError(
                status if 400 <= status < 500 else 500,
                str(message),
                kind="NativeAddError",
            )
        if any(not isinstance(item, dict) for item in outcomes):
            raise CompetitionError(
                500,
                "native Add returned malformed outcomes",
                kind="InternalError",
            )

        self._completed_adds[request_id] = (payload_fingerprint, dict(response))
        return response

    def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        query = _required_string(payload, "query")
        user_id = _required_string(payload, "user_id")
        options = payload.get("options")
        if options is not None and (
            not isinstance(options, list) or any(not isinstance(value, str) for value in options)
        ):
            raise CompetitionError(400, "options must be an array of strings when provided")

        top_k = payload.get("top_k", _DEFAULT_TOP_K)
        if isinstance(top_k, bool) or not isinstance(top_k, int):
            raise CompetitionError(400, "top_k must be an integer")
        if not 1 <= top_k <= self._max_top_k:
            raise CompetitionError(400, f"top_k must be between 1 and {self._max_top_k}")

        # The evaluator's options are intentionally not added to the query: Search
        # returns memory evidence, never an option-derived answer.
        status, body = self._native.dispatch(
            "search",
            {
                "tenant_id": _TENANT_ID,
                "scope": user_id,
                "query": query,
                "k": top_k,
            },
        )
        if status != 200:
            message = body.get("message") or body.get("error") or "native Search failed"
            raise CompetitionError(
                status if 400 <= status < 500 else 500,
                str(message),
                kind="NativeSearchError",
            )

        hits = body.get("hits", [])
        if not isinstance(hits, list):
            raise CompetitionError(
                500,
                "native Search returned malformed hits",
                kind="InternalError",
            )
        data = []
        for hit in hits[:top_k]:
            if not isinstance(hit, dict):
                continue
            data.append(
                {
                    "id": str(hit.get("item_id", "")),
                    "content": str(hit.get("content", "")),
                    "score": float(hit.get("score", 0.0)),
                }
            )
        return {"data": data}


class CompetitionHttpServer(ThreadingHTTPServer):
    """Thread-per-request transport; state is held by one service instance."""

    daemon_threads = True
    allow_reuse_address = True


def _handler_class(service: CompetitionService, max_body_bytes: int):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentMemoriesAdapter/1.0"

        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _read_json(self) -> dict[str, Any]:
            raw_length = self.headers.get("Content-Length")
            if raw_length is None:
                raise CompetitionError(411, "Content-Length is required")
            try:
                length = int(raw_length)
            except ValueError:
                raise CompetitionError(400, "Content-Length must be an integer") from None
            if length < 0:
                raise CompetitionError(400, "Content-Length must not be negative")
            if length > max_body_bytes:
                raise CompetitionError(413, "request body is too large", kind="PayloadTooLarge")
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CompetitionError(400, f"invalid JSON body: {exc}") from None
            if not isinstance(payload, dict):
                raise CompetitionError(400, "JSON body must be an object")
            return payload

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path.rstrip("/") or "/"
            if path in {"/health", "/healthz"}:
                self._send(200, {"status": "ok", "profile": service.profile})
            elif path == "/":
                self._send(200, {"service": "agent-memory", "add": "/add", "search": "/search"})
            else:
                self._send(404, {"error": "NotFound", "message": path})

        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path.rstrip("/") or "/"
            try:
                payload = self._read_json()
                if path in {"/add", "/v1/add"}:
                    body = service.add(payload)
                elif path in {"/search", "/v1/search"}:
                    body = service.search(payload)
                else:
                    self._send(404, {"error": "NotFound", "message": path})
                    return
                self._send(200, body)
            except CompetitionError as exc:
                self._send(exc.status, {"error": exc.kind, "message": exc.message})
            except Exception as exc:  # keep implementation details out of evaluator responses
                sys.stderr.write(f"unhandled request error: {type(exc).__name__}: {exc}\n")
                sys.stderr.flush()
                self._send(500, {"error": "InternalError", "message": "internal server error"})

        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("ACCESS_LOG", "").lower() in {"1", "true", "yes"}:
                super().log_message(format, *args)

    return Handler


def make_http_server(
    service: CompetitionService,
    host: str = "0.0.0.0",
    port: int = 8000,
) -> CompetitionHttpServer:
    max_body_bytes = int(os.environ.get("MAX_BODY_BYTES", str(_DEFAULT_MAX_BODY_BYTES)))
    return CompetitionHttpServer((host, port), _handler_class(service, max_body_bytes))
