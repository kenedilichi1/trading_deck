"""The crypto autopilot controller, driven synchronously with a fake clock and fake jobs."""

import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from desk.entrypoints.api.jobs.crypto_autopilot import (
    MAX_NETWORK_OUTAGE,
    NETWORK_DOWN_MESSAGE,
    STOP_CHECK_INTERVAL_SECONDS,
    AutopilotRefused,
    CryptoAutopilot,
)
from desk.entrypoints.api.jobs.manager import NotCancellable
from desk.entrypoints.api.jobs.models import CryptoRunStepJob, Job, JobRequest, JobResult
from desk.entrypoints.runners.network import ExchangeUnreachable
from desk.operations.domain.crypto_autopilot import AutopilotConfig, AutopilotDesk
from tests.entrypoints.api.jobs.crypto_autopilot_fixtures import (
    T0,
    FakeClock,
    FakeJobs,
    Rig,
    SteppedJobs,
    all_pairs,
    desk_config,
    failing_preflight,
    ok_handler,
    passing_preflight,
    run_step_result,
)

TESTNET_ONLY = desk_config("testnet")
SPOT_ONLY = desk_config("spot_paper")


def started(rig: Rig, config: AutopilotConfig | None = None) -> Rig:
    rig.autopilot.start(config or rig.config())
    rig.autopilot.warm_up()
    return rig


def test_a_fresh_controller_is_stopped(tmp_path: Path) -> None:
    status = Rig(tmp_path).autopilot.status()
    assert status.state == "stopped"
    assert status.cycles_completed == 0 and status.lanes == ()


def test_start_refuses_when_no_strategy_is_selected(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(AutopilotConfig(desk="testnet", strategies=()))
    assert e.value.status_code == 422 and "Tick at least one" in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.preflight_calls == 0


@pytest.mark.parametrize(
    ("desk", "strategy", "fragment"),
    [
        ("testnet", "nope.yaml", "Unknown"),
        ("testnet", "spot_pullback_zone_1h.yaml", "other desk"),
        ("spot_paper", "crypto_trend_4h.yaml", "other desk"),
    ],
)
def test_start_refuses_an_unknown_or_other_desk_strategy(
    tmp_path: Path, desk: AutopilotDesk, strategy: str, fragment: str
) -> None:
    rig = Rig(tmp_path, desk=desk)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(desk_config(desk, strategy))
    assert e.value.status_code == 422 and fragment in e.value.message
    assert strategy in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.preflight_calls == 0


def test_start_refuses_a_config_for_the_other_desk(tmp_path: Path) -> None:
    rig = Rig(tmp_path, desk="testnet")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(SPOT_ONLY)
    assert e.value.status_code == 422
    assert rig.autopilot.status().state == "stopped"


@pytest.mark.parametrize("flag", ["crypto_flag", "global_flag"])
def test_start_refuses_while_a_kill_flag_is_engaged(tmp_path: Path, flag: str) -> None:
    rig = Rig(tmp_path)
    getattr(rig, flag).write_text("")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 409
    assert "Safety → Resume" in e.value.message
    assert "desk " not in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.preflight_calls == 0


def test_start_refuses_live_account_mode(tmp_path: Path) -> None:
    rig = Rig(tmp_path, account_mode="live")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422 and "live" in e.value.message
    assert rig.preflight_calls == 0


def test_preflight_failure_refuses_start_with_check_details(tmp_path: Path) -> None:
    rig = Rig(tmp_path, preflight=failing_preflight)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422
    assert [c.name for c in e.value.checks] == ["credentials"]
    assert rig.autopilot.status().state == "stopped"


def test_preflight_only_runs_for_the_testnet_desk(tmp_path: Path) -> None:
    rig = Rig(tmp_path, preflight=failing_preflight, desk="spot_paper")
    rig.autopilot.start(SPOT_ONLY)  # spot paper needs no keys
    assert rig.preflight_calls == 0
    assert rig.autopilot.status().state == "starting"


def test_start_while_running_or_starting_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 409
    assert "Gate.io Testnet" in e.value.message and "already running" in e.value.message
    rig.autopilot.warm_up()
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "running"
    with pytest.raises(AutopilotRefused):
        rig.autopilot.start(TESTNET_ONLY)


def test_the_spot_desk_is_named_in_its_already_running_refusal(tmp_path: Path) -> None:
    rig = Rig(tmp_path, desk="spot_paper")
    rig.autopilot.start(SPOT_ONLY)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(SPOT_ONLY)
    assert "Spot Paper" in e.value.message and "Gate.io" not in e.value.message


def test_warm_up_fetches_h1_h4_d1_for_each_symbol_and_spot_only_on_the_spot_desk(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path, desk="spot_paper")
    started(rig)
    assert len(rig.jobs.fetches) == 9
    # Spot run steps read only spot bars: no perp bars, no funding rates.
    assert {(f.params.symbol, f.params.timeframe) for f in rig.jobs.fetches} == {
        (s, tf)
        for s in ("BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT")
        for tf in ("H1", "H4", "D1")
    }
    assert not any(f.params.include_spot for f in rig.jobs.fetches)

    (tmp_path / "b").mkdir()
    rig2 = Rig(tmp_path / "b")
    started(rig2)
    assert len(rig2.jobs.fetches) == 9
    assert {f.params.symbol for f in rig2.jobs.fetches} == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}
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
    assert len(rig.jobs.run_steps) == 6


def test_first_tick_runs_every_lane_live_with_the_spec_filename(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    rig.autopilot.tick()
    steps = rig.jobs.run_steps
    assert len(steps) == 6
    assert {s.params.bars_source for s in steps} == {"live"}
    assert {s.params.execution_mode for s in steps} == {"testnet"}
    assert "crypto_trend_4h.yaml" in {s.params.spec for s in steps}
    status = rig.autopilot.status()
    assert status.state == "running"
    assert status.cycles_completed == 1
    assert status.last_cycle_at == rig.clock.now
    assert len(status.lanes) == 6
    assert all(ls.last_bar_time is not None for ls in status.lanes)


def test_ticks_only_run_lanes_with_a_new_closed_bar(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    rig.autopilot.tick()
    rig.jobs.requests.clear()

    rig.autopilot.tick()  # same instant: nothing new
    assert rig.jobs.run_steps == []
    assert rig.autopilot.status().cycles_completed == 1

    rig.clock.advance(hours=1)  # 13:00:20 -> only the 3 H1 lanes
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 3
    assert rig.autopilot.status().cycles_completed == 2

    rig.jobs.requests.clear()
    rig.clock.advance(hours=3)  # 16:00:20 -> H4 closes too
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 6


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
    assert len(rig.jobs.run_steps) == 6
    rig.jobs.requests.clear()
    rig.clock.advance(seconds=5)  # 12:00:10: the 12:00 bar is not settled yet
    rig.autopilot.tick()
    assert rig.jobs.run_steps == []
    rig.clock.advance(seconds=5)  # 12:00:15
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 6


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
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 1
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and "Safety → Resume" in status.halt_reason
    assert rig.crypto_flag.exists()  # never cleared


def test_global_kill_flag_halts_before_the_first_lane(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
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
    rig.autopilot.start(TESTNET_ONLY)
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

    again = rig.autopilot.start(TESTNET_ONLY)
    assert again.state == "starting"
    assert again.cycles_completed == 0  # a new session
    rig.autopilot.warm_up()
    rig.jobs.requests.clear()
    rig.autopilot.tick()
    assert len(rig.jobs.run_steps) == 6


def test_stop_after_a_halt_returns_to_stopped_and_can_restart(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.global_flag.write_text("")
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "halted"
    assert rig.autopilot.status().halt_reason
    stopped = rig.autopilot.stop()
    assert stopped.state == "stopped" and stopped.halt_reason is None
    with pytest.raises(AutopilotRefused):  # still killed
        rig.autopilot.start(TESTNET_ONLY)


def test_stop_between_lanes_ends_the_cycle(tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        rig.autopilot.stop()
        return ok_handler(r)

    rig.jobs.handler = handler
    rig.autopilot.start(TESTNET_ONLY)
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
        desk="testnet",
        jobs=jobs,
        clock=FakeClock(),
        crypto_flag=tmp_path / "KILL_CRYPTO",
        global_flag=lambda: tmp_path / "KILL",
        account_mode=lambda: "testnet",
        preflight=passing_preflight,
        spec_pairs=all_pairs,
        poll_seconds=0.001,
        stop_check=lambda: (),
        engage_kill=lambda _r, _t: None,
    )
    return autopilot, jobs


def test_the_worker_thread_runs_a_cycle_then_close_joins_it(tmp_path: Path) -> None:
    autopilot, jobs = threaded(tmp_path)
    autopilot.start(TESTNET_ONLY)
    wait_for(lambda: autopilot.status().cycles_completed == 1)
    assert autopilot.status().state == "running"
    thread = autopilot.worker
    assert thread is not None and thread.is_alive() and thread.daemon
    assert thread.name == "desk-crypto-autopilot-testnet"
    autopilot.close()
    assert not thread.is_alive()
    assert autopilot.status().state == "stopped"
    assert len(jobs.run_steps) == 6


def test_stop_then_start_again_with_the_real_thread(tmp_path: Path) -> None:
    autopilot, _ = threaded(tmp_path)
    try:
        autopilot.start(TESTNET_ONLY)
        wait_for(lambda: autopilot.status().cycles_completed == 1)
        assert autopilot.stop().state == "stopped"
        assert autopilot.worker is None or not autopilot.worker.is_alive()
        autopilot.start(TESTNET_ONLY)
        wait_for(lambda: autopilot.status().cycles_completed == 1)
        assert autopilot.status().state == "running"
    finally:
        autopilot.close()


def test_signal_stop_returns_at_once_and_join_waits_for_the_worker(tmp_path: Path) -> None:
    autopilot, _ = threaded(tmp_path)
    autopilot.start(TESTNET_ONLY)
    wait_for(lambda: autopilot.status().cycles_completed == 1)
    autopilot.signal_stop()
    assert autopilot.status().state == "stopped"
    autopilot.join()
    assert not autopilot.thread_alive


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
    assert len(rig.autopilot.status().lanes) == 4
    assert rig.autopilot.status().consecutive_errors == 0


def test_start_refuses_when_a_spec_cannot_be_read(tmp_path: Path) -> None:
    def broken(spec: str) -> frozenset[str]:
        raise ValueError(f"cannot read {spec}")

    rig = Rig(tmp_path, spec_pairs=broken)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422
    assert "cannot read" in e.value.message
    assert rig.autopilot.status().state == "stopped"


def test_start_with_testnet_refuses_unless_account_mode_is_testnet(tmp_path: Path) -> None:
    rig = Rig(tmp_path, account_mode="paper")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422
    assert "Gate.io Testnet desk" in e.value.message
    assert rig.preflight_calls == 0
    rig.desks["spot_paper"].start(SPOT_ONLY)  # the spot desk runs in paper mode
    assert rig.desks["spot_paper"].status().state == "starting"
    assert rig.autopilot.status().state == "stopped"


@pytest.mark.parametrize(("config", "mode"), [(SPOT_ONLY, "live"), (TESTNET_ONLY, "paper")])
def test_a_mode_change_mid_run_halts_before_the_next_lane(
    tmp_path: Path, config: AutopilotConfig, mode: str
) -> None:
    rig = started(Rig(tmp_path, account_mode="testnet", desk=config.desk), config)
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
    assert "Safety → Resume" in reason


# --- kill-switch hints name the real Safety buttons ----------------------------------------


@pytest.mark.parametrize(
    ("flag", "button"), [("KILL", "Resume Global"), ("KILL_CRYPTO", "Resume Crypto")]
)
def test_kill_refusal_names_the_safety_resume_button(
    tmp_path: Path, flag: str, button: str
) -> None:
    rig = Rig(tmp_path)
    (tmp_path / flag).write_text("")
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert f"Safety → {button}" in e.value.message


# --- the stop race ---------------------------------------------------------------------------


def test_stop_during_the_tick_guards_is_not_undone(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path))
    calls = 0

    def mode() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            rig.autopilot.stop()  # the owner presses Pause while tick() reads the policy
        return "testnet"

    rig.autopilot._account_mode = mode
    assert rig.autopilot.tick() is None
    assert rig.autopilot.status().state == "stopped"
    assert rig.jobs.run_steps == []


# --- waiting on jobs -------------------------------------------------------------------------


def test_the_wait_polls_a_queued_then_running_job_until_it_is_done(tmp_path: Path) -> None:
    jobs = SteppedJobs()
    rig = started(Rig(tmp_path, jobs=jobs), TESTNET_ONLY)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 0
    assert all(n == 3 for n in jobs.gets.values())


def test_stop_cancels_the_job_in_flight_without_recording_an_error(tmp_path: Path) -> None:
    def step(job: Job, n: int) -> Job:
        if job.kind == "crypto_run_step":
            job.status = "running"
            rig.autopilot.stop()
        else:
            job.status = "done"
        return job

    jobs = SteppedJobs(step)
    rig = started(Rig(tmp_path, jobs=jobs), TESTNET_ONLY)
    assert rig.autopilot.tick() is None
    assert len(jobs.cancelled) == 1
    status = rig.autopilot.status()
    assert status.state == "stopped"
    assert status.last_error is None


def test_a_running_job_past_the_timeout_is_cancelled_and_counts_as_a_failure(
    tmp_path: Path,
) -> None:
    def step(job: Job, n: int) -> Job:
        job.status = "running" if job.kind == "crypto_run_step" else "done"
        return job

    jobs = SteppedJobs(step)
    rig = started(Rig(tmp_path, jobs=jobs, job_timeout_seconds=0.02), TESTNET_ONLY)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.consecutive_errors == 1
    assert status.last_error and "timed out" in status.last_error
    assert len(jobs.cancelled) == len(rig.jobs.run_steps)


def test_time_spent_queued_does_not_count_toward_the_timeout(tmp_path: Path) -> None:
    import time as _time

    def step(job: Job, n: int) -> Job:
        if job.kind == "crypto_run_step" and n < 4:
            _time.sleep(0.01)  # queued behind a long manual job
            job.status = "queued"
        else:
            job.status = "done"
        return job

    rig = started(Rig(tmp_path, jobs=SteppedJobs(step), job_timeout_seconds=0.02), TESTNET_ONLY)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 0


def test_a_cancel_that_races_the_job_ending_does_not_crash(tmp_path: Path) -> None:
    def step(job: Job, n: int) -> Job:
        job.status = "running" if job.kind == "crypto_run_step" else "done"
        return job

    jobs = SteppedJobs(step)

    def cancel(job_id: str) -> Job | None:
        raise NotCancellable(f"job {job_id} is already done")

    jobs.cancel = cancel  # type: ignore[method-assign]
    rig = started(Rig(tmp_path, jobs=jobs, job_timeout_seconds=0.01), TESTNET_ONLY)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "running"
    assert status.last_error and "timed out" in status.last_error


def test_a_vanished_job_and_a_failing_submit_are_lane_failures(tmp_path: Path) -> None:
    def vanish(job: Job, n: int) -> Job | None:
        if job.kind == "crypto_run_step":
            return None
        job.status = "done"
        return job

    vanished = SteppedJobs(vanish)
    rig = started(Rig(tmp_path, jobs=vanished), TESTNET_ONLY)
    rig.autopilot.tick()
    assert "disappeared" in (rig.autopilot.status().last_error or "")

    def boom(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        raise RuntimeError("queue full")

    rig = started(Rig(tmp_path), TESTNET_ONLY)
    rig.jobs.handler = boom
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.consecutive_errors == 1
    assert "queue full" in (status.last_error or "")


# --- failure paths ---------------------------------------------------------------------------


def test_an_unexpected_error_in_the_worker_halts_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)

    def broken_clock() -> object:
        raise RuntimeError("clock broke")

    rig.autopilot._clock = broken_clock  # type: ignore[assignment]
    rig.autopilot._run()
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason and "clock broke" in status.halt_reason


def test_start_while_the_old_worker_is_still_stopping_is_409(tmp_path: Path) -> None:
    rig = Rig(tmp_path, join_timeout_seconds=0.01)
    release = threading.Event()
    stuck = threading.Thread(target=release.wait, daemon=True)
    stuck.start()
    rig.autopilot.worker = stuck
    try:
        with pytest.raises(AutopilotRefused) as e:
            rig.autopilot.start(TESTNET_ONLY)
        assert e.value.status_code == 409
        assert "still stopping" in e.value.message
    finally:
        release.set()


def test_an_unreadable_policy_refuses_start_and_halts_a_running_autopilot(tmp_path: Path) -> None:
    def unreadable() -> str:
        raise OSError("crypto_risk.yaml: permission denied")

    rig = Rig(tmp_path)
    rig.autopilot._account_mode = unreadable
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422 and "could not be read" in e.value.message

    rig = started(Rig(tmp_path))
    rig.autopilot._account_mode = unreadable
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "halted"
    assert rig.jobs.run_steps == []


# --- what the owner sees ---------------------------------------------------------------------


def test_lane_bar_time_is_the_bar_open_time_like_the_rest_of_the_desk(tmp_path: Path) -> None:
    rig = started(Rig(tmp_path), TESTNET_ONLY)  # T0 is 12:00:20 UTC
    rig.autopilot.tick()
    by_tf = {s.lane.timeframe.value: s.last_bar_time for s in rig.autopilot.status().lanes}
    assert by_tf["H1"] is not None and by_tf["H1"].hour == 11
    assert by_tf["H4"] is not None and by_tf["H4"].hour == 8


def test_a_clean_cycle_clears_the_last_error(tmp_path: Path) -> None:
    failing = True

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if failing and r.kind == "crypto_run_step":
            return "failed", None, "boom"
        return ok_handler(r)

    rig = started(Rig(tmp_path, handler=handler), TESTNET_ONLY)
    rig.autopilot.tick()
    assert rig.autopilot.status().last_error
    failing = False
    rig.clock.advance(hours=1)
    rig.autopilot.tick()
    assert rig.autopilot.status().last_error is None


# --- one autopilot per desk ------------------------------------------------------------------


def test_a_strategy_subset_runs_only_those_lanes(tmp_path: Path) -> None:
    rig = Rig(tmp_path, desk="spot_paper")
    started(rig, desk_config("spot_paper", "spot_pullback_zone_1h.yaml"))
    rig.autopilot.tick()
    assert {(s.params.spec, s.params.symbol) for s in rig.jobs.run_steps} == {
        ("spot_pullback_zone_1h.yaml", f"{sym}_SPOT") for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT")
    }
    status = rig.autopilot.status()
    assert status.config.strategies == ("spot_pullback_zone_1h.yaml",)
    assert len(status.lanes) == 3


def test_the_desks_run_independently(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    testnet, spot = rig.desks["testnet"], rig.desks["spot_paper"]
    testnet.start(desk_config("testnet"))
    assert spot.status().state == "stopped" and spot.status().lanes == ()
    spot.start(desk_config("spot_paper"))
    testnet.warm_up()
    spot.warm_up()
    testnet.tick()
    spot.tick()
    modes = [s.params.execution_mode for s in rig.jobs.run_steps]
    assert modes.count("testnet") == 6 and modes.count("spot_paper") == 12
    assert testnet.status().cycles_completed == 1 and spot.status().cycles_completed == 1
    assert len(testnet.status().lanes) == 6 and len(spot.status().lanes) == 12


def test_stopping_one_desk_leaves_the_other_running(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    testnet, spot = rig.desks["testnet"], rig.desks["spot_paper"]
    testnet.start(desk_config("testnet"))
    spot.start(desk_config("spot_paper"))
    testnet.tick()
    spot.tick()
    assert testnet.stop().state == "stopped"
    assert spot.status().state == "running"
    rig.jobs.requests.clear()
    rig.clock.advance(hours=1)
    assert testnet.tick() is None and spot.tick() is not None
    assert {s.params.execution_mode for s in rig.jobs.run_steps} == {"spot_paper"}


def test_halting_one_desk_does_not_stop_the_other(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        assert isinstance(r, CryptoRunStepJob)
        if r.params.execution_mode == "testnet":
            return "done", run_step_result(r, halted=True, halt_reason="daily loss limit"), None
        return ok_handler(r)

    rig = Rig(tmp_path, handler=handler)
    testnet, spot = rig.desks["testnet"], rig.desks["spot_paper"]
    testnet.start(desk_config("testnet"))
    spot.start(desk_config("spot_paper"))
    testnet.tick()
    spot.tick()
    assert testnet.status().state == "halted"
    assert spot.status().state == "running"
    assert spot.status().cycles_completed == 1


@pytest.mark.parametrize("flag", ["crypto_flag", "global_flag"])
def test_a_kill_flag_halts_both_desks(tmp_path: Path, flag: str) -> None:
    rig = Rig(tmp_path)
    testnet, spot = rig.desks["testnet"], rig.desks["spot_paper"]
    testnet.start(desk_config("testnet"))
    spot.start(desk_config("spot_paper"))
    getattr(rig, flag).write_text("")
    assert testnet.tick() is None and spot.tick() is None
    assert testnet.status().state == "halted" and spot.status().state == "halted"
    assert rig.jobs.run_steps == []
    assert getattr(rig, flag).exists()


def test_the_spot_desk_needs_neither_testnet_mode_nor_a_preflight(tmp_path: Path) -> None:
    rig = Rig(tmp_path, account_mode="paper", preflight=failing_preflight, desk="spot_paper")
    started(rig)
    rig.autopilot.tick()
    assert rig.preflight_calls == 0
    assert rig.autopilot.status().state == "running"
    assert len(rig.jobs.run_steps) == 12


def test_each_lane_shows_why_it_did_what_it_did(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if not isinstance(r, CryptoRunStepJob):
            return "done", None, None
        if r.params.symbol == "BTCUSDT":
            return "done", run_step_result(r, reasons=["position_held_by:crypto_range_1h"]), None
        if r.params.symbol == "ETHUSDT":
            return "done", run_step_result(r, outcome="rejected", reasons=["fee_gate_failed"]), None
        return "done", run_step_result(r), None

    rig = Rig(tmp_path, handler=handler)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    reasons = {ls.lane.symbol: ls.last_reason for ls in rig.autopilot.status().lanes}
    assert reasons["BTCUSDT"] == "held by crypto_range_1h"
    assert reasons["ETHUSDT"] == "rejected: fee_gate_failed"
    assert reasons["SOLUSDT"] == "no signal"


def test_a_failed_lane_job_shows_error_as_its_reason(tmp_path: Path) -> None:
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        return ("failed", None, "boom") if isinstance(r, CryptoRunStepJob) else ok_handler(r)

    rig = Rig(tmp_path, handler=handler)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    assert {ls.last_reason for ls in rig.autopilot.status().lanes} == {"error"}


# --- network outages ------------------------------------------------------------------------

OFFLINE = "Live Gate.io bars unavailable: Gate.io request failed: [Errno 51] Network is unreachable"


def offline_handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
    if r.kind == "crypto_run_step":
        return "failed", None, OFFLINE
    return ok_handler(r)


def network_rig(tmp_path: Path) -> Rig:
    rig = Rig(tmp_path, handler=offline_handler)
    rig.jobs.network_failure = lambda request: request.kind == "crypto_run_step"
    return rig


def hourly(rig: Rig, n: int) -> None:
    for _ in range(n):
        rig.clock.advance(hours=1)
        rig.autopilot.tick()


def test_network_failed_cycles_never_halt_and_are_counted_separately(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 4)  # five cycles, well past max_consecutive_errors
    status = rig.autopilot.status()
    assert status.state == "running" and status.halt_reason is None
    assert status.consecutive_errors == 0
    assert status.network_failures == 5
    assert status.degraded_since == T0
    assert status.last_error == NETWORK_DOWN_MESSAGE
    assert status.cycles_completed == 5
    assert status.next_run_at is not None  # still scheduled


def test_a_run_step_that_could_not_reach_the_exchange_places_nothing_and_asks_nothing_more(
    tmp_path: Path,
) -> None:
    rig = network_rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    assert all(r.params.bars_source == "live" for r in rig.jobs.run_steps)
    assert [s.last_outcome for s in rig.autopilot.status().lanes] == ["error"] * len(
        rig.autopilot.status().lanes
    )
    assert rig.autopilot.status().trades_filled == 0


def test_a_real_failure_in_a_network_cycle_counts_and_three_halt(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    rig.jobs.network_failure = lambda r: (
        r.kind == "crypto_run_step" and r.params.symbol == "BTCUSDT"
    )
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    assert rig.autopilot.status().consecutive_errors == 1
    hourly(rig, 1)
    assert rig.autopilot.status().consecutive_errors == 2
    hourly(rig, 1)
    status = rig.autopilot.status()
    assert status.state == "halted" and status.halt_reason and "3" in status.halt_reason


def test_network_cycles_neither_count_nor_reset_real_failures(tmp_path: Path) -> None:
    rig = Rig(tmp_path, handler=offline_handler)
    network = False
    rig.jobs.network_failure = lambda r: network
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()  # real
    hourly(rig, 1)  # real
    assert rig.autopilot.status().consecutive_errors == 2
    network = True
    hourly(rig, 3)
    status = rig.autopilot.status()
    assert status.state == "running" and status.consecutive_errors == 2
    network = False
    hourly(rig, 1)  # the third real failure
    assert rig.autopilot.status().state == "halted"


def test_the_backstop_halts_after_six_hours_of_network_failures(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 6)  # exactly six hours in: not yet longer than the limit
    assert rig.autopilot.status().state == "running"
    hourly(rig, 1)
    status = rig.autopilot.status()
    assert timedelta(hours=6) == MAX_NETWORK_OUTAGE
    assert status.state == "halted"
    assert status.halt_reason is not None
    assert "network" in status.halt_reason and "6 hours" in status.halt_reason
    assert "start again" in status.halt_reason


def test_recovery_resets_the_outage_and_the_backstop_clock(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    online = False

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        return ok_handler(r) if online else offline_handler(r)

    rig.jobs.handler = handler
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 4)
    assert rig.autopilot.status().network_failures == 5
    online = True
    hourly(rig, 1)
    status = rig.autopilot.status()
    assert status.network_failures == 0 and status.degraded_since is None
    assert status.last_error is None and status.consecutive_errors == 0
    online = False
    hourly(rig, 5)  # a fresh outage: 5 hours old, the old one would be 10
    status = rig.autopilot.status()
    assert status.state == "running" and status.network_failures == 5


def test_the_kill_switch_still_halts_at_once_during_an_outage(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    rig.crypto_flag.write_text("")
    hourly(rig, 1)
    status = rig.autopilot.status()
    assert status.state == "halted" and "kill switch" in (status.halt_reason or "")
    assert rig.crypto_flag.exists()


def test_the_mode_check_still_halts_during_an_outage(tmp_path: Path) -> None:
    rig = network_rig(tmp_path)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    rig.account_mode = "live"
    hourly(rig, 1)
    assert rig.autopilot.status().state == "halted"


def test_the_typed_kind_beats_the_error_text(tmp_path: Path) -> None:
    rig = Rig(tmp_path, handler=offline_handler)  # network-looking text, typed as an ordinary error
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert (status.network_failures, status.consecutive_errors) == (0, 1)


@pytest.mark.parametrize(
    "error", [OFFLINE, "Crypto cycle failed: The read operation timed out", "boom"]
)
def test_a_failed_job_with_no_kind_is_an_error_whatever_its_text_says(
    tmp_path: Path, error: str
) -> None:
    """Fail closed: only a typed network kind keeps the autopilot going through an outage."""
    rig = Rig(
        tmp_path,
        handler=lambda r: ("failed", None, error) if r.kind == "crypto_run_step" else ok_handler(r),
    )
    rig.jobs.typed = False
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert (status.network_failures, status.consecutive_errors) == (0, 1)


# --- owner alerts ---------------------------------------------------------------------------


def test_a_kill_switch_halt_sends_one_alert_with_the_desk_and_reason(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = Rig(tmp_path, notifier=note)
    rig.autopilot.start(TESTNET_ONLY)
    rig.crypto_flag.write_text("")
    rig.autopilot.tick()
    rig.autopilot.tick()  # already halted: nothing more
    (message,) = note.messages
    assert "Gate.io Testnet" in message and "halted" in message and "kill switch" in message


def test_failed_cycles_halting_the_desk_send_one_alert_only_at_the_halt(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = Rig(
        tmp_path,
        handler=lambda r: (
            ("failed", None, "boom") if r.kind == "crypto_run_step" else ok_handler(r)
        ),
        notifier=note,
    )
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 1)
    assert note.messages == []
    hourly(rig, 1)
    (message,) = note.messages
    assert "3 cycles in a row" in message


def test_the_network_backstop_halt_sends_one_alert_after_the_outage_start_alert(
    tmp_path: Path,
) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = network_rig(tmp_path)
    rig.notifier = note
    rig.autopilot = rig.desks["testnet"] = rig.build("testnet", 900.0, 10.0, all_pairs)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 6)
    assert len(note.messages) == 1 and "unreachable since" in note.messages[0]
    hourly(rig, 1)
    assert len(note.messages) == 2
    message = note.messages[1]
    assert "unreachable" in message and "6 hours" in message


def test_an_owner_stop_sends_no_alert(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = Rig(tmp_path, notifier=note)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    rig.autopilot.stop()
    assert note.messages == []


def test_a_broken_notifier_does_not_stop_the_autopilot_from_halting_cleanly(
    tmp_path: Path,
) -> None:
    from tests.entrypoints.alert_fakes import BrokenNotifier

    note = BrokenNotifier()
    rig = Rig(tmp_path, notifier=note)
    rig.autopilot.start(TESTNET_ONLY)
    rig.global_flag.write_text("")
    assert rig.autopilot.tick() is None
    status = rig.autopilot.status()
    assert status.state == "halted" and status.halt_reason
    assert note.calls == 1


def test_an_outage_sends_one_alert_when_it_starts_and_one_when_it_ends(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = network_rig(tmp_path)
    online = False
    rig.jobs.handler = lambda r: ok_handler(r) if online else offline_handler(r)
    rig.notifier = note
    rig.autopilot = rig.desks["testnet"] = rig.build("testnet", 900.0, 10.0, all_pairs)
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 2)  # the outage goes on: no more alerts
    (start,) = note.messages
    assert (
        start
        == "Gate.io Testnet: Gate.io unreachable since 12:00 UTC; still running, retrying each bar"
    )
    online = True
    hourly(rig, 1)
    assert len(note.messages) == 2
    assert note.messages[1] == "Gate.io Testnet: connection back after 180 min"


def test_a_mixed_ok_and_network_cycle_neither_counts_nor_resets_real_failures(
    tmp_path: Path,
) -> None:
    rig = Rig(
        tmp_path,
        handler=lambda r: (
            ("failed", None, "boom") if r.kind == "crypto_run_step" else ok_handler(r)
        ),
    )
    rig.autopilot.start(TESTNET_ONLY)
    rig.autopilot.tick()
    hourly(rig, 1)
    assert rig.autopilot.status().consecutive_errors == 2

    # now only BTCUSDT fails, and only because the exchange is unreachable; the rest are fine
    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if r.kind == "crypto_run_step" and r.params.symbol == "BTCUSDT":
            return "failed", None, OFFLINE
        return ok_handler(r)

    rig.jobs.handler = handler
    rig.jobs.network_failure = lambda r: True
    hourly(rig, 1)
    status = rig.autopilot.status()
    assert status.state == "running"
    assert status.consecutive_errors == 2 and status.network_failures == 1


def test_starting_a_desk_resets_the_notifier_repeat_guard(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()
    rig = Rig(tmp_path, notifier=note)
    rig.autopilot.start(TESTNET_ONLY)
    assert note.resets == 1


# ---- every open testnet position must have a stop on its losing side ----


def _missing(*symbols: str) -> Callable[[], tuple[str, ...]]:
    return lambda: tuple(symbols)


class _LateCheck:
    """Passes at start; from `arm()` on it reports `missing` or raises `error`."""

    def __init__(self, missing: tuple[str, ...] = (), error: Exception | None = None) -> None:
        self.armed = False
        self.missing = missing
        self.error = error

    def __call__(self) -> tuple[str, ...]:
        if not self.armed:
            return ()
        if self.error is not None:
            raise self.error
        return self.missing


def _failing_check() -> tuple[str, ...]:
    raise RuntimeError("positions query 503")


def test_a_stopless_position_on_an_uncovered_symbol_kills_and_halts(tmp_path: Path) -> None:
    late = _LateCheck(("XRPUSDT",))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert len(rig.kills) == 1
    assert "position_stop_missing" in rig.kills[0][0] and "XRPUSDT" in rig.kills[0][0]
    assert rig.kills[0][1] == rig.clock.now
    assert status.halt_reason is not None and "XRPUSDT" in status.halt_reason
    assert rig.jobs.run_steps == []  # no lane ran after the stop was found missing


def test_every_stopless_symbol_is_named_in_the_kill_reason(tmp_path: Path) -> None:
    late = _LateCheck(("XRPUSDT", "DOGEUSDT"))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert "XRPUSDT" in rig.kills[0][0] and "DOGEUSDT" in rig.kills[0][0]


def test_protected_positions_change_nothing(tmp_path: Path) -> None:
    rig = Rig(tmp_path, stop_check=_missing())
    started(rig)
    rig.autopilot.tick()
    assert rig.stop_check_calls >= 1
    assert rig.kills == []
    assert rig.autopilot.status().state == "running"
    assert rig.jobs.run_steps


def test_start_refuses_when_a_position_has_no_stop(tmp_path: Path) -> None:
    rig = Rig(tmp_path, stop_check=_missing("SOLUSDT"))
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422
    assert "SOLUSDT" in e.value.message and "Safety → Flatten" in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.kills == []


def test_start_refuses_when_the_position_query_fails(tmp_path: Path) -> None:
    rig = Rig(tmp_path, stop_check=_failing_check)
    with pytest.raises(AutopilotRefused) as e:
        rig.autopilot.start(TESTNET_ONLY)
    assert e.value.status_code == 422 and "positions query 503" in e.value.message
    assert rig.autopilot.status().state == "stopped"
    assert rig.kills == []


def test_a_failing_position_query_does_not_kill_but_counts_as_a_failed_check(
    tmp_path: Path,
) -> None:
    late = _LateCheck(error=RuntimeError("positions query 503"))
    check = late
    rig = Rig(tmp_path, stop_check=check)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert rig.kills == []
    assert status.state == "running"
    limit = status.config.max_consecutive_errors
    for _ in range(limit + 1):
        rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
        rig.autopilot.tick()
    final = rig.autopilot.status()
    assert final.halt_reason is not None and "positions query 503" in final.halt_reason
    assert final.state == "halted"  # repeated failed checks halt, but never kill
    assert rig.kills == []


def test_the_stop_check_is_throttled_between_ticks(tmp_path: Path) -> None:
    rig = Rig(tmp_path, stop_check=_missing())
    started(rig)
    rig.autopilot.tick()
    rig.autopilot.tick()
    calls = rig.stop_check_calls
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert rig.stop_check_calls == calls + 1


def test_the_spot_desk_never_checks_exchange_positions(tmp_path: Path) -> None:
    rig = Rig(tmp_path, desk="spot_paper", stop_check=_missing("XRPUSDT"))
    started(rig)
    rig.autopilot.tick()
    assert rig.stop_check_calls == 0 and rig.kills == []
    assert rig.autopilot.status().state == "running"


def test_the_autopilot_still_halts_when_engaging_the_kill_fails(tmp_path: Path) -> None:
    late = _LateCheck(("XRPUSDT",))
    rig = Rig(tmp_path, stop_check=late)

    def boom(_r: str, _t: datetime) -> None:
        raise OSError("disk full")

    rig.autopilot._engage_kill = boom
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "halted"


def test_a_testnet_autopilot_without_a_stop_check_cannot_be_built(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="stop_check"):
        CryptoAutopilot(
            desk="testnet",
            jobs=FakeJobs(),
            clock=FakeClock(),
            crypto_flag=tmp_path / "KILL_CRYPTO",
            global_flag=lambda: tmp_path / "KILL",
            account_mode=lambda: "testnet",
            preflight=passing_preflight,
            spec_pairs=all_pairs,
        )


# ---- follow-ups: halt at once when the kill could not be written, busy jobs, network ----


def _job(status: str, kind: str = "crypto_run_step") -> Job:
    return Job(
        id=f"x-{status}-{kind}",
        kind=kind,
        params={},
        status=status,
        created_at=T0,
    )


def test_a_kill_that_could_not_be_written_halts_on_that_lane_and_says_so(tmp_path: Path) -> None:
    from tests.entrypoints.alert_fakes import RecordingNotifier

    note = RecordingNotifier()

    def handler(r: JobRequest) -> tuple[str, JobResult | None, str | None]:
        if isinstance(r, CryptoRunStepJob):
            return (
                "done",
                run_step_result(
                    r,
                    kill=True,
                    kill_engage_failed=True,
                    halted=True,
                    halt_reason="kill_switch_triggered",
                ),
                None,
            )
        return "done", None, None

    rig = Rig(tmp_path, handler=handler, notifier=note)
    started(rig)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert len(rig.jobs.run_steps) == 1  # the first lane halted it; no other lane ran
    assert status.halt_reason is not None and "could not be engaged" in status.halt_reason
    assert "NOT" in status.halt_reason or "not" in status.halt_reason
    assert len(note.messages) == 1 and "could not be engaged" in note.messages[0]


def test_a_failed_kill_write_on_a_missing_stop_says_it_could_not_be_engaged(
    tmp_path: Path,
) -> None:
    late = _LateCheck(("XRPUSDT",))
    rig = Rig(tmp_path, stop_check=late)

    def boom(_r: str, _t: datetime) -> None:
        raise OSError("disk full")

    rig.autopilot._engage_kill = boom
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "halted"
    assert status.halt_reason is not None and "could not be engaged" in status.halt_reason


def test_the_kill_is_engaged_before_the_autopilot_halts(tmp_path: Path) -> None:
    late = _LateCheck(("XRPUSDT",))
    rig = Rig(tmp_path, stop_check=late)
    states: list[str] = []
    rig.autopilot._engage_kill = lambda _r, _t: states.append(rig.autopilot.status().state)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert states == ["starting"]  # still active when the kill went in; halted right after
    assert rig.autopilot.status().state == "halted"


def test_the_stop_check_is_skipped_while_a_crypto_run_step_is_queued_or_running(
    tmp_path: Path,
) -> None:
    for busy in ("queued", "running"):
        late = _LateCheck(("XRPUSDT",))
        (tmp_path / busy).mkdir()
        rig = Rig(tmp_path / busy, stop_check=late)
        started(rig)
        late.armed = True
        calls = rig.stop_check_calls
        rig.jobs._jobs["manual"] = _job(busy)
        rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
        rig.autopilot.tick()
        assert rig.stop_check_calls == calls  # not even queried
        assert rig.kills == [] and rig.autopilot.status().state == "running"
        assert rig.autopilot.status().consecutive_errors == 0


def test_a_missing_stop_is_not_acted_on_when_a_run_step_started_meanwhile(tmp_path: Path) -> None:
    late = _LateCheck(("XRPUSDT",))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)

    def check_then_a_manual_run_appears() -> tuple[str, ...]:
        rig.jobs._jobs["manual"] = _job("running")  # it started while the query was in flight
        return ("XRPUSDT",)

    rig.autopilot._stop_check = check_then_a_manual_run_appears
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert rig.kills == []
    assert rig.autopilot.status().state == "running"


def test_lanes_are_skipped_while_the_stop_check_fails(tmp_path: Path) -> None:
    late = _LateCheck(error=RuntimeError("positions query 503"))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    rig.autopilot.tick()  # inside the throttle window: the last check still failed
    assert rig.jobs.run_steps == []
    assert rig.kills == [] and rig.autopilot.status().state == "running"
    late.armed = False  # the exchange answers again
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    assert rig.jobs.run_steps  # the lanes that were skipped run now


def test_a_transport_failure_of_the_check_is_a_network_outage_not_an_error(
    tmp_path: Path,
) -> None:
    late = _LateCheck(error=ExchangeUnreachable("Gate.io HTTP 503"))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)
    late.armed = True
    for _ in range(6):  # well past max_consecutive_errors
        rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
        rig.autopilot.tick()
    status = rig.autopilot.status()
    assert status.state == "running" and rig.kills == []
    assert status.degraded_since is not None and status.network_failures >= 1
    assert rig.jobs.run_steps == []
    late.armed = False
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    recovered = rig.autopilot.status()
    assert recovered.degraded_since is None and recovered.network_failures == 0


def test_a_stop_check_outage_past_the_backstop_halts_without_a_kill(tmp_path: Path) -> None:
    late = _LateCheck(error=ExchangeUnreachable("Gate.io HTTP 503"))
    rig = Rig(tmp_path, stop_check=late)
    started(rig)
    late.armed = True
    rig.clock.advance(seconds=STOP_CHECK_INTERVAL_SECONDS + 1)
    rig.autopilot.tick()
    rig.clock.advance(seconds=MAX_NETWORK_OUTAGE.total_seconds() + 1)
    rig.autopilot.tick()
    assert rig.autopilot.status().state == "halted"
    assert rig.kills == []
