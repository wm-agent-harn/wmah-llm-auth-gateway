"""The model table over the bearer API (#127): every operation the admin app has, for a script or
a deployment without the admin app.

A model's name travels in the body, never in the path: it may hold any printable character but a
space, a slash among them.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse

from llm_auth_gateway import admin_ops
from llm_auth_gateway.dependencies import get_model_store, get_settings
from llm_auth_gateway.model_table import ModelTableError
from llm_auth_gateway.routers.admin import require_admin


router = APIRouter(prefix="/admin/models", tags=["admin-models"])
AdminActor = Annotated[dict[str, str], Depends(require_admin)]


async def refused(_request: Request, exc: Exception) -> JSONResponse:
    """A refused model operation, in the `{"detail": ...}` envelope of `/admin/*`."""
    status_code, error = admin_ops.model_refusal(cast(ModelTableError, exc))
    return JSONResponse({"detail": error}, status_code=status_code)


async def _change(
    request: Request,
    operation: Callable[..., Awaitable[dict[str, object]]],
    actor: dict[str, str],
    route: str,
) -> dict[str, Any]:
    """Run one of admin_ops' operations that change the table."""
    return await operation(
        model_store=get_model_store(request),
        # The gateway's own rather than the list in Redis, so that this API works without it.
        connected=get_settings(request).providers.keys(),
        actor=actor,
        route=route,
        body=await request.body(),
    )


@router.get("")
async def list_models(request: Request, _admin_actor: AdminActor) -> dict[str, Any]:
    return await admin_ops.list_models(
        model_store=get_model_store(request), connected=get_settings(request).providers.keys()
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def add_model(request: Request, admin_actor: AdminActor) -> dict[str, Any]:
    return await _change(request, admin_ops.add_model, admin_actor, "/admin/models")


@router.post("/edit")
async def edit_model(request: Request, admin_actor: AdminActor) -> dict[str, Any]:
    return await _change(request, admin_ops.edit_model, admin_actor, "/admin/models/edit")


@router.post("/stop")
async def stop_model(request: Request, admin_actor: AdminActor) -> dict[str, Any]:
    return await _change(request, admin_ops.stop_model, admin_actor, "/admin/models/stop")


@router.post("/resume")
async def resume_model(request: Request, admin_actor: AdminActor) -> dict[str, Any]:
    return await _change(request, admin_ops.resume_model, admin_actor, "/admin/models/resume")


@router.get("/export")
async def export_models(request: Request, _admin_actor: AdminActor) -> JSONResponse:
    return JSONResponse(
        await get_model_store(request).export(), headers=admin_ops.MODEL_EXPORT_HEADERS
    )


@router.post("/import")
async def import_models(request: Request, admin_actor: AdminActor) -> dict[str, Any]:
    return await _change(request, admin_ops.import_models, admin_actor, "/admin/models/import")
