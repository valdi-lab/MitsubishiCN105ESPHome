"""Config and options flow validation for mitsubishi_climate_proxy on Home Assistant 2026.11.0."""

from __future__ import annotations

from datetime import UTC, datetime
import logging
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import selector
import pytest

from custom_components.mitsubishi_climate_proxy.climate import MitsubishiHybridClimate
from custom_components.mitsubishi_climate_proxy.config_flow import (
    MitsubishiHybridConfigFlow,
)

DOMAIN = "mitsubishi_climate_proxy"
SOURCE = "climate.room_esphome"

# Imported for its side effect: ConfigFlow.__init_subclass__ registers the handler.
assert MitsubishiHybridConfigFlow.VERSION == 2


def _publish_source(hass) -> None:
    hass.states.async_set(SOURCE, "heat", {"hvac_modes": ["off", "heat", "cool"]})


def _entry(hass, options: dict | None = None) -> ConfigEntry:
    entry = ConfigEntry(
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        data={"source": SOURCE, "name": "Room"},
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id="proxy-entry-flow",
        minor_version=1,
        modified_at=datetime(2026, 11, 1, tzinfo=UTC),
        options=dict(options or {}),
        source="user",
        subentries_data=(),
        title="Room",
        unique_id=f"{SOURCE}_hybrid",
        version=2,
    )
    hass.config_entries._entries[entry.entry_id] = entry
    return entry


async def test_user_flow_no_longer_offers_comfort_offset(hass) -> None:
    _publish_source(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    assert "comfort_offset" not in {str(key) for key in result["data_schema"].schema}


async def test_user_flow_requires_room_key_for_single_target(hass) -> None:
    _publish_source(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"source": SOURCE, "coordinator_single_target": True, "room_key": "   "},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"room_key": "room_key_required"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"source": SOURCE, "coordinator_single_target": True, "room_key": " primary "},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["room_key"] == "primary"
    assert "comfort_offset" not in result["data"]


async def test_user_flow_accepts_empty_room_key_without_single_target(hass) -> None:
    _publish_source(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"source": SOURCE})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_options_flow_requires_room_key_for_single_target(hass) -> None:
    entry = _entry(hass, options={"comfort_offset": 6.0})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert "comfort_offset" not in {str(key) for key in result["data_schema"].schema}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"coordinator_single_target": True, "room_key": ""}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"room_key": "room_key_required"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"coordinator_single_target": True, "room_key": "primary"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["room_key"] == "primary"
    assert entry.options["coordinator_single_target"] is True


async def test_entity_warns_when_single_target_has_no_room_key(hass, caplog) -> None:
    caplog.set_level(logging.WARNING)
    entity = MitsubishiHybridClimate(
        hass, "Room", SOURCE, coordinator_single_target=True, room_key="  "
    )
    assert entity._cst is False
    assert "room_key is empty" in caplog.text


def _schema_field(result, name):
    for key, validator in result["data_schema"].schema.items():
        if str(key) == name:
            return validator
    raise AssertionError(f"{name} not in the form")


async def test_user_flow_uses_native_entity_selectors(hass) -> None:
    _publish_source(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

    for name, domain in (
        ("source", "climate"),
        ("horizontal_vane_entity", "select"),
        ("vertical_vane_entity", "select"),
    ):
        field = _schema_field(result, name)
        assert isinstance(field, selector.EntitySelector), name
        assert field.config["domain"] in (domain, [domain]), name


async def test_user_flow_stores_chosen_vanes_and_drops_empty_ones(hass) -> None:
    _publish_source(hass)
    hass.states.async_set("select.room_horizontal_vane", "|", {"options": ["|", "SWING"]})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"source": SOURCE, "horizontal_vane_entity": "select.room_horizontal_vane"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["horizontal_vane_entity"] == "select.room_horizontal_vane"
    assert "vertical_vane_entity" not in result["data"]


async def test_user_flow_rejects_a_source_that_is_not_a_climate(hass) -> None:
    _publish_source(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"source": "select.room_horizontal_vane"}
        )
