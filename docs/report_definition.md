# Report Definition

Deliverable 3

## Periods and time
- **Morning:** 06:00 to 11:59, local time at the ZIP's location (6 hourly values).
- **Night:** 18:00 to 23:59, local time (does not cross midnight).
- **Local time zone:** from the NWS `/points` response (`timeZone`), or from Open-Meteo if NWS is unavailable, applied with Python `zoneinfo`, so daylight saving changes are handled by the time zone database, not by fixed offsets. Tested across 2026-11-01 (DST ends) and 2027-03-14 (DST starts), and in Arizona, which does not use DST.
- **Date range:** today through today plus 6, where "today" is the local date at the ZIP, not the server's date.
- **Today, late in the day:** hours already past are dropped. A period with no remaining hours shows "This period has already passed"; a partly passed period uses the remaining hours and says so.

## Aggregation (one value per period)
| Item | Shown | Why |
|---|---|---|
| Temperature | Low to high (°F), plus lowest feels-like | The range is what you dress for; the cold end drives the advice |
| Wind speed | Highest sustained wind and highest gust (mph) | Gusts matter for umbrellas and driving |
| Visibility | Lowest value in the period (miles). Under 1 mile = poor, 1 to 3 = reduced, above 3 = good | The worst hour is the one that affects driving |
| UV | Peak UV index, WHO scale (0 to 2 low, 3 to 5 moderate, 6 to 7 high, 8 to 10 very high, 11+ extreme). At night it is labeled "No sun at night" | Peak is what sun protection depends on |
| Humidity | Average (%), with range | Humidity changes slowly, so an average is representative |
| Rain | Category, plus highest chance (%) and total amount (inch) | See below |
| Snow | Category, plus highest chance (%) and total snowfall (inch) | See below |

## Rain: Heavy, Mild, No
Intensity uses the American Meteorological Society rain-rate convention (light up to 0.10 in/h, moderate 0.11 to 0.30 in/h, heavy above 0.30 in/h), applied to the highest hourly rain amount in the period.

**When a rain amount is available, the amount decides the category.** The amount source (Open-Meteo) already separates rain from snow, while the chance of precipitation says nothing about type, so the chance is shown on the report but does not change the category.

| Data available | Heavy | Mild | No |
|---|---|---|---|
| Amount (with or without chance) | Highest hourly rain above 0.30 in | 0.01 to 0.30 in | Below 0.01 in |
| Chance only | Never (intensity unknown) | Chance 30 % or more and the period gets above 34 °F (or temperature unknown) | Otherwise |
| Neither | "Not available" | | |

The 30 % line follows NWS wording, where 30 to 50 % is reported as a "chance" of precipitation.

## Snow: Heavy, Mild, No
**When a snowfall amount is available, the amount decides the category**, for the same reason as rain.

| Data available | Heavy | Mild | No |
|---|---|---|---|
| Amount (with or without chance) | Highest hourly snowfall 1.0 in or more, or period total 3.0 in or more | Period total 0.1 in or more | Otherwise |
| Chance only | Never | Chance 30 % or more and the period gets to 34 °F or below | Otherwise, including unknown temperature |
| Neither | "Not available" | | |

The thresholds follow the NWS Chicago criteria cited below: 1 in/h is the low end of the snow rates in their Winter Weather Advisory scenarios, and 3 in is the low end of their advisory accumulation range.

Amounts are rounded to 4 decimal places before comparing, which removes floating-point noise without changing any real value.

Boundaries tested: rain 0.30, 0.29, 0.31, 0.01 and 0.009 in/h; snow 1.0 and 0.99 in/h, 3.0 and 2.99 in total, 0.1 and 0.09 in total; chance 29 % and 30 %; temperature 34 °F and 35 °F.

## Freshness
- Weather facts are cached for 1 hour per (ZIP, date), or 10 minutes when one source was missing. NWS republishes its grid roughly hourly (`updateTime` in the response), so older data could be stale.
- Saved reports are kept 30 minutes per (ZIP, date, clothing category), or 2 minutes when the advice came from the fallback rules.
- When the weather sources are down, a cached copy up to 6 hours old may be shown, labeled with its age.

## Sources for the thresholds
- Rain intensity: American Meteorological Society, Glossary of Meteorology, "Rain": light up to 0.10 in/h, moderate 0.11 to 0.30 in/h, heavy above 0.30 in/h. https://glossary.ametsoc.org/wiki/Rain
- Heavy snow: NWS Chicago winter headline criteria. A Winter Weather Advisory typically involves a brief period of 1 to 2 in/h snow rates or 3 to 5 in total; a Winter Storm Warning, 6 in or more in 12 hours. My Heavy category (1 in/h, or 3 in in a 6 hour period) matches the level where NWS Chicago starts warning about travel impacts. https://www.weather.gov/lot/winterprepare and https://www.weather.gov/lot/headlines