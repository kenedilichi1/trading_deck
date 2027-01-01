import re
from decimal import Decimal
from pathlib import Path

import pytest

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.risk.domain.crypto_policy import CryptoKillSwitch, CryptoRiskPolicy
from desk.risk.infrastructure.crypto_policy_file import (
    CRYPTO_RISK_POLICY_PATH,
    CryptoRiskPolicyError,
    crypto_kill_switch_engaged,
    load_crypto_risk_policy,
)


def write_policy(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "crypto_risk.yaml"
    path.write_text(text)
    return path


def committed_text() -> str:
    return CRYPTO_RISK_POLICY_PATH.read_text()


def test_committed_crypto_policy_loads_in_testnet_mode() -> None:
    policy = load_crypto_risk_policy()
    assert policy.account_mode == "testnet"
    assert policy.allowed_pairs == (
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BTCUSDT_SPOT",
        "ETHUSDT_SPOT",
        "SOLUSDT_SPOT",
    )
    assert set(policy.allowed_pairs) <= set(CRYPTO_INSTRUMENTS)
    # The owner tunes the numbers (e.g. the testnet capital cap); the committed file must stay a
    # valid, non-live policy with micro mode defined, whatever values the owner picks.
    assert policy.micro_mode.enabled is True
    assert policy.micro_mode.capital_cap_usdt is not None
    assert policy.micro_mode.capital_cap_usdt > 0
    assert policy.micro_mode.equity_threshold_usdt > 0
    assert policy.kill_switch.flag_file == Path("runtime/KILL_CRYPTO")
    assert policy.kill_switch.global_flag_file == Path("runtime/KILL")


def test_duplicate_key_is_rejected(tmp_path: Path) -> None:
    text = committed_text().replace("per_trade:\n", "per_trade:\n  min_stop_pct: 0.1\n", 1)
    assert text.count("min_stop_pct:") == 2
    with pytest.raises(CryptoRiskPolicyError, match="duplicate"):
        load_crypto_risk_policy(write_policy(tmp_path, text))


@pytest.mark.parametrize(
    "text",
    [
        "account_mode: [testnet\n",  # malformed YAML
        "account_mode: testnet\n",  # missing sections
        "- just a list\n",  # wrong shape
        "",  # empty file
    ],
)
def test_bad_files_fail_closed_with_one_error_type(tmp_path: Path, text: str) -> None:
    with pytest.raises(CryptoRiskPolicyError):
        load_crypto_risk_policy(write_policy(tmp_path, text))


def test_invalid_bounds_in_yaml_fail_closed(tmp_path: Path) -> None:
    text = committed_text().replace("max_leverage: 2", "max_leverage: 10")
    with pytest.raises(CryptoRiskPolicyError):
        load_crypto_risk_policy(write_policy(tmp_path, text))


def test_missing_file_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(CryptoRiskPolicyError):
        load_crypto_risk_policy(tmp_path / "nope.yaml")


def _policy_with_flags(crypto_flag: Path, global_flag: Path) -> CryptoRiskPolicy:
    policy = load_crypto_risk_policy()
    return policy.model_copy(
        update={
            "kill_switch": CryptoKillSwitch(
                flag_file=crypto_flag,
                global_flag_file=global_flag,
            )
        }
    )


def test_crypto_kill_switch_reads_both_crypto_and_global_flags(tmp_path: Path) -> None:
    crypto_flag = tmp_path / "KILL_CRYPTO"
    global_flag = tmp_path / "KILL"
    policy = _policy_with_flags(crypto_flag, global_flag)

    assert crypto_kill_switch_engaged(policy) is False

    crypto_flag.touch()
    assert crypto_kill_switch_engaged(policy) is True
    crypto_flag.unlink()
    assert crypto_kill_switch_engaged(policy) is False

    global_flag.touch()
    assert crypto_kill_switch_engaged(policy) is True


def test_dangling_symlink_on_either_flag_counts_as_engaged(tmp_path: Path) -> None:
    crypto_flag = tmp_path / "KILL_CRYPTO"
    global_flag = tmp_path / "KILL"
    crypto_flag.symlink_to(tmp_path / "missing-target")
    assert crypto_kill_switch_engaged(_policy_with_flags(crypto_flag, global_flag)) is True


def test_unreadable_flag_location_counts_as_engaged(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "KILL_CRYPTO").touch()
    global_flag = tmp_path / "KILL"
    locked.chmod(0)
    try:
        policy = _policy_with_flags(locked / "KILL_CRYPTO", global_flag)
        assert crypto_kill_switch_engaged(policy) is True
    finally:
        locked.chmod(0o700)


# --- Adversarial edge-case tests ---


def test_duplicate_top_level_and_nested_yaml_keys_rejected(tmp_path: Path) -> None:
    dup_top = committed_text() + "\naccount_mode: live\n"
    with pytest.raises(CryptoRiskPolicyError, match="duplicate"):
        load_crypto_risk_policy(write_policy(tmp_path, dup_top))

    dup_nested = committed_text().replace(
        "    btc_eth_sol:\n",
        "    btc_eth_sol:\n      - BTCUSDT\n    btc_eth_sol:\n",
        1,
    )
    with pytest.raises(CryptoRiskPolicyError, match="duplicate"):
        load_crypto_risk_policy(write_policy(tmp_path, dup_nested))


def test_valid_and_dangling_symlinks_on_both_crypto_and_global_flags_fail_closed(
    tmp_path: Path,
) -> None:
    target = tmp_path / "real-target"
    target.write_text("engaged")

    # Valid symlink at KILL_CRYPTO
    crypto_link = tmp_path / "KILL_CRYPTO_LINK"
    global_absent = tmp_path / "KILL_ABSENT"
    crypto_link.symlink_to(target)
    assert crypto_kill_switch_engaged(_policy_with_flags(crypto_link, global_absent)) is True

    # Valid symlink at KILL (global flag)
    crypto_absent = tmp_path / "KILL_CRYPTO_ABSENT"
    global_link = tmp_path / "KILL_LINK"
    global_link.symlink_to(target)
    assert crypto_kill_switch_engaged(_policy_with_flags(crypto_absent, global_link)) is True

    # Dangling symlink at KILL (global flag)
    global_dangling = tmp_path / "KILL_DANGLING"
    global_dangling.symlink_to(tmp_path / "nonexistent-target")
    assert crypto_kill_switch_engaged(_policy_with_flags(crypto_absent, global_dangling)) is True


def test_unreadable_global_flag_location_counts_as_engaged(tmp_path: Path) -> None:
    locked = tmp_path / "locked_global"
    locked.mkdir()
    crypto_flag = tmp_path / "KILL_CRYPTO"
    locked.chmod(0)
    try:
        policy = _policy_with_flags(crypto_flag, locked / "KILL")
        assert crypto_kill_switch_engaged(policy) is True
    finally:
        locked.chmod(0o700)


def _without_block(text: str, key: str) -> str:
    """The policy text with one top-level block (the key line and its indented lines) removed."""
    return re.sub(rf"(?m)^{key}:.*\n(?:[ \t]+.*\n|[ \t]*\n)*", "", text)


def test_reality_view_is_optional_in_the_file(tmp_path: Path) -> None:
    without = _without_block(committed_text(), "reality_view")
    assert "reality_view" not in without
    assert load_crypto_risk_policy(
        write_policy(tmp_path, without)
    ).reality_view.capital_usdt == Decimal("20")
    text = without + "\nreality_view:\n  capital_usdt: 30\n"
    policy = load_crypto_risk_policy(write_policy(tmp_path, text))
    assert policy.reality_view.capital_usdt == Decimal("30")
