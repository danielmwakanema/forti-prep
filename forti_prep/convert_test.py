import unittest
import unittest.mock

import numpy as np
import xarray as xr

from forti_prep import config, convert


def _dataset(**data_vars) -> xr.Dataset:
    times = np.array(["2024-02-20T00:00:00", "2024-02-20T01:00:00"], dtype="datetime64[s]")
    return xr.Dataset(
        data_vars=data_vars,
        coords={"time": times},
    )


class TestSumVariables(unittest.TestCase):
    def test_sums_matching_units(self):
        ds = _dataset(
            RAINC=(
                ["time", "y", "x"],
                np.array([[[1.0, 2.0]], [[3.0, 4.0]]]),
                {"units": "mm"},
            ),
            RAINNC=(
                ["time", "y", "x"],
                np.array([[[10.0, 20.0]], [[30.0, 40.0]]]),
                {"units": "mm"},
            ),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="sum",
            variables={
                "a": config.SimpleParameterConfiguration(netcdf_name="RAINC", units="mm"),
                "b": config.SimpleParameterConfiguration(netcdf_name="RAINNC", units="mm"),
            },
        )

        result = convert.sum_variables("total_precipitation", ds, cfg)

        np.testing.assert_array_equal(
            result.values, np.array([[[11.0, 22.0]], [[33.0, 44.0]]])
        )
        self.assertEqual("mm", result.units)

    def test_raises_on_mismatched_units(self):
        ds = _dataset(
            A=(["time", "y", "x"], np.zeros((2, 1, 2)), {"units": "mm"}),
            B=(["time", "y", "x"], np.zeros((2, 1, 2)), {"units": "cm"}),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="sum",
            variables={
                "a": config.SimpleParameterConfiguration(netcdf_name="A", units="mm"),
                "b": config.SimpleParameterConfiguration(netcdf_name="B", units="cm"),
            },
        )

        with self.assertRaises(ValueError):
            convert.sum_variables("total", ds, cfg)


class TestMaxOverDim(unittest.TestCase):
    def test_reduces_dimensionless_fraction_to_percent(self):
        ds = _dataset(
            CLDFRA=(
                ["time", "level", "y", "x"],
                np.array(
                    [
                        [[[0.1, 0.2]], [[0.5, 0.9]]],
                        [[[0.0, 0.0]], [[0.3, 0.1]]],
                    ]
                ),
                {"units": ""},
            ),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="max_over_dim",
            dim="level",
            variables={
                "total_cloud_cover": config.SimpleParameterConfiguration(
                    netcdf_name="CLDFRA", units="%"
                )
            },
        )

        result = convert.max_over_dim("total_cloud_cover", ds, cfg)

        np.testing.assert_allclose(result.values, np.array([[[50.0, 90.0]], [[30.0, 10.0]]]))
        self.assertEqual("%", result.units)

    def test_raises_without_dim(self):
        ds = _dataset(
            CLDFRA=(["time", "level", "y", "x"], np.zeros((2, 1, 1, 2)), {"units": ""})
        )
        cfg = config.ParameterConfiguration(
            conversion_method="max_over_dim",
            variables={
                "total_cloud_cover": config.SimpleParameterConfiguration(
                    netcdf_name="CLDFRA", units="%"
                )
            },
        )

        with self.assertRaises(ValueError):
            convert.max_over_dim("total_cloud_cover", ds, cfg)


class TestPrecipitationAmount6h(unittest.TestCase):
    def test_true_six_step_difference_not_negative(self):
        # A monotonically increasing accumulator, as WRF's TACC_PRECIP is.
        acc = np.array([0, 1, 2, 4, 7, 11, 16, 22, 29, 37], dtype=np.float64)
        times = np.arange("2024-02-20", "2024-02-21", dtype="datetime64[h]")[: len(acc)]
        ds = xr.Dataset(
            data_vars={"TACC_PRECIP": (["time"], acc, {"units": "mm"})},
            coords={"time": times},
        )
        cfg = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(
                    netcdf_name="TACC_PRECIP", units="mm"
                )
            },
        )

        result = convert.precipitation_amount_6h("precipitation_amount_6h", ds, cfg)

        expected = acc[6:] - acc[:-6]
        np.testing.assert_array_equal(result.values, expected)
        self.assertTrue((result.values >= 0).all())

    def test_units_follow_configured_target_unit(self):
        acc = np.arange(8, dtype=np.float64)
        times = np.arange("2024-02-20", "2024-02-21", dtype="datetime64[h]")[: len(acc)]
        ds = xr.Dataset(
            data_vars={"TACC_PRECIP": (["time"], acc, {"units": "mm"})},
            coords={"time": times},
        )
        cfg = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(
                    netcdf_name="TACC_PRECIP", units="m"
                )
            },
        )

        result = convert.precipitation_amount_6h("precipitation_amount_6h", ds, cfg)

        self.assertEqual("m", result.units)
        np.testing.assert_allclose(result.values, (acc[6:] - acc[:-6]) / 1000)


class TestPrecipitationAmount6hCadence(unittest.TestCase):
    def _run(self, step_hours: int, n: int):
        acc = np.arange(n, dtype=np.float64) ** 2
        times = np.datetime64("2024-02-20T00") + np.arange(n) * np.timedelta64(step_hours, "h")
        ds = xr.Dataset(
            data_vars={"TACC_PRECIP": (["time"], acc, {"units": "mm"})},
            coords={"time": times},
        )
        cfg = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(
                    netcdf_name="TACC_PRECIP", units="mm"
                )
            },
        )
        return acc, times, convert.precipitation_amount_6h("p", ds, cfg)

    def test_three_hourly_output_spans_two_steps(self):
        acc, times, result = self._run(step_hours=3, n=8)

        np.testing.assert_array_equal(result.values, acc[2:] - acc[:-2])
        np.testing.assert_array_equal(result.times, times[2:])

    def test_interval_not_dividing_six_hours_raises(self):
        with self.assertRaises(ValueError):
            self._run(step_hours=4, n=8)


def _three_hourly(n: int, **data_vars) -> xr.Dataset:
    times = np.datetime64("2024-02-20T06") + np.arange(n) * np.timedelta64(3, "h")
    return xr.Dataset(data_vars=data_vars, coords={"time": times})


class TestWindowReduce(unittest.TestCase):
    def _cfg(self, method: str, netcdf_name: str):
        return config.ParameterConfiguration(
            conversion_method=method,
            hours=6,
            variables={
                "v": config.SimpleParameterConfiguration(netcdf_name=netcdf_name, units="celsius")
            },
        )

    def test_max_and_min_over_six_hours_of_three_hourly_data(self):
        # First sample is WRF's 0 K fill value and must never be used.
        kelvin = np.array([0, 300, 301, 299, 305, 298], dtype=np.float64)
        ds = _three_hourly(6, T02_MAX=(["time"], kelvin, {"units": "K"}), T02_MIN=(["time"], kelvin, {"units": "K"}))

        high = convert.max_over_window("hi", ds, self._cfg("max_over_window", "T02_MAX"))
        low = convert.min_over_window("lo", ds, self._cfg("min_over_window", "T02_MIN"))

        np.testing.assert_allclose(high.values, np.array([301, 301, 305, 305]) - 273.15)
        np.testing.assert_allclose(low.values, np.array([300, 299, 299, 298]) - 273.15)
        np.testing.assert_array_equal(high.times, ds.time.values[2:])
        self.assertEqual("celsius", high.units)

    def test_raises_without_hours(self):
        ds = _three_hourly(4, T=(["time"], np.zeros(4), {"units": "K"}))
        cfg = config.ParameterConfiguration(
            conversion_method="max_over_window",
            variables={"v": config.SimpleParameterConfiguration(netcdf_name="T", units="K")},
        )

        with self.assertRaises(ValueError):
            convert.max_over_window("x", ds, cfg)


class TestSymbolsOnThreeHourlyData(unittest.TestCase):
    def test_symbol_6h_uses_config_name_and_two_step_window(self):
        ds = _three_hourly(
            6,
            TACC=(["time"], np.array([0, 0, 6, 6, 6, 6], dtype=np.float64), {"units": "mm"}),
            CLD=(["time"], np.full(6, 1.0), {"units": "%"}),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="weather_symbol_6h",
            timezone="Africa/Dar_es_Salaam",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(netcdf_name="TACC", units="mm"),
                "total_cloud_cover": config.SimpleParameterConfiguration(
                    netcdf_name="CLD", units="%", source_units="1"
                ),
            },
        )

        result = convert.symbol_6h("weather_symbol_6h", ds, cfg)

        self.assertEqual("weather_symbol_6h", result.name)
        self.assertEqual((4,), result.values.shape)
        np.testing.assert_array_equal(result.times, ds.time.values[2:])

    def test_symbol_1h_rejects_three_hourly_data(self):
        ds = _three_hourly(
            6,
            TACC=(["time"], np.zeros(6), {"units": "mm"}),
            CLD=(["time"], np.zeros(6), {"units": "%"}),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="weather_symbol_1h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(netcdf_name="TACC", units="mm"),
                "total_cloud_cover": config.SimpleParameterConfiguration(netcdf_name="CLD", units="%"),
            },
        )

        with self.assertRaises(ValueError):
            convert.symbol_1h("weather_symbol_1h", ds, cfg)


class TestPrecipitationFromComponents(unittest.TestCase):
    # Mirrors WRF: convective (RAINC) and grid-scale (RAINNC) running totals.
    RAINC = np.array([0, 1, 1, 3, 4, 4], dtype=np.float64)
    RAINNC = np.array([0, 0, 2, 2, 5, 9], dtype=np.float64)

    def _ds(self, **extra) -> xr.Dataset:
        return _three_hourly(
            6,
            RAINC=(["time"], self.RAINC, {"units": "mm"}),
            RAINNC=(["time"], self.RAINNC, {"units": "mm"}),
            **extra,
        )

    def _variables(self, **extra):
        return {
            "convective_precipitation": config.SimpleParameterConfiguration(
                netcdf_name="RAINC", units="mm"
            ),
            "grid_scale_precipitation": config.SimpleParameterConfiguration(
                netcdf_name="RAINNC", units="mm"
            ),
            **extra,
        }

    def test_6h_amount_is_difference_of_summed_components(self):
        ds = self._ds()
        cfg = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h_from_components",
            variables=self._variables(),
        )

        result = convert.transform("precipitation_amount_acc6h", ds, cfg)

        total = self.RAINC + self.RAINNC
        np.testing.assert_array_equal(result.values, total[2:] - total[:-2])
        np.testing.assert_array_equal(result.times, ds.time.values[2:])
        self.assertEqual("mm", result.units)

    def test_matches_single_accumulator_method(self):
        ds = self._ds(TOTAL=(["time"], self.RAINC + self.RAINNC, {"units": "mm"}))
        single = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(
                    netcdf_name="TOTAL", units="mm"
                )
            },
        )
        parts = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h_from_components",
            variables=self._variables(),
        )

        np.testing.assert_array_equal(
            convert.transform("p", ds, parts).values,
            convert.transform("p", ds, single).values,
        )

    def test_symbol_ignores_cloud_cover_when_summing(self):
        cloud = np.full(6, 0.5)
        ds = self._ds(
            TOTAL=(["time"], self.RAINC + self.RAINNC, {"units": "mm"}),
            CLD=(["time"], cloud, {"units": "1"}),
        )
        cloud_cfg = config.SimpleParameterConfiguration(netcdf_name="CLD", units="%")
        single = config.ParameterConfiguration(
            conversion_method="weather_symbol_6h",
            variables={
                "total_precipitation": config.SimpleParameterConfiguration(
                    netcdf_name="TOTAL", units="mm"
                ),
                "total_cloud_cover": cloud_cfg,
            },
        )
        parts = config.ParameterConfiguration(
            conversion_method="weather_symbol_6h_from_components",
            variables=self._variables(total_cloud_cover=cloud_cfg),
        )

        expected = convert.transform("weather_symbol_6h", ds, single)
        result = convert.transform("weather_symbol_6h", ds, parts)

        self.assertEqual("weather_symbol_6h", result.name)
        np.testing.assert_array_equal(result.values, expected.values)
        np.testing.assert_array_equal(result.times, expected.times)

    def test_raises_on_mismatched_component_units(self):
        ds = self._ds()
        cfg = config.ParameterConfiguration(
            conversion_method="precipitation_amount_6h_from_components",
            variables={
                "a": config.SimpleParameterConfiguration(netcdf_name="RAINC", units="mm"),
                "b": config.SimpleParameterConfiguration(netcdf_name="RAINNC", units="cm"),
            },
        )

        with self.assertRaises(ValueError):
            convert.transform("p", ds, cfg)

    def test_raises_without_components(self):
        ds = self._ds(CLD=(["time"], np.zeros(6), {"units": "1"}))
        cfg = config.ParameterConfiguration(
            conversion_method="weather_symbol_6h_from_components",
            variables={
                "total_cloud_cover": config.SimpleParameterConfiguration(
                    netcdf_name="CLD", units="%"
                )
            },
        )

        with self.assertRaises(ValueError):
            convert.transform("s", ds, cfg)


class TestSourceUnitsOverride(unittest.TestCase):
    def test_overrides_incorrect_file_units(self):
        # Mirrors WRF's CLDFRAC2D: attrs claim "%" but values are a 0-1 fraction.
        ds = _dataset(
            CLDFRAC2D=(["time", "y", "x"], np.array([[[0.5, 1.0]], [[0.0, 0.25]]]), {"units": "%"}),
        )
        cfg = config.SimpleParameterConfiguration(
            netcdf_name="CLDFRAC2D", units="%", source_units="1"
        )

        result = convert.read_values("cloud_area_fraction", ds, cfg)

        np.testing.assert_allclose(result.values, np.array([[[50.0, 100.0]], [[0.0, 25.0]]]))


class TestSelectLevel(unittest.TestCase):
    def test_selects_index_and_converts_units(self):
        ds = _dataset(
            SMOIS=(
                ["time", "level", "y", "x"],
                np.array(
                    [
                        [[[0.1, 0.2]], [[0.3, 0.4]]],
                        [[[0.5, 0.6]], [[0.7, 0.8]]],
                    ]
                ),
                {"units": "m3 m-3"},
            ),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="select_level",
            dim="level",
            index=0,
            variables={
                "soil_moisture": config.SimpleParameterConfiguration(
                    netcdf_name="SMOIS", units="%"
                )
            },
        )

        result = convert.select_level("soil_moisture", ds, cfg)

        np.testing.assert_allclose(result.values, np.array([[[10.0, 20.0]], [[50.0, 60.0]]]))
        self.assertEqual("%", result.units)

    def test_raises_without_dim(self):
        ds = _dataset(
            SMOIS=(["time", "level", "y", "x"], np.zeros((2, 2, 1, 2)), {"units": "m3 m-3"})
        )
        cfg = config.ParameterConfiguration(
            conversion_method="select_level",
            variables={
                "soil_moisture": config.SimpleParameterConfiguration(
                    netcdf_name="SMOIS", units="%"
                )
            },
        )

        with self.assertRaises(ValueError):
            convert.select_level("soil_moisture", ds, cfg)


if __name__ == "__main__":
    unittest.main()



def _three_hourly_from_midnight(n: int, start: str = "2024-02-20T00", **data_vars) -> xr.Dataset:
    times = np.datetime64(start) + np.arange(n) * np.timedelta64(3, "h")
    return xr.Dataset(data_vars=data_vars, coords={"time": times})


def _var(netcdf_name: str, units: str, **kw) -> config.SimpleParameterConfiguration:
    return config.SimpleParameterConfiguration(netcdf_name=netcdf_name, units=units, **kw)


class TestRollingSixHourPeriods(unittest.TestCase):
    """A 6h value at every 3-hourly step, covering the 6h ending there, both ends included."""

    def _t2_ds(self, t2: np.ndarray, **kw) -> xr.Dataset:
        return _three_hourly_from_midnight(len(t2), T2=(["time"], t2, {"units": "celsius"}), **kw)

    def _cfg(self, name: str, reduce: str) -> config.ParameterConfiguration:
        return config.ParameterConfiguration(
            conversion_method=None,
            period_hours=6,
            period_reduce=reduce,
            variables={name: _var("T2", "celsius")},
        )

    def test_max_and_min_include_both_end_readings(self):
        ds = self._t2_ds(np.array([30, 20, 25, 18, 22], dtype=np.float64))

        high = convert.transform("hi", ds, self._cfg("hi", "max"))
        low = convert.transform("lo", ds, self._cfg("lo", "min"))

        # 06: {30, 20, 25}; 09: {20, 25, 18}; 12: {25, 18, 22}.
        np.testing.assert_allclose(high.values, [30, 25, 25])
        np.testing.assert_allclose(low.values, [20, 18, 18])

    def test_periods_are_not_tied_to_utc_midnight(self):
        # A run starting at 03 UTC gets its first 6h value at 09 UTC.
        ds = _three_hourly_from_midnight(
            5, start="2024-02-20T03", T2=(["time"], np.arange(5.0), {"units": "celsius"})
        )

        result = convert.transform("t", ds, self._cfg("t", "max"))

        np.testing.assert_allclose(result.values, [2, 3, 4])
        np.testing.assert_array_equal(result.times, ds.time.values[2:])

    def test_too_short_for_one_period_gives_no_values(self):
        ds = self._t2_ds(np.array([1.0, 2.0]))

        result = convert.transform("t", ds, self._cfg("t", "max"))

        self.assertEqual(0, len(result.times))
        self.assertEqual(0, len(result.values))

    def test_wind_direction_rejects_periods(self):
        ds = _three_hourly_from_midnight(
            3, U=(["time"], np.ones(3), {"units": "m/s"}), V=(["time"], np.ones(3), {"units": "m/s"})
        )
        for method in ("vector_to_direction_from", "vector_to_direction_to"):
            cfg = config.ParameterConfiguration(
                conversion_method=method,
                period_hours=6,
                period_reduce="max",
                variables={"x": _var("U", "m/s"), "y": _var("V", "m/s")},
            )
            with self.subTest(method=method), self.assertRaises(ValueError):
                convert.transform("d", ds, cfg)

    def test_period_applies_after_level_selection(self):
        smois = np.array([[0.1, 0.9], [0.2, 0.9], [0.3, 0.9]])
        ds = _three_hourly_from_midnight(3, SMOIS=(["time", "layer"], smois, {"units": "1"}))
        cfg = config.ParameterConfiguration(
            conversion_method="select_level",
            dim="layer",
            index=0,
            period_hours=6,
            period_reduce="max",
            variables={"soil_moisture": _var("SMOIS", "%")},
        )

        result = convert.transform("soil_moisture", ds, cfg)

        # Max of the selected layer (10, 20, 30 %), not of the other layer's 90 %.
        np.testing.assert_allclose(result.values, [30.0])

    def test_symbol_cloud_mean_uses_all_three_readings(self):
        # Cloud 60, 0, 0 %: the 3-reading mean (20 %) is "fair", while the
        # default 2-reading mean (0 %) would be "clear sky".
        ds = _three_hourly_from_midnight(
            3,
            RAINC=(["time"], np.zeros(3), {"units": "mm"}),
            RAINNC=(["time"], np.zeros(3), {"units": "mm"}),
            CLD=(["time"], np.array([0.6, 0.0, 0.0]), {"units": "1"}),
        )
        cfg = config.ParameterConfiguration(
            conversion_method="weather_symbol_6h_from_components",
            timezone="Africa/Dar_es_Salaam",
            period_hours=6,
            variables={
                "convective_precipitation": _var("RAINC", "mm"),
                "grid_scale_precipitation": _var("RAINNC", "mm"),
                "total_cloud_cover": _var("CLD", "%"),
            },
        )

        result = convert.transform("weather_symbol_6h", ds, cfg)

        from forti_prep import weather_symbol

        np.testing.assert_array_equal(result.values, [weather_symbol.fair])
        np.testing.assert_array_equal(result.times, ds.time.values[[2]])

    def test_config_rejects_reduce_without_period_hours(self):
        with self.assertRaises(ValueError):
            config.ParameterConfiguration(conversion_method=None, period_reduce="max", variables={})

    def test_config_rejects_non_positive_period(self):
        with self.assertRaises(ValueError):
            config.ParameterConfiguration(conversion_method=None, period_hours=0, variables={})


class TestWindDirection(unittest.TestCase):
    # (u, v) -> (blowing towards, coming from), in compass degrees.
    CASES = [
        ((0.0, 1.0), (0, 180)),  # southerly: blows north
        ((1.0, 0.0), (90, 270)),  # westerly: blows east
        ((0.0, -1.0), (180, 0)),  # northerly: blows south
        ((-1.0, 0.0), (270, 90)),  # easterly: blows west
        ((-3.7, 1.8), (295.9, 115.9)),  # Dar es Salaam, 2026-09-21 run: ESE monsoon
    ]

    def _run(self, method: str, u: float, v: float) -> float:
        ds = _three_hourly_from_midnight(
            1, U=(["time"], np.array([u]), {"units": "m/s"}), V=(["time"], np.array([v]), {"units": "m/s"})
        )
        cfg = config.ParameterConfiguration(
            conversion_method=method, variables={"x": _var("U", "m/s"), "y": _var("V", "m/s")}
        )
        return float(convert.transform("d", ds, cfg).values[0])

    def test_compass_convention(self):
        for (u, v), (to, frm) in self.CASES:
            with self.subTest(u=u, v=v):
                self.assertAlmostEqual(to, self._run("vector_to_direction_to", u, v), places=1)
                self.assertAlmostEqual(frm, self._run("vector_to_direction_from", u, v), places=1)

    def test_grid_rotation_is_removed(self):
        # True north lies 10 degrees clockwise of the grid's y-axis, so a wind
        # along that grid bearing blows due north.
        u, v = np.sin(np.radians(10)), np.cos(np.radians(10))
        with unittest.mock.patch.object(convert, "_grid_rotation_angles", return_value=np.radians(10)):
            to = self._run("vector_to_direction_to", u, v)
        self.assertAlmostEqual(0.0, min(to, 360 - to), places=6)
