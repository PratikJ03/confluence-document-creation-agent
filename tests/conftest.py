import pytest
from backend import config
from backend.sessions import state_store


@pytest.fixture(autouse=True)
def isolated_application_state(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "APP_STATE_DIRECTORY", str(tmp_path / "state"))
    monkeypatch.setattr(config, "WRITE_EXECUTION", "local")
    state_store.cache_clear()
    yield
    state_store.cache_clear()
