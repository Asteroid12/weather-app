# Source Map and API Report

Deliverable 2: Source map and API report

Evidence retrieved 2026-11-15 for ZIP 60616 (Chicago, IL), saved in fixtures/.

## Sources evaluated

| Source | Use | Key | Horizon (measured) | Time format | Terms |
|---|---|---|---|---|---|
| Zippopotam.us `/us/{zip}` | ZIP to latitude/longitude, city, state | None | n/a | n/a | Free. Unknown ZIP returns HTTP 404 (fixtures/zip_00000.txt) |
| NWS `/points/{lat},{lon}` | Grid office, time zone (`timeZone: America/Chicago`), grid data URL | None, User-Agent required | n/a | n/a | US public domain |
| NWS `/gridpoints/LOT/76,72` (raw grid) | Temperature, feels-like, wind, gusts, humidity, chance of precipitation | None, User-Agent required | Through 2026-11-23 00:00 UTC for core fields | UTC start plus ISO duration, for example `2026-11-15T13:00:00+00:00/PT5H` | US public domain |
| Open Meteo `/v1/forecast` | Visibility, UV, rain and snowfall amounts; backup for all other fields | None | 168 hours, 2026-11-15 00:00 to 2026-11-21 23:00 local | Local time, no offset (`timezone=auto`) | Free for non-commercial use, attribution required (CC BY 4.0) |

## What NWS actually covers (fixtures/nws_griddata_60616.json)

| Field | Unit | Last value (UTC) | Finding |
|---|---|---|---|
| temperature | degC | 2026-11-23 00:00 | Covers all 7 days |
| apparentTemperature | degC | 2026-11-23 00:00 | Covers all 7 days |
| windSpeed, windGust | km/h | 2026-11-23 00:00 | Covers all 7 days |
| relativeHumidity | percent | 2026-11-23 00:00 | Covers all 7 days |
| probabilityOfPrecipitation | percent | 2026-11-23 00:00 | Covers all 7 days |
| quantitativePrecipitation | mm | 2026-11-18 18:00 | **Stops after about 3 days.** Total liquid, does not separate rain from snow |
| snowfallAmount | mm | 2026-11-18 18:00 | **Stops after about 3 days** |
| visibility | none | none | **0 values. Not available at all** |
| UV index | none | none | **No such field in the NWS API** |

Conclusion: NWS cannot supply visibility, UV, or rain and snow amounts for days 4 to 7. A second source is required.

## Source for each output (both periods, all 7 days)

| # | Output | Primary source and field | Example (real) | Gap handling |
|---|---|---|---|---|
| 1 | Temperature | NWS `temperature`, `apparentTemperature` (degC, converted to °F) | 1.11 °C (34.0 °F) at 2026-11-15 13:00 UTC | open meteo `temperature_2m`, `apparent_temperature` (°F; 49.5 at noon day 1), labeled as backup |
| 2 | Wind speed | NWS `windSpeed`, `windGust` (km/h, converted to mph) | | open meteo `wind_speed_10m`, `wind_gusts_10m` (mph; 4.0 and 6.0 at noon day 1) |
| 3 | Visibility | open meteo `visibility` (ft, converted to miles) | 115157 ft (21.8 mi) at noon day 1 | NWS has none. If open meteo is down: "Not available (open meteo unavailable)" |
| 4 | UV | open meteo `uv_index` | 2.9 at noon day 1 | NWS has none. If open meteo is down: "Not available" |
| 5 | Humidity | NWS `relativeHumidity` (%) | | open meteo `relative_humidity_2m` (55 % at noon day 1) |
| 6 | Rain | Chance: NWS `probabilityOfPrecipitation`. Amount: open meteo `rain` plus `showers` (inch) | | If open meteo is down, the category uses the chance only (see report definition) |
| 7 | Snow | Chance: NWS `probabilityOfPrecipitation`. Amount: open meteo `snowfall` (inch) | | Same as rain |
| 8 to 10 | Road conditions, dressing, accessories | Gemini, given only the facts above | | Rule-based fallback in my own code |

Why open meteo for rain and snow amounts on every day, not NWS for days 1 to 3: one source gives the same method on all 7 days (no change in behavior at day 4), and it separates rain from snow, which NWS `quantitativePrecipitation` does not.

A missing value is never shown as zero. Each fact carries its source, and a missing one is shown as "Not available" with the reason.

## Contract tests

The recorded responses in fixtures/ are fed to the parsing code in tests/unit/test_parse_contract.py: real values (34.0 °F, 21.8 miles, UV 2.9), the expansion of NWS run-length values into hours, the Chicago and Phoenix time zones, a missing field (empty, never zero) and an unexpected unit (an error, never a silent wrong number).

## Resolution

NWS values cover 1 to 6 hour blocks, expanded to hours; Open Meteo is hourly.