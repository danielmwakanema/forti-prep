from typing import Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SimpleParameterConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    netcdf_name: str
    units: str
    source_units: Optional[str] = None


class TimeConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension: str = "time"
    variable: Optional[str] = None

    def resolved_variable(self) -> str:
        return self.variable or self.dimension


class DimensionConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: str
    y: str
    time: TimeConfiguration = Field(default_factory=TimeConfiguration)


class CoordinateConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latitude: str
    longitude: str


class ParameterConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    conversion_method: Optional[str]
    variables: Dict[str, SimpleParameterConfiguration]
    dim: Optional[str] = None
    index: int = 0
    hours: Optional[int] = None
    timezone: Optional[str] = None
    # Rolling period over point-in-time readings: at every output step, the
    # `period_hours` ending at that step, both end readings included (6h on
    # 3-hourly data: the value at 09 UTC uses the 03, 06 and 09 readings).
    period_hours: Optional[int] = None
    # How to combine a period's readings. Leave unset for methods that already
    # produce a per-period value (precipitation amounts, weather symbols).
    period_reduce: Optional[Literal["max", "min"]] = None

    @model_validator(mode="after")
    def _check_period(self) -> "ParameterConfiguration":
        if self.period_reduce is not None and self.period_hours is None:
            raise ValueError("period_reduce requires period_hours")
        if self.period_hours is not None and self.period_hours <= 0:
            raise ValueError("period_hours must be positive")
        return self


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    area: str

    dimensions: DimensionConfiguration
    coordinates: Optional[CoordinateConfiguration] = None

    parameters: Dict[str, ParameterConfiguration]
