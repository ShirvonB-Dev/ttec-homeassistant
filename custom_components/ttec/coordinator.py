"""Data coordinator: fetches usage and imports it as long-term statistics."""

from __future__ import annotations

import logging
from datetime import date, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from .api import (
    AccountUsage,
    Bill,
    TTECAuthError,
    TTECClient,
    TTECError,
    TTECTokens,
    TTECTwoFactorRequired,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_EXPIRES_AT,
    CONF_REFRESH_TOKEN,
    CURRENCY,
    DOMAIN,
    STATS_LOOKBACK,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

try:  # HA 2025.4+
    from homeassistant.components.recorder.models import StatisticMeanType
except ImportError:  # pragma: no cover
    StatisticMeanType = None  # type: ignore[assignment,misc]

_META_KEYS = getattr(StatisticMetaData, "__annotations__", {})


def statistic_id(kind: str, account_number: str) -> str:
    return f"{DOMAIN}:{kind}_{slugify(account_number)}"


def _metadata(stat_id: str, name: str, unit: str, unit_class: str | None) -> StatisticMetaData:
    meta: dict = {
        "source": DOMAIN,
        "statistic_id": stat_id,
        "name": name,
        "unit_of_measurement": unit,
        "has_sum": True,
    }
    if "mean_type" in _META_KEYS and StatisticMeanType is not None:
        meta["mean_type"] = StatisticMeanType.NONE
    else:
        meta["has_mean"] = False
    if "unit_class" in _META_KEYS:
        meta["unit_class"] = unit_class
    return meta  # type: ignore[return-value]


def price_for_day(day: date, bills: list[Bill]) -> float | None:
    """Energy price (TTD/kWh) of the bill cycle a day falls in; latest bill's price after the last bill."""
    priced = [b for b in bills if b.price_per_kwh]
    if not priced:
        return None
    for bill in priced:  # oldest first; a bill covers the days up to and including its date
        if day <= bill.day:
            return bill.price_per_kwh
    return priced[-1].price_per_kwh


class TTECCoordinator(DataUpdateCoordinator[dict[str, AccountUsage]]):
    """Fetch all linked accounts and their usage."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: TTECClient) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=UPDATE_INTERVAL, config_entry=entry)
        self.client = client

    @staticmethod
    def tokens_from_entry(entry: ConfigEntry) -> TTECTokens | None:
        if not entry.data.get(CONF_ACCESS_TOKEN):
            return None
        return TTECTokens(
            access_token=entry.data[CONF_ACCESS_TOKEN],
            refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
            expires_at=float(entry.data.get(CONF_EXPIRES_AT, 0)),
        )

    def save_tokens(self, tokens: TTECTokens) -> None:
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **self.config_entry.data,
                CONF_ACCESS_TOKEN: tokens.access_token,
                CONF_REFRESH_TOKEN: tokens.refresh_token,
                CONF_EXPIRES_AT: tokens.expires_at,
            },
        )

    async def _authenticate(self, force: bool = False) -> None:
        """Valid token -> refresh token -> saved password. Ask the user only if a code is needed."""
        if not force:
            try:
                await self.client.ensure_token()
                return
            except TTECAuthError:
                pass
        try:
            await self.client.login(self.config_entry.data[CONF_EMAIL], self.config_entry.data[CONF_PASSWORD])
        except TTECTwoFactorRequired as err:
            raise ConfigEntryAuthFailed("T&TEC needs a new verification code") from err
        except TTECAuthError as err:
            raise ConfigEntryAuthFailed("T&TEC rejected the saved login") from err

    async def _async_update_data(self) -> dict[str, AccountUsage]:
        try:
            await self._authenticate()
            try:
                accounts = await self.client.get_accounts()
            except TTECAuthError:
                await self._authenticate(force=True)
                accounts = await self.client.get_accounts()
            result: dict[str, AccountUsage] = {}
            for account in accounts:
                result[account.number] = await self.client.get_usage(account)
        except ConfigEntryAuthFailed:
            raise
        except TTECError as err:
            raise UpdateFailed(str(err)) from err

        for usage in result.values():
            try:
                await self._import_statistics(usage)
            except Exception:  # noqa: BLE001 - never lose sensor data over a stats problem
                _LOGGER.exception("Failed to import T&TEC statistics for %s", usage.account.number)
        return result

    async def _base_sum(self, stat_id: str, before) -> float:
        """Running total of the last statistic before `before` (0 if none)."""
        rows = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            before - STATS_LOOKBACK,
            before,
            {stat_id},
            "hour",
            None,
            {"sum"},
        )
        series = rows.get(stat_id) or []
        return float(series[-1].get("sum") or 0.0) if series else 0.0

    async def _import_statistics(self, usage: AccountUsage) -> None:
        """Write each day's kWh (and estimated cost) at that day's local midnight.

        The whole window returned by T&TEC is re-written every update, so later
        corrections to estimated reads are picked up.
        """
        if not usage.daily:
            return
        number = usage.account.number
        first_start = dt_util.start_of_local_day(usage.daily[0].day)

        energy_id = statistic_id("energy_consumption", number)
        cost_id = statistic_id("energy_cost", number)
        energy_sum = await self._base_sum(energy_id, first_start)
        cost_sum = await self._base_sum(cost_id, first_start)

        energy_rows: list[StatisticData] = []
        cost_rows: list[StatisticData] = []
        for reading in usage.daily:
            start = dt_util.start_of_local_day(reading.day)
            energy_sum += reading.kwh
            energy_rows.append({"start": start, "state": reading.kwh, "sum": round(energy_sum, 3)})
            price = price_for_day(reading.day, usage.bills)
            if price is not None:
                cost = reading.kwh * price
                cost_sum += cost
                cost_rows.append({"start": start, "state": round(cost, 2), "sum": round(cost_sum, 2)})

        async_add_external_statistics(
            self.hass,
            _metadata(energy_id, f"T&TEC {number} energy consumption", UnitOfEnergy.KILO_WATT_HOUR, "energy"),
            energy_rows,
        )
        if cost_rows:
            async_add_external_statistics(
                self.hass,
                _metadata(cost_id, f"T&TEC {number} estimated energy cost", CURRENCY, None),
                cost_rows,
            )
        _LOGGER.debug("Imported %d daily statistics for T&TEC %s", len(energy_rows), number)
