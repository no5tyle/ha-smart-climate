"""Tell Smart Climate's own AC changes apart from someone else's.

Pure Python (no Home Assistant imports) so it can be unit tested.

Some AC integrations (AirTouch included) report the new state later, from the
device, with a fresh context, so Home Assistant's context tracking alone can't say
who made a change. Instead Smart Climate records what it asked for. A change
counts as someone else's when it doesn't match that request and either arrives
outside a short settling window after the command, or contradicts the request
even inside it (a different mode).
"""

from __future__ import annotations

from dataclasses import dataclass

SETTLE_SECONDS = 90.0


@dataclass(frozen=True)
class AcState:
    """The parts of the AC's state that Smart Climate controls."""

    mode: str
    setpoint: float | None = None
    fan: str | None = None


@dataclass
class Command:
    """What Smart Climate last asked the AC to do."""

    mode: str
    setpoint: float | None
    fan: str | None
    at: float  # seconds (monotonic or epoch, used consistently)


def _setpoint_matches(expected: float | None, actual: float | None) -> bool:
    if expected is None or actual is None:
        return True
    return abs(expected - actual) < 0.25


def matches(command: Command, state: AcState) -> bool:
    """Whether the AC's state is what the command asked for."""
    if command.mode != state.mode:
        return False
    if command.mode in ("off", "fan_only"):
        return True
    if not _setpoint_matches(command.setpoint, state.setpoint):
        return False
    return command.fan is None or state.fan is None or command.fan == state.fan


class CommandTracker:
    """Remembers Smart Climate's last command and judges later AC changes."""

    def __init__(self, settle_seconds: float = SETTLE_SECONDS) -> None:
        self.settle_seconds = settle_seconds
        self.last: Command | None = None

    def record(self, mode: str, setpoint: float | None, fan: str | None, now: float) -> None:
        """Call before sending a command to the AC."""
        self.last = Command(mode, setpoint, fan, now)

    def forget(self) -> None:
        """Call when Smart Climate stops controlling the AC."""
        self.last = None

    def is_manual_change(self, state: AcState, now: float) -> bool:
        """Whether a change to `state` was made by someone other than Smart Climate.

        With no command on record, any change is manual (Smart Climate isn't
        controlling the AC). Within the settling window, intermediate states are
        allowed while the AC catches up, except a mode that contradicts the
        command (someone switched it to something else straight away).
        """
        cmd = self.last
        if cmd is None:
            return True
        if matches(cmd, state):
            return False
        settling = (now - cmd.at) < self.settle_seconds
        if settling:
            if cmd.mode in ("off", "fan_only"):
                # Switching off or to fan has no in-between states.
                return state.mode != cmd.mode
            # Starting to heat or cool, the AC can pass through off or its last
            # mode (often fan_only) and report the old setpoint or fan first.
            # Only a different heating/cooling mode counts as manual.
            return state.mode not in (cmd.mode, "off", "fan_only")
        return True
