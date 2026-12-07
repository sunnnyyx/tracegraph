"""HTTP API with request limits and workspace-aware authorization."""
import logging
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from hmac import compare_digest
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, File, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException

from . import evaluation, ingest
from .accounts import Accounts, COOKIE, SESSION_SECONDS, account_origin
from .answers import grounded_answer, groq_available
from .auth import Actor, authenticate, authorize, digest, identities
from .bucket_backup import snapshot_accounts_to_bucket, snapshot_to_bucket
from .embeddings import load_embedder, semantic_available
from .operations import Metrics, RateLimits, read_only, setting
from .query import Question, feedback, investigate, query_result, search
from .store import MAX_UPLOAD, Problem, Store, chunk_chars, data_dir, new_id

LOG = logging.getLogger("tracegraph.api")
bearer = HTTPBearer(auto_error=False)
api = APIRouter(prefix="/api/v1")
eval_lock = Lock()
backup_lock = Lock()


@asynccontextmanager
async def lifespan(app):
    app.state.actors = identities()
    app.state.read_only = read_only()
    app.state.search_limit = setting("TRACEGRAPH_SEARCH_PER_MINUTE", 60)
    app.state.query_limit = setting("TRACEGRAPH_QUERY_PER_MINUTE", 30)
    app.state.auth_limit = setting("TRACEGRAPH_AUTH_FAILURES_PER_MINUTE", 15)
    app.state.answer_limit = setting("TRACEGRAPH_ANSWERS_PER_MINUTE", 5)
    app.state.rate_limits = RateLimits()
    app.state.metrics = Metrics()
    app.state.account_origin = account_origin()
    if app.state.account_origin and not app.state.read_only and not getattr(app.state, "embedded_worker", False):
        raise RuntimeError("Start the API with --with-worker when password accounts are enabled.")
    app.state.account_capacity = setting("TRACEGRAPH_ACCOUNT_CAPACITY", 8)
    accounts = Accounts(data_dir())
    app.state.accounts = accounts
    app.state.stores = {
        workspace: Store(data_dir(), workspace) for workspace in {actor.workspace for actor in app.state.actors}
    }
    if app.state.account_origin or accounts.path.exists():
        accounts.migrate()
        personal = accounts.stores()
        if personal.keys() & app.state.stores.keys():
            raise RuntimeError("An account workspace collides with the configured identity registry.")
        app.state.stores.update(personal)
    for store in app.state.stores.values():
        store.migrate()
    directory = os.getenv("TRACEGRAPH_EMBEDDER_DIR")
    if directory:
        load_embedder(directory)
    if getattr(app.state, "embedded_worker", False) and not app.state.read_only:
        stop = Event()
        worker = Thread(
            name="tracegraph-ingestion",
            target=ingest.worker,
            args=(lambda: tuple(app.state.stores.values()),),
            kwargs={"chunk_chars": chunk_chars(), "stop": stop},
        )
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()
    else:
        yield


app = FastAPI(title="TraceGraph", version="1.0.0", lifespan=lifespan)
web = Path(__file__).with_name("web")
app.mount("/assets", StaticFiles(directory=web / "assets"), name="web-assets")


@app.get("/", include_in_schema=False)
def investigation_ui():
    return FileResponse(web / "index.html", headers={
        "Cache-Control": "no-cache",
        "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
    })


def error_response(request, status, code, message):
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else {}
    return JSONResponse(
        {"error": {"code": code, "message": message}, "request_id": request.state.request_id},
        status_code=status, headers=headers,
    )


@app.middleware("http")
async def request_data(request, call_next):
    request.state.request_id = new_id()
    start = time.perf_counter()
    try:
        if (request.method in {"POST", "PUT", "PATCH", "DELETE"}
                and request.cookies.get(COOKIE) and "authorization" not in request.headers):
            require_account_origin(request)
        if request.app.state.read_only and (
            request.method in {"PUT", "PATCH", "DELETE"} or (
                request.method == "POST" and request.url.path not in {"/api/v1/search", "/api/v1/queries"}
            )
        ):
            raise Problem(403, "read_only", "This workspace is in read-only mode.")
        if request.method == "POST":
            declared = request.headers.get("content-length", "")
            limit = MAX_UPLOAD + 32_768 if request.url.path.endswith("/documents") else 16_384
            if request.headers.get("transfer-encoding") or not declared.isascii() or not declared.isdecimal() or len(declared) > 10:
                raise Problem(411, "length_required", "Send a valid Content-Length header.")
            if int(declared) > limit:
                raise Problem(413, "body_limit", "The request body is too large.")
        response = await call_next(request)
    except Problem as error:
        response = error_response(request, error.status, error.code, str(error))
    except Exception as error:
        LOG.error("event=request_error request=%s type=%s", request.state.request_id, type(error).__name__)
        response = error_response(request, 500, "internal_error", "The request could not be completed.")
    response.headers["X-Request-ID"] = request.state.request_id
    if response.status_code == 429:
        response.headers["Retry-After"] = "60"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/") or request.url.path == "/metrics":
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    route = getattr(request.scope.get("route"), "path", "unmatched")
    elapsed = time.perf_counter() - start
    request.app.state.metrics.observe(route, response.status_code, elapsed)
    LOG.info("HTTP request", extra={"fields": {
        "event": "http_request", "request_id": request.state.request_id, "method": request.method,
        "route": route, "status": response.status_code, "elapsed_ms": round(elapsed * 1000, 2),
    }})
    return response


@app.exception_handler(Problem)
async def handle_problem(request, error):
    return error_response(request, error.status, error.code, str(error))


@app.exception_handler(RequestValidationError)
async def handle_validation(request, _):
    return error_response(request, 422, "invalid_input", "Check the request fields against the API schema.")


@app.exception_handler(HTTPException)
async def handle_http(request, error):
    return error_response(request, error.status_code, "http_error", "The requested operation is unavailable.")


@app.exception_handler(sqlite3.OperationalError)
async def handle_storage(request, error):
    LOG.warning("event=storage_error request=%s type=%s", request.state.request_id, type(error).__name__)
    return error_response(request, 503, "storage_unavailable", "The local store is temporarily unavailable.")


def current_actor(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    state = request.app.state
    if "authorization" not in request.headers and state.account_origin:
        return state.accounts.authenticate(request.cookies.get(COOKIE))
    address = request.client.host if request.client else "unknown"
    key = ("auth", address)
    state.rate_limits.count(key, state.auth_limit, record=False)
    try:
        return authenticate(state.actors, credentials.credentials if credentials else None)
    except Problem:
        state.rate_limits.count(key, state.auth_limit, record=True)
        raise


Principal = Annotated[Actor, Depends(current_actor)]


@api.post("/ops/backups", include_in_schema=False)
def backup_to_bucket(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    expected = os.getenv("TRACEGRAPH_BACKUP_TOKEN_SHA256")
    if not expected:
        raise Problem(404, "not_found", "This operation is unavailable.")
    if credentials is None or not compare_digest(digest(credentials.credentials).hex(), expected):
        raise Problem(401, "invalid_token", "A valid backup bearer token is required.")
    if not backup_lock.acquire(blocking=False):
        raise Problem(409, "backup_running", "A backup is already running.")
    try:
        stores = [store for store in tuple(request.app.state.stores.values()) if not store.personal]
        accounts = request.app.state.accounts
        if accounts.path.exists():
            stores.extend(snapshot_accounts_to_bucket(accounts).values())
        for store in stores:
            snapshot_to_bucket(store)
    finally:
        backup_lock.release()
    return {"status": "verified", "workspaces": len(stores)}


def store_for(request, actor):
    return request.app.state.stores[actor.workspace]


def limit_investigation(request: Request, actor: Actor, operation: str, limit: int) -> None:
    request.app.state.rate_limits.count((operation, actor.workspace, actor.name), limit, record=True)


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request, actor: Principal):
    authorize(actor, operator=True)
    return PlainTextResponse(request.app.state.metrics.render(), media_type="text/plain; version=0.0.4")


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CredentialsInput(Payload):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)


def require_account_origin(request: Request):
    origin = request.app.state.account_origin
    if not origin or request.app.state.read_only:
        raise Problem(404, "accounts_disabled", "Password accounts are unavailable.")
    if request.headers.get("origin") != origin:
        raise Problem(403, "invalid_origin", "Submit this request from the TraceGraph app.")
    return origin


def account_request(request, name, operation, limit):
    origin = require_account_origin(request)
    limits = request.app.state.rate_limits
    limits.count(("password", operation), limit, record=True)
    limits.count(("password", name.lower()), 5, record=True)
    return origin


def set_session_cookie(response, origin, token):
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/api/v1",
                        httponly=True, secure=origin.startswith("https:"), samesite="strict")


@api.get("/auth/status")
def account_status(request: Request):
    state = request.app.state
    return {"enabled": bool(state.account_origin) and not state.read_only}


@api.post("/auth/signup", status_code=201)
def signup(request: Request, payload: CredentialsInput):
    account_request(request, payload.username, "signup", 5)
    state = request.app.state
    store = state.accounts.signup(payload.username, payload.password, capacity=state.account_capacity,
                                  reserved=state.stores)
    state.stores[store.workspace] = store
    return {"created": True}


@api.post("/auth/login")
def login(request: Request, payload: CredentialsInput, response: Response):
    origin = account_request(request, payload.username, "login", 20)
    accounts = request.app.state.accounts
    token = accounts.login(payload.username, payload.password)
    accounts.logout(request.cookies.get(COOKIE))
    set_session_cookie(response, origin, token)
    return {"authenticated": True}


@api.post("/auth/logout")
def logout(request: Request, response: Response):
    origin = require_account_origin(request)
    request.app.state.accounts.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/api/v1", httponly=True,
                           secure=origin.startswith("https:"), samesite="strict")
    return {"authenticated": False}


class QueryInput(Payload):
    workspace: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=3, max_length=500)
    mode: Literal["keyword", "vector", "hybrid", "graph", "semantic"] = "graph"
    as_of: str | None = Field(None, max_length=40)
    start: str | None = Field(None, max_length=40)
    end: str | None = Field(None, max_length=40)
    service: str | None = Field(None, max_length=64)
    k: int = Field(5, ge=1, le=10, strict=True)
    budget: int = Field(1100, ge=100, le=2000, strict=True)


class SearchInput(QueryInput):
    mode: Literal["keyword", "vector", "hybrid", "graph", "semantic"] = "hybrid"


class AnswerInput(SearchInput):
    send_to_groq: Literal[True]


class FeedbackInput(Payload):
    label: Literal["helpful", "incomplete", "unsupported"]
    note: str | None = Field(None, max_length=500)


class EvaluationInput(Payload):
    k: Literal[3, 5, 8] = 5


@api.get("/me")
def identity(request: Request, actor: Principal):
    profile: dict[str, str | bool] = {"name": actor.name, "workspace": actor.workspace, "role": actor.role}
    if request.app.state.read_only:
        profile["read_only"] = True
    if actor.personal:
        profile["personal"] = True
    if semantic_available():
        profile["semantic"] = True
    if not request.app.state.read_only and groq_available(actor.workspace):
        profile["groq_answers"] = True
    return profile


@api.get("/health/live")
def live():
    return {"status": "alive"}


@api.get("/health/ready")
def ready(request: Request):
    for store in request.app.state.stores.values():
        with store.connection() as db:
            db.execute("SELECT 1 FROM passages LIMIT 1").fetchone()
    return {"status": "ready", "dependencies": {"workspace_stores": "ready"}}


@api.post("/workspaces/{workspace_id}/documents", status_code=202)
def upload(request: Request, workspace_id: str, actor: Principal,
           file: Annotated[UploadFile, File()], source: Annotated[str, Form(max_length=96)],
           title: Annotated[str, Form(max_length=160)], service: Annotated[str, Form(max_length=64)],
           effective_at: Annotated[str, Form(max_length=40)], synthetic: Annotated[bool, Form()] = False):
    authorize(actor, workspace_id, admin=True)
    return ingest.upload(store_for(request, actor), source=source, title=title, service=service,
                         effective_at=effective_at, filename=file.filename or "",
                         mime=file.content_type or "", raw=file.file.read(MAX_UPLOAD + 1), synthetic=synthetic)


@api.get("/workspaces/{workspace_id}/documents")
def list_documents(request: Request, workspace_id: str, actor: Principal):
    authorize(actor, workspace_id)
    return {"documents": ingest.documents(store_for(request, actor))}


@api.get("/jobs/{job_id}")
def inspect_job(request: Request, job_id: str, actor: Principal):
    return ingest.job_status(store_for(request, actor), job_id)


@api.post("/jobs/{job_id}/retry", status_code=202)
def retry_job(request: Request, job_id: str, actor: Principal):
    authorize(actor, admin=True)
    return ingest.retry_job(store_for(request, actor), job_id)


@api.get("/chunks/{chunk_id}")
def get_chunk(request: Request, chunk_id: str, actor: Principal):
    return ingest.inspect_passage(store_for(request, actor), chunk_id)


@api.get("/documents/{document_id}/versions")
def list_versions(request: Request, document_id: str, actor: Principal):
    return {"versions": ingest.documents(store_for(request, actor), document_id)}


@api.delete("/documents/{document_id}", status_code=204)
def delete_document(request: Request, document_id: str, actor: Principal):
    authorize(actor, admin=True)
    ingest.delete_document(store_for(request, actor), document_id)


@api.post("/search")
def search_passages(request: Request, payload: SearchInput, actor: Principal):
    authorize(actor, payload.workspace)
    filters = payload.model_dump(exclude={"workspace", "question"})
    limit_investigation(request, actor, "search", request.app.state.search_limit)
    return search(store_for(request, actor), Question(payload.question, **filters))


@api.post("/queries", status_code=201)
def query(request: Request, payload: QueryInput, actor: Principal):
    authorize(actor, payload.workspace)
    filters = payload.model_dump(exclude={"workspace", "question"})
    limit_investigation(request, actor, "query", request.app.state.query_limit)
    return investigate(store_for(request, actor), actor.name, Question(payload.question, **filters),
                       persist=not request.app.state.read_only and not actor.personal)


@api.post("/answers")
def answer(request: Request, payload: AnswerInput, actor: Principal):
    authorize(actor, payload.workspace)
    if not groq_available(actor.workspace):
        raise Problem(503, "answer_disabled", "Groq answers are disabled for this workspace.")
    request.app.state.rate_limits.count("groq", request.app.state.answer_limit, record=True)
    filters = payload.model_dump(exclude={"workspace", "question", "send_to_groq"})
    evidence = search(store_for(request, actor), Question(payload.question, **filters))
    return grounded_answer(payload.question, evidence["matches"])


@api.get("/queries/{query_id}")
def get_query(request: Request, query_id: str, actor: Principal):
    return query_result(store_for(request, actor), query_id, actor.name)


@api.post("/queries/{query_id}/feedback", status_code=201)
def submit_feedback(request: Request, query_id: str, payload: FeedbackInput, actor: Principal):
    return feedback(store_for(request, actor), query_id, actor.name, payload.label, payload.note)


@api.post("/admin/evaluations", status_code=201)
def run_evaluation(request: Request, payload: EvaluationInput, actor: Principal):
    authorize(actor, operator=True)
    if not eval_lock.acquire(blocking=False):
        raise Problem(409, "evaluation_busy", "An evaluation is already running.")
    try:
        return evaluation.save_evaluation(store_for(request, actor), payload.k)
    finally:
        eval_lock.release()


@api.get("/admin/evaluations/{run_id}")
def get_evaluation(request: Request, run_id: str, actor: Principal):
    authorize(actor, operator=True)
    return evaluation.evaluation_result(store_for(request, actor), run_id)


app.include_router(api)
