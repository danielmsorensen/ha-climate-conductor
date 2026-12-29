# Climate Conductor

Home Assistant integration that heats each room from layered, priority rules over your existing thermostats (Better Thermostat, Versatile Thermostat, plain TRVs). It only sets targets and HVAC modes; your thermostats keep regulating.

Status: v0.1, parity with the [`climate_engine` blueprint](https://github.com/danielmsorensen/ha-blueprints#climate-rules). Design: [docs/spec.md](docs/spec.md).

## How it works

- **Profiles**: a [Matrix Helper](https://github.com/danielmsorensen/ha-matrix-helper) matrix. Rows = profiles, columns = area IDs. Empty cell = no opinion, `0` = off.
- **Rules**: scripts with a label, made from the `climate_rule` script blueprint (profile, priority, time window, conditions, preheat, occupancy mode).
- **Layering**: per room, the highest-priority active rule with a value wins. Rooms no rule sets are turned off.
- **Occupancy**: `required` (only when occupied), `hold` (keeps going for the unoccupied hold after its start), `always`.
- **Preheat**: starts a rule early by `(target − current) / rate × margin`, capped. Rate = Better Thermostat's learned `heating_power`, else the fallback rate.
- **Away**: switch on + Away until (or an event in the Away calendar). With nobody home, all rules (incl. `always`) are suppressed; rooms only preheat to be ready by the return time. No time limit. The switch turns off at Away until or when someone gets home. Away until edits apply 20 s after the last change.
- **Return hold**: after Away until (or the event end) with nobody home yet, rules act as occupied for this long (default 60 min), then normal.
- **Preheat latch**: once a room starts preheating it keeps going until the target time.
- **Day types**: `select.<name>_today` / `_tomorrow` (Workday, WFH, Weekend, Holiday; configurable). A Day calendar event titled with a type wins (shortest event first), else weekday defaults (WFH Tue/Fri, Weekend Sat/Sun). A pick by hand sticks for that day; a picked tomorrow becomes today at midnight. Optional: someone still home at the check time on a workday → WFH. Rule conditions can read the selects.

## Install

HACS → Custom repositories → this repo, category Integration. Restart Home Assistant.

## Set up

1. Settings → Devices & services → Add integration → **Climate Conductor**: name, matrix, rule label, occupancy conditions, entities to watch.
2. On the new entry, **Add room** for each area (its ID must be a matrix column). Better Thermostat climates in the area are suggested.
3. Optional: Configure → second page **Day types** (types, weekday defaults, day calendar, still-home check).

## Actions

- `climate_conductor.set_day_type`: `type`, `first_day` (default today), `last_day` (optional), `config_entry_id` (only with several systems). Adds an all-day event to the day calendar, else keeps the days as picks. Today/tomorrow update at once.

## Modes (`select.<name>_mode`)

| Mode | Evaluates | Writes to thermostats |
|---|---|---|
| Off | no | no (thermostats left as they are) |
| Watch (default) | yes | no |
| Active | yes | yes, only changes; resends all on start or when switched to Active; resends a room when its thermostat comes back or reverts a write within 30 s (not by a user) |

## Entities

- System: mode, today, tomorrow, away (attrs `away`, `return_hold_until`), away until, preheat cap, occupied, active rules (attrs `rules`, `errors`).
- Per room: desired temperature (`off` or °C; attrs `rule`, `reason`, `next_change`, `rate`).

Errors (missing matrix row, broken rule script, room not in the matrix) also show as a persistent notification. Optional (Notify when heating an empty house): a notification listing rooms heated while nobody is home, and why.

## Development

Tests need POSIX (WSL on Windows): `python -m pytest -q`, `ruff check .`, `ruff format --check .`.
