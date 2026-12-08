# Weather data sources: permitted use and fitness

Terms read on 7 December 2026 from the providers' own pages, before any request.

## Used

| | Open-Meteo previous runs | Iowa Environmental Mesonet (IEM) |
|---|---|---|
| Host, route | `previous-runs-api.open-meteo.com/v1/forecast` | `mesonet.agron.iastate.edu/cgi-bin/request/asos.py` |
| Gives | what each model predicted N×24 h before each hour | raw METAR reports per airport station |
| Cost, key | free, none | free, none |
| Terms | free API for non-commercial use; data CC BY 4.0; under 10,000 calls a day, 600 a minute | "public domain ... may be used freely by anyone for any lawful purpose"; 1 request a second per IP |
| Our use | private research, no commercial use, a few dozen requests | a few dozen requests, 2 s apart |
| Attribution | Weather data by [Open-Meteo.com](https://open-meteo.com/) | Iowa Environmental Mesonet, Iowa State University |
| Archive | most models from January 2024 | multi-year |

**Condition to keep in mind.** If this lab ever became commercial (selling signals, managing money for others), the free
Open-Meteo tier and the Vike licence would both stop applying.

## Why these fit

* Forecasts carry a lead time, so a value that did not exist at the decision cannot be used by accident.
* The contracts name the airport station, routine METAR reports and the rounding rule. IEM serves the same reports, so the settled
  value can be rebuilt independently. The results report how often it agrees with the actual settlement.

## Assumptions, not verified

* `temperature_2m_previous_day2` is "the value predicted 48 hours before valid time". The page does not give run initialisation
  times or publication delays. We assume a run initialised 48 hours before an hour is public within 6 hours.
* IEM's copy equals what the resolution source (aviationweather.gov) showed at resolution time. Later corrections are possible.

## Not used

| Source | Reason |
|---|---|
| Open-Meteo ensemble members | the free ensemble page offers only about 3 days of history: no usable archive |
| Open-Meteo "historical forecast" | stitches the freshest runs together: not what was known at the decision |
| Weather Underground | not the resolution source for these contracts (only a fallback), and not an API we may scrape |
| ERA5 or other reanalysis | an observation reconstruction, never a forecast |

Spread between five deterministic models is not an ensemble distribution. The uncertainty used here comes from the past errors of
the five-model average at each station.
