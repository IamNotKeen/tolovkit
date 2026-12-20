"""FastAPI (or Starlette) routes for both providers.

    app.include_router(payment_router(payme=payme, click=click))

Then set the URLs in the provider dashboards:
Payme endpoint ``/payments/payme``, Click Prepare and Complete ``/payments/click``.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..click import Click
from ..payme import Payme


def payment_router(*, payme: Payme | None = None, click: Click | None = None,
                   prefix: str = "/payments") -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["payments"])

    if payme is not None:
        @router.post("/payme", include_in_schema=False)
        async def payme_endpoint(request: Request) -> JSONResponse:
            body = await request.body()
            return JSONResponse(await payme.handle(body, request.headers.get("authorization")))

    if click is not None:
        @router.post("/click", include_in_schema=False)
        async def click_endpoint(request: Request) -> JSONResponse:
            form = await request.form()
            return JSONResponse(await click.handle({k: str(v) for k, v in form.items()}))

    return router
