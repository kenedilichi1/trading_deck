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
    """Two books per strategy, kept apart on purpose.

    Research book (`research_*`, `stats`-style fields): every priced trade at its actual R, on
    whatever account and fee gate it ran. It measures sample size and execution.

    Promotion (`reality_*`, `placeable_rate`, `promotion_stats`, `trades_needed`): only trades
    that are placeable at the reference capital AND pass the micro-mode fee gate, at their $20
    R. This is the only number that may justify going live; a trade admitted solely by the
    research fee gate never counts here."""

    desk: AutopilotDesk
    strategy: str
    research_trades: int  # closed trades with an R multiple (research book)
    unpriced_trades: int  # closed trades the exchange could not price
    estimated_trades: int  # priced trades estimated from the journal (net of an estimated fee)
    research_stats: TradeStats  # actual R of every priced trade
    fee_share_of_r: float | None
    best_mfe_r: float | None
    worst_mae_r: float | None
    research_placeable_rate: float | None  # share placeable at the reference capital
    placeable_rate: float | None  # share placeable AND passing the micro fee gate (promotion)
    reality_trades: int  # placeable, priced and passing the micro fee gate (promotion)
    reality_expectancy_r: float | None  # their mean R at the reference capital (promotion)
    promotion_stats: TradeStats  # stats (PSR, MinTRL) of those trades' R at the reference capital
    trades_needed: int | None  # more promotion trades to reach the minimum track record length
    research_gate_trades: int  # trades admitted only by the research fee gate
    refused_at_capital_other: int  # other trades the promotion gate refuses at the capital
    curve: CapitalCurve


def _fee_share(trade: LedgerTrade) -> float | None:
    """Fees over the trade's initial risk in USDT, when both are known."""
    risk = abs(trade.entry_price - trade.initial_stop) * trade.qty
    if trade.fees_usdt is None or risk <= 0:
        return None
    return float(trade.fees_usdt / risk)


def _research_only(trade: LedgerTrade, reality: TradeReality) -> bool:
    """Admitted only by the research fee gate: marked by the runner, and the micro-mode gate
    does refuse it in the reality view (a mark on a trade that passes both counts as normal)."""
    return trade.research_gate_multiple is not None and reality.fee_gate_passes is not True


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
    # Promotion: placeable at the reference capital and passing the micro-mode fee gate.
    reality_r = [
        float(r.r_multiple)
        for _, r in rows
        if r.placeable
        and r.fee_gate_passes is True
        and r.pnl_usdt is not None
        and r.r_multiple is not None
    ]
    promotion = trade_stats(reality_r)
    mfe = [float(t.mfe_r) for t in priced if t.mfe_r is not None]
    mae = [float(t.mae_r) for t in priced if t.mae_r is not None]
    fee_shares = [f for t in priced if (f := _fee_share(t)) is not None]
    return StrategyScorecard(
        desk=desk,
        strategy=strategy,
        research_trades=len(priced),
        unpriced_trades=len(rows) - len(priced),
        estimated_trades=sum(1 for t in priced if t.source == "journal_estimate"),
        research_stats=stats,
        fee_share_of_r=_mean(fee_shares),
        best_mfe_r=max(mfe) if mfe else None,
        worst_mae_r=min(mae) if mae else None,
        research_placeable_rate=sum(1 for _, r in rows if r.placeable) / len(rows),
        placeable_rate=sum(1 for _, r in rows if r.placeable and r.fee_gate_passes is True)
        / len(rows),
        reality_trades=len(reality_r),
        reality_expectancy_r=_mean(reality_r),
        promotion_stats=promotion,
        trades_needed=(
            max(promotion.min_trl - promotion.trades, 0) if promotion.min_trl is not None else None
        ),
        research_gate_trades=sum(1 for t, r in rows if _research_only(t, r)),
        refused_at_capital_other=sum(
            1
            for t, r in rows
            if not _research_only(t, r) and not (r.placeable and r.fee_gate_passes is True)
        ),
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
