"""Per-strategy scorecards over the trade ledger and its reality view (pure)."""

from collections import defaultdict
from collections.abc import Iterable
from statistics import fmean

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.performance_stats import TradeStats, trade_stats
from desk.operations.domain.reality_view import (
    CapitalCurve,
    RealityRules,
    TradeReality,
    build_capital_curve,
)
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.shared.domain.record import Record


class StrategyScorecard(Record):
    desk: AutopilotDesk
    strategy: str
    trades: int  # closed trades with an R multiple (what the statistics count)
    unpriced_trades: int  # closed trades the exchange could not price
    estimated_trades: int  # priced trades estimated from the journal (net of an estimated fee)
    stats: TradeStats
    fee_share_of_r: float | None
    best_mfe_r: float | None
    worst_mae_r: float | None
    placeable_rate: float | None
    reality_trades: int  # placeable and priced at the reference capital
    reality_expectancy_r: float | None
    trades_needed: int | None  # more trades to reach the minimum track record length
    curve: CapitalCurve


def _fee_share(trade: LedgerTrade) -> float | None:
    """Fees over the trade's initial risk in USDT, when both are known."""
    risk = abs(trade.entry_price - trade.initial_stop) * trade.qty
    if trade.fees_usdt is None or risk <= 0:
        return None
    return float(trade.fees_usdt / risk)


def _mean(values: list[float]) -> float | None:
    return fmean(values) if values else None


def _scorecard(
    desk: AutopilotDesk,
    strategy: str,
    rows: list[tuple[LedgerTrade, TradeReality]],
    rules: RealityRules,
) -> StrategyScorecard:
    rows = sorted(rows, key=lambda pair: pair[0].closed_at)
    priced = [t for t, _ in rows if t.r_multiple is not None]
    stats = trade_stats([float(t.r_multiple) for t in priced if t.r_multiple is not None])
    reality_r = [
        float(r.r_multiple)
        for _, r in rows
        if r.placeable and r.pnl_usdt is not None and r.r_multiple is not None
    ]
    mfe = [float(t.mfe_r) for t in priced if t.mfe_r is not None]
    mae = [float(t.mae_r) for t in priced if t.mae_r is not None]
    fee_shares = [f for t in priced if (f := _fee_share(t)) is not None]
    return StrategyScorecard(
        desk=desk,
        strategy=strategy,
        trades=len(priced),
        unpriced_trades=len(rows) - len(priced),
        estimated_trades=sum(1 for t in priced if t.source == "journal_estimate"),
        stats=stats,
        fee_share_of_r=_mean(fee_shares),
        best_mfe_r=max(mfe) if mfe else None,
        worst_mae_r=min(mae) if mae else None,
        placeable_rate=sum(1 for _, r in rows if r.placeable) / len(rows),
        reality_trades=len(reality_r),
        reality_expectancy_r=_mean(reality_r),
        trades_needed=(max(stats.min_trl - stats.trades, 0) if stats.min_trl is not None else None),
        curve=build_capital_curve(rows, rules, start=min(t.opened_at for t, _ in rows)),
    )


def build_scorecards(
    rows: Iterable[tuple[LedgerTrade, TradeReality]], rules: RealityRules
) -> tuple[StrategyScorecard, ...]:
    """One scorecard per (desk, strategy), ordered by desk then strategy name."""
    groups: dict[tuple[AutopilotDesk, str], list[tuple[LedgerTrade, TradeReality]]] = defaultdict(
        list
    )
    for pair in rows:
        groups[(pair[0].desk, pair[0].strategy)].append(pair)
    return tuple(
        _scorecard(desk, strategy, members, rules)
        for (desk, strategy), members in sorted(groups.items())
    )
