"""Async client for the T&TEC customer portal (unofficial)."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

import aiohttp

from .const import API_BASE, PORTAL_ORIGIN, USAGE_URL

_LOGGER = logging.getLogger(__name__)
_TIMEOUT = aiohttp.ClientTimeout(total=45)


class TTECError(Exception):
    """Base error."""


class TTECConnectionError(TTECError):
    """Network or server problem."""


class TTECAuthError(TTECError):
    """Login rejected or token no longer valid."""


class TTECTwoFactorRequired(TTECAuthError):
    """T&TEC wants a verification code (sent to the user's email)."""


@dataclass
class TTECTokens:
    access_token: str
    refresh_token: str | None
    expires_at: float  # epoch seconds

    @property
    def valid(self) -> bool:
        return bool(self.access_token) and time.time() < self.expires_at

    @classmethod
    def from_response(cls, data: dict[str, Any]) -> TTECTokens:
        try:
            return cls(
                access_token=data["accessToken"],
                refresh_token=data.get("refreshToken"),
                expires_at=time.time() + int(data.get("expiresIn", 0)) - 60,
            )
        except (KeyError, TypeError, ValueError) as err:
            raise TTECError(f"Unexpected token response: {str(data)[:200]}") from err


@dataclass
class TTECAccount:
    usage_id: str  # screamingPowerId
    number: str  # account number (or best available label)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class DailyReading:
    day: date
    kwh: float
    estimated: bool


@dataclass
class Bill:
    day: date
    kwh: float
    energy_cost: float
    other_cost: float
    days_of_service: int | None

    @property
    def total(self) -> float:
        return round(self.energy_cost + self.other_cost, 2)

    @property
    def price_per_kwh(self) -> float | None:
        return round(self.energy_cost / self.kwh, 4) if self.kwh else None


@dataclass
class AccountUsage:
    account: TTECAccount
    daily: list[DailyReading]  # oldest first
    bills: list[Bill]  # oldest first
    rolling_avg: float | None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def latest_daily(self) -> DailyReading | None:
        return self.daily[-1] if self.daily else None

    @property
    def latest_bill(self) -> Bill | None:
        return self.bills[-1] if self.bills else None


def _needs_2fa(body: Any) -> bool:
    text = json.dumps(body) if not isinstance(body, str) else body
    return "twofactor" in text.lower().replace("_", "").replace(" ", "")


def _parse_day(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def find_usage_accounts(obj: Any, found: dict[str, TTECAccount] | None = None) -> dict[str, TTECAccount]:
    """Walk an /accounts response and collect accounts that have usage data."""
    if found is None:
        found = {}
    if isinstance(obj, dict):
        vd = obj.get("verifiedData") if isinstance(obj.get("verifiedData"), dict) else {}
        usage_id = vd.get("screamingPowerId") or obj.get("screamingPowerId")
        if usage_id and usage_id not in found:
            number = (
                obj.get("accountNumber")
                or vd.get("accountNumber")
                or obj.get("nickname")
                or obj.get("linkedAccountId")
                or usage_id
            )
            found[usage_id] = TTECAccount(usage_id=usage_id, number=str(number), raw=obj)
        for value in obj.values():
            find_usage_accounts(value, found)
    elif isinstance(obj, list):
        for value in obj:
            find_usage_accounts(value, found)
    return found


def parse_usage(account: TTECAccount, data: dict[str, Any]) -> AccountUsage:
    """Turn the usage service response into typed data."""
    daily_block = data.get("dailyUsage") or {}
    if daily_block.get("error"):
        _LOGGER.warning("T&TEC daily usage unavailable for %s: %s", account.number, daily_block.get("message"))
    readings: dict[date, DailyReading] = {}
    for item in daily_block.get("usage") or []:
        day = _parse_day(item.get("date"))
        if day:
            readings[day] = DailyReading(day, _num(item.get("energy")), bool(item.get("estimated")))

    bills: dict[date, Bill] = {}
    for item in (data.get("billingCycleUsage") or {}).get("bills") or []:
        day = _parse_day(item.get("date"))
        if day:
            days = item.get("daysOfService")
            bills[day] = Bill(
                day=day,
                kwh=_num(item.get("energy")),
                energy_cost=_num(item.get("energyCost")),
                other_cost=_num(item.get("otherCost")),
                days_of_service=int(days) if isinstance(days, (int, float)) else None,
            )

    avg = daily_block.get("dailyUsageRollingAvg")
    return AccountUsage(
        account=account,
        daily=[readings[d] for d in sorted(readings)],
        bills=[bills[d] for d in sorted(bills)],
        rolling_avg=_num(avg) if avg is not None else None,
        raw=data,
    )


class TTECClient:
    """Talks to portal-api.ttec.co.tt and the usage service."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tokens: TTECTokens | None = None,
        on_tokens: Callable[[TTECTokens], None] | None = None,
    ) -> None:
        self._session = session
        self.tokens = tokens
        self._on_tokens = on_tokens

    def _set_tokens(self, tokens: TTECTokens) -> TTECTokens:
        self.tokens = tokens
        if self._on_tokens:
            self._on_tokens(tokens)
        return tokens

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: Any = None,
        form: dict[str, str] | None = None,
        auth: bool = False,
    ) -> Any:
        headers = {"Accept": "application/json"}
        if auth:
            if not self.tokens:
                raise TTECAuthError("Not logged in")
            headers["Authorization"] = f"Bearer {self.tokens.access_token}"
        if form is not None:
            headers["Origin"] = PORTAL_ORIGIN
            headers["Referer"] = PORTAL_ORIGIN + "/"
        try:
            async with self._session.request(
                method, url, json=json_body, data=form, headers=headers, timeout=_TIMEOUT
            ) as resp:
                text = await resp.text()
                try:
                    body: Any = json.loads(text) if text else None
                except ValueError:
                    body = text
                if resp.status >= 400 and _needs_2fa(body):
                    raise TTECTwoFactorRequired(str(body)[:200])
                if resp.status in (400, 401, 403):
                    raise TTECAuthError(f"HTTP {resp.status}: {str(body)[:200]}")
                if resp.status >= 400:
                    raise TTECConnectionError(f"HTTP {resp.status}: {str(body)[:200]}")
                return body
        except (aiohttp.ClientError, TimeoutError) as err:
            raise TTECConnectionError(str(err) or type(err).__name__) from err

    # ---- auth -------------------------------------------------------------
    async def login(self, email: str, password: str, code: str | None = None) -> TTECTokens:
        data = await self._request(
            "POST",
            f"{API_BASE}/identity/login",
            json_body={"email": email, "password": password, "twoFactorCode": code or None},
        )
        return self._set_tokens(TTECTokens.from_response(data))

    async def refresh(self) -> TTECTokens:
        if not self.tokens or not self.tokens.refresh_token:
            raise TTECAuthError("No refresh token")
        data = await self._request(
            "POST", f"{API_BASE}/identity/refresh", json_body={"refreshToken": self.tokens.refresh_token}
        )
        return self._set_tokens(TTECTokens.from_response(data))

    async def ensure_token(self) -> None:
        """Make sure we hold a valid access token, refreshing if needed."""
        if self.tokens and self.tokens.valid:
            return
        await self.refresh()

    # ---- data -------------------------------------------------------------
    async def get_accounts(self) -> list[TTECAccount]:
        await self.ensure_token()
        raw = await self._request("GET", f"{API_BASE}/accounts", auth=True)
        found = find_usage_accounts(raw)
        if not found:
            ids: set[str] = set()

            def collect(obj: Any) -> None:
                if isinstance(obj, dict):
                    if obj.get("linkedAccountId"):
                        ids.add(str(obj["linkedAccountId"]))
                    for value in obj.values():
                        collect(value)
                elif isinstance(obj, list):
                    for value in obj:
                        collect(value)

            collect(raw)
            for account_id in ids:
                detail = await self._request("GET", f"{API_BASE}/accounts/{account_id}", auth=True)
                find_usage_accounts(detail, found)
        return list(found.values())

    async def get_usage(self, account: TTECAccount) -> AccountUsage:
        data = await self._request("POST", USAGE_URL, form={"accountNumber": account.usage_id})
        if not isinstance(data, dict):
            raise TTECConnectionError(f"Unexpected usage response: {str(data)[:200]}")
        if data.get("error"):
            raise TTECConnectionError(f"Usage service error: {data.get('message')}")
        return parse_usage(account, data)
