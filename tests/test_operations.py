import asyncio
import json
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from backend import config
from backend.operations import OperationsMiddleware


def service():
    app = FastAPI()
    app.add_middleware(OperationsMiddleware, service="backend")

    @app.post("/echo")
    def echo():
        return {"ok": True}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app


def test_production_requires_service_key(monkeypatch):
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "BACKEND_API_KEY", "")
    with pytest.raises(ValueError, match="BACKEND_API_KEY"):
        with TestClient(service()):
            pass


def test_key_is_required_and_telemetry_does_not_log_content(monkeypatch, capsys):
    key = "private-service-key-" + "x" * 32
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "BACKEND_API_KEY", key)
    with TestClient(service()) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/echo", json={}).status_code == 401
        result = client.post(
            "/echo",
            json={"access_token": "private-user-token"},
            headers={"X-Api-Key": key},
        )
        assert result.status_code == 200
        assert len(result.headers["x-request-id"]) == 32
        assert result.headers["cache-control"] == "no-store"
    output = capsys.readouterr().out
    assert (
        key not in output
        and "private-user-token" not in output
        and "/echo" not in output
    )
    metric = json.loads(output.splitlines()[-1])
    assert metric["RequestCount"] == 1
    assert metric["_aws"]["CloudWatchMetrics"][0]["Dimensions"] == [
        ["Service", "Environment"]
    ]


def test_oversized_stream_is_rejected_before_handler(monkeypatch):
    monkeypatch.setattr(config, "MAX_REQUEST_BYTES", 32)
    client = TestClient(service())
    assert client.post("/echo", content=b"x" * 33).status_code == 413
    assert client.post("/echo", content=iter([b"a" * 20, b"b" * 20])).status_code == 413
    assert client.post("/echo", content=b"small").status_code == 200


def test_concurrency_limit_releases_slot_after_request(monkeypatch):
    monkeypatch.setattr(config, "MAX_CONCURRENT_OPERATIONS", 1)

    async def run():
        app = FastAPI()
        app.add_middleware(OperationsMiddleware, service="backend")
        entered = asyncio.Event()
        finish = asyncio.Event()

        @app.get("/slow")
        async def slow():
            entered.set()
            await finish.wait()
            return {"ok": True}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = asyncio.create_task(client.get("/slow"))
            await entered.wait()
            assert (await client.get("/slow")).status_code == 429
            finish.set()
            assert (await first).status_code == 200
            assert (await client.get("/slow")).status_code == 200

    asyncio.run(run())


def test_production_refuses_automatically_moving_default_endpoint(monkeypatch):
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "BACKEND_API_KEY", "x" * 40)
    monkeypatch.setattr(config, "DOCUMENT_EXECUTION", "agentcore")
    monkeypatch.setattr(config, "AGENTCORE_QUALIFIER", "DEFAULT")
    with pytest.raises(ValueError, match="named AGENTCORE_QUALIFIER"):
        with TestClient(service()):
            pass
