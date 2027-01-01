"""The run step's side of auto-pause and the per-strategy sleeve (both reduce-only).

`pause_reason` asks the pause service whether a strategy may open new positions (a fresh ledger
read, so this step's own closes count). `paused_entry_outcome` journals and reports a blocked
entry. `sleeve_open_risk` works out the open risk of the positions a strategy owns, which the risk
manager's per-strategy sleeve is judged against. Nothing here places an order."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

import pandas as pd

from desk.entrypoints.api.jobs.models import (
    CryptoRunStepParams,
    CryptoRunStepResult,
    JobOutcome,
)
from desk.entrypoints.runners.crypto_pauses import StrategyPauseService
from desk.entrypoints.runners.env import scrub_credentials
from desk.entrypoints.runners.progress import Reporter
from desk.market_data.domain.bar import Timeframe
from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoDecisionJournal,
    CryptoDecisionOutcome,
)
from desk.operations.application.position_ownership import (
    position_owner_entry,
    strategy_open_risk,
)
from desk.risk.domain.crypto_policy import CryptoOpenPosition as RiskOpenPosition
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import CryptoOpenPosition as BrokerOpenPosition


@dataclass(frozen=True)
class EntryBlock:
    """Why a strategy may not open new positions: an owner pause (`kind="pause"`) or a data hold
    (`kind="data_hold"`, which lifts by itself)."""

    kind: Literal["pause", "data_hold"]
    reason: str

    @property
    def journal_reason(self) -> str:
        prefix = "strategy_paused" if self.kind == "pause" else "data_hold"
        return f"{prefix}: {self.reason}"

    @property
    def bear_case(self) -> str:
        if self.kind == "data_hold":
            return (
                f"No entry placed: the strategy is on a data hold ({self.reason}). It keeps "
                "managing any open position; the hold lifts by itself when the trade history "
                "can be read again"
            )
        return (
            f"No entry placed: the strategy is auto-paused ({self.reason}). It keeps managing "
            "any open position; only the owner resumes it, from Crypto \u2192 Auto-pause "
            "\u2192 Resume"
        )


def pause_reason(
    pauses: StrategyPauseService,
    desk: Literal["testnet", "spot_paper"],
    strategy: str,
    policy: CryptoRiskPolicy,
    reporter: Reporter,
    secrets: Iterable[str],
    timeframe: Timeframe,
) -> EntryBlock | None:
    """Why `strategy` may not open new positions on `desk` now, else None. The ledger is read
    fresh (not from the dashboard's 60 s cache). Warnings (an incomplete ledger, which changes
    nothing) are logged with credentials scrubbed."""
    check = pauses.check(desk, strategy, policy, fresh=True, bar=timeframe.duration)
    for warning in check.warnings:
        reporter.log(scrub_credentials(f"warning: {warning}", *secrets))
    if not check.paused:
        return None
    return EntryBlock(kind=check.kind, reason=check.reason or "paused")


def testnet_sleeve_open_risk(
    policy: CryptoRiskPolicy,
    strategy: str,
    broker_positions: Iterable[BrokerOpenPosition],
    risk_positions: Iterable[RiskOpenPosition],
    journal_rows: Iterable[CryptoDecisionEntry],
    outcomes: tuple[CryptoDecisionOutcome, ...],
) -> Decimal | None:
    """The open risk of the positions `strategy` owns on the exchange (the newest opening fill
    in the journal names the owner; an unowned position counts for nobody). None when no sleeve
    is configured."""
    if policy.strategy_sleeves is None:
        return None
    rows = list(journal_rows)
    owners: dict[str, str | None] = {}
    for held in broker_positions:
        opener = position_owner_entry(rows, symbol=held.symbol, side=held.side, outcomes=outcomes)
        owners[held.symbol] = opener.strategy if opener is not None else None
    return strategy_open_risk(risk_positions, owners, strategy)


def spot_sleeve_open_risk(
    policy: CryptoRiskPolicy,
    strategy: str,
    owners: Mapping[str, str | None],
    risk_positions: Iterable[RiskOpenPosition],
) -> Decimal | None:
    """The same for spot paper, where each position records its strategy (`owners` maps symbol
    to strategy). None when no sleeve is configured."""
    if policy.strategy_sleeves is None:
        return None
    return strategy_open_risk(risk_positions, owners, strategy)


def paused_entry_outcome(
    *,
    reporter: Reporter,
    journal: CryptoDecisionJournal,
    params: CryptoRunStepParams,
    spec_name: str,
    timeframe: Timeframe,
    closed_bars: pd.DataFrame,
    last_closed_bar_time: datetime,
    equity_usdt: Decimal,
    now: datetime,
    client_order_id: str,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    target: Decimal | None,
    block: EntryBlock,
    halted: bool,
    halt_reason: str | None,
) -> JobOutcome:
    """An entry signal from a paused or data-held strategy: nothing is placed. Rule 10: one
    `rejected` row carries the proposed entry and stop (and the planned target) so the shadow
    ledger can score what the block cost or saved. The journal writes one row per bar, so a
    re-run adds none."""
    reasons = [block.journal_reason]
    if halt_reason:
        reasons.insert(0, halt_reason)
    journal.record(
        CryptoDecisionEntry(
            time=now,
            strategy=spec_name,
            symbol=params.symbol,
            side=side,
            client_order_id=client_order_id,
            outcome="rejected",
            qty=Decimal(0),
            entry_price=entry,
            stop_loss=stop,
            bull_case=(
                f"{spec_name} {side.value} signal on {params.symbol} {timeframe} "
                f"bar close {last_closed_bar_time.isoformat()}"
            ),
            take_profit=target,
            bear_case=f"{spec_name}: {block.bear_case}",
            reasons=tuple(reasons),
            kill_switch_triggered=halted,
        )
    )
    reporter.log(
        f"{spec_name} on {params.symbol} {timeframe} ({params.execution_mode}): "
        f"{block.journal_reason}; no entry"
    )
    reporter.progress(1.0)
    return JobOutcome(
        CryptoRunStepResult(
            strategy=spec_name,
            symbol=params.symbol,
            timeframe=str(timeframe),
            execution_mode=params.execution_mode,
            bars_source=params.bars_source,
            bars_evaluated=len(closed_bars),
            last_closed_bar_time=last_closed_bar_time,
            equity_usdt=str(equity_usdt),
            halted=halted,
            halt_reason=halt_reason,
            warming_up=False,
            signal_found=True,
            signal_side="buy" if side is Side.BUY else "sell",
            outcome="rejected",
            qty="0",
            entry_price=str(entry),
            stop_loss=str(stop),
            client_order_id=client_order_id,
            reasons=reasons,
        ),
        None,
    )
