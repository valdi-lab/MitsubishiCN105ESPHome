"""Fan mode order, quiet/diffuse read-back and setpoint step of the climate proxy (HA 2026.11.0)."""

from __future__ import annotations

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.mitsubishi_climate_proxy.climate import MitsubishiHybridClimate
from custom_components.mitsubishi_climate_proxy.config_flow import (
    MitsubishiHybridConfigFlow,
)

DOMAIN = "mitsubishi_climate_proxy"
SOURCE = "climate.room_esphome"
# Order in which the HA ESPHome integration lists them (ESPHome enum order).
ESPHOME_ORDER = ["auto", "low", "medium", "high", "middle", "diffuse"]

# Imported for its side effect: ConfigFlow.__init_subclass__ registers the handler.
assert MitsubishiHybridConfigFlow.VERSION == 2


def _proxy(hass, **attributes) -> MitsubishiHybridClimate:
    hass.states.async_set(SOURCE, "cool", {"hvac_modes": ["off", "cool"], **attributes})
    entity = MitsubishiHybridClimate(hass, "Room", SOURCE)
    entity.hass = hass
    entity._source_state = hass.states.get(SOURCE)
    return entity


async def test_fan_modes_are_sorted_slowest_to_fastest(hass) -> None:
    entity = _proxy(hass, fan_modes=ESPHOME_ORDER, fan_mode="high")
    assert entity.fan_modes == ["auto", "diffuse", "low", "medium", "middle", "high"]


async def test_unknown_fan_modes_keep_their_order_after_the_known_ones(hass) -> None:
    entity = _proxy(hass, fan_modes=["turbo", "high", "focus", "auto", "low"])
    assert entity.fan_modes == ["auto", "low", "high", "turbo", "focus"]


async def test_quiet_read_back_is_shown_as_diffuse_when_only_diffuse_is_listed(hass) -> None:
    entity = _proxy(hass, fan_modes=ESPHOME_ORDER, fan_mode="quiet")
    assert entity.fan_mode == "diffuse"


async def test_quiet_stays_quiet_when_the_source_lists_it(hass) -> None:
    entity = _proxy(
        hass, fan_modes=["auto", "low", "medium", "high", "middle", "quiet"], fan_mode="quiet"
    )
    assert entity.fan_mode == "quiet"
    assert entity.fan_modes == ["auto", "quiet", "low", "medium", "middle", "high"]


async def test_other_fan_modes_are_forwarded_unchanged(hass) -> None:
    entity = _proxy(hass, fan_modes=ESPHOME_ORDER, fan_mode="middle")
    assert entity.fan_mode == "middle"


async def test_setpoint_step_is_forwarded_on_metric_installs(hass) -> None:
    assert _proxy(hass, target_temp_step=1).target_temperature_step == 1.0
    assert _proxy(hass).target_temperature_step is None


async def test_setpoint_step_is_not_forwarded_on_fahrenheit_installs(hass) -> None:
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert _proxy(hass, target_temp_step=1).target_temperature_step is None


async def test_loaded_proxy_exposes_sorted_fans_diffuse_and_step(hass) -> None:
    hass.states.async_set(
        SOURCE,
        "cool",
        {
            "hvac_modes": ["off", "cool", "heat"],
            "supported_features": 9,  # TARGET_TEMPERATURE | FAN_MODE
            "temperature": 26,
            "target_temp_step": 1,
            "min_temp": 16,
            "max_temp": 31,
            "fan_modes": ESPHOME_ORDER,
            "fan_mode": "quiet",
        },
    )
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"source": SOURCE}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    entry_id = result["result"].entry_id
    proxy_id = er.async_entries_for_config_entry(er.async_get(hass), entry_id)[0].entity_id
    attributes = hass.states.get(proxy_id).attributes
    assert attributes["fan_modes"] == ["auto", "diffuse", "low", "medium", "middle", "high"]
    assert attributes["fan_mode"] == "diffuse"
    assert attributes["target_temp_step"] == 1.0
