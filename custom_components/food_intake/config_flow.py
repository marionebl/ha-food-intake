"""Config flow for Food Intake."""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    DateSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_FAST_START,
    CONF_FAST_WEEKDAYS,
    CONF_GOAL_KG_PER_WEEK,
    CONF_RANGE_ABOVE,
    CONF_RANGE_BELOW,
    CONF_WATER_GOAL,
    CONF_EATING_OUT_PER_WEEK,
    CONF_PREPERONI_URL,
    CONF_ACTIVE_ENERGY_ENTITY,
    CONF_START_BUDGET,
    CONF_TARGET_WEIGHT,
    CONF_WEIGHT_ENTITY,
    DEFAULT_AI_TASK_ENTITY,
    DEFAULT_GOAL_KG_PER_WEEK,
    DEFAULT_RANGE_ABOVE,
    DEFAULT_RANGE_BELOW,
    DEFAULT_ACTIVE_ENERGY_ENTITY,
    DEFAULT_START_BUDGET,
    DEFAULT_WATER_GOAL_ML,
    DEFAULT_EATING_OUT_PER_WEEK,
    DEFAULT_PREPERONI_URL,
    MAX_EATING_OUT_PER_WEEK,
    DEFAULT_TARGET_WEIGHT,
    DEFAULT_WEIGHT_ENTITY,
    DOMAIN,
    MAX_GOAL_KG_PER_WEEK,
    MAX_RANGE_ABOVE,
    MAX_RANGE_BELOW,
    MAX_TARGET_WEIGHT,
    MAX_WATER_GOAL_ML,
    MIN_WATER_GOAL_ML,
    MIN_GOAL_KG_PER_WEEK,
    MIN_TARGET_WEIGHT,
    WEEKDAYS,
)


def _schema(current: dict[str, Any]) -> probatio.Schema:
    """The form for both the config and the options flow."""
    return probatio.Schema(
        {
            probatio.Required(
                CONF_AI_TASK_ENTITY,
                default=current.get(CONF_AI_TASK_ENTITY, DEFAULT_AI_TASK_ENTITY),
            ): EntitySelector(EntitySelectorConfig(domain="ai_task")),
            probatio.Required(
                CONF_WEIGHT_ENTITY,
                default=current.get(CONF_WEIGHT_ENTITY, DEFAULT_WEIGHT_ENTITY),
            ): EntitySelector(EntitySelectorConfig(domain="sensor")),
            probatio.Required(
                CONF_ACTIVE_ENERGY_ENTITY,
                default=current.get(CONF_ACTIVE_ENERGY_ENTITY, DEFAULT_ACTIVE_ENERGY_ENTITY),
            ): EntitySelector(EntitySelectorConfig(domain="sensor")),
            probatio.Required(
                CONF_START_BUDGET, default=current.get(CONF_START_BUDGET, DEFAULT_START_BUDGET)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=1000, max=4000, step=50, unit_of_measurement="kcal",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_GOAL_KG_PER_WEEK,
                default=current.get(CONF_GOAL_KG_PER_WEEK, DEFAULT_GOAL_KG_PER_WEEK),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_GOAL_KG_PER_WEEK, max=MAX_GOAL_KG_PER_WEEK, step=0.05,
                    unit_of_measurement="kg/week", mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_TARGET_WEIGHT, default=current.get(CONF_TARGET_WEIGHT, DEFAULT_TARGET_WEIGHT)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_TARGET_WEIGHT, max=MAX_TARGET_WEIGHT, step=0.5,
                    unit_of_measurement="kg", mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_RANGE_BELOW, default=current.get(CONF_RANGE_BELOW, DEFAULT_RANGE_BELOW)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=MAX_RANGE_BELOW, step=50, unit_of_measurement="kcal",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_RANGE_ABOVE, default=current.get(CONF_RANGE_ABOVE, DEFAULT_RANGE_ABOVE)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=MAX_RANGE_ABOVE, step=50, unit_of_measurement="kcal",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_WATER_GOAL, default=current.get(CONF_WATER_GOAL, DEFAULT_WATER_GOAL_ML)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_WATER_GOAL_ML, max=MAX_WATER_GOAL_ML, step=100,
                    unit_of_measurement="mL", mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_EATING_OUT_PER_WEEK, default=current.get(CONF_EATING_OUT_PER_WEEK, DEFAULT_EATING_OUT_PER_WEEK)
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0, max=MAX_EATING_OUT_PER_WEEK, step=1, mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Required(
                CONF_PREPERONI_URL, default=current.get(CONF_PREPERONI_URL, DEFAULT_PREPERONI_URL)
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT)),
            probatio.Required(
                CONF_FAST_WEEKDAYS, default=current.get(CONF_FAST_WEEKDAYS, [])
            ): SelectSelector(
                SelectSelectorConfig(
                    options=list(WEEKDAYS), multiple=True, mode=SelectSelectorMode.LIST,
                    translation_key="weekday",
                )
            ),
            probatio.Optional(
                CONF_FAST_START, description={"suggested_value": current.get(CONF_FAST_START)}
            ): DateSelector(),
        }
    )


class FoodIntakeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-instance config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return FoodIntakeOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the settings."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title="Food Intake", data=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema({}))


class FoodIntakeOptionsFlow(OptionsFlow):
    """Edit the same fields as the config flow."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))
