"""Optional HTTP access to explicitly shared, revision-pinned vault notes."""

from collections import deque
import hmac
import ipaddress
import json
import re
import threading
import time
from urllib.parse import urlsplit
import uuid

from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from .errors import VaultError
from .imports import sanitize
from .store import scope_name, tokens

MAX_BODY = 65536
MAX_RESPONSE = 16384
SHAREABLE = {"note", "decision", "preference"}


def public_origin(value):
    if value is None:
        return None
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        if (
            parsed.scheme != "https"
            or not host
            or parsed.username
            or parsed.password
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError
        if host == "localhost" or host.endswith((".localhost", ".local")):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or "." not in host:
                raise ValueError
        else:
            if not address.is_global:
                raise ValueError
        return "https://" + parsed.netloc.lower()
    except (TypeError, ValueError) as exc:
        raise VaultError("invalid_gateway_origin") from exc


def validate_gateway(policy, token, origin=None):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,512}", token):
        raise VaultError("invalid_gateway_token")
    if not isinstance(policy, dict) or set(policy) - {"version", "project", "records", "allow_writes"}:
        raise VaultError("invalid_gateway_policy")
    if type(policy.get("version")) is not int or policy["version"] != 1:
        raise VaultError("invalid_gateway_policy")
    project = scope_name(policy.get("project"))
    shares = policy.get("records", {})
    if (
        not isinstance(shares, dict)
        or len(shares) > 500
        or type(policy.get("allow_writes", False)) is not bool
    ):
        raise VaultError("invalid_gateway_policy")
    for rid, revision in shares.items():
        try:
            valid_id = isinstance(rid, str) and str(uuid.UUID(rid)) == rid
        except ValueError:
            valid_id = False
        if not valid_id or type(revision) is not int or not 1 <= revision <= 2147483647:
            raise VaultError("invalid_gateway_policy")
    return {
        "version": 1,
        "project": project,
        "records": dict(shares),
        "allow_writes": policy.get("allow_writes", False),
    }, public_origin(origin)


def openapi_schema(origin=None):
    origin = public_origin(origin)
    string = {"type": "string"}
    search = {
        "type": "object",
        "additionalProperties": False,
        "required": ["query"],
        "properties": {
            "query": {**string, "minLength": 1, "maxLength": 2048},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
        },
    }
    note = {
        "type": "object",
        "additionalProperties": False,
        "required": ["content"],
        "properties": {"content": {**string, "minLength": 1, "maxLength": 10000}},
    }

    def operation(name, description, body=None, status="200"):
        result = {
            "operationId": name,
            "description": description,
            "responses": {
                status: {
                    "description": "JSON result",
                    "content": {"application/json": {"schema": {"type": "object"}}},
                },
                "400": {"description": "Invalid request"},
                "401": {"description": "Bearer authentication required"},
                "403": {"description": "Operation not allowed"},
                "429": {"description": "Request limit exceeded"},
            },
        }
        if body:
            result["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
        return result

    get = operation("memoryGet", "Read an approved revision of a selected note.")
    get["parameters"] = [
        {"name": "id", "in": "path", "required": True, "schema": {**string, "format": "uuid"}},
        {
            "name": "offset",
            "in": "query",
            "schema": {"type": "integer", "minimum": 0, "maximum": 100000, "default": 0},
        },
    ]
    get["responses"]["404"] = {"description": "Record unavailable"}
    result = {
        "openapi": "3.1.0",
        "info": {"title": "Local Memory Bridge", "version": "1"},
        "security": [{"bearerAuth": []}],
        "components": {"securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer"}}},
        "paths": {
            "/v1/search": {"post": operation("memorySearch", "Search explicitly shared notes only.", search)},
            "/v1/records/{id}": {"get": get},
            "/v1/notes": {
                "post": operation("memorySave", "Create a proposed note, when locally enabled.", note, "201")
            },
        },
    }
    if origin:
        result["servers"] = [{"url": origin}]
    return result


class RequestError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def _error(status, code):
    return JSONResponse({"error": code}, status_code=status, headers={"Cache-Control": "no-store"})


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def read_gateway_policy(path):
    if path.is_symlink() or path.stat().st_size > MAX_BODY:
        raise VaultError("invalid_gateway_policy")
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=_unique_object)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise VaultError("invalid_gateway_policy") from exc


def _reject_constant(value):
    raise ValueError


async def _body(request, allowed):
    if request.query_params:
        raise RequestError(400, "invalid_request")
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise RequestError(415, "json_required")
    length = request.headers.get("content-length")
    if length is not None:
        try:
            length = int(length)
            if length < 0:
                raise ValueError
        except ValueError:
            raise RequestError(400, "invalid_request") from None
        if length > MAX_BODY:
            raise RequestError(413, "request_too_large")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            raise RequestError(413, "request_too_large")
        chunks.append(chunk)
    try:
        data = json.loads(b"".join(chunks), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise RequestError(400, "invalid_request") from None
    if not isinstance(data, dict) or set(data) - set(allowed):
        raise RequestError(400, "invalid_request")
    return data


class GatewayGuard:
    def __init__(self, app, token, origin, requests_per_minute):
        self.app, self.token, self.origin = app, token.encode(), origin
        self.public_host = urlsplit(origin).netloc if origin else None
        self.limit, self.calls, self.public_calls, self.lock = (
            requests_per_minute,
            deque(),
            deque(),
            threading.Lock(),
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)

        async def safe_send(message):
            if message["type"] == "http.response.start":
                message = {
                    **message,
                    "headers": [
                        (key, value)
                        for key, value in message["headers"]
                        if key.lower() not in {b"cache-control", b"x-content-type-options"}
                    ]
                    + [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")],
                }
            await send(message)

        try:
            parsed = urlsplit("http://" + headers.get("host", ""))
            local = parsed.hostname in {"127.0.0.1", "localhost"}
            if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
                raise ValueError
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError
            if not local and parsed.netloc.lower() != self.public_host:
                raise ValueError
            if headers.get("origin") and headers["origin"] != self.origin:
                raise ValueError
        except ValueError:
            return await _error(403, "origin_not_allowed")(scope, receive, safe_send)
        schema = scope["path"] == "/openapi.json" and scope["method"] == "GET"
        authenticated = hmac.compare_digest(
            headers.get("authorization", "").encode(), b"Bearer " + self.token
        )
        calls = self.public_calls if schema or not authenticated else self.calls
        limit = 60 if schema or not authenticated else self.limit
        with self.lock:
            now = time.monotonic()
            while calls and calls[0] <= now - 60:
                calls.popleft()
            limited = len(calls) >= limit
            if not limited:
                calls.append(now)
        if limited:
            return await _error(429, "rate_limited")(scope, receive, safe_send)
        if not schema and not authenticated:
            return await _error(401, "authentication_required")(scope, receive, safe_send)
        await self.app(scope, receive, safe_send)


def build_gateway(vault, policy, token, public_origin=None, *, requests_per_minute=60):
    policy, origin = validate_gateway(policy, token, public_origin)
    if type(requests_per_minute) is not int or not 1 <= requests_per_minute <= 600:
        raise VaultError("invalid_gateway_rate")
    project, shares = policy["project"], policy["records"]

    def approved(rid):
        if rid not in shares:
            return None
        try:
            item = vault.get(project, rid)
        except VaultError as exc:
            if str(exc) == "record_unavailable":
                return None
            raise
        return item if item["revision"] == shares[rid] and item["kind"] in SHAREABLE else None

    def view(item, offset=0):
        content = item["content"][offset : offset + 1500]
        end = offset + len(content)
        return {
            "id": item["id"],
            "revision": item["revision"],
            "kind": item["kind"],
            "content": content,
            "next_offset": end if end < len(item["content"]) else None,
        }

    async def dispatch(request):
        try:
            if request.url.path == "/openapi.json":
                return JSONResponse(openapi_schema(origin))
            if request.url.path == "/v1/search":
                data = await _body(request, {"query", "limit"})
                query, limit = data.get("query"), data.get("limit", 5)
                if (
                    not isinstance(query, str)
                    or not query.strip()
                    or len(query) > 2048
                    or type(limit) is not int
                    or not 1 <= limit <= 20
                ):
                    raise RequestError(400, "invalid_request")
                words = tokens(query)
                if not words or len(words) > 30:
                    raise RequestError(400, "invalid_request")
                records = []
                for rid in shares:
                    item = approved(rid)
                    if item and words <= tokens(item["content"]):
                        records.append(view(item))
                        if len(records) > limit:
                            break
                result = {"records": records[:limit], "truncated": len(records) > limit}
                while len(json.dumps(result, ensure_ascii=False).encode()) > MAX_RESPONSE:
                    result["records"].pop()
                    result["truncated"] = True
                return JSONResponse(result)
            if request.url.path == "/v1/notes":
                if not policy["allow_writes"]:
                    raise RequestError(403, "writes_disabled")
                data = await _body(request, {"content"})
                content = data.get("content")
                if not isinstance(content, str) or not content.strip() or len(content) > 10000:
                    raise RequestError(400, "invalid_request")
                cleaned, sensitive = sanitize(content)
                item = vault.save(project, cleaned, kind="note", client="muse_app", quarantine=sensitive)
                return JSONResponse(
                    {"id": item["id"], "revision": item["revision"], "quarantined": sensitive},
                    status_code=201,
                )
            if set(request.query_params) - {"offset"} or len(request.query_params.getlist("offset")) > 1:
                raise RequestError(400, "invalid_request")
            try:
                offset = int(request.query_params.get("offset", "0"))
                if not 0 <= offset <= 100000:
                    raise ValueError
            except ValueError:
                raise RequestError(400, "invalid_request") from None
            item = approved(request.path_params["id"])
            if item is None:
                raise RequestError(404, "record_unavailable")
            return JSONResponse({"record": view(item, offset)})
        except RequestError as exc:
            return _error(exc.status, exc.code)
        except Exception:
            return _error(500, "operation_failed")

    app = Starlette(
        routes=[
            Route("/openapi.json", dispatch),
            Route("/v1/search", dispatch, methods=["POST"]),
            Route("/v1/records/{id}", dispatch),
            Route("/v1/notes", dispatch, methods=["POST"]),
        ]
    )
    app.router.redirect_slashes = False
    return GatewayGuard(app, token, origin, requests_per_minute)
