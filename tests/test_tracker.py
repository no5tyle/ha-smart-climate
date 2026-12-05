"""Tests for telling Smart Climate's own AC changes apart from manual ones."""

from tracker import AcState, CommandTracker


def tracker_with(mode="cool", setpoint=24.0, fan="auto", at=0.0) -> CommandTracker:
    t = CommandTracker(settle_seconds=90)
    t.record(mode, setpoint, fan, at)
    return t


def test_no_command_means_any_change_is_manual():
    assert CommandTracker().is_manual_change(AcState("cool", 22, "auto"), now=0)


def test_matching_state_is_ours():
    t = tracker_with()
    assert not t.is_manual_change(AcState("cool", 24.0, "auto"), now=5)
    assert not t.is_manual_change(AcState("cool", 24.0, "auto"), now=5000)  # still ours later


def test_airtouch_style_transition_is_ours():
    """2026-12-05: turning on reported fan_only then cool with the old setpoint."""
    t = tracker_with(mode="cool", setpoint=21.0, fan="high")
    assert not t.is_manual_change(AcState("fan_only", None, "focus"), now=0.1)
    assert not t.is_manual_change(AcState("cool", 25.0, "focus"), now=0.2)
    assert not t.is_manual_change(AcState("cool", 21.0, "focus"), now=2)
    assert not t.is_manual_change(AcState("cool", 21.0, "high"), now=3)


def test_different_mode_straight_away_is_manual():
    """2026-12-05 15:06: Smart Climate asked for heat, Simon switched it to cool."""
    t = tracker_with(mode="heat", setpoint=25.0)
    assert t.is_manual_change(AcState("cool", 25.0, "auto"), now=18)


def test_turned_back_on_after_we_turned_it_off_is_manual():
    t = tracker_with(mode="off", setpoint=None, fan=None)
    assert t.is_manual_change(AcState("cool", 22.0, "auto"), now=10)


def test_off_command_confirmed():
    t = tracker_with(mode="off", setpoint=None, fan=None)
    assert not t.is_manual_change(AcState("off", 22.0, "auto"), now=1)


def test_setpoint_change_after_settling_is_manual():
    t = tracker_with()
    assert t.is_manual_change(AcState("cool", 22.0, "auto"), now=200)


def test_fan_change_after_settling_is_manual():
    t = tracker_with()
    assert t.is_manual_change(AcState("cool", 24.0, "low"), now=200)


def test_setpoint_rounding_is_tolerated():
    t = tracker_with(setpoint=24.0)
    assert not t.is_manual_change(AcState("cool", 24.1, "auto"), now=200)


def test_forget_makes_everything_manual():
    t = tracker_with()
    t.forget()
    assert t.is_manual_change(AcState("cool", 24.0, "auto"), now=1)
