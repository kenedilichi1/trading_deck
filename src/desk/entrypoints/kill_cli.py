"""`desk kill`: engage, show or clear the kill switch. cli.py wires it in with register().

- `desk kill [--reason TEXT]` engages it. That always works: with an invalid risk config
  it engages the default flag (runtime/KILL), which the policy also names.
- `desk kill --status` shows it without opening the database.
- `desk kill --clear` is for the owner only: it needs an interactive terminal and the typed
  word CLEAR. Agents are denied this command in .claude/settings.json.
- `desk kill --flatten` has nothing to close until the live broker arrives in M5: replays run
  on a throwaway paper broker that lives only inside the replay.
"""

import argparse
import sqlite3
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from desk.risk.infrastructure.kill_switch import (
    FlagFileKillSwitch,
    clear_kill_switch,
    flag_engaged,
    write_flag,
)
from desk.risk.infrastructure.policy_file import (
    RISK_POLICY_PATH,
    RiskPolicyError,
    kill_flag_path,
    load_risk_policy,
)
from desk.shared.infrastructure.database import DEFAULT_DB_PATH, connect, migrate
from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_FLAG = REPO_ROOT / "runtime" / "KILL"
CONFIRM_WORD = "CLEAR"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    *,
    risk_config: Path = RISK_POLICY_PATH,
    db_path: Path = DEFAULT_DB_PATH,
    fallback_flag: Path = DEFAULT_FLAG,
    clock: Callable[[], datetime] = _utc_now,
    confirm: Callable[[str], str] | None = None,
) -> None:
    """Add `kill` to the desk's subcommands.

    `confirm` is a test hook only: it replaces the terminal prompt of --clear (and its TTY
    check). It is not reachable from the command line.
    """
    cli = _KillCli(fallback_flag, clock, confirm)
    kill = subparsers.add_parser("kill", help="engage, show or clear the kill switch")
    mode = kill.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="show the kill switch state")
    mode.add_argument(
        "--clear", action="store_true", help="owner only: clear it (asks you to type CLEAR)"
    )
    mode.add_argument(
        "--flatten", action="store_true", help="close open positions (needs the live broker, M5)"
    )
    kill.add_argument("--reason", default="", help="why it is engaged or cleared")
    kill.add_argument("--risk-config", type=Path, default=risk_config)
    kill.add_argument("--db", type=Path, default=db_path)
    kill.set_defaults(handler=cli.run)


class _KillCli:
    def __init__(
        self,
        fallback_flag: Path,
        clock: Callable[[], datetime],
        confirm: Callable[[str], str] | None,
    ) -> None:
        self._fallback = fallback_flag
        self._clock = clock
        self._confirm = confirm

    def run(self, args: argparse.Namespace) -> int:
        if args.flatten:
            print(
                "desk kill --flatten: no live broker yet (M5), so there are no positions to close",
                file=sys.stderr,
            )
            return 2
        if args.status:
            return self._status(args)
        if args.clear:
            return self._clear(args)
        return self._engage(args)

    def _flag(self, risk_config: Path) -> Path | None:
        """The policy's flag path, or None (after explaining) if the policy is invalid."""
        try:
            return kill_flag_path(load_risk_policy(risk_config))
        except RiskPolicyError as e:
            print(f"RISK CONFIG INVALID - no trading allowed\n{e}", file=sys.stderr)
            return None

    def _engage(self, args: argparse.Namespace) -> int:
        flag = self._flag(args.risk_config)
        if flag is None:
            flag = self._fallback
            print(f"engaging the default flag {flag}", file=sys.stderr)
        if flag_engaged(flag):
            print(f"kill switch already ENGAGED ({flag})")
            return 0
        reason = args.reason or "engaged by hand (desk kill)"
        now = self._clock()
        try:
            conn = connect(args.db)
            try:
                migrate(conn)
                FlagFileKillSwitch(flag, conn).engage(reason, now)
            finally:
                conn.close()
        except sqlite3.Error as e:
            # The database must never stop the switch: the flag alone engages it.
            write_flag(flag, reason, now)
            print(
                f"kill switch ENGAGED ({flag}), but the event was not recorded: {e}",
                file=sys.stderr,
            )
            return 1
        print(f"kill switch ENGAGED ({flag}): {reason}")
        return 0

    def _status(self, args: argparse.Namespace) -> int:
        flag = self._flag(args.risk_config)
        shown = flag or self._fallback
        if flag_engaged(shown):
            print(f"kill switch: ENGAGED ({shown})")
            detail = _flag_text(shown)
            if detail:
                print(f"  {detail}")
        else:
            print(f"kill switch: off ({shown})")
        return 0 if flag is not None else 1

    def _clear(self, args: argparse.Namespace) -> int:
        if self._confirm is None and not sys.stdin.isatty():
            print("refusing: desk kill --clear needs an interactive terminal", file=sys.stderr)
            return 2
        flag = self._flag(args.risk_config)
        if flag is None:
            print("refusing to clear: fix the risk config first", file=sys.stderr)
            return 1
        if not flag_engaged(flag):
            print(f"kill switch is not engaged ({flag})")
            return 0
        prompt = f"Type {CONFIRM_WORD} to clear the kill switch at {flag}: "
        ask = self._confirm or input
        try:
            answer = ask(prompt)
        except EOFError:
            answer = ""
        if answer.rstrip("\r\n") != CONFIRM_WORD:
            print("not cleared", file=sys.stderr)
            return 1
        reason = args.reason or "cleared by the owner (desk kill --clear)"
        conn = connect(args.db)
        try:
            migrate(conn)
            clear_kill_switch(flag, conn, reason, self._clock())
        finally:
            conn.close()
        print(f"kill switch cleared ({flag}): {reason}")
        return 0


def _flag_text(flag: Path) -> str:
    try:
        return flag.read_text(errors="replace").strip()
    except OSError:
        return ""
