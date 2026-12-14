# Climate Conductor

Home Assistant integration that heats each room from layered, priority rules over your existing thermostats (Better Thermostat, Versatile Thermostat, plain TRVs). It only sets targets and HVAC modes; your thermostats keep regulating.

Status: v0.1, parity with the [`climate_engine` blueprint](https://github.com/danielmsorensen/ha-blueprints#climate-rules). Design: [docs/spec.md](docs/spec.md).

## How it works

- **Profiles**: a [Matrix Helper](https://github.com/danielmsorensen/ha-matrix-helper) matrix. Rows = profiles, columns = area IDs. Empty cell = no opinion, `0` = off.
- **Rules**: scripts with a label, made from the `climate_rule` script blueprint (profile, priority, time window, conditions, preheat, occupancy mode).
- **Layering**: per room, the highest-priority active rule with a value wins. Rooms no rule sets are turned off.
- **Occupancy**: `required` (only when occupied), `hold` (keeps going for the unoccupied hold after its start), `always`.
- **Preheat**: starts a rule early by `(target − current) / rate × margin`, capped. Rate = Better Thermostat's learned `heating_power`, else the fallback rate.
- **Away until**: while nobody is home before this time, rules are suppressed and rooms preheat to be ready by it.

## Install

HACS → Custom repositories → this repo, category Integration. Restart Home Assistant.

## Set up

1. Settings → Devices & services → Add integration → **Climate Conductor**: name, matrix, rule label, occupancy conditions, entities to watch.
2. On the new entry, **Add room** for each area (its ID must be a matrix column). Better Thermostat climates in the area are suggested.

## Modes (`select.<name>_mode`)

| Mode | Evaluates | Writes to thermostats |
|---|---|---|
| Off | no | no (thermostats left as they are) |
| Watch (default) | yes | no |
| Active | yes | yes, only changes; resends all on start, when switched to Active, or after a thermostat was unavailable |

## Entities

- System: mode, away until, preheat cap, occupied, active rules (attrs `rules`, `errors`).
- Per room: desired temperature (`off` or °C; attrs `rule`, `reason`, `next_change`, `rate`).

Errors (missing matrix row, broken rule script, room not in the matrix) also show as a persistent notification.

## Development

Tests need POSIX (WSL on Windows): `python -m pytest -q`, `ruff check .`, `ruff format --check .`.
