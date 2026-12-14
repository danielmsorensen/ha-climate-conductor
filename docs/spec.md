# Climate Conductor – spec

HA custom integration (domain `climate_conductor`). Orchestrator over existing `climate` entities (Better Thermostat, Versatile Thermostat, plain TRVs): sets only targets + hvac modes, no own regulation. Replaces ha-blueprints `climate_engine` + `climate_rule`. Terms: see [CONTEXT.md](../CONTEXT.md).

## Goals
- Layered, priority rules over shared room profiles; same results as blueprint engine (parity).
- One Heat source switch: same rules, boiler → heat-pump efficiency behaviour.
- Shareable: HACS custom repo first, Marketplace later. Works without Matrix Helper.

## Non-goals
- Own thermostat/PID; boiler relay control; hot water; day types (stay in `day_type` blueprint); custom card (v1).

## Structure
- Config entry = one **System** (heat source + rooms + rules).
- Subentries:
  - **Room**: area (matches matrix column), ≥1 climate entities (all get same target), optional temp sensor, `anchor` flag, setback floor + away floor (profile ref or number).
  - **Rule**: see Rules.
- Rule evaluation in own module (no HA deps) → reusable/testable.

## Profiles
Pluggable source per rule/floor:
- Matrix Helper row entity (`sensor.<matrix>_<row>`, attrs = room cells).
- Plain number (+ optional room filter).
Cell semantics: empty/None = no opinion, 0 = off, number = °C.

## Rules
Fields: name, profile, priority (int, title "50 · Evening"), window from/to (from = to → all day; from > to → crosses midnight), conditions (native, `ConditionSelector`), preheat flag, occupancy mode, room filter (optional), enabled (switch entity).
- Per room: highest-priority active rule with a value wins. No rule → off (then floors apply).
- Occupancy modes: `required` (only when occupied), `hold` (stays for unoccupied hold after leaving), `always` (ignores occupancy).
- v1 also reads label-discovered `climate_rule` scripts as rule source (parity/migration). Later: one-off action converts scripts → rule subentries.
- Conditions: validate in flow (`async_validate_conditions_config`, show errors) and again at setup; run via `async_conditions_from_config`.

## Occupancy
- System: occupied condition (native) + unoccupied hold (min, default 120).
- `datetime` away-until (owned entity): before it → away; preheat targets return at that time.
- Per-room occupancy: later, rule model must allow it without breaking change.

## Preheat
- Lead = min(cap, (target − current) / rate × margin). Cap = `number` entity (default 180 min), margin default 1.25.
- Rate: learned per room **per heat source** (EWMA °C/min while heating below target); seed from BT `heating_power` if present; fallback 60 min/°C.
- Stored via HA `Store`.

## Heat source
`select` entity; options configured in options flow, each with type `boiler` | `heat_pump` (+ optional adapter).
- **Boiler**: off = off; frost floor still applies.
- **Heat pump**:
  - Never off: desired < floor → floor. Setback floor while occupied/hold; away floor when unoccupied past hold or away-until set.
  - Stagger: max N rooms preheating at once (default 2); lower-priority rooms start earlier so all hit target time.
  - Anchor rooms: target ≥ heat-pump setpoint (or configured value) → valve stays open (anti short-cycle). Dynamic min-open (N rooms calling) later, with valve-position TRVs.
- Tariff (generic, any type): optional `cheap` + `peak` conditions. Cheap → bank +X °C, pull overlapping preheat into window. Peak → coast −X °C, never below floor. X default 0.5.
- Frost floor (all modes): default 7 °C.

## Adapters
Interface defined v1; Octopus built after Cosy 9 install.
- Read: COP, flow temp, zone setpoint, power-ups (→ bank), Saving Sessions (→ coast).
- Write (option, default off): Octopus zone setpoint = max anchor-room target.
- Hot water: Octopus owns, out of scope.

## Evaluation
- Event-driven: listen to entities used by conditions, rooms, profiles, occupancy.
- Timer for next known change (window edge, preheat start, hold expiry, override expiry).
- Coalesce/rate-limit (≤1 eval / 5 s).
- 5-min safety tick: resend only to flaky rooms (unavailable / BT degraded).
- Apply only changed targets; `climate.turn_off` for off, else `set_temperature` + hvac `heat`.

## Overrides + boost
- Manual change detected by context (not ours) → override until next rule change for that room or N h (default 3), whichever first.
- Action `climate_conductor.boost`: rooms, temperature, duration; `cancel` option.
- Optional resync times (e.g. 23:30, 00:30): clear overrides, reapply. Replaces Timed Off trigger.

## Modes
`select` mode: Off (no writes, leave climates) / Watch (decide + report, no writes) / Active.

## Entities
- System: `select` mode, `select` heat source, `datetime` away until, `number` preheat cap, `binary_sensor` occupied, `sensor` active rules.
- Room: `sensor` desired temp (attrs: rule, reason = window|preheat|hold|away|floor|override|boost|frost, next change, learned rate); `binary_sensor` overridden.
- Rule: `switch` enabled.

## Failures
- Invalid condition / missing entity → Repairs issue; failing rule skipped, rest apply.
- Unload/crash → climates keep last values.

## Migration (your setup)
1. Install, point at existing rule scripts + matrix, mode Watch.
2. ~1 week: compare vs blueprint engine (per-room diff).
3. Active; disable `automation.climate_engine`, remove Timed Off trigger, drop `input_select.heating_system` + HP rule scripts (now floors/heat source).
4. Convert scripts → rule subentries.

## Stack
Mirror ha-matrix-helper: Python, pytest-homeassistant-custom-component (WSL venv), ruff, same CI shape, HACS custom repo.

## Later
Per-room occupancy; dynamic min-open via valve position (Zigbee TRVs: Sonoff TRVZB / Danfoss Ally / Bosch BTH-RA); custom card; Marketplace listing.
