"""Request limits, service authentication, and content-free CloudWatch EMF events."""

import contextvars
import hmac
import json
import threading
import time
from uuid import uuid4
from backend import config

request_id = contextvars.ContextVar("request_id", default=None)


def emit_metric(service, event, **metrics):
    document = {
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": "DocumentAgent",
                    "Dimensions": [["Service", "Environment"]],
                    "Metrics": [
                        {
                            "Name": name,
                            "Unit": "Milliseconds" if name == "DurationMs" else "Count",
                        }
                        for name in metrics
                    ],
                }
            ],
        },
        "Service": service,
        "Environment": config.APP_ENV,
        "Event": event,
        "RequestId": request_id.get(),
        **metrics,
    }
    print(json.dumps(document), flush=True)


class OperationsMiddleware:
    def __init__(self, app, service):
        self.app, self.service = app, service
        self.key = config.BACKEND_API_KEY if service == "backend" else ""
        if config.APP_ENV not in {"development", "production"}:
            raise ValueError("APP_ENV must be development or production.")
        if (
            config.APP_ENV == "production"
            and service == "backend"
            and "agentcore" in {config.DOCUMENT_EXECUTION, config.WRITE_EXECUTION}
            and config.AGENTCORE_QUALIFIER == "DEFAULT"
        ):
            raise ValueError("Production backend must use a named AGENTCORE_QUALIFIER.")
        if (
            config.APP_ENV == "production"
            and service == "backend"
            and len(self.key) < 32
        ):
            raise ValueError(
                "Production backend requires BACKEND_API_KEY of at least 32 characters."
            )
        if config.MAX_REQUEST_BYTES <= 0 or config.MAX_CONCURRENT_OPERATIONS <= 0:
            raise ValueError("Request and concurrency limits must be positive.")
        self.limit = config.MAX_REQUEST_BYTES
        self.slots = threading.BoundedSemaphore(config.MAX_CONCURRENT_OPERATIONS)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        identifier = uuid4().hex
        token = request_id.set(identifier)
        started = time.perf_counter()
        status = 500
        acquired = False
        health = scope["path"] in {"/health", "/ping"}

        async def response(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = list(message.get("headers", [])) + [
                    (b"x-request-id", identifier.encode()),
                    (b"cache-control", b"no-store"),
                ]
            await send(message)

        async def reject(code, detail):
            await response(
                {
                    "type": "http.response.start",
                    "status": code,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await response(
                {
                    "type": "http.response.body",
                    "body": json.dumps({"detail": detail}).encode(),
                }
            )

        try:
            headers = dict(scope.get("headers", []))
            if self.key and not health:
                supplied = headers.get(b"x-api-key", b"")
                if not hmac.compare_digest(supplied, self.key.encode()):
                    return await reject(401, "Backend authentication required.")
            try:
                length = int(headers.get(b"content-length", b"0"))
                if length < 0:
                    raise ValueError
            except ValueError:
                return await reject(400, "Invalid content length.")
            if length > self.limit:
                return await reject(413, "Request exceeds the configured size limit.")
            # Bound the actual body too, including requests without Content-Length.
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    status = 499
                    return
                body.extend(message.get("body", b""))
                if len(body) > self.limit:
                    return await reject(
                        413, "Request exceeds the configured size limit."
                    )
                if not message.get("more_body", False):
                    break
            if not health:
                acquired = self.slots.acquire(blocking=False)
                if not acquired:
                    return await reject(429, "Service busy. Wait before trying again.")
            delivered = False

            async def buffered_receive():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {
                        "type": "http.request",
                        "body": bytes(body),
                        "more_body": False,
                    }
                return await receive()

            await self.app(scope, buffered_receive, response)
        finally:
            if acquired:
                self.slots.release()
            if not health:
                emit_metric(
                    self.service,
                    "request_completed",
                    RequestCount=1,
                    ErrorCount=int(status >= 500),
                    ClientErrorCount=int(400 <= status < 500),
                    DurationMs=round((time.perf_counter() - started) * 1000, 2),
                )
            request_id.reset(token)
