"""Loads the crypto risk policy from config/crypto_risk.yaml.

Any problem (missing file, malformed or duplicate-key YAML, invalid bounds) raises
CryptoRiskPolicyError, and callers treat that as "no new crypto trades".
"""

from pathlib import Path

import yaml
from pydantic import ValidationError

from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.risk.infrastructure.kill_switch import flag_engaged
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.shared.infrastructure.yaml_file import load_yaml

CRYPTO_RISK_POLICY_PATH = REPO_ROOT / "config" / "crypto_risk.yaml"


class CryptoRiskPolicyError(Exception):
    pass


def load_crypto_risk_policy(path: Path = CRYPTO_RISK_POLICY_PATH) -> CryptoRiskPolicy:
    try:
        raw = load_yaml(path)
        return CryptoRiskPolicy.model_validate(raw)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as e:
        raise CryptoRiskPolicyError(f"{path}: {e}") from e


def _resolve_flag_path(flag: Path) -> Path:
    return flag if flag.is_absolute() else REPO_ROOT / flag


def crypto_kill_switch_engaged(policy: CryptoRiskPolicy) -> bool:
    """True if either the crypto kill flag (`KILL_CRYPTO`) or the global kill flag (`KILL`)
    exists or cannot be checked (fail-closed)."""
    return flag_engaged(_resolve_flag_path(policy.kill_switch.flag_file)) or flag_engaged(
        _resolve_flag_path(policy.kill_switch.global_flag_file)
    )
