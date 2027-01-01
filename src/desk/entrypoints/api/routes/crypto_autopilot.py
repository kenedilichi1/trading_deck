"""GET/POST /api/crypto/autopilot: the one-click crypto desk (testnet and spot paper only)."""

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from desk.entrypoints.api.jobs.crypto_autopilot import AutopilotRefused, CryptoAutopilot
from desk.operations.domain.crypto_autopilot import AutopilotConfig, AutopilotStatus


class CryptoAutopilotStatusResponse(AutopilotStatus):
    """The autopilot's state, counters, next bar close and lanes."""


class CryptoAutopilotStartRequest(BaseModel):
    enable_testnet: bool = True
    enable_spot_paper: bool = True


def _respond(status: AutopilotStatus) -> CryptoAutopilotStatusResponse:
    return CryptoAutopilotStatusResponse.model_validate(status.model_dump())


def crypto_autopilot_router(autopilot: CryptoAutopilot, write: Callable[..., None]) -> APIRouter:
    router = APIRouter()

    @router.get("/api/crypto/autopilot")
    def get_crypto_autopilot() -> CryptoAutopilotStatusResponse:
        return _respond(autopilot.status())

    @router.post("/api/crypto/autopilot/start", dependencies=[Depends(write)])
    def start_crypto_autopilot(
        body: CryptoAutopilotStartRequest | None = None,
    ) -> CryptoAutopilotStatusResponse:
        request = body or CryptoAutopilotStartRequest()
        config = AutopilotConfig(
            enable_testnet=request.enable_testnet, enable_spot_paper=request.enable_spot_paper
        )
        try:
            return _respond(autopilot.start(config))
        except AutopilotRefused as refused:
            failed = [f"{c.name}: {c.detail}" for c in refused.checks if not c.ok]
            detail = refused.message if not failed else f"{refused.message} ({'; '.join(failed)})"
            raise HTTPException(status_code=refused.status_code, detail=detail) from refused

    @router.post("/api/crypto/autopilot/stop", dependencies=[Depends(write)])
    def stop_crypto_autopilot() -> CryptoAutopilotStatusResponse:
        return _respond(autopilot.stop())

    return router
