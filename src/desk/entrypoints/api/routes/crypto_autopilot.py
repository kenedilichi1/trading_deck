"""/api/crypto/autopilot: one crypto autopilot per desk (testnet and spot paper only)."""

from collections.abc import Callable, Mapping

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from desk.entrypoints.api.jobs.crypto_autopilot import AutopilotRefused, CryptoAutopilot
from desk.operations.domain.crypto_autopilot import (
    AUTOPILOT_DESKS,
    AutopilotConfig,
    AutopilotDesk,
    AutopilotStatus,
    desk_strategies,
)


class CryptoAutopilotStatusResponse(AutopilotStatus):
    """One desk's autopilot: state, counters, next bar close and lanes."""


class CryptoAutopilotDesksResponse(BaseModel):
    testnet: CryptoAutopilotStatusResponse
    spot_paper: CryptoAutopilotStatusResponse


class CryptoAutopilotStartRequest(BaseModel):
    strategies: list[str] | None = None  # None or omitted: all of the desk's strategies


class CatalogueStrategy(BaseModel):
    spec: str
    name: str
    timeframe: str
    pairs: list[str]
    error: str | None = None  # why the strategy file can't be read


class CryptoAutopilotCatalogueResponse(BaseModel):
    testnet: list[CatalogueStrategy]
    spot_paper: list[CatalogueStrategy]


def _respond(status: AutopilotStatus) -> CryptoAutopilotStatusResponse:
    return CryptoAutopilotStatusResponse.model_validate(status.model_dump())


def crypto_autopilot_router(
    autopilots: Mapping[AutopilotDesk, CryptoAutopilot],
    write: Callable[..., None],
    spec_summary: Callable[[str], tuple[str, tuple[str, ...]]],
) -> APIRouter:
    """`spec_summary(spec)` returns a strategy file's display name and its `pairs`."""
    router = APIRouter()

    @router.get("/api/crypto/autopilot")
    def get_crypto_autopilot() -> CryptoAutopilotDesksResponse:
        return CryptoAutopilotDesksResponse.model_validate(
            {desk: _respond(autopilots[desk].status()) for desk in AUTOPILOT_DESKS}
        )

    @router.get("/api/crypto/autopilot/catalogue")
    def get_crypto_autopilot_catalogue() -> CryptoAutopilotCatalogueResponse:
        def entries(desk: AutopilotDesk) -> list[CatalogueStrategy]:
            out: list[CatalogueStrategy] = []
            for strategy in desk_strategies(desk):
                try:
                    name, pairs = spec_summary(strategy.spec)
                    error = None
                except Exception as exc:
                    name, pairs = strategy.spec.removesuffix(".yaml"), ()
                    error = f"{strategy.spec} could not be read: {exc}"
                out.append(
                    CatalogueStrategy(
                        spec=strategy.spec,
                        name=name,
                        timeframe=strategy.timeframe.value,
                        pairs=list(pairs),
                        error=error,
                    )
                )
            return out

        return CryptoAutopilotCatalogueResponse(
            testnet=entries("testnet"), spot_paper=entries("spot_paper")
        )

    @router.post("/api/crypto/autopilot/{desk}/start", dependencies=[Depends(write)])
    def start_crypto_autopilot(
        desk: AutopilotDesk, body: CryptoAutopilotStartRequest | None = None
    ) -> CryptoAutopilotStatusResponse:
        picked = body.strategies if body is not None else None
        strategies = (
            tuple(s.spec for s in desk_strategies(desk)) if picked is None else tuple(picked)
        )
        config = AutopilotConfig(desk=desk, strategies=strategies)
        try:
            return _respond(autopilots[desk].start(config))
        except AutopilotRefused as refused:
            failed = [f"{c.name}: {c.detail}" for c in refused.checks if not c.ok]
            detail = refused.message if not failed else f"{refused.message} ({'; '.join(failed)})"
            raise HTTPException(status_code=refused.status_code, detail=detail) from refused

    @router.post("/api/crypto/autopilot/{desk}/stop", dependencies=[Depends(write)])
    def stop_crypto_autopilot(desk: AutopilotDesk) -> CryptoAutopilotStatusResponse:
        return _respond(autopilots[desk].stop())

    return router
