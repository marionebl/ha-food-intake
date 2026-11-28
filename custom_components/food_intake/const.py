"""Constants for the Food Intake integration."""

DOMAIN = "food_intake"

CONF_AI_TASK_ENTITY = "ai_task_entity"
CONF_WEIGHT_ENTITY = "weight_entity"
CONF_PREPERONI_URL = "preperoni_url"
CONF_PREPERONI_TOKEN = "preperoni_token"
CONF_START_BUDGET = "start_budget"
CONF_TARGET_WEIGHT = "target_weight"
CONF_ACTIVE_ENERGY_ENTITY = "active_energy_entity"
CONF_GOAL_KG_PER_WEEK = "goal_kg_per_week"

DEFAULT_AI_TASK_ENTITY = "ai_task.home_claude_ai_task"
DEFAULT_WEIGHT_ENTITY = "sensor.marios_iphone_2_weight"
DEFAULT_PREPERONI_URL = "https://preperoni-gamma.vercel.app"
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

STORAGE_KEY = "food_intake"
STORAGE_VERSION = 1

# Days run from 04:00 to 04:00 so a late snack belongs to the evening before.
DAY_START_HOUR = 4

COLORS = ("green", "yellow", "orange")
SOURCES = ("voice", "claude", "photo", "manual", "shortcut")
CONFIDENCES = ("low", "medium", "high")

RECIPE_REFRESH_SECONDS = 3600
RECIPE_MATCH_RATIO = 0.6
RECENT_RECIPE_IDS = 30
ALL_TITLES_BELOW = 200

MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MEDIA_SUBDIR = "food_intake"
PHOTO_URL = "/api/food_intake/photo"
