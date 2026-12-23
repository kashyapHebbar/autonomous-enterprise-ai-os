"""Phase 2 API endpoints for multi-provider LLM catalog, status, and runtime routing."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

from aeai_os.api.auth import AdminUser, RunReader
from aeai_os.llm.gateway import LLMError
from aeai_os.llm.providers import RUNTIME_LLM_STORE, list_llm_providers_status
from aeai_os.security.workspaces import deployed
from aeai_os.settings import get_settings


class UpdateRuntimeLLMConfigRequest(BaseModel):
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    fallback_provider: str | None = Field(default=None, max_length=64)
    fallback_model: str | None = Field(default=None, max_length=128)


def build_llm_router() -> APIRouter:
    router = APIRouter(prefix="/llm", tags=["llm"])

    @router.get("/providers")
    def get_llm_providers(user: RunReader) -> dict[str, Any]:
        del user
        return list_llm_providers_status(get_settings())

    @router.post("/runtime-config")
    def update_runtime_llm_config(
        request: Annotated[UpdateRuntimeLLMConfigRequest, Body(...)],
        actor: AdminUser,
    ) -> dict[str, Any]:
        del actor
        if deployed():
            raise HTTPException(403, "Shared model routing is managed by the deployment operator.")
        try:
            RUNTIME_LLM_STORE.update(
                provider=request.provider,
                model=request.model,
                fallback_provider=request.fallback_provider,
                fallback_model=request.fallback_model,
            )
        except LLMError as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc
        return list_llm_providers_status(get_settings())

    return router
