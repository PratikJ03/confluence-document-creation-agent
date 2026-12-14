"""Persist browser sessions and OAuth transactions without a process-local token cache."""

import hashlib
import secrets
import time
from dataclasses import asdict, dataclass
from functools import lru_cache
from uuid import uuid4
from fastapi import HTTPException
from backend import config
from backend.state import StateStore
from backend.document_service import create_document_service
from integrations.atlassian.auth_atlassian import (
    AtlassianAuthManager,
    AtlassianSession,
    AuthState,
)

SESSION_TTL = 8 * 60 * 60
OAUTH_TTL = 10 * 60


@lru_cache(maxsize=1)
def state_store():
    return StateStore(config.APP_STATE_DIRECTORY)


def owner_id(token):
    return hashlib.sha256(token.encode()).hexdigest()


def restore_auth(data):
    auth = AtlassianAuthManager(auto_load_saved=False)
    if data:
        auth.session = AtlassianSession(**data)
        auth.state = AuthState.AUTHENTICATED
    return auth


@dataclass
class Session:
    owner: str
    epoch: str
    runtime_session_id: str
    auth: AtlassianAuthManager

    @property
    def orchestrator(self):
        return create_document_service(session_id=self.runtime_session_id)


def create_session():
    token = secrets.token_urlsafe(32)
    state_store().put(
        "session",
        owner_id(token),
        {
            "epoch": secrets.token_hex(16),
            "runtime_session_id": str(uuid4()),
            "auth": None,
        },
        SESSION_TTL,
    )
    return token


def session_for(token):
    if not token:
        raise HTTPException(401, "Session expired. Refresh the application.")
    owner = owner_id(token)
    data = state_store().mutate("session", owner, lambda value: True, ttl=SESSION_TTL)
    if not data:
        raise HTTPException(401, "Session expired. Refresh the application.")
    return Session(
        owner, data["epoch"], data["runtime_session_id"], restore_auth(data["auth"])
    )


def save_auth(session, auth):
    def update(data):
        if data["epoch"] != session.epoch:
            return False
        data["auth"] = asdict(auth.session) if auth.session else None
        data["epoch"] = secrets.token_hex(16)
        return True

    if not state_store().mutate("session", session.owner, update):
        raise HTTPException(409, "Authentication changed. Connect your account again.")


class SessionAuth:
    def __init__(self, owner, epoch, deadline):
        self.owner = owner
        self.epoch = epoch
        self.deadline = deadline

    def get_auth_header(self):
        data = state_store().get("session", self.owner)
        if not data or data["epoch"] != self.epoch or time.time() >= self.deadline:
            raise RuntimeError("Authentication changed. Prepare a new action.")
        return restore_auth(data["auth"]).get_auth_header()
