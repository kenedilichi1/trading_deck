"""Backtest reports: markdown for reading, JSON for tools. Results are net of costs only."""

import json
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from desk.research.application.backtest import BacktestRun, BaselineComparison
from desk.research.domain.metrics import equity_by_trade_date
from desk.research.domain.result import Metrics, Trade
from desk.shared.infrastructure.paths import REPO_ROOT

REPORTS_DIR = REPO_ROOT / "reports" / "backtests"
MARKDOWN_TRADE_ROWS = 50
NET_OF_COSTS = "All results are net of spread, commission and slippage. Swap is not modelled (M6)."


def write_report(
    run: BacktestRun,
    comparison: BaselineComparison | None,
    directory: Path,
    now: datetime,
) -> tuple[Path, Path]:
    """Write `<name>-<PAIR>-<UTC timestamp>.md` and `.json` in `directory`; never overwrite."""
    if now.tzinfo is None:
        raise ValueError("report time must be timezone-aware")
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    stem = f"{run.spec.name}-{run.pair}-{stamp}"
    directory.mkdir(parents=True, exist_ok=True)
    md, js = directory / f"{stem}.md", directory / f"{stem}.json"
    for path in (md, js):
        if path.exists():
            raise FileExistsError(f"report already exists: {path}")
    with js.open("x", encoding="utf-8") as f:
        json.dump(report_data(run, comparison), f, indent=2)
        f.write("\n")
    with md.open("x", encoding="utf-8") as f:
        f.write(render_markdown(run, comparison))
    return md, js


def report_data(run: BacktestRun, comparison: BaselineComparison | None) -> dict[str, Any]:
    result = run.result
    equity = result.equity
    daily = equity_by_trade_date(equity.iloc[1:])
    return {
        "strategy": {"name": run.spec.name, "version": run.spec.version, "source": run.spec.source},
        "pair": run.pair,
        "timeframe": str(run.spec.timeframe),
        "net_of_costs": True,
        "period": {
            "requested_start": _iso(run.start),
            "requested_end": _iso(run.end),
            "first_bar": run.first_bar.isoformat(),
            "last_bar": run.last_bar.isoformat(),
            "bars": run.bars,
        },
        "data_hash": run.data_hash,
        "data_source": run.data_source,
        "missing_trade_days": [d.isoformat() for d in run.missing_days],
        "config": run.config.model_dump(mode="json"),
        "spec": run.spec.model_dump(mode="json"),
        "metrics": result.metrics.model_dump(mode="json"),
        "baseline_comparison": None
        if comparison is None
        else {**asdict(comparison), "verdict": comparison.verdict},
        "skipped": dict(Counter(s.reason for s in result.skipped)),
        "limit_warning": run.limit_warning,
        "limit_breaches": [
            {"limit": b.limit, "time": b.time.isoformat(), "equity": b.equity}
            for b in result.breaches
        ],
        "trades": [_trade_data(t) for t in result.trades],
        # The starting equity, then the last close of each FX trade date (17:00 NY roll).
        "equity_daily": [
            {
                "trade_date": None,
                "time": pd.Timestamp(equity.index[0]).isoformat(),
                "equity": float(equity.iloc[0]),
            },
            *(
                {
                    "trade_date": day.date().isoformat(),
                    "time": pd.Timestamp(time).isoformat(),
                    "equity": float(value),
                }
                for day, time, value in zip(
                    pd.DatetimeIndex(daily.index), daily["time"], daily["equity"], strict=True
                )
            ),
        ],
    }


def render_markdown(run: BacktestRun, comparison: BaselineComparison | None) -> str:
    spec, result, config = run.spec, run.result, run.config
    ccy = config.account_currency
    lines = [
        f"# Backtest: {spec.name} v{spec.version} on {run.pair} {spec.timeframe}",
        "",
        NET_OF_COSTS,
        "",
        *_warning_lines(run),
        "## Baseline comparison",
        "",
        comparison.verdict if comparison else "Not compared with a baseline.",
        "",
        "## Metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        *(f"| {label} | {value} |" for label, value in _metric_rows(result.metrics, ccy)),
        "",
        "## Run",
        "",
        f"- Source: {spec.source}",
        f"- Bars: {run.first_bar.isoformat()} to {run.last_bar.isoformat()} ({run.bars} bars)",
        f"- Range asked for: {_iso(run.start) or 'all'} to {_iso(run.end) or 'all'}",
        f"- Data hash (SHA-256): `{run.data_hash}`",
        f"- Data source: {run.data_source or 'not recorded'}",
        f"- Start equity {config.start_equity:,.2f} {ccy}, risk {config.risk_pct}% per trade,"
        f" commission {config.costs.commission_per_lot} {ccy} per side per lot,"
        f" slippage {config.costs.slippage_pips} pips",
        "",
        "## Skipped signals",
        "",
        *_skipped_lines(run),
        "",
        "## Loss-limit breaches",
        "",
        *_breach_lines(run, ccy),
        "",
        "## Trades",
        "",
        *_trade_lines(result.trades),
        "",
    ]
    return "\n".join(lines)


def _warning_lines(run: BacktestRun) -> list[str]:
    warning = run.data_warning
    return [] if warning is None else ["## Data warning", "", f"Warning: {warning}.", ""]


def _metric_rows(m: Metrics, ccy: str) -> list[tuple[str, str]]:
    pf = "n/a (no losing trades)" if m.profit_factor is None else f"{m.profit_factor:.2f}"
    return [
        ("Net P&L", f"{m.net_pnl:,.2f} {ccy}"),
        ("Return", f"{m.return_pct:.2f}%"),
        ("CAGR", f"{m.cagr_pct:.2f}%"),
        ("Max drawdown", f"{m.max_drawdown_pct:.2f}%"),
        ("Sharpe (FX trade days, x sqrt 252)", f"{m.sharpe:.2f}"),
        ("Profit factor", pf),
        ("Win rate", f"{m.win_rate_pct:.1f}%"),
        ("Trades", str(m.trades)),
        ("Average R", f"{m.average_r:.2f}"),
        ("Exposure", f"{m.exposure_pct:.1f}%"),
    ]


def _skipped_lines(run: BacktestRun) -> list[str]:
    counts = Counter(s.reason for s in run.result.skipped)
    if not counts:
        return ["None."]
    return [f"- {reason}: {n}" for reason, n in sorted(counts.items())]


def _breach_lines(run: BacktestRun, ccy: str) -> list[str]:
    breaches = run.result.breaches
    if not breaches:
        return ["None."]
    return [
        "The policy's loss limits were simulated at each bar close. After a breach new entries"
        " were blocked (daily: until the next trade date; weekly: until the next week; drawdown:"
        " for the rest of the run); open positions kept their stops.",
        "",
        f"| Limit | Time (UTC) | Equity ({ccy}) |",
        "|---|---|---|",
        *(f"| {b.limit} | {b.time:%Y-%m-%d %H:%M} | {b.equity:,.2f} |" for b in breaches),
    ]


def _trade_lines(trades: tuple[Trade, ...]) -> list[str]:
    if not trades:
        return ["No trades."]
    shown = trades[:MARKDOWN_TRADE_ROWS]
    lines = [
        "| Entry time | Side | Units | Entry | Stop | Exit time | Exit | Reason | P&L | R |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {t.entry_time:%Y-%m-%d %H:%M} | {t.side.value} | {t.units:,} | {t.entry_price:.5f}"
        f" | {t.initial_stop:.5f} | {t.exit_time:%Y-%m-%d %H:%M} | {t.exit_price:.5f}"
        f" | {t.exit_reason} | {t.pnl:,.2f} | {t.r_multiple:.2f} |"
        for t in shown
    ]
    if len(trades) > len(shown):
        lines += ["", f"First {len(shown)} of {len(trades)} trades; the JSON report has all."]
    return lines


def _trade_data(trade: Trade) -> dict[str, Any]:
    data = asdict(trade)
    data["side"] = trade.side.value
    for key in ("signal_time", "entry_time", "exit_time"):
        data[key] = data[key].isoformat()
    return data


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()
