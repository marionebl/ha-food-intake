# Food Intake for Home Assistant

A personal calorie tracker whose data lives in Home Assistant. Every input path
(Claude through the HA MCP server, the HA voice agent, Siri Shortcuts, photo
uploads) calls the same services. The tone follows Noom: no punitive language,
food colours green / yellow / orange by calorie density. The daily budget adapts
to your own intake and weight trend instead of external norms. Half of today's
active energy is added on top (Noom logic).

## Installation

Install through HACS as a custom repository (`marionebl/ha-food-intake`, type
Integration), restart Home Assistant, then add **Food Intake** under
Settings > Devices & services. Only one instance is allowed.

Photos are kept in the `food_intake` folder of the Home Assistant config folder, so the
backup includes them. Photos from older versions are copied there from `/media` once.

## Settings

| Field | Default | Meaning |
| --- | --- | --- |
| `ai_task_entity` | `ai_task.home_claude_ai_task` | AI task entity used for estimates |
| `weight_entity` | `sensor.marios_iphone_2_weight` | Weight sensor in kg |
| `active_energy_entity` | `sensor.marios_iphone_2_active_energy` | Apple Health daily cumulative active kcal |
| `start_budget` | 1900 kcal | Base budget without activity, used until adaptive data exists |
| `goal_kg_per_week` | -0.5 | Weekly weight goal, -1.0 to 0.5 |
| `target_weight` | 70 kg | Target weight, 40 to 150 kg, step 0.5 |
| `range_below` | 250 kcal | Target range below the day's budget, 0 to 800, step 50 |
| `range_above` | 100 kcal | Target range above the day's budget, 0 to 500, step 50 |
| `eating_out_per_week` | 1 | Takeout, delivery or restaurant meals per Monday-to-Sunday tracker week (0 to 7) |
| `preperoni_url` | `https://preperoni-gamma.vercel.app` | Web address of the Preperoni app for recipe links; empty turns the links off |
| `fast_weekdays` | none | Weekdays that are fasting days (a whole tracker day, 04:00 to 04:00) |
| `fast_start` | empty | Fasting days apply on or after this date; empty means no lower bound |

The options flow edits the same fields.

## A day

A day runs from 04:00 to 04:00 local time, so a late snack counts for the
evening before.

## Services

- `food_intake.log`: `food` (optional when `code` is given), optional `code`, optional `amount` (1), `unit` (portion), `kcal`
  (total for the entry), `water_ml`, `color`, `when`, `source` (manual), `note`. Without
  `kcal` the food name is matched against recipes from the `preperoni`
  integration (see below); a matched recipe gets a one-time kcal-per-serving estimate that
  is cached, then the AI task estimates the amount eaten. Otherwise the AI task
  estimates kcal and colour. Your own earlier entries go along as calibration.
  Returns `{entry, today, speech, nudge}`. The speech adds one encouraging line for a
  green entry. For an orange entry it adds a lighter swap: a green (else yellow)
  food you usually eat at that time of day, else the AI's `lighter_swap` when the
  AI estimated the entry. Explicit kcal and colour make no extra AI call.
  Water: every entry has `water_ml` (default 0). The AI estimate also returns the
  drinkable fluid (plain water 250 ml per glass). Plain water (`water`, `Wasser`, ...)
  with unit `ml` or `l` is decided without the AI: kcal 0, green, `water_ml` = the
  amount. A given `water_ml` wins. With a `code`, `water_ml` is the ml amount of an
  Open Food Facts beverage (`en:beverages`) when the amount resolves to ml. Entries
  logged with explicit kcal and colour have no water unless `water_ml` is given. The
  speech adds "X litres of water today.". A drink (water and at most 20 kcal) gets only
  "Logged: black coffee, 200 millilitres. 0.7 litres of water today, about 1.3 litres to go."
  (or "... You reached your water goal."), with no kcal, range, colour, swap or nudge line.
  The goal is the option `water_goal_ml` (default 2000, 500 to 5000; EFSA gives 2.5 l
  total water for men, about 80 % from drinks); `status` has `water_goal_ml` and
  `water_left_ml`. `update_entry` accepts `water_ml` and `recipe_id` (empty clears; only the link changes, so kcal, colour and `health_synced` stay and no AI runs; the id is not checked; only a food change through `confirm_pending` corrections clears the recipe, `update_entry` never does).
  Drink reminder: a log of an entry without water adds a last line (also in the
  result as `nudge`, else null) when no drink with `water_ml` > 0 was logged earlier
  in the same tracker day within the last 3 hours ("Your last drink was at HH:MM. ..."
  or "Nothing to drink logged today yet. ..."). Entries logged with a `when` more than
  1 hour in the past get none. Applies to `log`, `log_photo` and the photo endpoint.
  Activity hint: after a log that is not a drink and not backfilled (more than 1 hour
  in the past), when today is over the range by 1 to 600 kilocalories, or between 11:00
  and 15:00 the usual remaining intake (median of what was eaten after this clock time
  on the last 28 complete days, at least 5) would take the day over it, the speech
  adds the minutes of a brisk walk (MET 4.3) and a bike ride (MET 6.8) that balance it.
  Half of the active energy counts, so 2 x the excess is needed; minutes use the
  trend weight (else the latest weight, else 80 kg) and round up to 5. After 21:00 it
  says "tomorrow morning". The result and `status` carry `activity_hint`
  `{kind, excess, active_kcal_needed, walk_minutes, bike_minutes}` or null. No hint
  on fast days.
- `food_intake.log_photo`: `before` (media-source id or path under a media
  directory), optional `after`, `note`, `source` (photo). The AI task identifies
  the food, estimates the full plate and the fraction eaten. Without an `after`
  photo the AI estimates the eaten part only if the photo clearly shows leftovers. By default the meal is only
  proposed: nothing is logged, the response is `{pending, speech}` with a question
  ("This looks like ..., about N kilocalories. Shall I log it?"). `confirm: true` logs
  at once and returns `{entry, today, speech, nudge}`.
- `food_intake.confirm_pending`: optional `pending_id` (default the newest proposal),
  `discard`, and corrections `food`, `amount`, `unit`, `kcal`, `water_ml`, `color`.
  Logs with the time of the photo and returns what `log` returns; `discard` returns
  `{speech: "Okay, not logged."}`. A new `amount` scales kcal and water in proportion
  (explicit `kcal`/`water_ml` win) only when the unit stays the same (case-insensitive).
  A new unit `ml` or `l` on a drink makes `water_ml` that volume and scales kcal with it; any
  other unit change, or a new `food` without `kcal`, is estimated again from the text. One
  entry may hold at most 5000 ml of water on every log path (error otherwise). No proposal: error "Nothing to confirm". Proposals are stored (they
  survive a restart), expire after 2 hours and at most the 5 newest are kept. `status`
  lists them as `pending`.
- `food_intake.update_entry`, `food_intake.delete_entry`: change or remove an entry
  by `entry_id`. Both return today's status.
- `food_intake.status` (response only): optional `date`. Returns `date`, `budget`,
  `base_budget`, `activity_bonus`, `active_energy`, `target_weight`, `to_target`,
  `target_date`, `effective_goal`, `target_reached`, `day_logged`, `eaten`, `water_ml`, `remaining`,
  `range_low`, `range_high`, `range_position` (below, in, above, fasting, sick), `range_deviation`, `fast_day`, `sick_day`, `to_range_low`, `to_range_high`, `colors`, `entries`, `tdee`, `tdee_source`,
  `trend_weight`, `suggestions`, `speech`.
- `food_intake.list_entries` (response only): `start`, `end` (days, inclusive,
  default today). Returns `entries` and `days`, a map of each date in the range to
  `{"logged": bool, "kcal": int, "water_ml": int, "fast": bool, "sick": bool}`.
- `food_intake.set_day_logged`: `logged` (required) and optional `date` (default the
  current tracker day). `logged: false` marks a day as not fully logged, for example
  today: it never counts as a complete day when the adaptive budget is learned.
  `true` includes it again. Returns `{date, logged}`. Logging on such a day still
  works and the speech does not change. The adaptive value is computed once per
  tracker day, so a change for a past day shows from the next tracker day on.
- `food_intake.set_day_sick`: `sick` (required) and optional `date` (default the current
  tracker day). `sick: true` marks a sick day (see Sick days), `false` removes the mark.
  Returns `{date, sick}`. A change for a past day updates its stored row.
- `food_intake.set_container`: `container` (glass, cup, mug, bottle, bowl, plate) and one
  of `ml` (drinks and bowls), `factor` (plate and bowl portion compared to a standard
  portion, 0.3 to 2) or `reset: true`. A set size wins over the learned one. Without it,
  sizes are learned: a glass corrected from 250 to 350 ml is 350 ml from then on (median
  of the newest 20 values, at least one correction or three logged entries), and a plate
  factor is the median of kcal corrections (at least three; only foods that kept their unit with kcal above 0 and a changed kcal or amount count, never drinks with water or corrections to ml or l; a drink once stored on a plate counts as a glass). `reset: learned` drops the learned samples of a container and keeps a set size. Known sizes go to the
  estimates, set the water of a drink in that container, show in `status` as
  `containers` and in the context text. Script line for the voice agent: "Set container:
  my glasses hold 300 ml" calls `food_intake.set_container` with `container: glass`,
  `ml: 300`.
- Vessels: the photo AI recognises Mario's own plates, glasses, cups and bowls. Each
  gets a registry record (type, short description, sightings, newest three photos) and
  learns what it holds (`volume_ml`), the typical food weight on it (`content_g`) and a
  portion factor, with the same rules as the container sizes but per vessel. A vessel
  value wins over the container type, which wins over the default. Photos are only
  linked to a new vessel when the AI is at least medium sure. `food_intake.set_vessel`
  (`vessel_id` and any of `name`, `volume_ml`, `content_g`, `empty_g`, `portion_factor`,
  or `reset` with field names), `food_intake.merge_vessels` (`source`, `target`) and
  `food_intake.list_vessels` (response only, with learned values and sample counts).
  Entries and proposals carry `vessel_id`; `log` accepts it too. Reference thumbnails in
  the photo call are not sent: the AI task attachments are media files, so thumbnails
  would need extra files, and the text descriptions are enough.
- Named vessels: `food_intake.add_vessel` (`name`, `type` glass by default, `volume_ml`, optional `photo`)
  defines a vessel by its everyday name ("big glass") without a photo; a second vessel with the same name
  (case ignored) is refused. `log` takes `vessel` (name or id): the vessel's size sets the water and its type is
  the unit when none is given. `update_entry` takes `vessel` too. `set_vessel` accepts a name in `vessel_id`.
  When `update_entry` changes the `amount` or the `vessel` of an entry with water in a container of known size,
  the water is recomputed unless `water_ml` is given. Every named vessel (up to 8) is in the context text and
  comes first in the photo prompt, so photo recognition can pick it.
- Kitchen-scale photos: the photo AI also reports one packed text field `scale`: empty
  when no scale is visible, `empty|grams` for an empty dish, or
  `food|grams|kcal per 100 g|dish grams` (dish 0 for food straight on the scale, `?` when
  unknown, `|unsure` at the end when the display is hard to read). An unreadable field
  means the normal estimate is used. The dish is reported in the single text field
  `vessel` (empty, a known id, or `new|type|description`). The API rejects structured
  output that is too complex, so the photo schema has 12 fields (2 optional) and a test
  keeps every schema at most 12 fields and 8 optional (photo: 4).
  An empty dish on the scale creates a proposal of kind `vessel_weight`; "yes" stores its
  `empty_g` on the vessel, a correction (`amount`, with `unit` g or kg) stores that
  instead, and nothing is saved without it, even with `confirm: true`. Food on the
  scale gives grams (reading minus the vessel's empty weight, or minus the AI's estimate
  of the dish, which the speech says: "assuming the plate weighs about 500 grams") and
  kcal from the AI's kcal per 100 g. Those grams feed the vessel's content weight.
  Proposals show their `kind` (food or vessel_weight) in `status` and the context text.
- Food identity: every entry has a `food_key`, the canonical English singular lowercase
  base food ("Diced apple" is `apple`); `food` stays as shown. The estimate returns the
  key in the same AI call and it is matched to a catalog (key, alias, normalised string,
  else a new key). Manual entries get a key from a plain normaliser. `food_intake.merge_foods`
  (`source_key`, `target_key`) rewrites the key on all entries and moves the aliases;
  `food_intake.rename_food` (`key`, `new_key`) renames a key and keeps the old one as an
  alias. The frequent foods group by key. At startup, entries without a key get one from
  the normaliser only.
- Meals: every entry has a `meal_id` (the id of the meal's first entry). An entry less than
  45 minutes after the previous one of the same tracker day joins its meal. Water-only
  drinks have `meal_id: null` and neither start nor join a meal. Meals are recomputed when
  an entry is added, edited or deleted.
- `food_intake.query` (response only): `start`, `end` (default the last 30 tracker days),
  `food_key` (one or a list), `color`, `source`, `meal_with` (a food key that must be in
  the same meal; the entries of those meals are kept), `group_by` (one or two of food,
  meal, day, weekday, hour, color, source, container, vessel; default food), `metrics`
  (count, kcal, water_ml, amount, days, meals), `sort` (a column, largest first, or
  `group`), `limit` (default 20). Returns `rows` with the group fields, `count`,
  `kcal_total`, `kcal_avg`, `water_ml_total`, `amount_avg`, `days`, `first`, `last` (the
  columns follow `metrics`), `rows_total` and `totals` over all matches. Water-only drinks
  have no meal but count by food.
- `food_intake.food_report` (response only): `food_key`, `start`, `end`. Returns `count`,
  `days`, `meals`, total and average kcal and amount, `by_hour` (24 counts), `by_weekday`,
  the last 10 entries and `companions`: the top 10 foods in the same meals with the number
  of meals and their share of this food's meals.
- `food_intake.list_corrections` (response only) returns the kept corrections, newest first, with
  an `index`; `food_intake.forget_correction` removes one by `index` or `ts`, so a wrong
  sample stops teaching sizes and factors.
- Frequent foods in the context texts are named by their food key (first letter capitalised)
  and show a usual amount only when all entries share one unit. In `query` and `food_report`
  `amount_avg` and `amount_total` are `{unit: value}` when the units differ.
- Food directly on a kitchen scale (`empty_dish_g` 0) gives grams equal to the reading, without
  tare. A hard-to-read display is still used and the speech asks Mario to check it. Every AI call
  logs, at DEBUG level on `custom_components.food_intake.ai`, its duration in ms, prompt size,
  attachment and field counts, and the raw structured result on one line.
- When a confirmation changes the food key ("egg whites" instead of eggs) the record is a
  `clarification`, not a `correction`: it never teaches container sizes, portion factors or vessel
  values and is not in the estimator's corrections block. A same-food change ("only half") stays a
  correction. `list_corrections` shows the `kind`; `forget_correction` removes either.
- Evening snack idea: from 19:00 to 22:59 (not on fast days) when he is at least 300 kcal below
  the low end of the range, the `status` speech (and the response's `snack_idea`) and the log
  replies (not for drinks, and only while the gap is still 300 or more) add one idea made from
  the open items of `todo.vorrat` that are not past their due date (one AI call, kept for 60
  minutes or until an entry changes; the AI call has a 20 second timeout, after which the status and log replies go without the idea, and the structured output is only three fields: `items` separated by semicolons, `total_kcal`, `total_protein_g`; `snack_idea.items` is a list of `{name}` with the amount in the text). `food_intake.suggest_snack` (response only) asks for it at
  any time while below the range. Outside the window nothing calls the AI. The context text has
  "Snack idea: ..." while one is cached.

## Recipes from the preperoni integration

Recipes come from the separate `preperoni` Home Assistant integration. Without
its `preperoni.search` service, recipe matching is skipped silently (one debug
log line) and the AI task estimates plain foods.

1. Today's meal first: `sensor.preperoni_today` (title from attribute `title`,
   else `name`, else the state; `id` or `recipe_id`, `servings` and `ingredients`
   from its attributes). It is used when the food text matches its title
   (similarity at least 0.6) or is one of "today's meal", "dinner", "lunch",
   "abendessen", "mittagessen".
2. Otherwise `preperoni.search` with `{"query": food}`. Accepted responses hold a
   list under `recipes` or `results`; items have `id` and `title` (or `name`). The
   title closest to the food (similarity at least 0.6) wins.
3. Ingredients and servings come from `preperoni.get_recipe` with `{"recipe_id": id}`
   (retried with `{"id": id}` if that field is rejected), under `recipe` or at the
   top level. Ingredients may be strings or dicts. Details are only requested
   when the recipe has no cached kcal estimate; the estimate per recipe id is
   cached.
4. A response in an unknown shape is ignored with a warning naming its keys, and
   the AI task estimates plainly.

The photo prompt lists today's meal and the titles of your 30 most recent
recipes; no search is done for that. The recipe named by the AI is resolved
with one search.

## Photo upload for Shortcuts

`POST /api/food_intake/photo` with a long-lived access token as Bearer token and
multipart fields `photo` (JPEG, PNG or HEIC, required), `note`, `confirm`
(optional, `true` logs at once, default is a proposal) and `auto` (optional, `true`,
`1` or `yes`). Files up to 15 MB are saved to
`<local media dir>/food_intake/<YYYY-MM-DD>/<uuid>.jpg` as JPEG (EXIF orientation applied,
longest edge at most 1280 px, quality 80, no metadata; a JPEG that is already small and
has no EXIF is stored unchanged; an unreadable file such as HEIC is stored as it is
with a warning) with source `shortcut`, or the optional multipart field `source` (voice, claude, photo, manual, shortcut or dashboard; anything else gives 400; the dashboard log card sends `dashboard`). The AI identifies the food and estimates what
is on the plate; if the photo clearly shows leftovers it estimates the eaten part.
The response is `{pending, speech, status}`, or `{entry, today, speech, nudge, status}` with `confirm`.
`status` is `logged`, `confirm` (ask "shall I log it?") or `ask` (ask what the food is).
With `auto`, a result with high confidence is logged at once (`logged`); one with low
confidence is stored as a proposal and gives `ask`; all others give `confirm`, as does a
high result with a scale display that was hard to read. An empty dish on a scale always
gives `confirm`, and `confirm` itself keeps its meaning. Other content types, or a request
without `photo` (for example one that sends `before`), give 400; larger files 413.

## Health outbox

Mac and HomePod Shortcuts cannot write to Apple Health, so Home Assistant keeps every value that must go
there and the iPhone Shortcut writes them on its next run. Each food entry has `health_synced` (new
entries start `false`). Entries stored before this feature count as synced (a missing key means `true`),
so old data is never sent. An entry with 0 kcal and 0 water is synced at once.

- `food_intake.health_pending` (response only): optional `limit` (default 100). Returns `{"items": [...]}`,
  oldest first, only unsynced values of the last 30 tracker days. An item is `{id, kind, value, unit, when}`
  with `kind` `dietary_energy` (`kcal`), `water` (`mL`) or `weight` (`kg`) and `when` as ISO 8601 local time
  with offset. One entry gives up to two items: `<entry_id>:energy` when kcal is above 0 and
  `<entry_id>:water` when `water_ml` is above 0. A weight item is `weight:<weight_id>`.
- `food_intake.health_mark_synced`: `ids` (required), item ids from `health_pending`. An entry counts as
  synced only when all its items are marked (energy and water). An id that names no existing item is
  ignored. Returns `{"marked": n}`, the number of ids that named an item.
- The Shortcut flow: call `health_pending`, write each item to Health with its `when`, then call
  `health_mark_synced` with the ids it wrote.
- A deleted entry never appears. An entry edited after it was synced is not sent again, because a Shortcut
  cannot change or delete a Health sample. An edit before the sync changes the value that is sent.

## Weight

`food_intake.log_weight`: `kg` (required, 20 to 300, one decimal), optional `when` (default now) and
`source` (as for `log`, default `manual`). It stores `{id, ts, kg, source, health_synced}` and returns
`{"weight": record, "speech": "Logged 85.4 kilograms."}`. When a trend weight exists the speech adds
"Your trend weight is 80.0 kilograms.". The trend weight is still computed from the Health weight sensor
only; a logged weight reaches it after the Health sync.

## Photo to text

`POST /api/food_intake/photo_text` with a bearer token and multipart fields `photo` (same types, size limit
and storage as the photo upload), `topic` (`shopping`, `inventory` or `weight`; required, else 400) and
optional `note`. One AI call reads the photo and the response is `{"topic", "text", "confidence"}`
(`low`, `medium` or `high`; an unusable confidence becomes `low`). Nothing is logged; only the photo file is
saved.

- `shopping`: the products that belong on a German shopping list, German names separated by commas, no
  quantities unless they are visible on the pack.
- `inventory`: the food items as `name: quantity` with g, kg, ml, l or Stück and a German decimal comma, for
  example `Eier: 6 Stück, Milch: 1,5 l`.
- `weight`: the number on a bathroom scale display in kilograms, or `not readable`.

## Packaged foods (Open Food Facts)

`food_intake.search_food` (`query`, `limit` 6, at most 10) searches Open Food
Facts by text and returns `{"candidates": [{code, name, brand, quantity,
serving_g, kcal_100g}]}`. The query is searched with `countries:"en:germany"`
first and once more without it if that finds nothing. `kcal_100g` is null when the
search index has no energy values. On a timeout or HTTP error the answer is
`{"candidates": [], "error": "..."}`; the service never raises. Results are cached
in memory for an hour per query.

The agent flow: call `search_food`, pick the best candidate (the name, brand and
pack size should match what he said), then call `food_intake.log` with its `code`,
`amount` and `unit`. The product (API v2, 10 s timeout, User-Agent
`ha-food-intake/<version> (https://github.com/marionebl/ha-food-intake)`) is cached
in the store without expiry. kcal come from `energy-kcal_100g` (or `energy_100g` in
kJ divided by 4.184):

- `unit` g or ml: `amount` x kcal per 100 / 100.
- `unit` portion, serving or piece: `amount` x the serving size in grams; when the
  product has none, the AI task estimates the grams of one portion (cached).
- `unit` pack: `amount` x the pack size.
- `food` defaults to "{brand} {product name}". Given `food`, `kcal` and `color`
  win over the product.
- The colour comes from the energy density per 100 g: under 100 green, 100 to 240
  yellow, over 240 orange. For liquids (unit ml, or a pack size in ml or l): under
  40 green, 40 to 100 yellow, over 100 orange. Confidence is high; the entry gets
  `source_db: openfoodfacts` and the code as `barcode`, and the speech says
  "Logged: Alpro Soya, 250 millilitres, 98 kilocalories (Open Food Facts)."

If the product is unknown, has no energy values, the unit does not fit or the
request fails, the log never fails: the AI estimate is used and the entry note says
why (for example "Open Food Facts: not found"). Without any food name, that case
returns an error asking for one. The old field name `barcode` still works as an
alias of `code`.

## Target range

Instead of one number, a day has a range: low = base budget + half the activity bonus - `range_below`, high =
budget + `range_above` (budget = base + bonus), so activity moves the low end at half the speed of the high end. The low end never goes below 1500 kcal, and never above the
budget. `budget` and `remaining` (budget - eaten) stay as they are. The range feeds
`range_position`, the sensors and the activity hint; the speech does not mention it.
Speech says what is left: "1,170 kilocalories left today." or "You're 150 kilocalories
over today." The status speech is that sentence plus at most one more: the activity
hint, else the first food suggestion. The log speech is "Logged: <food>, <kcal>
kilocalories." plus the left sentence, the colour line (green line, orange swap or
hint), the activity hint and the drink nudge. Suggestions fit under the top of the
range. A past day uses its own range.

## Context for the AI and the voice agent

- Corrections: when `confirm_pending` logs something different from the proposal, a
  record `{ts, proposed, confirmed}` (food, amount, unit, kcal) is stored; the newest
  50 are kept.
- Estimator block: photo analysis and text estimates (`log` without kcal) get an
  "About Mario's eating" block of at most 1500 characters: up to 15 foods eaten at least
  twice in the last 30 days with the median amount and kcal per entry, and the newest 10
  corrections ("proposed X (...), he confirmed Y (...)"). Without history it is left out.
- `sensor.food_intake_context`: the state is the number of open photo proposals. The
  attribute `text` (under 1200 characters, not recorded) says in plain English: open
  proposals with their age, today's entries, water today and left, the room left in the
  range, and the top 8 frequent foods. Render it in the agent prompt with
  `{{ state_attr('sensor.food_intake_context', 'text') }}`.

## Daily log and CSV export

At each rollover (04:00:05) a row for the day that just ended is stored (`days_log`):
`date`, `eaten`, `green`, `yellow`, `orange`, `entries_count`, `budget`,
`base_budget`, `activity_bonus`, `active_energy`, `range_low`, `range_high`,
`range_position`, `tdee` (without activity, may be null), `tdee_source`,
`trend_weight`, `weight` (last reading of the day), `logged`, `fast`, `sick`. The budget
values are those in effect that day and are never recomputed. Editing or deleting
entries, logging with a past `when` and `set_day_logged` update `eaten`, the
colours, `entries_count`, `logged` and `sick` of a stored row; the budget values stay. On
startup, days from the first entry up to yesterday that have no row are backfilled
from the entries: the budget values are null, `weight` and `trend_weight` come from
the weight history.

- `food_intake.daily_summary` (response only): `start`, `end` (default the last 30
  days). Returns `{"days": [...]}` with `final: true` for stored rows and today as a
  live row with `final: false`.
- `food_intake.export_csv`: `start`, `end` (default all finished days). Returns
  `{daily_url, entries_url, rows, entries}`: relative links signed for 24 hours (usable
  without a login, e.g. from a Shortcut: prefix your HA base URL) and the number of
  daily rows and entries. Nothing is written to disk. Today is not exported until it
  has ended.

### CSV download

`GET /api/food_intake/export/daily.csv` and `/api/food_intake/export/entries.csv`, with
optional `start`, `end` (`YYYY-MM-DD`; defaults as for `export_csv`). Needs a bearer
token or a signed link. `text/csv; charset=utf-8`, downloaded as
`daily_YYYYMMDD-YYYYMMDD.csv` / `entries_YYYYMMDD-YYYYMMDD.csv`. Daily columns are as
above (booleans true/false, empty cells for null). Entry columns: `id`, `ts` (minute),
`date`, `time`, `food`, `amount`, `unit`, `kcal`, `cum_kcal_day`, `color`, `source`,
`confidence`, `code`, `source_db`, `recipe_id`, `note`. Unknown kind: 404; bad date or
start after end: 400; integration not loaded: 503. Built on every request.

## Fasting days

A tracker day is a fasting day when its weekday is in `fast_weekdays` and it is on
or after `fast_start`. Nothing is stored. The budget and range stay as computed
(no redistribution to other days). A fasting day always counts as a complete day for
the adaptive TDEE, with its real intake (usually 0), unless it is marked not
logged. The status has `fast_day` and `range_position` is `fasting`; the status
speech is just "Today is your fasting day.". The log speech has no left sentence. `range_deviation` (sensor and status) is 0 inside the range and on
fasting days, intake minus the low end below the range (negative) and minus the high
end above it. `list_entries` marks each day with `fast`.

## Sick days

A tracker day marked as a sick day (`food_intake.set_day_sick`, or the switch "Sick today" on the
Food Intake device, `switch.food_intake_sick_today`) is not a representative day, so the tracker
stops guiding it. The switch is on while the current tracker day is sick and follows the 04:00
rollover. The flag is stored per day. The budget and range stay as computed.

- The day never counts for the adaptive TDEE, like a day marked not logged, even when it is marked logged.
- `status` has `sick_day`; `range_position` is `sick` (it wins over `fasting`), `range_deviation` is 0,
  and there are no food suggestions, no snack idea, no meal ideas and no activity hint.
- The status speech is "Today is a sick day. Eat and drink what feels right.". The log speech is
  "Logged: <food>, <kcal> kilocalories." with the water and drink reminder lines, but no left sentence, colour
  or swap line. The drink reminder stays. The context text says "Today is a sick day.".
- `list_entries`, the daily log, `daily_summary` and the daily CSV carry `sick`.

## Sensors

Device "Food Intake": `eaten_today`, `water_today` (mL, resets at 04:00), `budget`, `remaining`, `range_low`, `range_high`,
`range_position` (enum: below, in, above, fasting, sick), `range_deviation`, `green_today`,
`yellow_today`, `orange_today`, `base_budget`, `activity_bonus`, `tdee`
(energy use without activity, unknown until adaptive; attributes `source`
`adaptive|start`, `days_used`),
`trend_weight`, `to_target` (kg), `target_date`, `intake_7d_avg`, `last_entry`. They update after each change, at
04:00:05 and every 30 minutes.

## How the budget adapts

- `budget_today = base_budget + round(0.5 * active(today))`. Remaining, speech
  and suggestions use it. The factor 0.5 is fixed.
- Active energy of a day is the highest numeric state of the active energy
  entity whose `last_changed` falls on that calendar date. The Apple Health
  sensor keeps yesterday's final value after midnight until the phone syncs;
  that state still has yesterday's date, so it gives no bonus today. After a
  Home Assistant restart the same value is republished with a new `last_changed`
  of today; a first value of the day that equals the last value before it is
  skipped. The history is read without the start-of-window snapshot. Half a kcal
  of bonus rounds up (53 kcal active gives 27).
  `unavailable` and other non-numeric states are ignored. The sensor
  refreshes when the entity changes.
- A day is complete when it holds at least 1000 kcal. Today never counts.
- The trend weight is an exponential moving average (alpha 0.1 per day) over the
  last 35 days of the weight entity, carrying the last reading over days
  without one.
- With at least 14 complete days in the last 28 and weight readings spanning at
  least 14 days:
  `tdee = mean intake - trend change * 7700 / days - mean active energy` (same
  complete days, days without data count as 0). It is blended once per day as
  `0.7 * new + 0.3 * previous`.
- The effective goal is `goal_kg_per_week`, or 0 (maintenance) once the trend
  weight reaches `target_weight` (a loss goal stops at or below it, a gain goal at
  or above it). Without a trend weight the configured goal applies. The status
  text then adds that you are at your target and the budget keeps it steady.
- `to_target` is trend minus target (not below 0 for a loss goal) and
  `target_date` is today plus `ceil(to_target / |effective goal|)` weeks; it is
  unknown when the effective goal is 0 or no trend exists.
- `base_budget = tdee + effective goal * 7700 / 7`, with a deficit of at most
  750 kcal per day against `tdee` and never below 1500 kcal. Without enough
  data the base budget is `start_budget`.

## Development

```
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest
```

## Standard meals

A standard meal is a named, fixed set of foods with amounts, such as the usual breakfast. It is not a recipe and is not stored in Preperoni. `food_intake.save_meal` creates or updates one (`name`, optional `key`, `aliases`, `items` as a list of `food`, `amount`, `unit`, optional `visual_description`); `list_meals`, `rename_meal` (new display name, the old name stays as an alias, the key stays) and `delete_meal` manage them. `save_meal` on an existing meal replaces its items when `items` is given and keeps them otherwise. The HA scripts `food_meal_list`, `food_meal_save`, `food_meal_rename`, `food_meal_delete` and `food_log_meal` expose all of this to the voice agent and to MCP agents. `food_intake.log_meal` (`meal` as key, name or alias, optional `scale`, `when`, `source`) logs every item at once with one shared time, so the items form one meal, and says the total.

Values that an item does not give are estimated once at the first log and then kept on the item (kcal, protein, water, colour), so later logs need no AI call. A food that is a custom food keeps its exact label values instead. Give `kcal` on an item to skip the estimate.

The voice agent text lists up to six meals and tells the agent to log a matching meal with one call. The photo prompt lists them too: the AI writes `food_key` as `meal:<key>|<look>` when the plate shows the meal. With `auto` and high confidence the meal is logged at once, otherwise the proposal waits for `confirm_pending`. Each meal also gets a button entity (`button.food_intake_log_<name>`) that logs it with source `dashboard`.

Suggestions: `list_meals` also returns `suggestions`, sets of foods (at least two) that Mario logged as a similar meal (75 % food overlap) on at least three days of the last 30 and that no standard meal covers. Meals logged as a standard meal and eating-out meals do not count. The voice agent text lists up to two and tells the agent to offer once to save one, and to save only after a yes.

## Custom foods

A custom food has per 100 g or 100 ml values (kcal, protein, carbs, sugar, fat, saturated fat, fibre, salt), an optional serving and photos. It is taught from the dashboard, not from the Snap flow: `POST /api/food_intake/label` (multipart `label`, optional `prepared`; auth required) reads the label with one AI call and returns `{draft}` without storing anything; `food_intake.save_food` stores it (create or update by key); `list_foods`, `update_food` and `delete_food` manage the catalog. Logging a custom food by name or alias (`food_intake.log`, or a photo the AI matches) computes kcal and protein exactly: grams or millilitres from the label values, `serving`/`portion`/`pack` from the label serving, a container (glass, bowl) from its known size; when the size is unknown the AI is asked only for the gram amount. Entries carry `protein_g` when known.

Custom foods can also start from an Open Food Facts product (`food_intake.off_draft` gives the draft for a product code; the source is stored as `{type: off, code}`, label foods store `{type: label}`) or be composites: `save_food` with `components` (each `ref_type` custom or off, `ref` the food key or product code, `amount`, `unit` g, ml, piece or serving). The per-serving totals are always computed from the components, database values are cached on the composite (`refresh: true` fetches them again), an optional `total` weight or volume makes it loggable by grams or millilitres, totals are recomputed when a referenced food changes, a used component cannot be deleted, and a composite cannot contain itself. "2 protein shakes" is exact with no AI call; without a total, grams or millilitres cost one AI call for the serving count only.

The dashboard card is `www/food-intake-foods-card.js`; add it as a resource (`/local/...` or HACS) and use `type: custom:food-intake-foods-card`. It lists the foods and has dialogs for a label photo, a database product and composites.

Photos recognise a prepared custom food: the photo prompt lists up to 15 custom foods (key, name and visual description), and the AI writes `food_key` as `<key>|<short look of the dish>` when the dish is one of them. A proposal that matches a custom food with no reference photo, or a correction "that's my <name>", adds the photo to the food's `ref_photos` (three at most) when confirmed, stores the look as `visual_description` when it has none, and says "Got it, I'll recognise <name> from now on."

## Recipe nutrition

`food_intake.recipe_nutrition` (response only) gives kcal, protein, carbs and fat per serving of a Preperoni recipe, estimated by one AI call from the title, servings and the raw ingredient lines and cached with a hash of the ingredients (a changed ingredient list makes it stale; the cache is trusted while the ingredients are not at hand). This week's plan (`preperoni.doc_get` for `plans/<sensor.preperoni_week>`) is precomputed at 05:00 and whenever the week sensor changes, without discarded recipes. Logging a recipe by name or "today's meal"/"dinner" computes kcal and protein from the per-serving values with no further estimate: serving and portion units count as one serving each, plates and bowls by their learned factor; other units still ask the AI for the portion. A photo whose recipe hint matches a cached recipe does the same; an uncached one keeps the photo estimate (no extra AI call).

`sensor.food_intake_todays_meal` shows today's planned meal (the state is the recipe title, or `none`) with the attributes `recipe_id`, `image_url` (from `sensor.preperoni_today`), `kcal_per_serving`, `protein_g_per_serving` and `carbs_g_per_serving` from the nutrition cache. The sensor never asks the AI; the values appear once the plan has been precomputed.

## Protein plan

Every entry with energy gets protein, carbs and fat in grams (`protein_g`, `carbs_g`, `fat_g`). Custom foods and recipe servings give exact values. For all other entries one AI call estimates the whole batch 10 seconds after the last log or correction, so the log reply does not wait for it; failures are logged and retried at the next change or `macros` call. Water and zero-energy entries get 0. A correction of food, kcal, amount or unit clears the entry's macros and they are estimated again. `food_intake.macros` (response only; `start`, `end`, `fill` default true) estimates what is missing, then returns grams, share of macro energy in percent and the position (`below`, `within`, `above`) per day and for the range, with a speech sentence. The target ranges for a protein-rich diet are in `macros.py`: protein 30 to 40 percent, carbs 30 to 40 percent, fat 25 to 35 percent of the energy. `food_intake.status` has a `macros` block for its day. Sensors `protein_today`, `carbs_today`, `fat_today` (grams, with `share_pct`, target percent, target grams at today's budget, `position`, `entries_missing`) and `protein_share`, `carbs_share`, `fat_share` (percent) show today.

`food_intake.protein_plan` (response only, no writes) looks at this week's plan: for every recipe that is not discarded and has under 25 g protein per serving it suggests one add-on for Mario's portion (eggs, skyr, quark, chicken breast, tofu, cottage cheese, in turn, sized to reach 30 g) with its amount, kcal and protein, then drafts the shopping list: the week's total per add-on minus what `todo.vorrat` has and what `todo.shopping_list` already lists (matched by German name, case-insensitive; an item without a readable quantity counts as covering the need). The speech asks "Shall I?"; adding to a list stays with the voice agent and `script.add_to_shopping_list`.

## Meal ideas and takeout

Meal pattern: Mario eats more earlier in the day (breakfast 40 percent, lunch 35, dinner 25 of the day's range middle) and cooks one full meal a day, at lunch. So lunch ideas start from today's planned recipe and the week's other recipes, while dinner is a quick meal from the stock (bread, skyr or quark, eggs, salad, edamame): dinner gets no plan recipes and planned or week ideas for dinner are dropped; only a Friday or Saturday takeout replaces it. An idea is `planned` only when it is today's recipe, any other recipe is `week`. One meal is sized as its share of the day's middle (at least 250 kilocalories, at most what is left to the middle, band of 15 percent).

`food_intake.suggest_meal` (response only; fields `meal` lunch, dinner or auto, and `count` 1 to 3, default 2) gives ideas for Mario's own portion, never the family's recipe. Auto means lunch 11:00 to 14:59, dinner 17:00 to 21:59, otherwise a snack. One AI task gets what is left to the bottom, middle and top of the range, today's entries, today's planned meal (`sensor.preperoni_today`), this week's other planned meals that are neither discarded nor cooked (at most six, with the cached per-serving kcal, protein and carbs; nothing is estimated for this), the open items of `todo.vorrat` (not past due, 60 lines) and the frequent and custom foods. It prefers the planned meal, then the week's meals, then dishes from the stock, with concrete modifications (half the pasta, 150 g chicken breast, 2 eggs or 200 g skyr) and the Noom colour; anything to buy is marked `needs`. With no plan and no stock nothing is asked. The answer is three text fields `idea1` to `idea3`, each packed as `title|source|modifications;...|kcal|protein_g|color|needs` (source planned, week, stock or takeout), so the schema stays small. The response has `meal`, `meal_ideas` (a list of `{meal, title, source, modifications, kcal, protein_g, color, needs}`) and a `speech` of at most two ideas, one sentence each.

During the lunch or dinner window, when no food of that window is logged yet, the `status` speech adds the first idea and the response has `meal_ideas`. The evening snack keeps priority: when it has an idea, no meal idea is added. Outside the windows, on fast days, for past days and in sensors nothing calls the AI. Ideas are cached per day and meal for 30 minutes or until an entry changes, the call times out after 20 seconds and the status never waits longer. The context text has "Meal ideas: ..." while they are cached, and `sensor.food_intake_todays_meal` gets `my_portion` and `my_portion_kcal` from the cached lunch idea that is made from the planned meal.

Takeout: entries have `eating_out`. The `log` field `eating_out` sets it; without it the text estimate decides (restaurant, delivery or takeout food), and a photo marks it by ending the food key with `|out`. The week runs Monday 04:00 to Monday 04:00; the entries of one meal count once. `status` has `eating_out_used` and `eating_out_left` (the option `eating_out_per_week`). With one left, a Friday or Saturday dinner suggestion includes one takeout idea with a lighter way to order, and otherwise takeout is only a fallback when neither plan nor stock fits; with none left it is never suggested (an idea of that source is dropped). The log reply of the entry that uses the last one adds "That was your takeout for this week." and nothing else.

## Recognition priors

When a food is recognised, the recipes of this week's plan (not discarded), the recipes marked cooked in this week's or last week's plan (`plans/<previous ISO week>`, skipped when missing) and the stock are priors. A text log tries today's meal, then these recipes (the usual similarity, or every word of the text found in the title), and only then the global `preperoni.search`. The photo prompt lists today's meal, the plan and the cooked recipes under "planned this week or cooked recently: more likely", before the recently eaten ones (those keep their cap of 30), and the photo and text estimate prompts get the open `todo.vorrat` items (past due skipped, 60 lines) as "Items at home (more likely; use the product name when it fits)". The plan documents and the stock are read at most every 10 minutes. An English food text does not match a German recipe title; only the title words do.

## Recipe links

Every recipe id has a `recipe_url` next to it: `<preperoni_url>/recipes/<id>`. The Preperoni server redirects that route to the recipe's mode, and on iOS the same link opens the Preperoni app as a Universal Link. `recipe_url` is in the entries of `log`, `status`, `list_entries` and in pending photo proposals (null without a recipe), in the planned and week `meal_ideas` that have a recipe (`recipe_id` too), and `sensor.food_intake_todays_meal` has it as the attribute `url`. The link is derived from the option when a response is built and never stored. The context text and all speech stay free of links. The card shows a small "Recipe" link on entries that have one.

## Entries that are in Apple Health

The Health Shortcut can only add samples, so an entry that is already in Health (`health_synced`, or some of its items marked) is locked: `update_entry` refuses a different `kcal`, `water_ml`, `amount` or `when` ("That entry is already in Apple Health, so I can't change its kilocalories. Log a correction instead."), and `delete_entry` refuses it. Name, colour, note, unit and `recipe_id` can still change. Entries have a derived `locked` flag in `status`, `list_entries` and the `log` reply, and the card hides the delete button and makes amount and kcal read-only for them. An entry with nothing to send (no kilocalories, no water) is never locked. `health_pending` returns an entry only 10 minutes after its time (`HEALTH_GRACE_MINUTES`), so a correction right after logging still works; weights are sent at once. The grace counts from the entry time, so an entry logged for an earlier time is pending at once.
