"""Constants for the Food Intake integration."""

DOMAIN = "food_intake"

CONF_AI_TASK_ENTITY = "ai_task_entity"
CONF_WEIGHT_ENTITY = "weight_entity"
CONF_START_BUDGET = "start_budget"
CONF_TARGET_WEIGHT = "target_weight"
CONF_ACTIVE_ENERGY_ENTITY = "active_energy_entity"
CONF_GOAL_KG_PER_WEEK = "goal_kg_per_week"
CONF_RANGE_BELOW = "range_below"
CONF_RANGE_ABOVE = "range_above"
CONF_FAST_WEEKDAYS = "fast_weekdays"
CONF_FAST_START = "fast_start"
CONF_WATER_GOAL = "water_goal_ml"
CONF_EATING_OUT_PER_WEEK = "eating_out_per_week"
CONF_PREPERONI_URL = "preperoni_url"

DEFAULT_AI_TASK_ENTITY = "ai_task.home_claude_ai_task"
DEFAULT_WEIGHT_ENTITY = "sensor.marios_iphone_2_weight"
DEFAULT_START_BUDGET = 1900
DEFAULT_TARGET_WEIGHT = 70
MIN_TARGET_WEIGHT = 40
MAX_TARGET_WEIGHT = 150
DEFAULT_ACTIVE_ENERGY_ENTITY = "sensor.marios_iphone_2_active_energy"
# Noom logic: half of the day's active energy is added to the budget.
ACTIVE_ENERGY_FACTOR = 0.5
DEFAULT_GOAL_KG_PER_WEEK = -0.5
MIN_GOAL_KG_PER_WEEK = -1.0
MAX_GOAL_KG_PER_WEEK = 0.5

# Noom-style target range around the day's budget, in kcal.
DEFAULT_RANGE_BELOW = 250
MAX_RANGE_BELOW = 800
DEFAULT_RANGE_ABOVE = 100
MAX_RANGE_ABOVE = 500
# EFSA adequate intake for men is 2.5 l total water, about 80 % of it from drinks.
DEFAULT_WATER_GOAL_ML = 2000
DEFAULT_EATING_OUT_PER_WEEK = 1
# Web app whose /recipes/<id> route opens a recipe (the iOS app takes the same link as a Universal Link).
DEFAULT_PREPERONI_URL = "https://preperoni-gamma.vercel.app"
MAX_EATING_OUT_PER_WEEK = 7
MIN_WATER_GOAL_ML = 500
MAX_WATER_GOAL_ML = 5000
# An entry with water and at most this many kcal is a drink: it is answered with the water line only.
LOW_KCAL_DRINK = 20
# More than this in one entry is a typing or scaling mistake.
MAX_ENTRY_WATER_ML = 5000
# Activity hint: MET values from the Compendium of Physical Activities (brisk walk, cycling 16-19 km/h).
MET_WALK = 4.3
MET_BIKE = 6.8
FALLBACK_WEIGHT_KG = 80.0
MAX_HINT_EXCESS = 600
HINT_ROUND_MINUTES = 5
PROJECTION_DAYS = 28
PROJECTION_MIN_DAYS = 5
PROJECTION_FROM_HOUR = 11
PROJECTION_TO_HOUR = 15
TOMORROW_FROM_HOUR = 21
RANGE_POSITIONS = ("below", "in", "above", "fasting", "sick")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

STORAGE_KEY = "food_intake"
STORAGE_VERSION = 1

# Days run from 04:00 to 04:00 so a late snack belongs to the evening before.
DAY_START_HOUR = 4

COLORS = ("green", "yellow", "orange")
SOURCES = ("voice", "claude", "photo", "manual", "shortcut", "dashboard")
CONFIDENCES = ("low", "medium", "high")

# Drink reminder: no drink within this many hours; no reminder when backfilling older entries.
WATER_NUDGE_HOURS = 3
NUDGE_MAX_AGE_HOURS = 1

# Evening snack idea: 19:00 to 22:59, at least this far below the range low end.
SNACK_GAP = 300
SNACK_FROM_HOUR = 19
SNACK_TO_HOUR = 22
SNACK_CACHE_MINUTES = 60
# Meal ideas: the hours (inclusive) of the lunch and dinner windows; a new idea after this many minutes.
MEAL_WINDOWS = {"lunch": (11, 14), "dinner": (17, 21)}
MEAL_CACHE_MINUTES = 30
MEAL_CANDIDATES_MAX = 6
MEAL_DEFAULT_COUNT = 2
# One meal is a share of the day's range middle, at least this big, within this band (percent).
# Mario eats breakfast > lunch > dinner and cooks once a day, at lunch: 40 / 35 / 25 percent of the day.
BREAKFAST_SHARE = 0.40  # documentation only: no breakfast ideas
LUNCH_SHARE = 0.35
DINNER_SHARE = 0.25
MEAL_FLOOR_KCAL = 250
MEAL_BAND_PERCENT = 15
MEAL_OVERSHOOT = 1.5  # an idea above this times the top of the band is dropped
# Recognition priors (this week's plan, cooked recipes, the stock) are read at most this often.
RECOGNITION_CACHE_MINUTES = 10
RECIPE_POOL_MAX = 12
STOCK_ENTITY = "todo.vorrat"
SHOPPING_ENTITY = "todo.shopping_list"
STOCK_LINES_MAX = 60
PLAN_HOUR = 5

RECIPE_MATCH_RATIO = 0.6
RECENT_RECIPE_IDS = 30

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MEDIA_DIR_ID = "food_intake"  # media dir id and folder name in the config folder
PHOTO_URL = "/api/food_intake/photo"
EXPORT_URL = "/api/food_intake/export"
LABEL_URL = "/api/food_intake/label"
PHOTO_TEXT_URL = "/api/food_intake/photo_text"
PHOTO_TEXT_TOPICS = ("shopping", "inventory", "weight")
HEALTH_WINDOW_DAYS = 30
HEALTH_DEFAULT_LIMIT = 100
# An entry goes to the outbox only this long after its time, so a quick correction still works.
HEALTH_GRACE_MINUTES = 10
MIN_WEIGHT_KG = 20
MAX_WEIGHT_KG = 300

MACRO_DELAY_S = 10  # wait for more logs before one macro estimate
MACRO_BATCH = 40  # entries per macro AI call
MACRO_MAX_DAYS = 93
