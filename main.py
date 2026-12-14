"""The main program that runs when the app starts.
Configures the router, sessions.
"""

import asyncio
import contextlib
import json
import logging
import os
import sys
from contextlib import asynccontextmanager

from dotenv import load_dotenv


def get_worker_count() -> int:
    """
    Get the number of uvicorn worker processes from the command line or WEB_CONCURRENCY.

    uvicorn starts the workers with "spawn", and the workers inherit sys.argv of the parent process.
    """
    if "--reload" in sys.argv:
        # --reload runs a single worker (--workers is ignored)
        return 1
    value = os.getenv("WEB_CONCURRENCY", "1")
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--workers" and i + 1 < len(args):
            value = args[i + 1]
        elif arg.startswith("--workers="):
            value = arg.split("=", 1)[1]
    try:
        return int(value)
    except ValueError:
        return 1


def ensure_single_process():
    """
    Stop the app if it is started with multiple worker processes.

    The conversation history, the rate limit and the chat_id check data are kept in the memory of the process.
    They are not shared between processes, so the app must run in a single process.
    """
    workers = get_worker_count()
    if workers <= 1:
        return
    message = (
        f"This app must run in a single process, but {workers} workers were requested. "
        "The conversation history and the rate limit are kept in the memory of each process. "
        "Start it without --workers (and without WEB_CONCURRENCY)."
    )
    logging.critical(message)
    # Each worker is started by the uvicorn supervisor, which restarts workers that stop.
    # Stop the supervisor too, so that the server does not keep restarting the workers.
    try:
        import multiprocessing
        import signal

        if multiprocessing.parent_process() is not None:
            os.kill(os.getppid(), signal.SIGTERM)
    except Exception as err:
        logging.error(f"Failed to stop the parent process: {err}")
    raise RuntimeError(message)


# Check before loading the models, so that a wrong start fails quickly.
ensure_single_process()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.routers.agentic_rag.auto_rag_agent import AutoRagAgent
from src.routers.ask_agent import expire_threads_periodically
from src.routers.ask_agent import router as ask_agent
from src.routers.get_chat_id import router as chat_id
from src.routers.get_csrf import router as get_csrf
from src.routers.get_param import router as get_param
from src.routers.start_chat import router as start_chat
from src.routers.utils.constants import (
    MIN_SESSION_SECRET_KEY_LENGTH,
    THREAD_CLEANUP_INTERVAL_SEC,
)

load_dotenv()

# For watsonx gpt-oss
WATSONX_GPT_OSS = os.getenv("WATSONX_GPT_OSS")
if WATSONX_GPT_OSS == "True":
    # --- Safety patch for Watsonx streaming bug (choices=None) ---
    import langchain_ibm.chat_models as _cm

    # keep original function
    _orig = _cm._convert_chunk_to_generation_chunk

    # Secure conversion functions
    def _safe_convert(
        chunk, default_chunk_class, is_first_tool_chunk, _prompt_tokens_included
    ):
        # Absorb cases where Watsonx GPT-OSS returns null choices
        if chunk.get("choices") is None:
            chunk = {**chunk, "choices": []}
        return _orig(
            chunk, default_chunk_class, is_first_tool_chunk, _prompt_tokens_included
        )

    # パッチを適用
    _cm._convert_chunk_to_generation_chunk = _safe_convert


@asynccontextmanager
async def lifespan(app: FastAPI):
    ar = AutoRagAgent()
    app.state.graph_app = await ar.create_graph()
    # Delete expired conversation history periodically, even when no request comes in.
    cleanup_task = asyncio.create_task(
        expire_threads_periodically(app.state.graph_app, THREAD_CLEANUP_INTERVAL_SEC)
    )
    try:
        yield
    finally:
        cleanup_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await cleanup_task


def get_session_secret_key() -> str:
    """
    Get the secret key for signing the session cookie.

    If the key is not set, Starlette signs with "None", so anyone can forge the session.
    Stop the app if the key is missing, still the template value, or too short.
    """
    key = os.getenv("SESSION_SECRET_KEY", "")
    if len(key) < MIN_SESSION_SECRET_KEY_LENGTH or "*" in key:
        raise RuntimeError(
            f"SESSION_SECRET_KEY must be a random string of at least {MIN_SESSION_SECRET_KEY_LENGTH} characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(32))"'
        )
    return key


def get_cors_origins() -> list[str]:
    """
    Get the origins allowed by CORS from CORS_ORIGINS.

    CORS is not needed when the front end is served from this server (dist/) or through the Vite proxy.
    In that case leave CORS_ORIGINS empty.

    Accepts a JSON list (["https://a.example.com"]) or a comma-separated string.
    """
    value = os.getenv("CORS_ORIGINS", "").strip()
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value.split(",")
    if isinstance(parsed, str):
        parsed = [parsed]
    if not isinstance(parsed, list) or not all(isinstance(o, str) for o in parsed):
        raise RuntimeError(
            'CORS_ORIGINS must be a JSON list of origins, e.g. ["https://chat.example.com"].'
        )
    origins = [o.strip().rstrip("/") for o in parsed if o.strip()]
    if "*" in origins:
        # With allow_credentials=True, "*" would allow every site to send requests with the session cookie.
        raise RuntimeError("CORS_ORIGINS must not contain '*'. List the origins explicitly.")
    return origins


def get_allowed_hosts() -> list[str]:
    """
    Get the host names accepted in the Host header from ALLOWED_HOSTS (comma-separated).

    The default allows only local access.
    """
    value = os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost")
    hosts = [h.strip() for h in value.split(",") if h.strip()]
    if not hosts:
        raise RuntimeError("ALLOWED_HOSTS must contain at least one host name.")
    return hosts


# Since for production use, the settings will not display specifications, etc.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=get_session_secret_key(),
    same_site="Strict",
    https_only=True,
)

# --- Security headers ---
# 'unsafe-hashes' + hash allows only the inline handler onload="this.rel='stylesheet'"
# that unplugin-fonts writes into index.html to load the Google Fonts stylesheet.
FONT_ONLOAD_HASH = "'sha256-F1noxsLOnJhyRSgc0zu5JgzoLjG2BBMaXaSG24k2mRM='"
CONTENT_SECURITY_POLICY = (
    "default-src 'self';"
    "style-src 'self';"
    "style-src-elem 'self' https://fonts.googleapis.com 'sha256-47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSuFU=' 'sha256-HcB32D63QxbHF81G9ir4A4ZtfSFlntT1ZUYUPKNuzfI=';"
    "font-src 'self' https://fonts.gstatic.com;"
    "script-src 'self';"
    f"script-src-attr 'unsafe-hashes' {FONT_ONLOAD_HASH};"
    "img-src 'self';"
    "frame-src 'self';"
    "connect-src 'self';"
    "object-src 'none';"
    "base-uri 'self';"
    "form-action 'self';"
    "frame-ancestors 'none';"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
HSTS_HEADER = "max-age=31536000"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        # HSTS only over HTTPS. Behind a reverse proxy, the scheme comes from X-Forwarded-Proto
        # (uvicorn trusts it only from FORWARDED_ALLOW_IPS).
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = HSTS_HEADER
        return response


# --- CORS setting ---
# Allowed origins (only needed when the front end is served from another origin)
origins = get_cors_origins()
if origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-CSRF-TOKEN"],
    )

app.add_middleware(SecurityHeadersMiddleware)
# Added last so that it runs first and rejects unexpected Host headers before other processing.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=get_allowed_hosts())

app.include_router(get_param)
app.include_router(chat_id)
app.include_router(get_csrf)
app.include_router(start_chat)
app.include_router(ask_agent)


WATSONX_GPT_OSS = os.getenv("WATSONX_GPT_OSS")
if WATSONX_GPT_OSS == "True":
    print(" LLM: watsonx gpt-oss.")

INDEX_HTML_PATH = os.path.join("dist", "index.html")
if os.path.isdir(os.path.join("dist", "assets")):
    # If you mount dist/, you will get a 404 when accessing the Vue Router path. So you should not mount it.
    app.mount("/assets", StaticFiles(directory="dist/assets", html=True), name="assets")
if not os.path.isfile(INDEX_HTML_PATH):
    logging.warning(
        f"{INDEX_HTML_PATH} was not found. Build the front end and copy it to dist/ to serve the screen."
    )

# Vue Router Support


@app.get("/{catchall:path}", response_class=HTMLResponse)
def catch_all():
    if not os.path.isfile(INDEX_HTML_PATH):
        return PlainTextResponse("Not found.", status_code=404)
    with open(INDEX_HTML_PATH, encoding="utf-8") as f:
        return HTMLResponse(f.read())


# Reference: Starlette session middleware: https://www.starlette.io/middleware/#sessionmiddleware
