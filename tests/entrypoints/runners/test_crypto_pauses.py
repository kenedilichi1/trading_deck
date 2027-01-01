import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from desk.entrypoints.runners.crypto_pauses import (
    ResumeNotAudited,
    StrategyNotPaused,
    StrategyPauseService,
)
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import paused_entry
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.operations.infrastructure.strategy_pause_store import (
    JsonStrategyPauseStore,
    StrategyPauseStoreError,
)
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
        self.fresh_flags: list[bool] = []

    def closed_trades(
        self,
        desk: AutopilotDesk,
        policy: CryptoRiskPolicy | None,
        warnings: list[str],
        *,
        fresh: bool = False,
    ) -> tuple[LedgerTrade, ...] | None:
        del policy
        self.calls += 1
        self.fresh_flags.append(fresh)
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
    assert result.reason is not None and "fell 10.0R below its peak" in result.reason
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True
    assert saved.paused_at == clock.now and saved.reason == result.reason


def test_a_pause_survives_a_restart_without_asking_the_ledger(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    restarted = StrategyPauseService(
        trades=FakeLedger(None),  # the ledger is down after the restart
        store=store,
        clock=clock,
        audit_path=tmp_path / "audit.log",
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
    assert result.paused is True and "average" in (result.reason or "")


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


def test_an_incomplete_ledger_does_not_pause_and_says_so(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, None)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False
    assert any("could not be fetched" in w for w in result.warnings)
    saved = store.get("testnet", STRAT)  # only the failed-check count is recorded
    assert saved is not None and saved.paused is False and saved.failed_checks == 1


def test_an_incomplete_ledger_never_lifts_a_pause(tmp_path: Path) -> None:
    service, ledger, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    assert service.check("testnet", STRAT, policy()).paused is True


def test_a_ledger_that_raises_is_treated_as_incomplete(tmp_path: Path) -> None:
    class Boom:
        def closed_trades(self, *args: object, **kwargs: object) -> tuple[LedgerTrade, ...]:
            raise RuntimeError("gate exploded")

    store = JsonStrategyPauseStore(tmp_path / "p.json")
    service = StrategyPauseService(
        trades=Boom(), store=store, clock=Clock(), audit_path=tmp_path / "audit.log"
    )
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
    assert result.reason is not None and "can't be read" in result.reason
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
    assert result.paused is True and "fell 10.0R below its peak" in (result.reason or "")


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
    report = service.report(policy())
    rows, warnings = report.rows, report.warnings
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
    (row, *_) = service.report(policy()).rows
    assert row.trades_since_resume == 1 and row.cumulative_r == Decimal(1)
    assert row.resumed_at == clock.now and row.since == clock.now


def test_the_report_of_a_paused_strategy_needs_no_ledger_but_says_numbers_are_missing(
    tmp_path: Path,
) -> None:
    service, ledger, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    report = service.report(policy())
    rows, warnings = report.rows, report.warnings
    (row,) = [r for r in rows if r.strategy == STRAT]
    assert row.paused is True and row.reason
    assert row.evaluated is False and row.trades_since_resume is None
    assert any("could not be fetched" in w for w in warnings)


def test_the_report_never_writes_state(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, losing(10))
    service.report(policy())  # a read: even a breaching strategy is only paused by a run step
    assert store.read_all() == {}


def test_check_passes_the_fresh_flag_to_the_ledger(tmp_path: Path) -> None:
    service, ledger, _, _ = make(tmp_path, [])
    service.check("testnet", STRAT, policy())
    service.check("testnet", STRAT, policy(), fresh=True)
    assert ledger.fresh_flags == [False, True]


def test_the_report_reads_the_ledger_from_the_cache(tmp_path: Path) -> None:
    service, ledger, _, _ = make(tmp_path, [])
    service.report(policy())
    assert ledger.fresh_flags and not any(ledger.fresh_flags)


def test_resume_is_audited_before_the_state_is_saved(tmp_path: Path) -> None:
    service, _, _, clock = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    service.resume("testnet", STRAT, "reviewed")
    lines = (tmp_path / "runtime" / "audit.log").read_text().splitlines()
    entry = json.loads(lines[-1])
    assert entry["event"] == "strategy_resumed" and entry["reason"] == "reviewed"
    assert entry["desk"] == "testnet" and entry["strategy"] == STRAT
    assert entry["time"] == clock.now.isoformat()


def test_resume_is_refused_when_the_audit_row_cannot_be_written(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    audit = tmp_path / "runtime" / "audit.log"
    audit.unlink()
    audit.mkdir()  # a folder where the log file should be: appending fails
    with pytest.raises(ResumeNotAudited):
        service.resume("testnet", STRAT, "reviewed")
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True


def test_resume_with_a_corrupt_store_raises_and_changes_nothing(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [])
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(StrategyPauseStoreError):
        service.resume("testnet", STRAT, "reviewed")
    assert path.read_text(encoding="utf-8") == "{broken"
    assert not (tmp_path / "runtime" / "audit.log").exists()


def test_the_unreadable_reason_points_at_a_developer_fix_not_a_command(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [])
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    result = service.check("testnet", STRAT, policy())
    assert result.reason == (
        "Pause records can't be read; every strategy is held for safety until a developer "
        "repairs them"
    )


def test_resumable_is_true_only_for_a_normally_paused_row(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [*losing(10), trade(1, "1", strategy="other")])
    service.check("testnet", STRAT, policy())
    rows = {r.strategy: r for r in service.report(policy()).rows if r.desk == "testnet"}
    assert rows[STRAT].paused is True and rows[STRAT].resumable is True
    assert rows["other"].paused is False and rows["other"].resumable is False


def test_no_row_is_resumable_when_the_store_is_unreadable(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [trade(1, "1")])
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    report = service.report(policy())
    assert report.rows and all(r.paused and not r.resumable for r in report.rows)
    assert any("Pause records can't be read" in (r.reason or "") for r in report.rows)


def test_the_report_counts_active_strategies_it_could_not_judge(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, None)  # the ledger is incomplete
    report = service.report(policy())
    assert report.unevaluated == 1  # the one known testnet strategy
    assert report.attention == (
        "Auto-pause can't judge 1 strategy because the trade history is incomplete; "
        "it keeps trading unjudged."
    )


def test_the_attention_message_is_plural_for_several_and_absent_when_all_is_judged(
    tmp_path: Path,
) -> None:
    ledger = FakeLedger(None)
    store = JsonStrategyPauseStore(tmp_path / "p.json")
    service = StrategyPauseService(
        trades=ledger,
        store=store,
        clock=Clock(),
        audit_path=tmp_path / "audit.log",
        known_strategies=lambda desk: ("a", "b") if desk == "testnet" else ("c",),
    )
    report = service.report(policy())
    assert report.unevaluated == 3  # a, b and c: no desk's ledger could be read
    assert report.attention is not None and "3 strategies" in report.attention
    ledger.trades = []
    healthy = service.report(policy())
    assert healthy.unevaluated == 0 and healthy.attention is None


def test_a_paused_strategy_is_not_counted_as_unjudged(tmp_path: Path) -> None:
    service, ledger, _, _ = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    report = service.report(policy())
    assert report.unevaluated == 0 and report.attention is None


# ---- unpriced losing trades count as -1R toward the pause only ---------------------------


def unpriced(hours: int, *, strategy: str = STRAT) -> LedgerTrade:
    return trade(hours, None, strategy=strategy)


def test_unpriced_trades_pause_a_strategy_and_the_reason_says_so(tmp_path: Path) -> None:
    service, _, store, _ = make(tmp_path, [unpriced(i) for i in range(1, 11)])
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "pause"
    assert result.reason == (
        "fell 10.0R below its peak (limit 10R) (includes 10 unpriced trades counted as \u22121R)"
    )
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.reason == result.reason


def test_the_report_shows_how_many_assumed_losses_are_in_the_numbers(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, [trade(1, "1"), unpriced(2), unpriced(3)])
    (row,) = [r for r in service.report(policy()).rows if r.strategy == STRAT]
    assert row.assumed_loss_trades == 2
    assert row.trades_since_resume == 3 and row.cumulative_r == Decimal(-1)


# ---- data hold: a strategy that cannot be judged for too long ---------------------------


def read_audit(tmp_path: Path) -> list[dict[str, str]]:
    path = tmp_path / "runtime" / "audit.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def fail_checks(service: StrategyPauseService, clock: Clock, n: int, *, minutes: int = 60) -> None:
    for _ in range(n):
        service.check("testnet", STRAT, policy())
        clock.now += timedelta(minutes=minutes)


def test_five_failed_checks_do_not_hold(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 5)
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.failed_checks == 5 and saved.data_hold is False
    assert read_audit(tmp_path) == []


def test_the_sixth_consecutive_failed_check_holds_new_entries(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 5)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "data_hold"
    assert result.reason == "trade history unavailable since 2026-06-11 08:00 UTC"
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.data_hold is True and saved.failed_checks == 6
    assert saved.paused is False  # not an owner pause
    (line,) = read_audit(tmp_path)
    assert line["event"] == "strategy_data_hold_on"
    assert line["desk"] == "testnet" and line["strategy"] == STRAT and line["reason"]


def test_twenty_four_hours_unjudged_holds_with_only_two_checks(tmp_path: Path) -> None:
    service, _, _, clock = make(tmp_path, None)
    first = service.check("testnet", STRAT, policy())
    assert first.paused is False
    clock.now += timedelta(hours=23, minutes=59)
    assert service.check("testnet", STRAT, policy()).paused is False
    clock.now += timedelta(minutes=1)
    held = service.check("testnet", STRAT, policy())
    assert held.paused is True and held.kind == "data_hold"


def test_a_hold_does_not_announce_itself_again_and_keeps_its_first_time(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 8)
    assert len(read_audit(tmp_path)) == 1
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.unjudged_since == T0 + timedelta(days=10)


def test_the_first_successful_check_lifts_the_hold_and_applies_the_normal_rule(
    tmp_path: Path,
) -> None:
    service, ledger, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    assert service.check("testnet", STRAT, policy()).kind == "data_hold"
    ledger.trades = [trade(1, "1")]  # the history is back and the strategy is healthy
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.data_hold is False and saved.failed_checks == 0
    assert saved.unjudged_since is None
    assert [line["event"] for line in read_audit(tmp_path)] == [
        "strategy_data_hold_on",
        "strategy_data_hold_lifted",
    ]


def test_a_lifted_hold_is_judged_by_the_normal_rule_in_the_same_check(tmp_path: Path) -> None:
    service, ledger, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    ledger.trades = losing(10)  # the history is back, and it is bad
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "pause"
    assert "fell 10.0R below its peak" in (result.reason or "")
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True and saved.data_hold is False
    events = [line["event"] for line in read_audit(tmp_path)]
    assert events == ["strategy_data_hold_on", "strategy_data_hold_lifted", "strategy_auto_paused"]


def test_a_successful_check_resets_the_failure_counter(tmp_path: Path) -> None:
    service, ledger, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 5)
    ledger.trades = []
    assert service.check("testnet", STRAT, policy()).paused is False
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.failed_checks == 0 and saved.unjudged_since is None
    ledger.trades = None
    fail_checks(service, clock, 5)  # five more: still under six in a row
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.data_hold is False and saved.failed_checks == 5


def test_a_hold_survives_a_restart_and_its_counters_persist(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    restarted = StrategyPauseService(
        trades=FakeLedger(None),
        store=JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json"),
        clock=clock,
        audit_path=tmp_path / "runtime" / "audit.log",
    )
    result = restarted.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "data_hold"
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.failed_checks == 7


def test_a_partial_streak_survives_a_restart(tmp_path: Path) -> None:
    service, _, _, clock = make(tmp_path, None)
    fail_checks(service, clock, 5)
    restarted = StrategyPauseService(
        trades=FakeLedger(None),
        store=JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json"),
        clock=clock,
        audit_path=tmp_path / "runtime" / "audit.log",
    )
    assert restarted.check("testnet", STRAT, policy()).kind == "data_hold"  # the sixth in a row


def test_an_owner_pause_is_never_turned_into_a_data_hold(tmp_path: Path) -> None:
    service, ledger, store, clock = make(tmp_path, losing(10))
    service.check("testnet", STRAT, policy())
    ledger.trades = None
    fail_checks(service, clock, 8)
    result = service.check("testnet", STRAT, policy())
    assert result.kind == "pause"
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True and saved.data_hold is False


def test_a_ledger_that_raises_counts_as_a_failed_check(tmp_path: Path) -> None:
    class Boom:
        def closed_trades(self, *args: object, **kwargs: object) -> tuple[LedgerTrade, ...]:
            raise RuntimeError("gate exploded")

    store = JsonStrategyPauseStore(tmp_path / "p.json")
    clock = Clock()
    service = StrategyPauseService(
        trades=Boom(), store=store, clock=clock, audit_path=tmp_path / "audit.log"
    )
    kinds = []
    for _ in range(6):
        kinds.append(service.check("testnet", STRAT, policy()).kind)
        clock.now += timedelta(hours=1)
    assert kinds == ["pause"] * 5 + ["data_hold"]


def test_an_unreadable_store_still_holds_everything(tmp_path: Path) -> None:
    service, _, _, _ = make(tmp_path, None)
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and "can't be read" in (result.reason or "")


def test_the_report_shows_the_hold_and_it_is_not_resumable(tmp_path: Path) -> None:
    service, _, _, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    report = service.report(policy())
    (row,) = [r for r in report.rows if r.strategy == STRAT]
    assert row.data_hold is True and row.paused is False and row.resumable is False
    assert row.failed_checks == 6 and row.unjudged_since == T0 + timedelta(days=10)
    assert report.data_holds == 1
    assert report.unevaluated == 1
    assert report.attention == (
        "Auto-pause can't judge 1 strategy because the trade history is incomplete; it is on a "
        "data hold (no new entries) until the history can be read again."
    )


def test_the_attention_message_separates_held_from_still_trading(tmp_path: Path) -> None:
    ledger = FakeLedger(None)
    clock = Clock()
    service = StrategyPauseService(
        trades=ledger,
        store=JsonStrategyPauseStore(tmp_path / "p.json"),
        clock=clock,
        audit_path=tmp_path / "audit.log",
        known_strategies=lambda desk: ("a", "b") if desk == "testnet" else (),
    )
    for _ in range(6):
        service.check("testnet", "a", policy())  # only "a" reaches the hold
        clock.now += timedelta(hours=1)
    report = service.report(policy())
    assert report.unevaluated == 2 and report.data_holds == 1
    assert report.attention == (
        "Auto-pause can't judge 2 strategies because the trade history is incomplete; 1 is on a "
        "data hold (no new entries) until the history can be read again, the rest keep trading "
        "unjudged."
    )


def test_a_hold_is_not_counted_as_a_judged_strategy_after_the_history_returns(
    tmp_path: Path,
) -> None:
    service, ledger, _, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    ledger.trades = []
    (row,) = [r for r in service.report(policy()).rows if r.strategy == STRAT]
    # The hold lifts at the next run-step check; a read-only report still shows what is enforced.
    assert row.data_hold is True and row.evaluated is True


def test_checks_in_the_same_bar_count_once_however_many_lanes_make_them(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    for _ in range(4):  # four lanes and a re-run, all inside one H1 bar
        service.check("testnet", STRAT, policy(), bar=timedelta(hours=1))
        clock.now += timedelta(minutes=10)
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.failed_checks == 1 and saved.data_hold is False


def test_six_unjudged_h1_bars_hold_and_five_do_not(tmp_path: Path) -> None:
    service, _, store, clock = make(tmp_path, None)
    for _ in range(5):
        for _lane in range(3):  # three symbols a bar
            result = service.check("testnet", STRAT, policy(), bar=timedelta(hours=1))
            clock.now += timedelta(minutes=10)
            assert result.paused is False
        clock.now += timedelta(minutes=30)
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.failed_checks == 5
    held = service.check("testnet", STRAT, policy(), bar=timedelta(hours=1))
    assert held.kind == "data_hold" and held.paused is True


def test_h4_reaches_a_hold_after_six_bars_or_24_hours(tmp_path: Path) -> None:
    service, _, _, clock = make(tmp_path, None)
    four = timedelta(hours=4)
    kinds = []
    for _ in range(6):
        kinds.append(service.check("testnet", STRAT, policy(), bar=four).paused)
        clock.now += four
    assert kinds == [False] * 5 + [True]  # the sixth bar, 20 h in
    other, _, _, clock2 = make(tmp_path / "b", None)
    assert other.check("testnet", STRAT, policy(), bar=four).paused is False
    clock2.now += timedelta(hours=24)
    assert other.check("testnet", STRAT, policy(), bar=four).paused is True  # two checks, 24 h


# ---- fail closed when the pause records cannot be saved -----------------------------------


def unwritable(tmp_path: Path) -> None:
    """A file where the runtime folder should be: reads see nothing, every save fails."""
    (tmp_path / "runtime").write_text("a file where the folder should be", encoding="utf-8")


def test_every_save_failing_holds_from_the_first_unjudged_check(tmp_path: Path) -> None:
    unwritable(tmp_path)
    service, _, _, clock = make(tmp_path, None)
    for hour in range(48):  # two days of hourly checks: never a moment without the hold
        result = service.check("testnet", STRAT, policy())
        assert result.paused is True and result.kind == "data_hold", hour
        clock.now += timedelta(hours=1)
    assert result.reason == "trade history unavailable and pause records can't be saved"
    assert any("could not be saved" in w for w in result.warnings)


def test_a_failed_save_does_not_hold_a_strategy_the_ledger_can_judge(tmp_path: Path) -> None:
    unwritable(tmp_path)
    service, _, _, _ = make(tmp_path, [])
    assert service.check("testnet", STRAT, policy()).paused is False


def test_a_hold_already_on_still_holds_when_a_later_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    assert service.check("testnet", STRAT, policy()).kind == "data_hold"

    def broken(entry: object) -> None:
        raise StrategyPauseStoreError("disk full")

    monkeypatch.setattr(store, "save", broken)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "data_hold"


def test_a_failed_reset_save_still_clears_the_hold_fields_from_the_pause_that_follows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ledger, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    assert store.get("testnet", STRAT) is not None
    ledger.trades = losing(10)  # the history is back, and it is bad
    real_save = store.save
    calls: list[bool] = []

    def flaky(entry: object) -> None:
        calls.append(True)
        if len(calls) == 1:  # the reset save fails; the pause save after it works
            raise StrategyPauseStoreError("disk hiccup")
        real_save(entry)  # type: ignore[arg-type]

    monkeypatch.setattr(store, "save", flaky)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is True and result.kind == "pause"
    assert any("could not be reset" in w for w in result.warnings)
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True
    assert saved.data_hold is False and saved.failed_checks == 0 and saved.unjudged_since is None
    resumed = service.resume("testnet", STRAT, "reviewed")
    assert resumed.data_hold is False and resumed.failed_checks == 0
    (row,) = [r for r in service.report(policy()).rows if r.strategy == STRAT]
    assert row.data_hold is False and row.paused is False


def test_a_failed_reset_save_alone_is_a_warning_and_the_strategy_trades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, ledger, store, clock = make(tmp_path, None)
    fail_checks(service, clock, 6)
    ledger.trades = []

    def broken(entry: object) -> None:
        raise StrategyPauseStoreError("disk full")

    monkeypatch.setattr(store, "save", broken)
    result = service.check("testnet", STRAT, policy())
    assert result.paused is False
    assert any("could not be reset" in w for w in result.warnings)


# --- owner alerts ---------------------------------------------------------------------------


def with_notifier(service: StrategyPauseService, notifier: object) -> StrategyPauseService:
    return StrategyPauseService(
        trades=service._trades,
        store=service._store,
        clock=service._clock,
        audit_path=service._audit_path,
        known_strategies=service._known,
        notifier=notifier,  # type: ignore[arg-type]
    )


def test_an_auto_pause_sends_one_alert_naming_desk_strategy_and_reason(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    base, _, _, _ = make(tmp_path, losing(10))
    note = RecordingNotifier()
    service = with_notifier(base, note)
    service.check("testnet", STRAT, policy())
    service.check("testnet", STRAT, policy())  # already paused: nothing new to say
    (message,) = note.messages
    assert "testnet" in message.lower() and STRAT in message and "paused" in message
    assert "10.0R below its peak" in message


def test_a_data_hold_starting_and_lifting_each_send_one_alert(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    base, ledger, _, clock = make(tmp_path, None)
    note = RecordingNotifier()
    service = with_notifier(base, note)
    fail_checks(service, clock, 8)
    assert len(note.messages) == 1
    assert "data hold" in note.messages[0].lower() and STRAT in note.messages[0]
    ledger.trades = [trade(1, "1")]
    service.check("testnet", STRAT, policy())
    assert len(note.messages) == 2
    assert "lifted" in note.messages[1].lower() and STRAT in note.messages[1]


def test_a_healthy_check_and_an_unjudged_one_below_the_threshold_send_nothing(
    tmp_path: Path,
) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    base, _, _, clock = make(tmp_path, None)
    note = RecordingNotifier()
    fail_checks(with_notifier(base, note), clock, 5)
    assert note.messages == []


def test_a_broken_notifier_changes_nothing_about_the_pause(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import BrokenNotifier

    base, _, store, _ = make(tmp_path, losing(10))
    note = BrokenNotifier()
    result = with_notifier(base, note).check("testnet", STRAT, policy())
    assert result.paused is True and "10.0R below its peak" in (result.reason or "")
    saved = store.get("testnet", STRAT)
    assert saved is not None and saved.paused is True
    assert note.calls == 1
