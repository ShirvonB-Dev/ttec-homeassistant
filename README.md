# T&TEC for Home Assistant

A Home Assistant custom integration for **T&TEC** (Trinidad and Tobago Electricity Commission) customers. It brings your daily electricity usage and bill details into Home Assistant, including the **Energy dashboard**.

> **Unofficial.** This project is not affiliated with or endorsed by T&TEC. It uses the customer portal's internal API, which can change without notice. Use it only with your own account.

## What you get

**Energy dashboard statistics**, one set per linked account:
- `ttec:energy_consumption_<account>`: kWh for each day, recorded on the day it was used (not the day T&TEC posted it). Your available history is backfilled on first setup.
- `ttec:energy_cost_<account>`: **estimated** energy cost per day. This is each day's kWh multiplied by the energy price (TTD/kWh) of the bill cycle the day falls in. Days after your latest bill use the latest bill's price. It covers energy charges only, not other charges such as fuel or customer charges.

**Sensors** for each account:

| Sensor | Description |
|---|---|
| Latest daily usage | kWh of the most recent daily read. Attributes: `date`, `estimated` |
| Latest reading date | Date of that read (T&TEC usually posts reads a day or more late) |
| Rolling daily average | kWh per day, as calculated by T&TEC |
| Last bill total | Energy cost plus other cost, in TTD |
| Last bill energy cost | TTD |
| Last bill usage | kWh billed |
| Last bill date | Date of the latest bill |
| Last bill days of service | Length of the billing period |
| Energy price | Last bill's energy cost divided by its kWh, in TTD/kWh |

Data refreshes every 4 hours.

## Requirements

- Home Assistant 2024.11 or newer
- A [T&TEC portal](https://portal.ttec.co.tt/) account that signs in with **email and password**. Google, Apple and Microsoft sign-in are not supported.
- At least one linked account that shows **Energy Usage** in the portal

## Installation

### HACS (recommended)

1. In HACS, open the menu (⋮) → **Custom repositories**.
2. Add `https://github.com/ShirvonB-Dev/ttec-homeassistant` with type **Integration**.
3. Search for **T&TEC** in HACS, download it, then restart Home Assistant.

### Manual

Copy `custom_components/ttec` into your Home Assistant `config/custom_components/` folder, then restart Home Assistant.

## Setup

1. Go to **Settings → Devices & services → Add integration → T&TEC**.
2. Enter your portal email and password.
3. If T&TEC emails you a verification code, enter it on the next screen.

The integration keeps its session alive by refreshing its token. If T&TEC ever asks for a new verification code, Home Assistant shows a **Reconfigure / Re-authenticate** notice. Enter your password and the new code there.

## Energy dashboard

1. Go to **Settings → Dashboards → Energy**. On older versions, it's **Settings → Energy**.
2. Under **Electricity grid → Add consumption**, choose **T&TEC \<account\> energy consumption**.
3. For cost, choose **Use an entity tracking the total costs** and pick **T&TEC \<account\> estimated energy cost**. Alternatively, choose **Use an entity with current price** and pick the **Energy price** sensor.

Daily data shows up in the day, week and month views. Because T&TEC only provides daily totals, the hourly view puts each day's whole total at midnight.

## Troubleshooting

To turn on debug logging, add this to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.ttec: debug
```

If setup says no accounts have Energy Usage, check that the **Energy Usage** button appears for your account at https://portal.ttec.co.tt/.

## How it works

1. `POST https://portal-api.ttec.co.tt/api/identity/login` returns a bearer token. The token is refreshed with `/identity/refresh`.
2. `GET /accounts` lists your linked accounts. Accounts with usage data have a `verifiedData.screamingPowerId`.
3. `POST https://ttec.screamingpower.ca/usage` with that ID returns daily, billing-cycle and yearly usage. This is the service behind the portal's usage charts.

For a standalone CSV exporter that uses the same API, see [ttec-usage](https://github.com/ShirvonB-Dev/ttec-usage).

## License

MIT
