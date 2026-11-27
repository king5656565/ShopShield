import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import router
from app.core.bootstrap import create_schema, seed_data
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import configure_logging, get_request_id, request_id_var
from app.services.tool_queue import get_tool_queue_worker

configure_logging()
logger = logging.getLogger("shopshield")


def _startup():
    create_schema()
    db = SessionLocal()
    try:
        seed_data(db)
    finally:
        db.close()
    worker = get_tool_queue_worker(get_settings())
    worker.start()
    return worker


def _shutdown(worker) -> None:
    if worker is not None:
        worker.stop()


@asynccontextmanager
async def lifespan(app: FastAPI):
    worker = _startup()
    app.state.tool_queue_worker = worker
    try:
        yield
    finally:
        _shutdown(worker)


def create_app() -> FastAPI:
    app = FastAPI(title="ShopShield · 购物交易助手", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        token = request_id_var.set(rid)
        start = time.perf_counter()
        try:
            response = await call_next(request)
            path = request.url.path
            if path == "/" or path.endswith((".html", ".js", ".css")):
                response.headers["Cache-Control"] = "no-store"
            response.headers["X-Request-Id"] = rid
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "request completed",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                },
            )
            return response
        except Exception:
            logger.exception("unhandled request error", extra={"path": request.url.path, "method": request.method})
            raise
        finally:
            request_id_var.reset(token)

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.status_code, "message": str(exc.detail), "requestId": get_request_id()},
            headers={"X-Request-Id": get_request_id()},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"code": 422, "message": "请求参数校验失败", "details": exc.errors(), "requestId": get_request_id()},
            headers={"X-Request-Id": get_request_id()},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception("unhandled exception", extra={"path": request.url.path, "method": request.method})
        return JSONResponse(
            status_code=500,
            content={"code": 500, "message": "服务器内部错误", "requestId": get_request_id()},
            headers={"X-Request-Id": get_request_id()},
        )

    app.include_router(router)
    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app


app = create_app()
