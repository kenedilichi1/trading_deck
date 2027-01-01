"""The crypto autopilot controller, driven synchronously with a fake clock and fake jobs."""

import threading
import time
from pathlib import Path

import pytest

from desk.entrypoints.api.jobs.crypto_autopilot import AutopilotRefused, CryptoAutopilot
from desk.entrypoints.api.jobs.models import CryptoRunStepJob, JobRequest, JobResult
from desk.operations.domain.crypto_autopilot import AutopilotConfig
from tests.entrypoints.api.jobs.crypto_autopilot_fixtures import (
    FakeClock,
    FakeJobs,
    Rig,
    all_pairs,
    failing_preflight,
    ok_handler,
    passing_preflight,
    run_step_result,
)

TESTNET_ONLY = AutopilotConfig(enable_spot_paper=False)
SPOT_ONLY = AutopilotConfig(enable_testnet=False)


def started(rig: Rig, config: AutopilotConfig | None = None) -> Rig:
    rig.autopilot.start(config or AutopilotConfig())
    rig.autopilot.warm_up()
    return rig


def test_a_fresh_controller_is_stopped(tmp_path: Path) -> None:
    status = Rig(tmp_path).autopilot.status()
    assert status.state == "stopped"
    assert status.cycles_completed == 0 and status.lanes == ()


def test_start_refuses_when_both_toggles_are_off(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig(enable_testnet=False, enable_spot_paper=False))
    assert e.value.status_code == 422
    assert rig.autopilot.status().state == "stopped"


@pytest.mark.parametrize("flag", ["crypto_flag", "global_flag"])
def test_start_refuses_while_a_kill_flag_is_engaged(tmp_path: Path, flag: str) -> None:
    rig = Rig(tmp_path)
    getattr(rig, flag).write_text("")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig())
    assert e.value.status_code == 409
    assert "Safety → Clear kill switch" in e.value.message
    assert "desk " not in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.preflight_calls == 0


def test_start_refuses_live_account_mode(tmp_path: Path) -> None:
    rig = Rig(tmp_path, account_mode="live")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig())
    assert e.value.status_code == 422 and "live" in e.value.message
    assert rig.preflight_calls == 0


def test_preflight_failure_refuses_start_with_check_details(tmp_path: Path) -> None:
    rig = Rig(tmp_path, preflight=failing_preflight)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig())
    assert e.value.status_code == 422
    assert [c.name for c in e.value.checks] == ["credentials"]
    assert rig.autopilot.status().state == "stopped"


def test_preflight_only_runs_when_testnet_is_on(tmp_path: Path) -> None:
    rig = Rig(tmp_path, preflight=failing_preflight)
    rig.autopilot.start(SPOT_ONLY)  # spot paper needs no keys
    assert rig.preflight_calls == 0
    assert rig.autopilot.status().state == "starting"


def test_start_while_running_or_starting_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(AutopilotConfig())
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig())
    assert e.value.status_code == 409
    rig.autopilot.warm_up()
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "running"
    with pytest.raises(AutopilotRefused):
        rig.autopilot.start(AutopilotConfig())


def test_warm_up_fetches_h1_h4_d1_for_each_symbol_and_spot_only_when_on(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    started(rig, AutopilotConfig())
    assert len(rig.jobs.fetches) == 9
    assert {(f.params.symbol, f.params.timeframe) for f in rig.jobs.fetches} == {
        (s, tf) for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT") for tf in ("H1", "H4", "D1")
    }
    assert all(f.params.include_spot for f in rig.jobs.fetches)

    rig2 = Rig(tmp_path / "b")
    (tmp_path / "b").mkdir()
    started(rig2, TESTNET_ONLY)
    assert not any(f.params.include_spot for f in rig2.jobs.fetches)


def test_warm_up_failure_is_recorded_but_does_not_block(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if r.kind == "crypto_fetch":
            return "failed", None, "gate.io unreachable"
        return ok_handler(r)

    rig = Rig(tmp_path, handler=handler)
    started(rig)
    status = rig.autopilot.status()
    assert status.last_error and "gate.io unreachable" in status.last_error
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "running"
    assert len(rig.jobs.run_steps) == 18


def test_first_tick_runs_every_lane_live_with_the_spec_filename(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    rig.autopilot.tick()
    steps = rig.jobs.run_steps
    assert len(steps) == 18
    assert {s.params.bars_source for s in steps} == {"live"}
    assert {s.params.execution_mode for s in steps} == {"testnet", "spot_paper"}
    assert "crypto_trend_4h.yaml" in {s.params.spec for s in steps}
    status = rig.autopilot.status()
    assert status.state == "running"
    assert status.cycles_completed == 1
    assert status.last_cycle_at == rig.clock.now
    assert len(status.lanes) == 18
    assert all(ls.last_bar_time is not None for ls in status.lanes)


def test_ticks_only_run_lanes_with_a_new_closed_bar(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    rig.autopilot.tick()
    rig.jobs.requests.clear()

    rig.autopilot.tick()  # same instant: nothing new
    assert rig.jobs.run_steps == []
    assert rig.autopilot.status().cycles_completed == 1

    rig.clock.advance(hours=1)  # 13:00:20 -> only H1 lanes (3 testnet + 9 spot)
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 12
    assert rig.autopilot.status().cycles_completed == 2

    rig.jobs.requests.clear()
    rig.clock.advance(hours=3)  # 16:00:20 -> H4 closes too
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 18


def test_tick_returns_seconds_to_the_next_bar_close_plus_buffer(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    wait = rig.autopilot.tick()
    assert wait == pytest.approx(3600 - 20 + 15)
    status = rig.autopilot.status()
    assert status.next_run_at is not None
    assert (status.next_run_at - rig.clock.now).total_seconds() == pytest.approx(wait)


def test_tick_waits_out_the_close_buffer(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.clock.now = rig.clock.now.replace(minute=0, second=5)  # 12:00:05, inside the buffer
    started(rig)
    rig.autopilot.tick()
    # the 11:00 bars count as closed, so the first cycle still runs every lane once
    assert len(rig.jobs.run_steps) == 18
    rig.jobs.requests.clear()
    rig.clock.advance(seconds=5)  # 12:00:10: the 12:00 bar is not settled yet
    rig.autopilot.tick()
    assert rig.jobs.run_steps == []
    rig.clock.advance(seconds=5)  # 12:00:15
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 18


def test_fills_and_rejections_are_counted(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        assert isinstance(r, CryptoRunStepJob)
        outcome = "filled" if r.params.symbol == "BTCUSDT" else "rejected"
        return "done", run_step_result(r, outcome=outcome), None

    rig = Rig(tmp_path, handler=handler)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.trades_filled == 2 and status.trades_rejected == 4


def test_kill_flag_engaged_mid_run_halts_before_the_next_lane(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        rig.crypto_flag.write_text("")  # engaged while the first lane runs
        return ok_handler(r)

    rig.jobs.handler = handler
    rig.autopilot.start(AutopilotConfig())
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 1
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and "Safety → Clear kill switch" in status.halt_reason
    assert rig.crypto_flag.exists()  # never cleared


def test_global_kill_flag_halts_before_the_first_lane(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(AutopilotConfig())
    rig.global_flag.write_text("")
    rig.autopilot.tick()
    assert rig.jobs.run_steps == []
    assert rig.autopilot.status().state == "halted"
    assert rig.global_flag.exists()


@pytest.mark.parametrize("field", ["kill", "halted"])
def test_a_run_step_reporting_kill_or_halt_halts_the_autopilot(tmp_path: Path, field: str) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        assert isinstance(r, CryptoRunStepJob)
        return (
            "done",
            run_step_result(
                r,
                kill=field == "kill",
                halted=field == "halted",
                halt_reason="drawdown breach",
            ),
            None,
        )

    rig = Rig(tmp_path, handler=handler)
    rig.autopilot.start(AutopilotConfig())
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 1
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and "drawdown breach" in status.halt_reason


def test_consecutive_failed_cycles_halt_and_a_good_cycle_resets_the_count(tmp_path: Path) -> None:
    failing = True

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if failing and r.kind == "crypto_run_step":
            return "failed", None, "boom"
        return ok_handler(r)

    rig = Rig(tmp_path, handler=handler)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 1
    assert rig.autopilot.status().last_error == "boom" or "boom" in (
        rig.autopilot.status().last_error or ""
    )
    rig.clock.advance(hours=1)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 2
    assert rig.autopilot.status().state == "running"

    failing = False
    rig.clock.advance(hours=1)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 0

    failing = True
    for _ in range(3):
        rig.clock.advance(hours=1)
        rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and "3" in status.halt_reason
    rig.jobs.requests.clear()
    rig.clock.advance(hours=1)
    rig.autopilot.tick()  # halted stays halted and does nothing
    assert rig.jobs.requests == []


def test_stop_goes_to_stopped_without_touching_flags_and_start_works_again(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    rig.autopilot.tick()
    stopped = rig.autopilot.stop()
    assert stopped.state == "stopped"
    assert not rig.crypto_flag.exists() and not rig.global_flag.exists()
    assert rig.autopilot.tick() is None

    again = rig.autopilot.start(AutopilotConfig())
    assert again.state == "starting"
    assert again.cycles_completed == 0  # a new session
    rig.autopilot.warm_up()
    rig.jobs.requests.clear()
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 18


def test_stop_after_a_halt_returns_to_stopped_and_can_restart(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(AutopilotConfig())
    rig.global_flag.write_text("")
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "halted"
    assert rig.autopilot.stop().state == "stopped"
    with pytest.raises(AutopilotRefused):  # still killed
        rig.autopilot.start(AutopilotConfig())


def test_stop_between_lanes_ends_the_cycle(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        rig.autopilot.stop()
        return ok_handler(r)

    rig.jobs.handler = handler
    rig.autopilot.start(AutopilotConfig())
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 1
    assert rig.autopilot.status().state == "stopped"


# --- the real thread -----------------------------------------------------------------------


def wait_for(predicate: "object", timeout: float = 5.0) -> None:
    assert callable(predicate)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition not reached")


def threaded(tmp_path: Path) -> tuple[CryptoAutopilot, FakeJobs]:
    jobs = FakeJobs()
    autopilot = CryptoAutopilot(
        jobs=jobs,
        clock=FakeClock(),
        crypto_flag=tmp_path / "KILL_CRYPTO",
        global_flag=lambda: tmp_path / "KILL",
        account_mode=lambda: "testnet",
        preflight=passing_preflight,
        spec_pairs=all_pairs,
        poll_seconds=0.001,
    )
    return autopilot, jobs


def test_the_worker_thread_runs_a_cycle_then_close_joins_it(tmp_path: Path) -> None:
    autopilot, jobs = threaded(tmp_path)
    autopilot.start(AutopilotConfig())
    wait_for(lambda: autopilot.status().cycles_completed == 1)
    assert autopilot.status().state == "running"
    thread = autopilot.worker
    assert thread is not None and thread.is_alive() and thread.daemon
    autopilot.close()
    assert not thread.is_alive()
    assert autopilot.status().state == "stopped"
    assert len(jobs.run_steps) == 18


def test_stop_then_start_again_with_the_real_thread(tmp_path: Path) -> None:
    autopilot, _ = threaded(tmp_path)
    try:
        autopilot.start(AutopilotConfig())
        wait_for(lambda: autopilot.status().cycles_completed == 1)
        assert autopilot.stop().state == "stopped"
        assert autopilot.worker is None or not autopilot.worker.is_alive()
        autopilot.start(AutopilotConfig())
        wait_for(lambda: autopilot.status().cycles_completed == 1)
        assert autopilot.status().state == "running"
    finally:
        autopilot.close()


def test_close_is_safe_when_never_started_and_twice(tmp_path: Path) -> None:
    autopilot, _ = threaded(tmp_path)
    autopilot.close()
    autopilot.close()
    assert threading.active_count() >= 1


def test_lanes_only_cover_the_pairs_each_spec_trades(tmp_path: Path) -> None:
    def pairs(spec: str) -> frozenset[str]:
        if spec.startswith("crypto_"):
            return frozenset({"BTCUSDT", "ETHUSDT"})  # no SOLUSDT, as in the real specs
        return frozenset({"BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"})

    rig = started(Rig(tmp_path, spec_pairs=pairs))
    rig.autopilot.tick()
    testnet = [r.params.symbol for r in rig.jobs.run_steps if r.params.execution_mode == "testnet"]
    assert "SOLUSDT" not in testnet
    assert len(testnet) == 4
    assert len(rig.autopilot.status().lanes) == 16
    assert rig.autopilot.status().consecutive_errors == 0


def test_start_refuses_when_a_spec_cannot_be_read(tmp_path: Path) -> None:
    def broken(spec: str) -> frozenset[str]:
        raise ValueError(f"cannot read {spec}")

    rig = Rig(tmp_path, spec_pairs=broken)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig())
    assert e.value.status_code == 422
    assert "cannot read" in e.value.message
    assert rig.autopilot.status().state == "stopped"


def test_start_with_testnet_refuses_unless_account_mode_is_testnet(tmp_path: Path) -> None:
    rig = Rig(tmp_path, account_mode="paper")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422
    assert "Run Gate.io Testnet" in e.value.message
    assert rig.preflight_calls == 0
    rig.autopilot.start(SPOT_ONLY)  # spot paper runs in paper mode
    assert rig.autopilot.status().state == "starting"


@pytest.mark.parametrize(("config", "mode"), [(SPOT_ONLY, "live"), (TESTNET_ONLY, "paper")])
def test_a_mode_change_mid_run_halts_before_the_next_lane(
    tmp_path: Path, config: AutopilotConfig, mode: str
) -> None:
    rig = started(Rig(tmp_path, account_mode="testnet"), config)
    rig.account_mode = mode
    rig.autopilot.tick()
    assert rig.jobs.run_steps == []
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and mode in status.halt_reason


def test_a_run_step_halt_without_the_kill_switch_does_not_point_to_clearing_it(
    tmp_path: Path,
) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        assert isinstance(r, CryptoRunStepJob)
        return "done", run_step_result(r, halted=True, halt_reason="daily loss limit"), None

    rig = started(Rig(tmp_path, handler=handler))
    rig.autopilot.tick()
    reason = rig.autopilot.status().halt_reason or ""
    assert "daily loss limit" in reason
    assert "Clear kill switch" not in reason
    assert "Crypto decision journal" in reason


def test_a_run_step_that_engaged_the_kill_switch_points_to_clearing_it(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        assert isinstance(r, CryptoRunStepJob)
        return "done", run_step_result(r, kill=True, halt_reason="drawdown breach"), None

    rig = started(Rig(tmp_path, handler=handler))
    rig.autopilot.tick()
    reason = rig.autopilot.status().halt_reason or ""
    assert "drawdown breach" in reason
    assert "Safety → Clear kill switch" in reason
