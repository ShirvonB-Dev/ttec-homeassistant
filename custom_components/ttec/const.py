"""Constants for the T&TEC integration."""

from datetime import timedelta

DOMAIN = "ttec"

API_BASE = "https://portal-api.ttec.co.tt/api"
USAGE_URL = "https://ttec.screamingpower.ca/usage"
PORTAL_ORIGIN = "https://portal.ttec.co.tt"

CONF_ACCESS_TOKEN = "access_token"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_EXPIRES_AT = "expires_at"
CONF_CODE = "code"

CURRENCY = "TTD"

# T&TEC posts daily reads roughly once a day, often a day or more late.
UPDATE_INTERVAL = timedelta(hours=4)

# How far back to look for the running total when re-importing statistics.
STATS_LOOKBACK = timedelta(days=400)
