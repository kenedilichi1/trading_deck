"""Loads the risk policy from config/risk.yaml.

Any problem (missing file, malformed or duplicate-key YAML, invalid values) raises
RiskPolicyError, and callers treat that as "no new trades".
"""

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from desk.risk.domain.policy import RiskPolicy
from desk.shared.infrastructure.paths import REPO_ROOT

RISK_POLICY_PATH = REPO_ROOT / "config" / "risk.yaml"


class RiskPolicyError(Exception):
    pass


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys instead of silently keeping the last one."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


def load_risk_policy(path: Path = RISK_POLICY_PATH) -> RiskPolicy:
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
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
