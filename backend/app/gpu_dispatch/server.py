"""ASGI worker routes. Mount on an existing FastAPI app at /gpu or serve behind TLS."""
import asyncio
import hmac
import json
import os
import re
import sqlite3

from .result_schema import MAX_BODY
from .store import Conflict, Queue


class TooLarge(ValueError):
    pass


async def json_body(receive, headers, limit):
    if headers.get(b"content-type", b"").split(b";")[0].strip().lower() != b"application/json":
        raise ValueError("Expected JSON")
    if b"content-length" in headers:
        size = int(headers[b"content-length"])
        if not 0 <= size <= limit:
            raise TooLarge()
    data = bytearray()
    while True:
        message = await receive()
        if message["type"] != "http.request":
            raise ConnectionAbortedError()
        block = message.get("body", b"")
        if len(data) + len(block) > limit:
            raise TooLarge()
        data.extend(block)
        if not message.get("more_body", False):
            break
    return json.loads(data)


async def answer(send, status, data=None):
    body = b"" if data is None else json.dumps(data, separators=(",", ":")).encode()
    headers = [(b"cache-control", b"no-store")]
    if data is not None:
        headers.extend([(b"content-length", str(len(body)).encode()), (b"content-type", b"application/json")])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def create_app(queue, worker_token):
    if not isinstance(worker_token, str) or not worker_token.isascii() or len(worker_token) < 32:
        raise ValueError("Configure a random worker credential of at least 32 ASCII characters")
    expected = b"Bearer " + worker_token.encode("ascii")

    async def app(scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        raw = [(k.lower(), v) for k, v in scope["headers"]]
        headers = dict(raw)
        if (sum(k == b"authorization" for k, v in raw) != 1
                or not hmac.compare_digest(headers.get(b"authorization", b""), expected)):
            return await answer(send, 401, {"detail": "unauthorized"})
        path = scope["path"]
        mount = scope.get("root_path", "").rstrip("/")
        if mount and path.startswith(mount + "/"):
            path = path[len(mount):]
        if path.startswith("/gpu/"):
            path = path[4:]
        elif not mount:
            return await answer(send, 404, {"detail": "unknown_route"})
        match = re.fullmatch(r"/jobs/([a-f0-9]{32})/(source|heartbeat|result|failure)", path)
        method = scope["method"]
        try:
            if path == "/jobs/claim" and method == "POST":
                if await json_body(receive, headers, 256) != {}:
                    raise ValueError("Empty object required")
                lease = await asyncio.to_thread(queue.claim)
                return await answer(send, 200 if lease else 204, lease)
            if match is None:
                return await answer(send, 404, {"detail": "unknown_route"})
            job, action = match.groups()
            if method != ("GET" if action == "source" else "POST"):
                return await answer(send, 405, {"detail": "method_not_allowed"})
            token = headers.get(b"x-lease-token", b"")
            if (sum(k == b"x-lease-token" for k, v in raw) != 1
                    or not re.fullmatch(rb"[A-Za-z0-9_-]{1,256}", token)):
                raise Conflict()
            token = token.decode("ascii")
            if action == "source":
                stream, size = await asyncio.to_thread(queue.source, job, token)
            else:
                payload = await json_body(receive, headers, MAX_BODY if action == "result" else 512)
                if action == "heartbeat":
                    if payload != {}:
                        raise ValueError("Empty object required")
                    result = await asyncio.to_thread(queue.heartbeat, job, token)
                elif action == "failure":
                    result = await asyncio.to_thread(queue.fail, job, token, payload)
                else:
                    result = await asyncio.to_thread(queue.complete, job, token, payload)
                return await answer(send, 200, result)
        except TooLarge:
            return await answer(send, 413, {"detail": "body_too_large"})
        except Conflict:
            return await answer(send, 409, {"detail": "lease_or_result_conflict"})
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return await answer(send, 422, {"detail": "invalid_request"})
        except ConnectionAbortedError:
            return
        except (OSError, sqlite3.Error):
            return await answer(send, 503, {"detail": "storage_unavailable"})
        # The worker verifies the expected length and SHA-256 before decoding.
        with stream:
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"video/mp4"), (b"cache-control", b"no-store"), (b"content-length", str(size).encode())]})
            while block := await asyncio.to_thread(stream.read, 512 * 1024):
                await send({"type": "http.response.body", "body": block, "more_body": True})
            await send({"type": "http.response.body", "body": b""})
    return app


def from_env():
    """Uvicorn factory: uvicorn gpu_dispatch.server:from_env --factory --host 127.0.0.1."""
    return create_app(Queue(os.environ["DOROROK_QUEUE_DB"], os.environ["DOROROK_UPLOAD_ROOT"]),
                      os.environ["DOROROK_WORKER_TOKEN"])
