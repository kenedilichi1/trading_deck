import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from desk.entrypoints.runners.crypto_pauses import (
    StrategyNotPaused,
    StrategyPauseService,
)
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import paused_entry
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.operations.infrastructure.strategy_pause_store import JsonStrategyPauseStore
from desk.risk.domain.crypto_policy import CryptoAutoPause, CryptoRiskPolicy
from desk.shared.domain.primitives import Side
from tests.entrypoints.api.routes.test_crypto import _crypto_policy

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
STRAT = "crypto_trend_4h"


def trade(
    hours: int, r: str | None, *, strategy: str = STRAT, desk: AutopilotDesk = "testnet"
) -> LedgerTrade:
    return LedgerTrade(
        trade_id=f"{desk}-{strategy}-{hours}",
        desk=desk,
        strategy=strategy,
        symbol="BTCUSDT",
        side=Side.BUY,
        opened_at=T0 + timedelta(hours=hours - 1),
        closed_at=T0 + timedelta(hours=hours),
        entry_price=Decimal(100),
        initial_stop=Decimal(99),
        exit_price=Decimal(101),
        exit_reason="target",
        qty=Decimal(1),
        r_multiple=None if r is None else Decimal(r),
        source="exchange" if r is not None else "unpriced",
    )


class FakeLedger:
    def __init__(self, trades: list[LedgerTrade] | None) -> None:
        self.trades = trades
        self.calls = 0

    def closed_trades(
        self, desk: AutopilotDesk, policy: CryptoRiskPolicy | None, warnings: list[str]
    ) -> tuple[LedgerTrade, ...] | None:
        del policy
        self.calls += 1
        if self.trades is None:
            warnings.append("Exchange close history could not be fetched")
            return None
        return tuple(t for t in self.trades if t.desk == desk)


class Clock:
    def __init__(self) -> None:
        self.now = T0 + timedelta(days=10)

    def __call__(self) -> datetime:
        return self.now


def policy(**pause: object) -> CryptoRiskPolicy:
    base = _crypto_policy()
    if not pause:
        return base
    return base.model_copy(update={"auto_pause": CryptoAutoPause.model_validate(pause)})


def make(
    tmp_path: Path, trades: list[LedgerTrade] | None, clock: Clock | None = None
) -> tuple[StrategyPauseService, FakeLedger, JsonStrategyPauseStore, Clock]:
    ledger = FakeLedger(trades)
    store = JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json")
    the_clock = clock or Clock()
    service = StrategyPauseService(
        trades=ledger,
        store=store,
        clock=the_clock,
        audit_path=tmp_path / "runtime" / "audit.log",
        known_strategies=lambda desk: (STRAT,) if desk == "testnet" else (),
    )
    return service, ledger, store, the_clock


def losing(n: int, r: str = "-1") -> list[LedgerTrade]:
    return [trade(i, r) for i in range(1, n + 1)]


def test_a_healthy_strategy_is_not_paused_and_nothing_is_written(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, [trade(1, "1"), trade(2, "-1")])
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False and result.reason is None
    assert store.read_all() == {}


def test_ten_r_of_drawdown_pauses_and_persists_it_with_the_time_and_reason(
    tmp_path: Path,
) -> None:
    service, _, store, clock = make(tmp_path, losing(10))
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True
    assert result.reason is not None and "drawdown 10.00R" in result.reason
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True
    assert saved.paused_at == clock.now and saved.reason == result.reason


def test_a_pause_survives_a_restart_without_asking_the_ledger(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    restarted = StrategyPauseService(
        trades=FakeLedger(None),
        store=store,
        clock=clock,  # the ledger is down after the restart
    )
    result = restarted.check("testnet", STRAT, policy())
    assert result.paused is True and result.reason is not None


def test_checking_again_is_idempotent_and_keeps_the_first_pause_time(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, losing(10))
    first = service.check("testnet", STRAT, policy())
    before = store.get("testnet", STRAT)
    clock.now += timedelta(hours=5)
    second = service.check("testnet", STRAT, policy())
    assert second == first
    assert store.get("testnet", STRAT) == before


def test_a_pause_does_not_lift_itself_when_the_numbers_recover(tmp_path: Path) -> None:
    trades = losing(10)
    service, ledger, _, _ = make(tmp_path, trades)
    service.check("testnet", STRAT, policy())
    ledger.trades = [*trades, trade(11, "30")]
    assert service.check("testnet", STRAT, policy()).paused is True


def test_negative_expectancy_after_the_minimum_sample_pauses(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [trade(i, "-0.1") for i in range(1, 41)])
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and "expectancy" in (result.reason or "")


def test_the_owner_thresholds_in_the_policy_apply(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, losing(3))
    assert service.check("testnet", STRAT, policy()).paused is False
    assert (
        service.check(
            "testnet", STRAT, policy(max_drawdown_r="3", min_trades_for_expectancy=40)
        ).paused
        is True
    )


def test_other_strategies_and_desks_are_not_affected(tmp_path: Path) -> None:
    trades = [*losing(10), *[trade(i, "-1", desk="spot_paper") for i in range(1, 11)]]
    service, _, store, _ = make(tmp_path, trades)
    assert service.check("testnet", STRAT, policy()).paused is True
    assert service.check("testnet", "other", policy()).paused is False
    assert service.check("spot_paper", "other", policy()).paused is False
    assert set(store.read_all()) == {("testnet", STRAT)}


def test_unpriced_trades_do_not_count(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [trade(i, None) for i in range(1, 60)])
    assert service.check("testnet", STRAT, policy()).paused is False


def test_an_incomplete_ledger_does_not_pause_and_says_so(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, None)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False
    assert any("could not be fetched" in w for w in result.warnings)
    assert store.read_all() == {}


def test_an_incomplete_ledger_never_lifts_a_pause(tmp_path: Path) -> None:
    service, ledger, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    assert service.check("testnet", STRAT, policy()).paused is True


def test_a_ledger_that_raises_is_treated_as_incomplete(tmp_path: Path) -> None:
    class Boom:
        def closed_trades(self, *args: object) -> tuple[LedgerTrade, ...]:
            raise RuntimeError("gate exploded")

    store = JsonStrategyPauseStore(tmp_path / "p.json")
    service = StrategyPauseService(trades=Boom(), store=store, clock=Clock())
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False
    assert any("gate exploded" in w for w in result.warnings)


def test_an_unreadable_state_file_means_paused(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, [])
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True
    assert result.reason is not None and "unreadable" in result.reason
    assert path.read_text(encoding="utf-8") == "{broken"  # never overwritten
    del store


def test_a_failed_save_still_pauses_for_this_step(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, losing(10))
    blocker = tmp_path / "runtime"
    blocker.write_text("a file where the folder should be", encoding="utf-8")
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True
    assert any("could not be saved" in w for w in result.warnings)


def test_the_auto_pause_is_written_to_the_audit_log_once(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    service.check("testnet", STRAT, policy())
    lines = (tmp_path / "runtime" / "audit.log").read_text().splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["event"] == "strategy_auto_paused"
    assert entry["desk"] == "testnet" and entry["strategy"] == STRAT and entry["reason"]


def test_resume_clears_the_pause_and_the_old_trades_no_longer_count(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    clock.now += timedelta(days=1)
    entry = service.resume("testnet", STRAT, "reviewed: the feed was bad")
    assert entry.paused is False
    assert entry.resumed_at == clock.now and entry.resume_reason == "reviewed: the feed was bad"
    saved = store.get("testnet", STRAT)
    assert saved == entry
    # The ten old losses are before the baseline: no instant re-pause.
    assert service.check("testnet", STRAT, policy()).paused is False


def test_after_a_resume_only_new_trades_can_pause_again(tmp_path: Path) -> None:
    old = losing(10)
    service, ledger, _, clock = make(tmp_path, old)
    service.check("testnet", STRAT, policy())
    clock.now = T0 + timedelta(days=20)
    service.resume("testnet", STRAT, "ok")
    later = [trade(24 * 21 + i, "-1") for i in range(10)]  # closed after the resume
    ledger.trades = [*old, *later]
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and "drawdown 10.00R" in (result.reason or "")


def test_resuming_a_strategy_that_is_not_paused_is_refused(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [])
    with pytest.raises(StrategyNotPaused):
        service.resume("testnet", STRAT, "why not")


def test_a_manual_pause_record_is_honoured(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, [])
    store.save(paused_entry(None, desk="testnet", strategy=STRAT, reason="manual", now=clock.now))
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.reason == "manual"


def test_the_report_lists_known_and_traded_strategies_with_their_numbers(
    tmp_path: Path,
) -> None:
    trades = [*losing(4, "-1"), trade(5, "2", strategy="other")]
    service, _, _, _ = make(tmp_path, trades)
    rows, warnings = service.report(policy())
    by_key = {(r.desk, r.strategy): r for r in rows}
    assert set(by_key) == {("testnet", STRAT), ("testnet", "other")}
    mine = by_key[("testnet", STRAT)]
    assert mine.paused is False and mine.evaluated is True
    assert mine.trades_since_resume == 4
    assert mine.cumulative_r == Decimal(-4) and mine.drawdown_r == Decimal(4)
    assert mine.expectancy_r == Decimal(-1)
    assert warnings == []


def test_the_report_counts_only_trades_since_the_resume(tmp_path: Path) -> None:
    old = losing(10)
    service, ledger, _, clock = make(tmp_path, old)
    service.check("testnet", STRAT, policy())
    clock.now = T0 + timedelta(days=20)
    service.resume("testnet", STRAT, "ok")
    ledger.trades = [*old, trade(24 * 21, "1")]
    (row, *_), _ = service.report(policy())
    assert row.trades_since_resume == 1 and row.cumulative_r == Decimal(1)
    assert row.resumed_at == clock.now and row.since == clock.now


def test_the_report_of_a_paused_strategy_needs_no_ledger_but_says_numbers_are_missing(
    tmp_path: Path,
) -> None:
    service, ledger, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    rows, warnings = service.report(policy())
    (row,) = [r for r in rows if r.strategy == STRAT]
    assert row.paused is True and row.reason
    assert row.evaluated is False and row.trades_since_resume is None
    assert any("could not be fetched" in w for w in warnings)


def test_the_report_never_writes_state(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, losing(10))
    service.report(policy())  # a read: even a breaching strategy is only paused by a run step
    assert store.read_all() == {}
