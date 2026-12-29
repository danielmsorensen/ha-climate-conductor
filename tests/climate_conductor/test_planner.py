from dataclasses import replace

from custom_components.climate_conductor.planner import (
    PlanInput,
    RoomReading,
    Rule,
    in_window,
    plan,
)


def rule(name="R", profile="p", priority=50, start=0, end=0, **kw):
    return Rule(
        entity_id=kw.pop("entity_id", f"script.{name.lower()}"),
        name=name,
        active=kw.pop("active", True),
        profile=profile,
        priority=priority,
        start=start,
        end=end,
        preheat=kw.pop("preheat", False),
        occupancy=kw.pop("occupancy", "required"),
    )


def mk(rules, rows, **kw):
    base = PlanInput(
        now=600,
        rules=rules,
        rows=rows,
        rooms=["living", "bedroom"],
        readings={},
        occupied=True,
        away_in=None,
        cap=180,
        margin=1.25,
        fallback_rate=60,
        hold=120,
    )
    return replace(base, **kw)


def test_in_window():
    assert in_window(100, 0, 0)
    assert in_window(600, 600, 720)
    assert not in_window(720, 600, 720)
    assert in_window(30, 1320, 360)
    assert not in_window(400, 1320, 360)


def test_highest_priority_wins():
    p = plan(
        mk(
            [rule("Low", "a", 10), rule("High", "b", 50)],
            {"a": {"living": 18, "bedroom": 16}, "b": {"living": 21}},
        )
    )
    assert p.rooms["living"].value == 21.0
    assert p.rooms["living"].rule == "High"
    assert p.rooms["bedroom"].value == 16.0
    assert p.rooms["bedroom"].rule == "Low"
    assert p.active == ["High", "Low"]


def test_empty_cell_no_opinion():
    p = plan(
        mk(
            [rule("Low", "a", 10), rule("High", "b", 50)],
            {"a": {"living": 18}, "b": {"living": None}},
        )
    )
    assert p.rooms["living"].value == 18.0
    assert p.active == ["Low"]


def test_zero_is_off_and_uncovered_off():
    p = plan(mk([rule("R", "a")], {"a": {"living": 0}}))
    assert p.rooms["living"].value == "off"
    assert p.rooms["bedroom"].value == "off"
    assert p.rooms["bedroom"].reason == "none"
    assert p.rooms["bedroom"].rule is None


def test_equal_priority_deterministic():
    a = rule("A", "a", 50, entity_id="script.a")
    b = rule("B", "b", 50, entity_id="script.b")
    rows = {"a": {"living": 18}, "b": {"living": 20}}
    assert plan(mk([a, b], rows)).rooms["living"].value == 20.0
    assert plan(mk([b, a], rows)).rooms["living"].value == 20.0


def test_required_needs_occupied():
    p = plan(mk([rule("R", "a")], {"a": {"living": 20}}, occupied=False))
    assert p.rooms["living"].value == "off"


def test_hold_within_and_after():
    r = rule("R", "a", start=540, end=900, occupancy="hold")
    rows = {"a": {"living": 20}}
    p = plan(mk([r], rows, occupied=False))
    assert p.rooms["living"].value == 20.0
    assert p.rooms["living"].reason == "hold"
    assert plan(mk([r], rows, occupied=False, now=670)).rooms["living"].value == "off"


def test_always_ignores_occupancy():
    r = rule("R", "a", occupancy="always")
    p = plan(mk([r], {"a": {"living": 20}}, occupied=False))
    assert p.rooms["living"].value == 20.0
    assert p.rooms["living"].reason == "window"


def test_preheat_lead():
    r = rule("R", "a", start=660, end=720, preheat=True)
    rows = {"a": {"bedroom": 19}}
    readings = {"bedroom": RoomReading(current=17, rate=0.028)}
    p = plan(mk([r], rows, readings=readings))
    assert p.rooms["bedroom"].value == 19.0
    assert p.rooms["bedroom"].reason == "preheat"
    assert (
        plan(mk([r], rows, readings=readings, now=560)).rooms["bedroom"].value == "off"
    )


def test_preheat_no_reading_uses_cap():
    rows = {"a": {"living": 20}}
    on = rule("R", "a", start=770, end=800, preheat=True)
    off = rule("R", "a", start=790, end=800, preheat=True)
    assert plan(mk([on], rows)).rooms["living"].value == 20.0
    assert plan(mk([off], rows)).rooms["living"].value == "off"


def test_fallback_rate():
    r = rule("R", "a", start=670, end=700, preheat=True)
    readings = {"living": RoomReading(current=18, rate=None)}
    p = plan(mk([r], {"a": {"living": 19}}, readings=readings))
    assert p.rooms["living"].value == 19.0


def test_midnight_window():
    r = rule("R", "a", start=1320, end=360)
    rows = {"a": {"living": 20}}
    assert plan(mk([r], rows, now=30)).rooms["living"].value == 20.0
    assert plan(mk([r], rows, now=400)).rooms["living"].value == "off"
    pre = rule("R", "a", start=30, end=360, preheat=True)
    readings = {"living": RoomReading(current=18, rate=None)}
    p = plan(mk([pre], rows, now=1430, readings=readings))
    assert p.rooms["living"].value == 20.0


def test_away_suppresses_and_preheats_return():
    r = rule("R", "a", start=700, end=900)
    rows = {"a": {"living": 20}}
    p = plan(mk([r], rows, occupied=False, away=True, away_in=120))
    assert p.rooms["living"].value == 20.0
    assert p.rooms["living"].reason == "away"
    far = mk([r], rows, occupied=False, away=True, away_in=300)
    assert plan(far).rooms["living"].value == "off"


def test_away_suppresses_always_rules():
    always = rule("A", "b", start=500, end=900, occupancy="always")
    p = plan(mk([always], {"b": {"bedroom": 15}}, occupied=False, away=True))
    assert p.rooms["bedroom"].value == "off"


def test_away_has_no_day_limit():
    r = rule("R", "a")
    rows = {"a": {"living": 20}}
    # Back in 2 days + 120 min: not yet.
    p = plan(mk([r], rows, occupied=False, away=True, away_in=2 * 1440 + 120))
    assert p.rooms["living"].value == "off"
    # Timer: preheat starts at away_in - lead (cap 180 without a reading).
    assert p.next_change == 2 * 1440 + 120 - 180


def test_away_needs_away_flag():
    r = rule("R", "a", start=500, end=900, occupancy="always")
    p = plan(mk([r], {"a": {"living": 20}}, occupied=False, away_in=120))
    assert p.rooms["living"].value == 20.0


def test_away_preheat_latches():
    r = rule("R", "a", start=700, end=900)
    rows = {"a": {"living": 20}}
    readings = {"living": RoomReading(current=19, rate=None)}  # lead 75
    kw = {"occupied": False, "away": True, "readings": readings}
    assert plan(mk([r], rows, away_in=110, **kw)).rooms["living"].value == "off"
    # Started last run with the return 111 min away.
    latched = {("living", "R"): 111}
    p = plan(mk([r], rows, away_in=110, latched=latched, **kw))
    assert p.rooms["living"].value == 20.0
    assert p.rooms["living"].reason == "away"
    assert p.rooms["living"].until == 110
    # Return pushed later: the latch no longer holds.
    later = mk([r], rows, away_in=150, latched=latched, **kw)
    assert plan(later).rooms["living"].value == "off"


def test_preheat_latches():
    r = rule("R", "a", start=700, end=720, preheat=True)
    rows = {"a": {"living": 19}}
    readings = {"living": RoomReading(current=18, rate=None)}  # lead 75
    early = mk([r], rows, readings=readings, now=620)
    assert plan(early).rooms["living"].value == "off"
    p = plan(replace(early, latched={("living", "R"): 80}))
    assert p.rooms["living"].reason == "preheat"
    assert p.rooms["living"].until == 80
    moved = plan(replace(early, latched={("living", "R"): 60}))
    assert moved.rooms["living"].value == "off"


def test_return_hold_acts_occupied():
    r = rule("R", "a", start=500, end=900)
    rows = {"a": {"living": 20}}
    p = plan(mk([r], rows, occupied=False, return_in=30))
    assert p.rooms["living"].value == 20.0
    assert p.rooms["living"].reason == "return"
    assert p.next_change == 30
    p = plan(mk([r], rows, occupied=True, return_in=30))
    assert p.rooms["living"].reason == "window"


def test_missing_row_error():
    p = plan(mk([rule("R", "Nope"), rule("S", "a", 10)], {"a": {"living": 18}}))
    assert p.errors == ['R: no matrix row "Nope"']
    assert p.rooms["living"].value == 18.0


def test_profile_label_slugified():
    p = plan(mk([rule("R", "HP Setback")], {"hp_setback": {"living": 16}}))
    assert p.rooms["living"].value == 16.0


def test_inactive_rule_ignored():
    p = plan(mk([rule("R", "a", active=False)], {"a": {"living": 18}}))
    assert p.rooms["living"].value == "off"


def test_room_without_subentry_ignored():
    p = plan(mk([rule("R", "a")], {"a": {"garage": 18}}))
    assert "garage" not in p.rooms
    assert p.active == []


def test_next_change():
    p = plan(mk([rule("R", "a", start=600, end=720)], {"a": {"living": 18}}, now=650))
    assert p.next_change == 70


def test_next_change_preheat_start():
    r = rule("R", "a", start=700, end=720, preheat=True)
    readings = {"living": RoomReading(current=18, rate=None)}
    # lead = 1 / (1/60) * 1.25 = 75 -> starts at 625, 25 min from now
    p = plan(mk([r], {"a": {"living": 19}}, readings=readings))
    assert p.next_change == 25
