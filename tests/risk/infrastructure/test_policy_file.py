from pathlib import Path

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_switch_engaged,
    load_risk_policy,
)


def write_policy(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "risk.yaml"
    path.write_text(text)
    return path


def committed_text() -> str:
    return RISK_POLICY_PATH.read_text()


def test_committed_policy_loads_in_demo_mode() -> None:
    policy = load_risk_policy()
    assert policy.account_mode == "demo"
    assert policy.per_trade.require_stop_loss is True
    assert policy.allowed_pairs
    assert set(policy.allowed_pairs) <= set(INSTRUMENTS)


def test_duplicate_key_is_rejected(tmp_path: Path) -> None:
    text = committed_text().replace(
        "  max_risk_pct: 1.0", "  max_risk_pct: 1.0\n  max_risk_pct: 50"
    )
    assert text.count("max_risk_pct:") == 2
    with pytest.raises(RiskPolicyError, match="duplicate"):
        load_risk_policy(write_policy(tmp_path, text))


@pytest.mark.parametrize(
    "text",
    [
        "account_mode: [demo\n",  # malformed YAML
        "account_mode: demo\n",  # missing sections
        "- just a list\n",  # wrong shape
        "",  # empty file
    ],
)
def test_bad_files_fail_closed_with_one_error_type(tmp_path: Path, text: str) -> None:
    with pytest.raises(RiskPolicyError):
        load_risk_policy(write_policy(tmp_path, text))


def test_missing_file_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(RiskPolicyError):
        load_risk_policy(tmp_path / "nope.yaml")


def _policy_with_flag(flag: Path) -> RiskPolicy:
    policy = load_risk_policy()
    return policy.model_copy(update={"kill_switch": type(policy.kill_switch)(flag_file=flag)})


def test_kill_switch_reads_the_flag_file(tmp_path: Path) -> None:
    flag = tmp_path / "KILL"
    policy = _policy_with_flag(flag)
    assert kill_switch_engaged(policy) is False
    flag.touch()
    assert kill_switch_engaged(policy) is True


def test_dangling_symlink_counts_as_engaged(tmp_path: Path) -> None:
    flag = tmp_path / "KILL"
    flag.symlink_to(tmp_path / "missing-target")
    assert kill_switch_engaged(_policy_with_flag(flag)) is True


def test_unreadable_flag_location_counts_as_engaged(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "KILL").touch()
    locked.chmod(0)
    try:
        assert kill_switch_engaged(_policy_with_flag(locked / "KILL")) is True
    finally:
        locked.chmod(0o700)
