# forti-prep for TMA's WRF

How forti-prep turns TMA's WRF output into data for forti. The configuration is [sample_wrf_config.json](../sample_wrf_config.json).

## Input

- A `wrfout` NetCDF file covering the full East Africa domain.
- Output every **3 hours**, with times read from `XTIME` and treated as UTC.
- The grid comes from `XLAT`/`XLONG`.

## Output

Every parameter has a value at each 3-hourly step. There are two kinds:

- **Instant values** (temperature, wind, cloud, humidity, soil) are the model reading at that step, with no averaging.
- **6-hour values** (max/min temperature, rain, weather symbol) describe the **6 hours ending at that step**, and both end readings are included:

| Value stamped at | Covers | Readings used |
|---|---|---|
| 06 UTC | 00–06 UTC | 00, 03, 06 |
| 09 UTC | 03–09 UTC | 03, 06, 09 |
| 12 UTC | 06–12 UTC | 06, 09, 12 |

- **Overlap:** neighbouring 6-hour periods overlap, so a reading counts in more than one period.
- **First two steps:** a run's first two steps get no 6-hour values, because their 6 hours would start before the run does. A run starting at 12 UTC therefore has its first 6-hour values at 18 UTC.
- **Times:** all times are UTC, with no shift to local time.
- **Not produced:** there are no 1-hour or 12-hour parameters.

### Day parts are left to the app

TMA reports four fixed 6-hour day parts in local time (EAT, UTC+3): night 00–06, morning 06–12, afternoon 12–18 and evening 18–24. Each one combines its 3-hourly readings, with both ends included, so morning uses 06, 09 and 12 EAT. forti-prep doesn't build these. The app does, from the values above:

| Day part (EAT) | UTC | Instant readings to combine | 6-hour values stamped at (UTC) |
|---|---|---|---|
| Night 00–06 | 21–03 | 21, 00, 03 | 03 |
| Morning 06–12 | 03–09 | 03, 06, 09 | 09 |
| Afternoon 12–18 | 09–15 | 09, 12, 15 | 15 |
| Evening 18–24 | 15–21 | 15, 18, 21 | 21 |

The API shows a 6-hour value stamped at T as `next_6_hours` at T − 6, so morning's max/min, rain and symbol appear under 03 UTC.

## Parameters

| Parameter | WRF variables | Value | Unit |
|---|---|---|---|
| `air_temperature_2m` | `T2` | Reading at the step | °C |
| `air_temperature_2m_max6h` | `T2` | Highest of the 3 readings | °C |
| `air_temperature_2m_min6h` | `T2` | Lowest of the 3 readings | °C |
| `precipitation_amount_acc6h` | `RAINC` + `RAINNC` | Total at the end minus total at the start | mm |
| `wind_speed_10m` | `U10`, `V10` | Speed at the step | m/s |
| `wind_from_direction_10m` | `U10`, `V10` | Direction the wind comes from at the step (compass degrees, 0 = north, clockwise) | degrees |
| `cloud_area_fraction` | `CLDFRAC2D` | Reading at the step | % |
| `relative_humidity_2m` | `RH02` | Reading at the step | % |
| `soil_moisture_0_10cm` | `SMOIS`, 0–10 cm layer | Reading at the step | % |
| `soil_moisture_10_40cm` | `SMOIS`, 10–40 cm layer | Reading at the step | % |
| `soil_moisture_40_100cm` | `SMOIS`, 40–100 cm layer | Reading at the step | % |
| `soil_temperature_0_10cm` | `TSLB`, 0–10 cm layer | Reading at the step | °C |
| `soil_temperature_10_40cm` | `TSLB`, 10–40 cm layer | Reading at the step | °C |
| `soil_temperature_40_100cm` | `TSLB`, 40–100 cm layer | Reading at the step | °C |
| `weather_symbol_6h` | `RAINC` + `RAINNC`, `CLDFRAC2D` | Symbol from the 6-hour rain and the mean cloud of the 3 readings | code |

Notes:

- **Max and min** use `T2` rather than `T02_MAX`/`T02_MIN`. In the 2026-09-21 run, `T02_MAX` reached 75 °C and its first reading is 0 K.
- **`CLDFRAC2D`** is labelled `%` in the file but holds a 0–1 fraction, so the config corrects its source unit.
- **Soil layers** are picked by index along `soil_layers_stag` (0, 1, 2). Each value is the layer average, which the file places at the layer centre (5, 25 and 70 cm). The 100–200 cm layer is not extracted.
- **Day or night symbols** are chosen from local time in Dar es Salaam, using the middle of the period: before 06:00 or from 18:00 on is night. A period that is half day and half night therefore gets a night symbol. The 6 hours ending at 21 EAT (shown as `next_6_hours` at 12 UTC, i.e. 15–21 EAT) has its middle at 18:00, so an afternoon step shows a night symbol. The four day parts are not affected, because none of them straddles 06:00 or 18:00.
- **Serving:** forti's `jsonfrontend` only serves parameters listed in its own config. The six soil parameters must be listed there under `instant` by these names; the old `soil_moisture` and `soil_temperature` no longer exist.

## Validation

Checked against `wrfout_d01_2026-09-21_12_00_00`: 61 readings, 271 × 287 points, Mercator grid.

- **Values:** every stored value matched an independent recomputation from the raw file, at every point and timestep. The largest difference was 0.05, which is the storage rounding.
- **Speed:** the run took 9 seconds and about 530 MB of memory.
- **Sanity checks:** no negative rain, max never below min, and no resets in the rain totals (`BUCKET_MM = -1`).
- **Plausibility:** over Tanzanian land, temperature ranged from 2.6 to 40.1 °C and the heaviest 6-hour rain was 62 mm. Wind at Dar es Salaam came from about 115° (ESE), as expected for the September monsoon.

## Known limitations

- **Soil over water:** WRF fills these points with 0 °C and 100% moisture in every soil layer, and forti-prep passes them through. This affects lake shores. The soil parameters are provisional until they're agreed with Agromet.
- **The app:** its rain thresholds, symbols and summaries were tuned for hourly data, and still need adapting to 6-hour values. Its six-hour blocks follow TMA's four day parts and use the matching `next_6_hours` period, but its step-by-step list shows each step's own `next_6_hours` symbol, so it shows the night symbol described above at 15:00 EAT.
- **`RAINC`:** it is zero in this run, so all rain comes from `RAINNC`.
