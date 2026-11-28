# Kalorien for Home Assistant

A personal calorie tracker whose data lives in Home Assistant. Every input path
(Claude through the HA MCP server, the HA voice agent, Siri Shortcuts, photo
uploads) calls the same services. The tone follows Noom: no punitive language,
food colours green / yellow / orange by calorie density. The daily budget adapts
to your own intake and weight trend instead of external norms.

## Installation

Install through HACS as a custom repository (`marionebl/ha-kalorien`, type
Integration), restart Home Assistant, then add **Kalorien** under
Settings > Devices & services. Only one instance is allowed.

## Settings

| Field | Default | Meaning |
| --- | --- | --- |
| `ai_task_entity` | `ai_task.home_claude_ai_task` | AI task entity used for estimates |
| `weight_entity` | `sensor.marios_iphone_2_weight` | Weight sensor in kg |
| `preperoni_url` | `https://preperoni-gamma.vercel.app` | Preperoni base URL |
| `preperoni_token` | empty | Admin token. Without it recipes are skipped |
| `start_tdee` | 2500 kcal | Energy use until enough data exists |
| `goal_kg_per_week` | -0.25 | Weekly weight goal, -1.0 to 0.5 |

The options flow edits the same fields.

## A day

A day runs from 04:00 to 04:00 local time, so a late snack counts for the
evening before.

## Services

- `kalorien.log`: `food`, optional `amount` (1), `unit` (portion), `kcal`
  (total for the entry), `color`, `when`, `source` (manual), `note`. Without
  `kcal` the food name is matched against Preperoni recipe titles (similarity
  at least 0.6); a matched recipe gets a one-time kcal-per-serving estimate that
  is cached, then the AI task estimates the amount eaten. Otherwise the AI task
  estimates kcal and colour. Your own earlier entries go along as calibration.
  Returns `{entry, today, speech}`.
- `kalorien.log_photo`: `before` (media-source id or path under a media
  directory), optional `after`, `note`, `source` (photo). The AI task identifies
  the food, estimates the full plate and the fraction eaten. Without an `after`
  photo everything counts as eaten. Returns `{entry, today, speech}`.
- `kalorien.update_entry`, `kalorien.delete_entry`: change or remove an entry
  by `entry_id`. Both return today's status.
- `kalorien.status` (response only): optional `date`. Returns `date`, `budget`,
  `eaten`, `remaining`, `colors`, `entries`, `tdee`, `tdee_source`,
  `trend_weight`, `suggestions`, `speech`.
- `kalorien.list_entries` (response only): `start`, `end` (days, inclusive,
  default today).
- `kalorien.refresh_recipes`: reload the Preperoni list now (otherwise at most
  once per hour).

## Photo upload for Shortcuts

`POST /api/kalorien/photo` with a long-lived access token as Bearer token and
multipart fields `before` (JPEG or PNG, required), `after` (optional), `note`
(optional). Files up to 15 MB each are saved to
`<local media dir>/kalorien/<YYYY-MM-DD>/` and logged with source `shortcut`.
The response is `{entry, today, speech}`. Other content types give 400, larger
files 413.

## Sensors

Device "Kalorien": `eaten_today`, `budget`, `remaining`, `green_today`,
`yellow_today`, `orange_today`, `tdee` (attributes `source`, `days_used`),
`trend_weight`, `intake_7d_avg`, `last_entry`. They update after each change, at
04:00:05 and every 30 minutes.

## How the budget adapts

- A day is complete when it holds at least 1000 kcal. Today never counts.
- The trend weight is an exponential moving average (alpha 0.1 per day) over the
  last 35 days of the weight entity, carrying the last reading over days
  without one.
- With at least 14 complete days in the last 28 and weight readings spanning at
  least 14 days: `tdee = mean intake - trend change * 7700 / days`. It is
  blended once per day as `0.7 * new + 0.3 * previous`. Otherwise `start_tdee`
  applies.
- `budget = tdee + goal_kg_per_week * 7700 / 7`, with a deficit of at most
  750 kcal per day and never below 1500 kcal.

## Development

```
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest
```
