"""FastAPI application factory, CORS configuration, and consistent JSON error handling."""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.routes import ApiDomainError, router
from app.config import Settings, get_settings
from app.schemas.api import ErrorDetail, ErrorResponse
from app.services.analyzer.python_ast_analyzer import PythonASTRepoAnalyzer
from app.services.analyzer_interface import RepoAnalyzer
from app.services.ingestion.errors import IngestionError
from app.services.ingestion.repo_ingestor import (
    IngestedRepository,
    IngestionLimits,
    ingest_github_repository,
)
from app.services.session_store import FileBackedSessionStore
from app.services.viva.gemini_adapter import build_gemini_adapter
from app.services.viva.report_builder import VivaReportBuilder
from app.services.viva.session_engine import VivaSessionEngine, SessionEngineError

logger = logging.getLogger(__name__)


def _error_json_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: dict | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=message,
            details=details or {},
        )
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def create_app(
    *,
    settings: Settings | None = None,
    repo_ingestor: Callable[[str], IngestedRepository] | None = None,
    repo_analyzer: RepoAnalyzer | None = None,
    session_engine: VivaSessionEngine | None = None,
) -> FastAPI:
    """Create and configure the VivaVoce AI FastAPI application."""
    active_settings = settings or get_settings()

    application = FastAPI(
        title=active_settings.app_name,
        version=active_settings.app_version,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    limits = IngestionLimits(
        clone_timeout_seconds=active_settings.clone_timeout_seconds,
        max_file_count=active_settings.max_repo_files,
        max_file_bytes=active_settings.max_file_bytes,
        max_total_bytes=active_settings.max_repo_total_bytes,
    )

    application.state.settings = active_settings
    application.state.repo_ingestor = repo_ingestor or (
        lambda url: ingest_github_repository(url, limits=limits)
    )
    application.state.repo_analyzer = (
        repo_analyzer if repo_analyzer is not None else PythonASTRepoAnalyzer()
    )
    if session_engine is not None:
        application.state.session_engine = session_engine
    else:
        gemini_adapter = build_gemini_adapter(active_settings)
        if gemini_adapter is None:
            logger.info(
                "Gemini adapter inactive (no API key configured or provider disabled); "
                "using deterministic viva fallbacks."
            )
        application.state.session_engine = VivaSessionEngine(
            store=FileBackedSessionStore(),
            question_llm=gemini_adapter,
            evaluator_llm=gemini_adapter,
            report_builder=VivaReportBuilder(llm_client=gemini_adapter),
        )

    @application.exception_handler(IngestionError)
    async def handle_ingestion_error(
        _request: Request, exc: IngestionError
    ) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @application.exception_handler(SessionEngineError)
    async def handle_session_engine_error(
        _request: Request, exc: SessionEngineError
    ) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @application.exception_handler(ApiDomainError)
    async def handle_api_domain_error(
        _request: Request, exc: ApiDomainError
    ) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
        )

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _error_json_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            details={"errors": jsonable_encoder(exc.errors())},
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return _error_json_response(
            status_code=exc.status_code,
            code="HTTP_ERROR",
            message=str(exc.detail) if exc.detail else "HTTP request failed.",
        )

    @application.exception_handler(Exception)
    async def handle_unexpected_error(
        _request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error("Unhandled error in FastAPI request: %s", type(exc).__name__)
        return _error_json_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
        )

    application.include_router(router)
    return application


app = create_app()
