import os
from contextlib import asynccontextmanager
import logging
from typing import AsyncIterator, Iterable, List, Tuple

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask


logger = logging.getLogger("cf_access_proxy")

HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


def _get_env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _missing_required_env() -> List[str]:
    missing: List[str] = []
    if not _get_env("UPSTREAM_BASE_URL"):
        missing.append("UPSTREAM_BASE_URL")
    if not _get_env("CF_ACCESS_CLIENT_ID"):
        missing.append("CF_ACCESS_CLIENT_ID")
    if not _get_env("CF_ACCESS_CLIENT_SECRET"):
        missing.append("CF_ACCESS_CLIENT_SECRET")
    return missing


def _filter_inbound_headers(raw_headers: Iterable[Tuple[bytes, bytes]]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for k_b, v_b in raw_headers:
        k = k_b.decode("latin-1")
        v = v_b.decode("latin-1")
        lk = k.lower()
        if lk in HOP_BY_HOP_HEADERS:
            continue
        if lk in {"host", "content-length"}:
            continue
        out.append((k, v))
    return out


def _filter_outbound_headers(headers: httpx.Headers) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for k, v in headers.items():
        lk = k.lower()
        if lk in HOP_BY_HOP_HEADERS:
            continue
        out.append((k, v))
    return out


def _drop_header(headers: List[Tuple[str, str]], name: str) -> List[Tuple[str, str]]:
    lname = name.lower()
    return [(k, v) for (k, v) in headers if k.lower() != lname]


def _get_header(headers: List[Tuple[str, str]], name: str) -> str:
    lname = name.lower()
    for k, v in headers:
        if k.lower() == lname:
            return v
    return ""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    timeout = float(_get_env("HTTP_TIMEOUT") or "30")
    app.state.http = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    try:
        yield
    finally:
        await app.state.http.aclose()


app = FastAPI(lifespan=lifespan)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


@app.api_route(
    "/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
async def proxy(path: str, request: Request):
    missing = _missing_required_env()
    if missing:
        return JSONResponse(
            status_code=500,
            content={"error": "missing_required_env", "missing": missing},
        )

    upstream_base = _get_env("UPSTREAM_BASE_URL").rstrip("/")
    upstream_url = upstream_base + request.url.path
    if request.url.query:
        upstream_url += "?" + request.url.query

    follow_redirects = _as_bool(_get_env("FOLLOW_REDIRECTS"))

    headers = _filter_inbound_headers(request.headers.raw)

    # Inject/overwrite Cloudflare Access headers.
    headers = _drop_header(headers, "CF-Access-Client-Id")
    headers = _drop_header(headers, "CF-Access-Client-Secret")
    headers.append(("CF-Access-Client-Id", _get_env("CF_ACCESS_CLIENT_ID")))
    headers.append(("CF-Access-Client-Secret", _get_env("CF_ACCESS_CLIENT_SECRET")))

    # Forwarding metadata.
    client_host = request.client.host if request.client else ""
    if client_host:
        existing_xff = _get_header(headers, "X-Forwarded-For")
        headers = _drop_header(headers, "X-Forwarded-For")
        headers.append(("X-Forwarded-For", f"{existing_xff}, {client_host}" if existing_xff else client_host))

    headers = _drop_header(headers, "X-Forwarded-Proto")
    headers.append(("X-Forwarded-Proto", request.url.scheme))

    async def body_iter() -> AsyncIterator[bytes]:
        async for chunk in request.stream():
            yield chunk

    client: httpx.AsyncClient = request.app.state.http
    upstream_req = client.build_request(
        method=request.method,
        url=upstream_url,
        headers=headers,
        content=body_iter(),
    )

    upstream_resp = await client.send(upstream_req, stream=True, follow_redirects=follow_redirects)
    if upstream_resp.status_code in {301, 302, 303, 307, 308}:
        location = upstream_resp.headers.get("location", "")
        logger.info("Upstream redirect %s -> %s", upstream_resp.status_code, location)
    resp = StreamingResponse(
        upstream_resp.aiter_raw(),
        status_code=upstream_resp.status_code,
        # Don't set media_type here; we forward upstream Content-Type header
        # to avoid emitting duplicate Content-Type values.
        media_type=None,
        background=BackgroundTask(upstream_resp.aclose),
    )
    for k, v in _filter_outbound_headers(upstream_resp.headers):
        # Use append to preserve any repeated headers.
        resp.headers.append(k, v)
    return resp


def _as_bool(value: str) -> bool:
    v = (value or "").strip().lower()
    return v in {"1", "true", "yes", "y", "on"}


if __name__ == "__main__":
    import uvicorn

    port = int(_get_env("LISTEN_PORT") or "8080")
    reload = _as_bool(_get_env("RELOAD"))
    uvicorn.run("proxy:app", host="0.0.0.0", port=port, reload=reload)
