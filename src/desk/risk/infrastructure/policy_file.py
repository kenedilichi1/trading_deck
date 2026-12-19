"""Loads the risk policy from config/risk.yaml.

Any problem (missing file, malformed or duplicate-key YAML, invalid values) raises
RiskPolicyError, and callers treat that as "no new trades".
"""

import os
from pathlib import Path

import yaml
from pydantic import ValidationError

from desk.risk.domain.policy import RiskPolicy
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.shared.infrastructure.yaml_file import load_yaml

RISK_POLICY_PATH = REPO_ROOT / "config" / "risk.yaml"


class RiskPolicyError(Exception):
    pass


def load_risk_policy(path: Path = RISK_POLICY_PATH) -> RiskPolicy:
    try:
        raw = load_yaml(path)
        return RiskPolicy.model_validate(raw)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as e:
        raise RiskPolicyError(f"{path}: {e}") from e


def kill_flag_path(policy: RiskPolicy) -> Path:
    flag = policy.kill_switch.flag_file
    return flag if flag.is_absolute() else REPO_ROOT / flag


def kill_switch_engaged(policy: RiskPolicy) -> bool:
    """True if anything exists at the flag path (even a dangling symlink).

    Fails closed: if the path can't be checked for any reason other than "not found",
    the switch counts as engaged.
    """
    try:
        os.lstat(kill_flag_path(policy))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True
