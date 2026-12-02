import datetime as dt
import typing
import zoneinfo

import numpy as np
import pyproj
import xarray as xr
from cf_units import Unit

from . import config, weather_symbol
from .data import Data
from .projection import find_latlon


def _convert_units(values: np.ndarray, src_unit_str: str, target_unit_str: str) -> np.ndarray:
    if src_unit_str in ("kg m**-2", "kg/m^2"):
        src_unit_str = "mm"
    if src_unit_str in ("", "dimensionless"):
        # Some models (e.g. WRF's CLDFRA, RH02) leave `units` blank or write
        # "dimensionless" for a plain 0-1 fraction rather than using the CF "1"
        # udunits actually recognizes.
        src_unit_str = "1"

    src_unit = Unit(src_unit_str)
    target_unit = Unit(target_unit_str)

    if src_unit == target_unit:
        return values
    return src_unit.convert(values, target_unit)


def read_values(
    name: str, ds: xr.Dataset, cfg: config.SimpleParameterConfiguration
) -> Data:
    da = ds[cfg.netcdf_name]

    src_units = cfg.source_units or da.attrs["units"]
    values = _convert_units(da.values, src_units, cfg.units)

    return Data(
        name=name,
        values=values,
        times=ds.time.values,
        units=cfg.units,
    )


def speed(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    x = read_values("", ds, cfg.variables["x"])
    y = read_values("", ds, cfg.variables["y"])

    values = np.sqrt(x.values**2 + y.values**2)
    return Data(
        name=name,
        # timesteps=x.timesteps,
        values=values,
        times=ds.time.values,
        units="m/s",
    )


def from_direction(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _direction(name, ds, cfg, offset=180)


def to_direction(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    return _direction(name, ds, cfg, offset=0)


def _grid_rotation_angles(ds: xr.Dataset) -> np.ndarray | float:
    """Return the clockwise angle (radians) from each grid point's y-axis to true north.

    This is non-zero whenever the dataset's projection causes the grid axes to
    diverge from geographic north/east (e.g. Lambert Conformal, Polar Stereographic).
    Returns a scalar 0.0 when no grid-mapping variable is found.
    """
    grid_mapping_var = next(
        (ds[v] for v in ds.data_vars if "grid_mapping_name" in ds[v].attrs), None
    )
    if grid_mapping_var is None:
        return 0.0

    latlon = find_latlon(ds)
    if latlon is None:
        return 0.0

    proj = pyproj.Proj(pyproj.CRS.from_cf(grid_mapping_var.attrs))

    delta = 1e-5  # degrees — small enough for accuracy, large enough to avoid rounding
    x1, y1 = proj(latlon.lon, latlon.lat)
    x2, y2 = proj(latlon.lon, latlon.lat + delta)

    dx = x2 - x1
    dy = y2 - y1
    # arctan2(dx, dy): angle of the true-north displacement vector from the grid y-axis,
    # measured clockwise — i.e. how much the grid is rotated relative to geographic north.
    return np.arctan2(dx, dy)


def _direction(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration, offset: float
) -> Data:
    if cfg.period_hours is not None:
        # Averaging bearings breaks at the 359/1 degree wrap, so directions
        # stay instant readings; consumers combine them as they need.
        raise ValueError("wind direction can't be combined over periods; leave period_hours unset")
    x = read_values("", ds, cfg.variables["x"])
    y = read_values("", ds, cfg.variables["y"])

    alpha = _grid_rotation_angles(ds)  # shape (ny, nx) or scalar 0.0

    # Compass bearing the wind blows towards, clockwise from north: atan2(x, y),
    # not the math angle atan2(y, x), which runs anticlockwise from east. The
    # bearing is relative to the grid's y-axis; true north lies `alpha`
    # clockwise of that axis, so subtract it to get a true bearing. `offset`
    # 180 turns "blowing towards" into "coming from".
    values = (np.degrees(np.arctan2(x.values, y.values) - alpha) + offset) % 360
    return Data(name=name, values=values, times=x.times, units="degrees")


def _accumulation_over(name: str, ds: xr.Dataset, acc: Data, hours: int) -> Data:
    """Amount accumulated over the preceding `hours`, from a running total.

    A true "value `timestep_count` steps later minus now" difference.
    np.diff(..., n=timestep_count) is NOT this: it's the n-th order finite
    difference, which produces near-meaningless (and sometimes negative)
    results for accumulator data.
    """
    timestep_count = _steps_per(ds.time.values, hours)
    values = acc.values[timestep_count:] - acc.values[:-timestep_count]

    assert values.shape[0] + timestep_count == len(ds.time.values)

    return Data(
        name=name,
        values=values,
        times=ds.time.values[timestep_count:],
        units=acc.units,
    )


def _summed_precipitation(ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    """Total accumulated precipitation from every configured component.

    For models that split precipitation across several accumulators, e.g. WRF's
    convective (RAINC) and grid-scale (RAINNC) rain. Every variable except
    `total_cloud_cover` is treated as a component, so the same configuration
    shape works for both the precipitation and the weather symbol methods.
    """
    parts = [
        read_values("", ds, var_cfg)
        for key, var_cfg in cfg.variables.items()
        if key != "total_cloud_cover"
    ]
    if not parts:
        raise ValueError("no precipitation component variables configured")
    return _sum_parts("total_precipitation", parts)


def precipitation_amount_1h(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    acc = read_values("", ds, cfg.variables["total_precipitation"])
    return _accumulation_over(name, ds, acc, 1)


def precipitation_amount_1h_from_components(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _accumulation_over(name, ds, _summed_precipitation(ds, cfg), 1)


def _steps_per(times: np.ndarray, hours: int) -> int:
    """Number of output steps spanning `hours`, from the file's actual cadence."""
    deltas = np.unique(np.diff(times))
    if len(deltas) != 1:
        raise ValueError("time axis is not evenly spaced")
    step_hours = deltas[0] / np.timedelta64(1, "h")
    if hours % step_hours != 0:
        raise ValueError(f"{hours}h is not a multiple of the {step_hours}h output interval")
    return int(hours // step_hours)


def precipitation_amount_6h(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    acc = read_values("", ds, cfg.variables["total_precipitation"])
    return _accumulation_over(name, ds, acc, 6)


def precipitation_amount_6h_from_components(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _accumulation_over(name, ds, _summed_precipitation(ds, cfg), 6)


def _symbol_tz(cfg: config.ParameterConfiguration) -> dt.tzinfo:
    if cfg.timezone is None:
        return weather_symbol.DEFAULT_TZ
    return zoneinfo.ZoneInfo(cfg.timezone)


def _symbol(
    name: str,
    ds: xr.Dataset,
    cfg: config.ParameterConfiguration,
    hours: int,
    precip: Data,
) -> Data:
    steps = _steps_per(ds.time.values, hours)
    cloud = read_values("", ds, cfg.variables["total_cloud_cover"])
    tz = _symbol_tz(cfg)
    # With period_hours set, a period includes both end readings, so its
    # cloud mean spans one more reading than the default window does.
    cloud_steps = steps + 1 if cfg.period_hours is not None else steps
    if hours == 1:
        symbol = weather_symbol.get_weather_symbol_1h(precip, cloud, tz=tz)
    elif hours == 6:
        symbol = weather_symbol.get_weather_symbol_6h(
            precip, cloud, steps=steps, cloud_steps=cloud_steps, tz=tz
        )
    else:
        symbol = weather_symbol.get_weather_symbol_12h(
            precip, cloud, steps=steps, cloud_steps=cloud_steps, tz=tz
        )
    symbol.name = name
    return symbol


def symbol_1h(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    precip = read_values("", ds, cfg.variables["total_precipitation"])
    return _symbol(name, ds, cfg, 1, precip)


def symbol_6h(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    precip = read_values("", ds, cfg.variables["total_precipitation"])
    return _symbol(name, ds, cfg, 6, precip)


def symbol_12h(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    precip = read_values("", ds, cfg.variables["total_precipitation"])
    return _symbol(name, ds, cfg, 12, precip)


def symbol_1h_from_components(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _symbol(name, ds, cfg, 1, _summed_precipitation(ds, cfg))


def symbol_6h_from_components(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _symbol(name, ds, cfg, 6, _summed_precipitation(ds, cfg))


def symbol_12h_from_components(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _symbol(name, ds, cfg, 12, _summed_precipitation(ds, cfg))


def _window_reduce(
    name: str,
    ds: xr.Dataset,
    cfg: config.ParameterConfiguration,
    reduce: typing.Callable[..., np.ndarray],
) -> Data:
    """Reduce each sample with the ones before it, over a `hours`-long window.

    Meant for period extremes (e.g. WRF's T02_MAX/T02_MIN, each covering the
    preceding output interval): each result at time T covers (T - hours, T], so
    the first `hours` worth of steps have no full window and are dropped. That
    also drops the unusable first step, which WRF fills with 0 K.
    """
    if cfg.hours is None:
        raise ValueError("this conversion requires an 'hours' config value")

    var_cfg = next(iter(cfg.variables.values()))
    data = read_values(name, ds, var_cfg)
    k = _steps_per(ds.time.values, cfg.hours)
    n = len(data.values)

    windows = np.stack([data.values[k - j : n - j] for j in range(k)])
    return Data(
        name=name,
        values=reduce(windows, axis=0),
        times=ds.time.values[k:],
        units=data.units,
    )


def max_over_window(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _window_reduce(name, ds, cfg, np.max)


def min_over_window(
    name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration
) -> Data:
    return _window_reduce(name, ds, cfg, np.min)


def sum_variables(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    """Add together several variables holding the same physical unit.

    Useful for models that split a quantity across components, e.g. WRF
    reporting accumulated precipitation as separate convective (RAINC) and
    grid-scale (RAINNC) fields that must be summed into one total.
    """
    parts = [read_values("", ds, var_cfg) for var_cfg in cfg.variables.values()]
    return _sum_parts(name, parts)


def _sum_parts(name: str, parts: list[Data]) -> Data:
    units = {p.units for p in parts}
    if len(units) != 1:
        raise ValueError(f"sum requires all variables to share one unit, got {units}")

    total = np.sum(np.stack([p.values for p in parts]), axis=0)
    return Data(name=name, values=total, times=parts[0].times, units=parts[0].units)


def max_over_dim(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    """Reduce a variable to 2D by taking its maximum over a named dimension.

    Useful for models that report a per-level field (e.g. WRF's 3D CLDFRA
    cloud fraction per model level) where only the column maximum is needed.
    """
    if cfg.dim is None:
        raise ValueError("max_over_dim requires a 'dim' config value")

    var_cfg = next(iter(cfg.variables.values()))
    da = ds[var_cfg.netcdf_name]

    src_units = var_cfg.source_units or da.attrs["units"]
    values = _convert_units(da.max(dim=cfg.dim).values, src_units, var_cfg.units)
    return Data(name=name, values=values, times=ds.time.values, units=var_cfg.units)


def select_level(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    """Reduce a variable to 2D by selecting a single index along a named dimension.

    Useful for models that report a field per vertical level (e.g. WRF's
    soil-layer SMOIS/TSLB) where only one specific layer is wanted, selected
    via `dim` and `index` (default 0, e.g. WRF's topmost/near-surface layer).
    """
    if cfg.dim is None:
        raise ValueError("select_level requires a 'dim' config value")

    var_cfg = next(iter(cfg.variables.values()))
    da = ds[var_cfg.netcdf_name].isel({cfg.dim: cfg.index})

    src_units = var_cfg.source_units or da.attrs["units"]
    values = _convert_units(da.values, src_units, var_cfg.units)
    return Data(name=name, values=values, times=ds.time.values, units=var_cfg.units)


_conversion_function = typing.Callable[
    [str, xr.Dataset, config.ParameterConfiguration], Data
]

_conversions: typing.Dict[str, _conversion_function] = {
    "vector_to_speed": speed,
    "vector_to_direction_from": from_direction,
    "vector_to_direction_to": to_direction,
    "weather_symbol_1h": symbol_1h,
    "weather_symbol_6h": symbol_6h,
    "weather_symbol_12h": symbol_12h,
    "precipitation_amount_1h": precipitation_amount_1h,
    "precipitation_amount_6h": precipitation_amount_6h,
    "precipitation_amount_1h_from_components": precipitation_amount_1h_from_components,
    "precipitation_amount_6h_from_components": precipitation_amount_6h_from_components,
    "weather_symbol_1h_from_components": symbol_1h_from_components,
    "weather_symbol_6h_from_components": symbol_6h_from_components,
    "weather_symbol_12h_from_components": symbol_12h_from_components,
    "sum": sum_variables,
    "max_over_dim": max_over_dim,
    "select_level": select_level,
    "max_over_window": max_over_window,
    "min_over_window": min_over_window,
}


_reducers: typing.Dict[str, typing.Callable[..., np.ndarray]] = {
    "max": np.max,
    "min": np.min,
}


def _reduce_periods(
    name: str, data: Data, hours: int, reduce: typing.Callable[..., np.ndarray]
) -> Data:
    """At every step, combine the readings over the `hours` ending at that step.

    Both end readings are included: on 3-hourly data a 6h value at 09 UTC
    uses 03, 06 and 09, so neighbouring periods overlap. The first steps,
    whose period would start before the file does, are dropped.
    """
    k = _steps_per(data.times, hours)
    n = len(data.values)
    if n <= k:
        values = np.empty((0,) + data.values.shape[1:], data.values.dtype)
    else:
        windows = np.stack([data.values[j : n - k + j] for j in range(k + 1)])
        values = reduce(windows, axis=0)
    return Data(name=name, values=values, times=data.times[k:], units=data.units)


def _apply_period(name: str, data: Data, cfg: config.ParameterConfiguration) -> Data:
    if cfg.period_reduce is None:
        return data
    assert cfg.period_hours is not None
    return _reduce_periods(name, data, cfg.period_hours, _reducers[cfg.period_reduce])


def transform(name: str, ds: xr.Dataset, cfg: config.ParameterConfiguration) -> Data:
    if cfg.conversion_method is None:
        data = read_values(name, ds, cfg.variables[name])
    else:
        data = _conversions[cfg.conversion_method](name, ds, cfg)
    return _apply_period(name, data, cfg)
