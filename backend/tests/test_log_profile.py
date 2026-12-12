"""LogProfile validation and log-profile-v1 (M8.2)."""

from datetime import timedelta

import pytest
from pydantic import ValidationError

from sentinelops.simulation.log_specs.errors import LogPlanningError
from sentinelops.simulation.log_specs.profile import (
    LOG_PROFILE_V1,
    MAX_LOG_INTERVAL_S,
    LogProfile,
    validate_profile_intervals,
)


def _profile(**overrides: object) -> LogProfile:
    values: dict[str, object] = {
        "name": "log-profile-test",
        "first_n_individual": 10,
        "summary_interval_s": 300,
        "background_interval_s": 300,
    }
    values.update(overrides)
    return LogProfile(**values)


def test_log_profile_v1_values():
    assert LOG_PROFILE_V1.model_dump() == {
        "name": "log-profile-v1",
        "first_n_individual": 10,
        "summary_interval_s": 300,
        "background_interval_s": 300,
    }


def test_max_interval_is_six_hours():
    assert MAX_LOG_INTERVAL_S == 21_600


def test_profile_is_frozen():
    with pytest.raises(ValidationError):
        LOG_PROFILE_V1.first_n_individual = 3  # type: ignore[misc]


def test_extra_fields_are_rejected():
    with pytest.raises(ValidationError):
        _profile(scenario_id="redis-outage-protected-fallback-01")


@pytest.mark.parametrize(
    "field", ["first_n_individual", "summary_interval_s", "background_interval_s"]
)
@pytest.mark.parametrize("value", [True, False, 10.0, 300.0, "10", None])
def test_integer_fields_are_strict(field, value):
    with pytest.raises(ValidationError):
        _profile(**{field: value})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("first_n_individual", 0),
        ("first_n_individual", 9999),
        ("summary_interval_s", 1),
        ("summary_interval_s", 21_600),
        ("background_interval_s", 1),
        ("background_interval_s", 21_600),
    ],
)
def test_boundary_values_are_accepted(field, value):
    assert getattr(_profile(**{field: value}), field) == value


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("first_n_individual", -1),
        ("first_n_individual", 10_000),
        ("summary_interval_s", 0),
        ("summary_interval_s", 21_601),
        ("background_interval_s", 0),
        ("background_interval_s", 21_601),
    ],
)
def test_out_of_bounds_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        _profile(**{field: value})


@pytest.mark.parametrize("name", ["", "Log-profile", "1profile", "log profile", "a" * 65, b"x"])
def test_invalid_names_are_rejected(name):
    with pytest.raises(ValidationError):
        _profile(name=name)


def test_json_input_is_strict_integer():
    with pytest.raises(ValidationError):
        LogProfile.model_validate_json(
            '{"name":"p","first_n_individual":10.0,"summary_interval_s":300,'
            '"background_interval_s":300}'
        )


def test_v1_intervals_match_the_default_sampling_interval():
    validate_profile_intervals(LOG_PROFILE_V1, timedelta(minutes=5))


@pytest.mark.parametrize("sampling", [timedelta(seconds=60), timedelta(seconds=100)])
def test_multiples_of_the_sampling_interval_are_accepted(sampling):
    validate_profile_intervals(_profile(), sampling)


@pytest.mark.parametrize("overrides", [{"summary_interval_s": 450}, {"background_interval_s": 301}])
def test_intervals_that_are_not_multiples_are_rejected(overrides):
    with pytest.raises(LogPlanningError, match="not a whole multiple"):
        validate_profile_intervals(_profile(**overrides), timedelta(minutes=5))


@pytest.mark.parametrize(
    "sampling", [timedelta(0), timedelta(seconds=-300), timedelta(seconds=300, microseconds=1)]
)
def test_invalid_sampling_intervals_are_rejected(sampling):
    with pytest.raises(LogPlanningError):
        validate_profile_intervals(LOG_PROFILE_V1, sampling)


def test_argument_types_are_checked():
    with pytest.raises(TypeError):
        validate_profile_intervals(LOG_PROFILE_V1.model_dump(), timedelta(minutes=5))

    with pytest.raises(TypeError):
        validate_profile_intervals(LOG_PROFILE_V1, 300)
