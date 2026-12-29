from datetime import date, datetime, timedelta

import pytest

from custom_components.climate_conductor.daytype import (
    DayConfig,
    DayEvent,
    day_range,
    resolve,
)

CFG = DayConfig()
TZ = datetime(2026, 12, 28).astimezone().tzinfo


def at(day, hour=0):
    return datetime(day.year, day.month, day.day, hour, tzinfo=TZ)


def ev(summary, first, days=1):
    return DayEvent(summary, at(first), at(first + timedelta(days=days)))


MON = date(2026, 12, 28)


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(0, "Workday"), (1, "WFH"), (2, "Workday"), (4, "WFH"), (5, "Weekend")],
)
def test_weekday_defaults(offset, expected):
    assert resolve(MON + timedelta(days=offset), [], CFG) == expected


def test_matching_event_wins_case_insensitive():
    assert resolve(MON, [ev(" holiday ", MON)], CFG) == "Holiday"


def test_unknown_title_ignored():
    assert resolve(MON, [ev("Dentist", MON)], CFG) == "Workday"


def test_shortest_event_wins():
    events = [ev("Holiday", MON - timedelta(days=2), 7), ev("WFH", MON)]
    assert resolve(MON, events, CFG) == "WFH"


def test_event_not_covering_day_ignored():
    assert resolve(MON, [ev("Holiday", MON + timedelta(days=1))], CFG) == "Workday"


def test_timed_event_counts_for_its_day():
    e = DayEvent("Holiday", at(MON, 9), at(MON, 17))
    assert resolve(MON, [e], CFG) == "Holiday"


def test_custom_config():
    cfg = DayConfig(
        types=("Office", "Home", "Off"),
        workday="Office",
        wfh="Home",
        weekend="Off",
        wfh_days=frozenset({"mon"}),
        weekend_days=frozenset({"sun"}),
    )
    assert resolve(MON, [], cfg) == "Home"
    assert resolve(MON + timedelta(days=5), [], cfg) == "Office"
    assert cfg.options == ["Office", "Home", "Off"]


def test_options_include_defaults_missing_from_types():
    assert DayConfig(types=("Holiday",)).options == [
        "Holiday",
        "Workday",
        "WFH",
        "Weekend",
    ]


def test_match_returns_type_spelling():
    assert CFG.match("wfh") == "WFH"
    assert CFG.match("nope") is None


def test_day_range():
    assert day_range(MON, None) == [MON]
    assert day_range(MON, MON + timedelta(days=2)) == [
        MON,
        MON + timedelta(days=1),
        MON + timedelta(days=2),
    ]
    with pytest.raises(ValueError, match="before"):
        day_range(MON, MON - timedelta(days=1))


def test_late_timed_event_stays_on_its_day():
    e = DayEvent(
        "Holiday", at(MON, 22), at(MON + timedelta(days=1)) + timedelta(minutes=30)
    )
    assert resolve(MON, [e], CFG) == "Holiday"
    assert resolve(MON + timedelta(days=1), [e], CFG) == "WFH"


def test_multi_day_timed_event_covers_middle_days():
    e = DayEvent("Holiday", at(MON, 9), at(MON + timedelta(days=2), 17))
    assert resolve(MON + timedelta(days=1), [e], CFG) == "Holiday"
