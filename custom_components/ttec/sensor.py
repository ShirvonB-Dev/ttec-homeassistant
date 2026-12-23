"""Sensors for T&TEC accounts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import TTECConfigEntry
from .api import AccountUsage
from .const import CURRENCY, DOMAIN
from .coordinator import TTECCoordinator


@dataclass(frozen=True, kw_only=True)
class TTECSensorDescription(SensorEntityDescription):
    value_fn: Callable[[AccountUsage], Any]
    attrs_fn: Callable[[AccountUsage], dict[str, Any]] | None = None


def _latest(u: AccountUsage):
    return u.latest_daily


def _bill(u: AccountUsage):
    return u.latest_bill


SENSORS: tuple[TTECSensorDescription, ...] = (
    TTECSensorDescription(
        key="latest_daily_usage",
        translation_key="latest_daily_usage",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda u: _latest(u).kwh if _latest(u) else None,
        attrs_fn=lambda u: (
            {"date": _latest(u).day.isoformat(), "estimated": _latest(u).estimated} if _latest(u) else {}
        ),
    ),
    TTECSensorDescription(
        key="latest_reading_date",
        translation_key="latest_reading_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda u: _latest(u).day if _latest(u) else None,
    ),
    TTECSensorDescription(
        key="rolling_daily_average",
        translation_key="rolling_daily_average",
        native_unit_of_measurement=f"{UnitOfEnergy.KILO_WATT_HOUR}/d",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=lambda u: u.rolling_avg,
    ),
    TTECSensorDescription(
        key="last_bill_total",
        translation_key="last_bill_total",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value_fn=lambda u: _bill(u).total if _bill(u) else None,
        attrs_fn=lambda u: (
            {
                "bill_date": _bill(u).day.isoformat(),
                "energy_cost": _bill(u).energy_cost,
                "other_cost": _bill(u).other_cost,
            }
            if _bill(u)
            else {}
        ),
    ),
    TTECSensorDescription(
        key="last_bill_energy_cost",
        translation_key="last_bill_energy_cost",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value_fn=lambda u: _bill(u).energy_cost if _bill(u) else None,
    ),
    TTECSensorDescription(
        key="last_bill_usage",
        translation_key="last_bill_usage",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=0,
        value_fn=lambda u: _bill(u).kwh if _bill(u) else None,
    ),
    TTECSensorDescription(
        key="last_bill_date",
        translation_key="last_bill_date",
        device_class=SensorDeviceClass.DATE,
        value_fn=lambda u: _bill(u).day if _bill(u) else None,
    ),
    TTECSensorDescription(
        key="last_bill_days",
        translation_key="last_bill_days",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.DAYS,
        value_fn=lambda u: _bill(u).days_of_service if _bill(u) else None,
    ),
    TTECSensorDescription(
        key="energy_price",
        translation_key="energy_price",
        native_unit_of_measurement=f"{CURRENCY}/{UnitOfEnergy.KILO_WATT_HOUR}",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        value_fn=lambda u: _bill(u).price_per_kwh if _bill(u) else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: TTECConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        TTECSensor(coordinator, number, desc) for number in coordinator.data for desc in SENSORS
    )


class TTECSensor(CoordinatorEntity[TTECCoordinator], SensorEntity):
    """A value for one T&TEC account."""

    _attr_has_entity_name = True
    entity_description: TTECSensorDescription

    def __init__(self, coordinator: TTECCoordinator, number: str, description: TTECSensorDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._number = number
        self._attr_unique_id = f"{number}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, number)},
            name=f"T&TEC {number}",
            manufacturer="T&TEC",
            model="Electricity account",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://portal.ttec.co.tt/",
        )

    @property
    def _usage(self) -> AccountUsage | None:
        return (self.coordinator.data or {}).get(self._number)

    @property
    def available(self) -> bool:
        return super().available and self._usage is not None

    @property
    def native_value(self) -> Any:
        usage = self._usage
        return self.entity_description.value_fn(usage) if usage else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        usage = self._usage
        if usage and self.entity_description.attrs_fn:
            return self.entity_description.attrs_fn(usage)
        return None
