"""Small demo identity registry. Credentials stay in environment configuration."""
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass

from .store import IDENTIFIER, Problem


@dataclass(frozen=True)
class Actor:
    name: str
    workspace: str
    role: str
    token_hash: bytes
    personal: bool = False


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def identities():
    try:
        settings = json.loads(os.environ["TRACEGRAPH_USERS"])
        if not isinstance(settings, list) or not 1 <= len(settings) <= 30:
            raise ValueError
        actors = []
        for item in settings:
            if not isinstance(item, dict):
                raise ValueError
            name, workspace, role = (item[key] for key in ("name", "workspace", "role"))
            if not (IDENTIFIER.fullmatch(name) and IDENTIFIER.fullmatch(workspace) and role in {"admin", "analyst"}):
                raise ValueError
            if "token_sha256" in item and "token" not in item:
                value = item["token_sha256"]
                if not re.fullmatch(r"[0-9a-f]{64}", value):
                    raise ValueError
                token_hash = bytes.fromhex(value)
            elif "token" in item and "token_sha256" not in item:
                token = item["token"]
                if not (isinstance(token, str) and token.isascii() and token.isprintable()
                        and 24 <= len(token) <= 128 and not any(char.isspace() for char in token)):
                    raise ValueError
                token_hash = digest(token)
            else:
                raise ValueError
            actors.append(Actor(name, workspace, role, token_hash))
        if len({entry.token_hash for entry in actors}) != len(actors):
            raise ValueError
        if len({(entry.workspace, entry.name) for entry in actors}) != len(actors):
            raise ValueError
        return actors
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("Set TRACEGRAPH_USERS to a valid JSON identity registry.") from None


def authenticate(actors, token):
    presented = digest(token) if token and len(token) <= 128 else digest("")
    match = None
    for actor in actors:
        if hmac.compare_digest(presented, actor.token_hash):
            match = actor
    if match is None:
        raise Problem(401, "unauthenticated", "Sign in or provide a valid bearer token.")
    return match


def authorize(actor, workspace=None, *, admin=False, operator=False):
    if workspace is not None and workspace != actor.workspace:
        raise Problem(404, "not_found", "Workspace not found.")
    if admin and actor.role != "admin":
        raise Problem(403, "forbidden", "This action requires an administrator.")
    if operator and (actor.personal or actor.role != "admin"):
        raise Problem(403, "forbidden", "This action requires a configured workspace administrator.")
