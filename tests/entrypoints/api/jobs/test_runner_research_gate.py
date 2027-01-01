"""The research-only fee gate and the per-bar de-duplication of rejected rows, through the real
crypto run-step job (spot paper and dry run; the futures testnet path shares the same journal
wrapper, which is unit-tested directly)."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from desk.entrypoints.api.jobs.runner import _ScrubbingCryptoJournal
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.risk.domain.crypto_policy import CryptoResearchGate, CryptoRiskPolicy
from desk.shared.domain.primitives import Side
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _breakout_spot_bars,
    _make_client,
    _spot_policy,
    _wait_job,
    _write_spot_breakout_spec,
)


def _offline(url: str, params: dict[str, str | int]) -> Any:
    raise GateMarketDataError("offline")


def _client(tmp_path: Path, policy: CryptoRiskPolicy, *, scale: float = 1.0) -> TestClient:
    """Tiny-range bars: at scale 1 the planned target is a 0.4% move, and at scale 5 about 2%,
    both below the 8x micro gate (3.2%)."""
    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, atr_multiple=0.5)
    ParquetBarStore(tmp_path / "data").write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=0.2 * scale, breakout_jump=0.3 * scale),
    )
    return _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: policy,
        gateio_factory=lambda: GatePublicMarketData(http_get=_offline),
    )


def _run(client: TestClient, mode: str = "spot_paper") -> dict[str, Any]:
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": mode,
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "done", job.get("error")
    result: dict[str, Any] = job["result"]
    return result


def _with_gate(policy: CryptoRiskPolicy, multiple: str) -> CryptoRiskPolicy:
    return policy.model_copy(
        update={"research_gate": CryptoResearchGate(min_fee_multiple=Decimal(multiple))}
    )


def _rows(tmp_path: Path) -> tuple[CryptoDecisionEntry, ...]:
    return JsonlCryptoDecisionJournal(tmp_path / "runtime" / "crypto_journal.jsonl").read_all()


def test_without_a_research_gate_the_micro_multiple_rejects(tmp_path: Path) -> None:
    result = _run(_client(tmp_path, _spot_policy()))
    assert result["outcome"] == "rejected"
    assert any("fee_gate_failed" in r and "8x" in r for r in result["reasons"])


def test_a_research_gate_rejection_names_the_multiple_that_applied(tmp_path: Path) -> None:
    result = _run(_client(tmp_path, _with_gate(_spot_policy(), "7")))
    assert result["outcome"] == "rejected"
    joined = " | ".join(result["reasons"])
    assert "fee_gate_failed" in joined and "7x round-trip fee" in joined
    assert "(research gate 7x)" in joined


def test_a_research_gate_lets_a_setup_through_that_the_micro_gate_rejects(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, _with_gate(_spot_policy(), "2"), scale=5.0)
    assert client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "1000"}).is_success
    result = _run(client)
    assert result["outcome"] == "filled", result["reasons"]
    rows = _rows(tmp_path)
    assert any("research gate 2x" in r for row in rows for r in row.reasons)


def test_the_paper_account_mode_also_uses_the_research_gate(tmp_path: Path) -> None:
    result = _run(_client(tmp_path, _with_gate(_spot_policy(mode="paper"), "7")))
    assert any("7x round-trip fee" in r and "(research gate 7x)" in r for r in result["reasons"])


def test_a_fee_gate_rejection_journals_entry_stop_and_take_profit(tmp_path: Path) -> None:
    _run(_client(tmp_path, _spot_policy()))
    (row,) = _rows(tmp_path)
    assert row.outcome == "rejected"
    assert row.entry_price > row.stop_loss > 0
    assert row.take_profit is not None and row.take_profit > row.entry_price


def test_the_same_rejected_bar_is_journaled_once_across_reruns_and_restarts(
    tmp_path: Path,
) -> None:
    policy = _spot_policy()
    client = _client(tmp_path, policy)
    _run(client)
    _run(client)
    restarted = _make_client(
        tmp_path,
        strategies_root=tmp_path / "strategies",
        crypto_policy_loader=lambda: policy,
        gateio_factory=lambda: GatePublicMarketData(http_get=_offline),
    )
    _run(restarted)
    assert len(_rows(tmp_path)) == 1


def test_dry_run_and_spot_paper_share_one_row_per_bar(tmp_path: Path) -> None:
    client = _client(tmp_path, _spot_policy())
    _run(client, "dry_run")
    _run(client, "spot_paper")
    assert len(_rows(tmp_path)) == 1


def _row(**overrides: Any) -> CryptoDecisionEntry:
    base: dict[str, Any] = {
        "time": NOW,
        "strategy": "s",
        "symbol": "BTCUSDT",
        "side": Side.BUY,
        "client_order_id": "d-btcusd-20260320T0800-abc123",
        "outcome": "rejected",
        "qty": Decimal(0),
        "entry_price": Decimal("100"),
        "stop_loss": Decimal("99"),
        "bull_case": "b",
        "bear_case": "r",
        "reasons": ("fee_gate_failed: x",),
    }
    base.update(overrides)
    return CryptoDecisionEntry(**base)


def test_the_journal_wrapper_drops_only_true_duplicates(tmp_path: Path) -> None:
    raw = JsonlCryptoDecisionJournal(tmp_path / "j.jsonl")
    journal = _ScrubbingCryptoJournal(raw)
    journal.record(_row())
    journal.record(_row())  # same strategy, symbol, bar and first reason: dropped
    journal.record(_row(reasons=("max_open_positions",)))  # another reason: kept
    journal.record(_row(client_order_id="d-btcusd-20260320T1200-abc123"))  # another bar: kept
    journal.record(_row(strategy="t"))  # another strategy: kept
    journal.record(_row(outcome="filled", reasons=("fee_gate_failed: x",)))  # not a rejection
    assert len(raw.read_all()) == 5


def test_the_same_setup_is_rejected_at_the_micro_multiple(tmp_path: Path) -> None:
    result = _run(_client(tmp_path, _spot_policy(), scale=5.0))
    assert result["outcome"] == "rejected"
    assert any("fee_gate_failed" in r and "8x" in r for r in result["reasons"])


def test_the_dedupe_scan_is_bounded_to_the_recent_rows(tmp_path: Path) -> None:
    raw = JsonlCryptoDecisionJournal(tmp_path / "j.jsonl")
    journal = _ScrubbingCryptoJournal(raw, dedupe_window=2)
    journal.record(_row())
    for i in range(3):  # three newer rows push the first out of the window
        journal.record(_row(client_order_id=f"d-btcusd-20260320T1{i}00-abc123"))
    journal.record(_row())  # outside the window: written again (a safe failure)
    journal.record(_row())  # now inside the window: dropped
    assert len(raw.read_all()) == 5


def test_a_kill_after_a_rejection_is_still_journaled_on_a_rerun_of_the_bar(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path, _spot_policy())
    _run(client)
    assert client.post("/api/crypto/kill-switch", json={"reason": "test halt"}).is_success
    result = _run(client)
    assert result["halted"] is True
    rows = _rows(tmp_path)
    assert len(rows) == 2
    assert any(r.kill_switch_triggered for r in rows)
    assert len({r.reasons[0] for r in rows}) == 2  # the halt reason differs from the fee gate


def test_live_mode_is_refused_before_any_fee_gate_even_with_a_research_gate(
    tmp_path: Path,
) -> None:
    policy = _with_gate(_spot_policy(mode="live"), "1")
    client = _client(tmp_path, policy)
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "failed"
    assert "live" in job["error"].lower()
    assert _rows(tmp_path) == ()


def test_a_fill_that_passes_both_gates_is_not_marked_as_research_gate(tmp_path: Path) -> None:
    client = _client(tmp_path, _with_gate(_spot_policy(), "2"), scale=20.0)  # about an 8% move
    assert client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "1000"}).is_success
    result = _run(client)
    assert result["outcome"] == "filled", result["reasons"]
    for row in _rows(tmp_path):
        assert "research gate" not in " ".join((*row.reasons, row.bull_case))


def test_every_row_records_the_execution_mode_it_was_written_in(tmp_path: Path) -> None:
    client = _client(tmp_path, _spot_policy())
    _run(client, "dry_run")
    (row,) = _rows(tmp_path)
    assert row.execution_mode == "dry_run"
    other = tmp_path / "other"
    other.mkdir()
    _run(_client(other, _spot_policy()), "spot_paper")
    (row,) = JsonlCryptoDecisionJournal(other / "runtime" / "crypto_journal.jsonl").read_all()
    assert row.execution_mode == "spot_paper"
