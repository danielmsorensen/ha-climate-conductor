# Climate Conductor v1 (Watch parity) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** HA integration `climate_conductor` that reproduces the `climate_engine` blueprint's decisions from the existing `climate_rule` scripts + Matrix Helper matrix, reports them per room (Watch) and can apply them (Active).

**Architecture:** Pure planner module (no HA imports) computes desired per room from rules, profile rows, room readings, occupancy and time. HA layer: config entry (System) with Room subentries, a coordinator that gathers inputs (runs rule scripts, reads matrix + climates, evaluates occupancy condition), runs the planner on events/timers, and in Active mode applies changes. Entities expose mode, away-until, preheat cap, occupancy, active rules and per-room desired + reason.

**Tech Stack:** Python 3.14, Home Assistant 2026.11, pytest-homeassistant 2026.11.0b6, ruff 0.17.3. Mirrors `D:\GitHub\Personal\ha-matrix-helper`.

**Spec:** `docs/spec.md` (+ `CONTEXT.md`). Parity reference: `D:\GitHub\Personal\ha-blueprints\blueprints\automation\climate\climate_engine.yaml` (the `plan` template) and `...\blueprints\script\climate\climate_rule.yaml` (rule response shape).

## Global Constraints

- Domain `climate_conductor`; repo `ha-climate-conductor`; manifest `integration_type: "service"`, `iot_class: "calculated"`, `config_flow: true`, `dependencies: []`, `after_dependencies: ["script", "matrix_helper", "better_thermostat"]`, version `0.1.0`.
- hacs.json `homeassistant: "2026.11.0"`; requirements pins identical to ha-matrix-helper (`pytest-homeassistant==2026.11.0b6`, `ruff==0.17.3`, `colorlog==6.12.0`; no frontend pin).
- `.ruff.toml`, `pytest.ini`, `.github/workflows/{lint,tests,validate}.yml`, `.gitattributes`, `.gitignore`, `LICENSE` copied from ha-matrix-helper (drop card workflow).
- Tests run in WSL: `wsl.exe -d Ubuntu -- bash -lc 'cd /mnt/d/GitHub/Personal/ha-climate-conductor && source ~/.venvs/matrix-helper/bin/activate && python -m pytest -q -p no:cacheprovider'` (abbreviated `PYTEST` below; append test path).
- Cell semantics: `None` = no opinion; `<= 0` = off; else °C (float).
- Defaults: unoccupied hold 120 min; preheat cap 180 min (number 0–720); margin 1.25 (1–3); fallback rate 60 min/°C (1–600); default mode Watch.
- Mode Off = no evaluation, no writes, climates untouched. Watch = evaluate + entities, no writes. Active = evaluate + apply.
- Never write to climates when the matrix is unavailable or has no `data`.
- No personal entity IDs in code, tests or docs.
- Out of v1 (later plans): rule subentries, rate learning, heat source/heat-pump logic, tariff, adapters, overrides/boost/resync, frost floor, Repairs for rule subentries.

## Review Focus

1. Equal priorities → winner must be deterministic: sort by `(priority, entity_id)`; later wins. (Task 2 test)
2. Room climate unavailable / no `current_temperature` → preheat lead = cap, no crash; unavailable climates mark state flaky → resend next run. (Tasks 2, 5)
3. Matrix unavailable or empty after restart → no writes, error reported, sensors keep `unknown`. (Task 5)
4. One rule script failing/returning junk → listed as error, other rules still apply. (Task 3)
5. Windows/preheat across midnight (e.g. 22:00–06:00; preheat for 00:30 at 23:50) → same as blueprint. (Task 2)

---

### Task 1: Scaffold

**Files:**
- Create: `custom_components/__init__.py`, `custom_components/climate_conductor/{__init__.py,const.py,manifest.json,strings.json→translations/en.json}`, `hacs.json`, `requirements_dev.txt`, `requirements_lint.txt`, `pytest.ini`, `.ruff.toml`, `.github/workflows/*`, `.gitignore`, `.gitattributes`, `LICENSE`, `README.md`, `tests/__init__.py`, `tests/climate_conductor/{__init__.py,conftest.py,test_init.py}`

**Interfaces:**
- Produces: `const.py`: `DOMAIN = "climate_conductor"`, `CONF_MATRIX`, `CONF_RULE_LABEL`, `CONF_OCCUPANCY`, `CONF_WATCH`, `CONF_HOLD`, `CONF_MARGIN`, `CONF_FALLBACK_RATE`, `CONF_AREA`, `CONF_CLIMATES`, `SUBENTRY_ROOM = "room"`, `MODES = ["off", "watch", "active"]`, defaults `DEFAULT_HOLD = 120`, `DEFAULT_CAP = 180`, `DEFAULT_MARGIN = 1.25`, `DEFAULT_FALLBACK_RATE = 60`, `STORAGE_VERSION = 1`.
- `async_setup_entry` / `async_unload_entry` stubs returning True; `PLATFORMS = []` for now.

- [ ] **Step 1:** Copy tooling files from ha-matrix-helper as listed in Global Constraints; write manifest/hacs.json/const.
- [ ] **Step 2:** Test `test_setup_unload(hass)`: MockConfigEntry(domain=DOMAIN, options={...defaults, CONF_MATRIX: "matrix_helper.x", CONF_RULE_LABEL: "climate_rule"}) sets up → `entry.state is ConfigEntryState.LOADED`; unload → `NOT_LOADED`. conftest provides `system_entry` fixture with those options.
- [ ] **Step 3:** Run `PYTEST tests/climate_conductor/test_init.py` → PASS; `ruff check . && ruff format --check .` → clean.
- [ ] **Step 4:** Commit `chore: scaffold integration`.

### Task 2: Planner (pure, parity core)

**Files:**
- Create: `custom_components/climate_conductor/planner.py`
- Test: `tests/climate_conductor/test_planner.py`

**Interfaces:**
- Produces:
```python
Value = float | Literal["off"]
@dataclass(frozen=True) class Rule:
    entity_id: str; name: str; active: bool; profile: str; priority: int
    start: int; end: int            # minutes of day, 0..1439
    preheat: bool; occupancy: Literal["required", "hold", "always"]
@dataclass(frozen=True) class RoomReading:
    current: float | None; rate: float | None   # rate °C/min (BT heating_power), None = unknown
@dataclass(frozen=True) class PlanInput:
    now: int                        # minute of day
    rules: list[Rule]
    rows: dict[str, dict[str, float | None]]   # slug(profile) -> {room: cell}
    rooms: list[str]                # room keys = matrix columns that have a Room subentry
    readings: dict[str, RoomReading]
    occupied: bool
    away_in: int | None             # minutes until away-until, None if unset/past
    cap: float; margin: float; fallback_rate: float; hold: int
@dataclass(frozen=True) class RoomPlan:
    value: Value; rule: str | None
    reason: Literal["window", "preheat", "hold", "away", "none"]
@dataclass(frozen=True) class Plan:
    rooms: dict[str, RoomPlan]; active: list[str]; errors: list[str]; next_change: int | None  # minutes from now
def plan(inp: PlanInput) -> Plan
def in_window(m: int, start: int, end: int) -> bool
```
- `slug(profile)` uses `homeassistant.util.slugify` — allowed (pure util), import only that.

Algorithm (must match blueprint `plan` template exactly):
```
away = not occupied and away_in is not None and 0 < away_in <= 1440
at = (now + away_in) % 1440
for r in sorted(rules, key=(priority, entity_id)):          # later overwrites → highest wins
  row = rows.get(slug(r.profile)); if not mapping: errors += f'{r.name}: no matrix row "{r.profile}"'; continue
  if not r.active: continue
  inwin = in_window(now); at_in = in_window(at) (start==end → True; start>end wraps)
  until_start = (start-now)%1440; since = (now-start)%1440
  held = occupancy=="hold" and not away
  on_now = inwin and (always or occupied or (held and since < hold))
  may_pre = preheat and not inwin and (always or occupied or held)
  away_pre = away and occupancy!="always" and at_in
  for room, cell in row (cell not None, room in rooms):
    val = "off" if cell<=0 else float(cell)
    rate = reading.rate if rate and rate>0.001 else 1/fallback_rate
    lead = 0 if off else cap if current is None else min(cap, max(0,(val-current)/rate*margin))
    if on_now or (may_pre and until_start<=lead) or (away_pre and away_in<=lead): set room → (val, r.name, reason)
  reason: on_now → "hold" if (held and not occupied and occupancy=="hold") else "window"; else "preheat" if may_pre branch else "away"
  any room set → active.append(r.name)
rooms not set → RoomPlan("off", None, "none"); active reversed (highest first)
next_change = min over active rules of: until_start, (end-now)%1440 if start!=end, hold-since if held&inwin&since<hold,
  until_start - lead (if >0) for preheat rooms, away_in if away; None if no candidate
```

- [ ] **Step 1: Failing tests** (`test_planner.py`), each builds a `PlanInput` via helper `mk(**overrides)` (now=600, cap 180, margin 1.25, fallback 60, hold 120, occupied True, rooms ["living","bedroom"]):
  - `test_highest_priority_wins`: rule "Low" P10 row a {living:18, bedroom:16}, rule "High" P50 row b {living:21} → living 21.0 rule "High", bedroom 16.0 rule "Low"; `active == ["High", "Low"]`.
  - `test_empty_cell_no_opinion`: P50 row {living: None}, P10 row {living:18} → 18.0.
  - `test_zero_is_off_and_uncovered_off`: P50 row {living:0} → living "off"; bedroom "off", reason "none".
  - `test_equal_priority_deterministic`: two P50 rules `script.a` {living:18}, `script.b` {living:20} → 20.0 regardless of list order.
  - `test_required_needs_occupied`: occupied False, occupancy required, in window → off.
  - `test_hold_within_and_after`: occupancy hold, start 540, now 600, occupied False → value set, reason "hold"; now 670 (since 130) → off.
  - `test_always_ignores_occupancy`.
  - `test_preheat_lead`: rule start 660, now 600, current 17, target 19, rate 0.028 → lead=min(180,2/0.028*1.25=89.3) → until_start 60 ≤ 89.3 → 19.0 reason "preheat"; now 560 (until 100) → off.
  - `test_preheat_no_reading_uses_cap`: current None, start = now+170 → on; now+190 → off.
  - `test_fallback_rate`: rate None, current 18, target 19, start now+70 → lead 75 → on.
  - `test_midnight_window`: start 1320, end 360; now 30 → in; now 400 → out. Preheat start 30 at now 1430, lead ≥ 40 → on.
  - `test_away_suppresses_and_preheats_return`: occupied False, away_in 120, required rule window covers now+120, lead ≥ 120 → value, reason "away"; away_in 300 → off; occupancy always rule unaffected by away.
  - `test_missing_row_error`: profile "Nope" → errors == ['R: no matrix row "Nope"'], others still applied.
  - `test_next_change`: P50 window 600–720 active at now 650 → next_change 70.
- [ ] **Step 2:** `PYTEST tests/climate_conductor/test_planner.py` → FAIL (ImportError).
- [ ] **Step 3:** Implement `planner.py` per Interfaces/Algorithm.
- [ ] **Step 4:** Run → PASS; ruff clean.
- [ ] **Step 5:** Commit `feat: add rule planner`.

### Task 3: Inputs from HA (script rules, matrix rows, room readings)

**Files:**
- Create: `custom_components/climate_conductor/inputs.py`
- Test: `tests/climate_conductor/test_inputs.py`

**Interfaces:**
- Consumes: `Rule`, `RoomReading` (Task 2).
- Produces:
```python
async def collect_script_rules(hass, label_id: str) -> tuple[list[Rule], list[str]]  # (rules, errors)
def read_rows(hass, matrix_entity_id: str) -> tuple[dict[str, dict[str, float | None]], list[str]] | None  # None = unavailable/no data
def read_room(hass, climates: list[str]) -> RoomReading   # first climate: current_temperature, heating_power
def is_flaky(hass, climates: list[str]) -> bool   # any unavailable/unknown or attr degraded_mode is True
def parse_hhmm(value: str) -> int   # "HH:MM[:SS]" -> minutes
```
- Scripts = `label_registry`-labelled entities `script.*` (via `er.async_entries_for_label`), sorted by entity_id. Call `hass.services.async_call("script", object_id, blocking=True, return_response=True)` with a `Context()`; response must be mapping with `active`; else error `"<entity_id>: not a climate rule script"`. Exceptions → same error, logged at debug.
- `read_rows` returns `(data, columns)` from matrix attributes `data`/`columns`; cells coerced `float(v)` else None.

- [ ] **Step 1: Failing tests**: set up `script` component with two scripts whose sequence is `variables: {result: {...}}` + `stop` with `response_variable: result` (shape per climate_rule.yaml), a third that raises (`action: does.not_exist`); create label `climate_rule` and assign to all three.
  - `test_collect_script_rules`: returns 2 rules with `start`/`end` parsed ("06:30:00" → 390), priority int, and errors == ["script.broken: not a climate rule script"].
  - `test_read_rows_unavailable`: no state → None; state with `data` {"evening": {"living": 21, "bedroom": None}} → ({"evening": {"living": 21.0, "bedroom": None}}, columns).
  - `test_read_room_and_flaky`: climate state attrs current_temperature 19.5, heating_power 0.03 → RoomReading(19.5, 0.03); `unavailable` → flaky True; `degraded_mode: True` → flaky True.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS, ruff clean.
- [ ] **Step 5:** Commit `feat: read rules, matrix and rooms from HA`.

### Task 4: Config flow (System + Room subentries)

**Files:**
- Create: `custom_components/climate_conductor/config_flow.py`, `translations/en.json`
- Test: `tests/climate_conductor/test_config_flow.py`

**Interfaces:**
- System user step (options stored in `entry.options`): name, `CONF_MATRIX` (EntitySelector integration matrix_helper), `CONF_RULE_LABEL` (LabelSelector), `CONF_OCCUPANCY` (ConditionSelector, optional, default []), `CONF_WATCH` (EntitySelector multiple, optional), `CONF_HOLD`, `CONF_MARGIN`, `CONF_FALLBACK_RATE` (NumberSelector, defaults per Global Constraints). Options flow edits the same fields. Occupancy validated with `condition.async_validate_conditions_config`; failure → error `invalid_condition` on that field.
- Room subentry flow (`SUBENTRY_ROOM`): `CONF_AREA` (AreaSelector), `CONF_CLIMATES` (EntitySelector domain climate, multiple). Suggested climates = area's Better Thermostat climates if any, else all area climates. Title = area name; `unique_id` = area_id (abort `already_configured` on duplicate). Reconfigure supported.

- [ ] **Step 1: Failing tests**: `test_user_flow_creates_entry` (options saved, defaults applied); `test_invalid_occupancy_condition` (condition `{"condition": "state", "entity_id": "x"}` missing `state` → form error `invalid_condition`); `test_room_subentry_suggests_bt_climates` (area with `climate.a_bt` from platform better_thermostat + `climate.a_trv` → suggested value == ["climate.a_bt"]); `test_room_duplicate_aborts`; `test_options_flow_updates`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS, ruff clean.
- [ ] **Step 5:** Commit `feat: add config flow with room subentries`.

### Task 5: Coordinator (evaluate, schedule, apply)

**Files:**
- Create: `custom_components/climate_conductor/coordinator.py`
- Modify: `__init__.py` (create coordinator, store in `entry.runtime_data`, start/stop, reload on options/subentry change)
- Test: `tests/climate_conductor/test_coordinator.py`

**Interfaces:**
- Consumes: Tasks 2–4.
- Produces:
```python
class Conductor:
    def __init__(self, hass, entry): ...
    mode: str; away_until: datetime | None; cap: float          # set by entities
    plan: Plan | None; occupied: bool | None; errors: list[str]
    async def async_start(self) -> None; async def async_stop(self) -> None
    async def async_request(self, *, resend: bool = False) -> None   # coalesced (≤1 run / 5 s via Debouncer cooldown=5, immediate=True)
    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]
```
- Triggers: state change (state only, not attribute) of `CONF_WATCH` entities + entities extracted from occupancy (`condition.async_extract_entities`) + matrix entity (any change) + room climates (any change, so `current_temperature` updates move preheat); `track_point_in_time` at `now + plan.next_change` min; `async_track_time_interval` 5 min tick; HA started → `resend=True`; mode → active → `resend=True`.
- Evaluation: Off → nothing. Else gather (Task 3), occupied = occupancy checker(hass) (empty → True), `away_in` from `away_until` (minutes, None if past or > 1440 handled by planner), run `plan`, notify listeners. Matrix None → `errors=["Matrix unavailable"]`, keep previous plan, no apply.
- Apply (Active only): changed = rooms whose value != last sent (`Store` key `climate_conductor.<entry_id>`: `{"sent": {room: value}, "flaky": bool}`); all rooms if resend or stored flaky. `"off"` → `climate.turn_off`; else `climate.set_temperature` {temperature, hvac_mode: "heat"}; `blocking=True`, own `Context`, exceptions logged not raised. Save sent + flaky (any room `is_flaky`).
- Errors (rule errors + planner errors): persistent notification id `climate_conductor_<entry_id>` created when non-empty, dismissed when empty (parity; Repairs comes with rule subentries).

- [ ] **Step 1: Failing tests** (mock services with `async_mock_service(hass, "climate", "set_temperature")` / `"turn_off"`; matrix as a plain state with `data`/`columns` attrs; one script rule; freezer for time):
  - `test_watch_mode_no_writes`: plan computed (room desired 21.0), zero service calls.
  - `test_active_applies_changes_only`: first run sets living 21 + bedroom off; second run with no change → no calls; change matrix cell → one call.
  - `test_resend_on_start_and_flaky`: stored sent == plan, flaky True → resends all; HA start event → resends all.
  - `test_matrix_unavailable_no_writes`: matrix state removed → no calls, errors == ["Matrix unavailable"].
  - `test_failing_rule_other_rules_apply`.
  - `test_next_change_timer_fires`: window ends in 10 min → after `freezer.tick(600)` + `async_fire_time_changed` room goes off.
  - `test_attribute_change_on_watch_ignored`: watched person attribute change → no re-evaluation (spy run count).
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run → PASS, ruff clean.
- [ ] **Step 5:** Commit `feat: add conductor evaluation loop`.

### Task 6: Entities

**Files:**
- Create: `select.py`, `datetime.py`, `number.py`, `binary_sensor.py`, `sensor.py`, `entity.py` (base with device per System, room entities on per-room device via subentry)
- Modify: `__init__.py` `PLATFORMS`, `icons.json`, translations
- Test: `tests/climate_conductor/test_entities.py`

**Interfaces:**
- Consumes: `Conductor` listeners/attrs (Task 5).
- System: `select.<name>_mode` (off/watch/active, RestoreEntity, default watch; change → `conductor.mode` + `async_request(resend=mode=="active")`); `datetime.<name>_away_until` (RestoreEntity, None default; set → request); `number.<name>_preheat_cap` (0–720 min, RestoreNumber, default 180); `binary_sensor.<name>_occupied`; `sensor.<name>_active_rules` (state = ", ".join(active)[:255] or "No active rules", attr `rules` list, attr `errors`).
- Room (per subentry, `config_subentry_id` on add): `sensor.<area>_desired_temperature` (state float or "off"; attrs `rule`, `reason`, `next_change` ISO datetime, `rate`).
- Unique IDs: `<entry_id>_<key>` / `<entry_id>_<subentry_id>_desired`.

- [ ] **Step 1: Failing tests**: `test_mode_select_restores_and_switches` (restore "active" → conductor.mode active); `test_room_sensor_reports_reason` (preheat case → state 19.0, attrs rule/reason "preheat"); `test_active_rules_sensor_truncates` (state ≤ 255 chars); `test_away_until_sets_conductor`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** Run full `PYTEST` → PASS, ruff clean.
- [ ] **Step 5:** Commit `feat: add conductor entities`.

### Task 7: Diagnostics, README, live Watch install

**Files:**
- Create: `diagnostics.py`, `tests/climate_conductor/test_diagnostics.py`, `README.md` (install via HACS custom repo, setup System + Rooms, modes, parity note)

- [ ] **Step 1:** Test `test_diagnostics`: returns options, rooms, last plan (rooms/active/errors), mode.
- [ ] **Step 2:** Implement; run full suite → PASS; ruff clean.
- [ ] **Step 3:** Commit `feat: add diagnostics and README`.
- [ ] **Step 4 (needs user OK):** Create GitHub repo, push, install on live HA as HACS custom repo; configure System (matrix, label `climate_rule`, same occupancy/watch as `automation.climate_engine`) + 6 Rooms; mode Watch; set away-until to match `input_datetime.climate_away_until`.
- [ ] **Step 5:** Parity check over ~1 week: compare each room sensor state with `input_text.climate_desired` (`d` map) on every change (Chrome + HA WS history); log diffs in `docs/parity.md`; fix planner deviations with a failing test first.
