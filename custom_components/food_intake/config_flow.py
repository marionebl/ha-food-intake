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
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_AI_TASK_ENTITY,
    CONF_GOAL_KG_PER_WEEK,
    CONF_PREPERONI_TOKEN,
    CONF_PREPERONI_URL,
    CONF_ACTIVE_ENERGY_ENTITY,
    CONF_START_BUDGET,
    CONF_TARGET_WEIGHT,
    CONF_WEIGHT_ENTITY,
    DEFAULT_AI_TASK_ENTITY,
    DEFAULT_GOAL_KG_PER_WEEK,
    DEFAULT_PREPERONI_URL,
    DEFAULT_ACTIVE_ENERGY_ENTITY,
    DEFAULT_START_BUDGET,
    DEFAULT_TARGET_WEIGHT,
    DEFAULT_WEIGHT_ENTITY,
    DOMAIN,
    MAX_GOAL_KG_PER_WEEK,
    MAX_TARGET_WEIGHT,
    MIN_GOAL_KG_PER_WEEK,
    MIN_TARGET_WEIGHT,
)


def _schema(current: dict[str, Any]) -> probatio.Schema:
    """The form for both the config and the options flow."""
    token = current.get(CONF_PREPERONI_TOKEN)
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
                CONF_PREPERONI_URL,
                default=current.get(CONF_PREPERONI_URL, DEFAULT_PREPERONI_URL),
            ): str,
            probatio.Optional(
                CONF_PREPERONI_TOKEN,
                description={"suggested_value": token} if token else None,
            ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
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
            # An empty token must override the one in the entry data.
            return self.async_create_entry(data={CONF_PREPERONI_TOKEN: "", **user_input})
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(current))
