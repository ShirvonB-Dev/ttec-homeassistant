"""The T&TEC (Trinidad and Tobago Electricity Commission) integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TTECClient
from .coordinator import TTECCoordinator

PLATFORMS: list[Platform] = [Platform.SENSOR]

type TTECConfigEntry = ConfigEntry[TTECCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: TTECConfigEntry) -> bool:
    client = TTECClient(async_get_clientsession(hass), tokens=TTECCoordinator.tokens_from_entry(entry))
    coordinator = TTECCoordinator(hass, entry, client)
    client._on_tokens = coordinator.save_tokens  # persist refreshed tokens to the entry
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TTECConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
