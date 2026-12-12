"""Named, immutable log profile (M8.2).

A ``LogProfile`` holds the few numbers that shape *how* observable occurrences
are logged. It holds no fault parameter and nothing hidden: every count and
timestamp still comes from the observable metric effects and the healthy
baseline (decision L4).

- ``first_n_individual``: occurrences of one stream logged as individual events
  before the rest are aggregated into periodic summaries (DOMAIN_MODEL.md §3.3,
  "after the first N occurrences the caller logs a periodic summary").
- ``summary_interval_s``: length of the summary intervals for occurrence streams.
- ``background_interval_s``: length of the background request summary intervals.

Both intervals are anchored at ``window_start`` and must be whole multiples of
the metric sampling interval, so every summary boundary is also a metric sample
time. That multiple rule needs the sampling interval and is checked when logs
are planned (``validate_profile_intervals``).

**Documented deviation (M8.2 decision 7–8):** DOMAIN_MODEL.md §3.3 calls N a
scenario parameter. In M8.2, N is a parameter of the named profile
``log-profile-v1`` and ``ScenarioDefinition`` has no override. The profile used
by a run is kept on the run's hidden side (``SimulationRun.log_profile``).
"""

from datetime import timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, Strict, StringConstraints

from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.simulation.log_specs.errors import LogPlanningError

# An interval longer than the longest incident window could never close inside it.
MAX_LOG_INTERVAL_S = int(MAX_INCIDENT_WINDOW.total_seconds())

LogIntervalSeconds = Annotated[int, Strict(), Field(ge=1, le=MAX_LOG_INTERVAL_S)]


class LogProfile(BaseModel):
    """How occurrences are logged: first-N individual events, then summaries."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$"),
    ]
    # 0 means summaries only. The upper bound is the per-incident LOG ID budget;
    # the whole run's budget is checked again when logs are planned.
    first_n_individual: Annotated[int, Strict(), Field(ge=0, le=MAX_EVIDENCE_SEQUENCE)]
    summary_interval_s: LogIntervalSeconds
    background_interval_s: LogIntervalSeconds


# log-profile-v1 (M8.2). Designed values, not measured ones:
# - 10 individual events per stream give concrete lines (error type, attributes,
#   trace IDs) while bounding untrusted text per incident (AI_INVESTIGATOR §7.2);
# - 300 s equals the metric generator's DEFAULT_SAMPLING_INTERVAL, so each
#   summary covers exactly the time between two metric samples.
LOG_PROFILE_V1 = LogProfile(
    name="log-profile-v1",
    first_n_individual=10,
    summary_interval_s=300,
    background_interval_s=300,
)


def validate_profile_intervals(profile: LogProfile, sampling_interval: timedelta) -> None:
    """Require both profile intervals to be whole multiples of ``sampling_interval``.

    Raises ``TypeError`` for wrong argument types and ``LogPlanningError`` for a
    sampling interval that is not a positive whole number of seconds or an
    interval that is not a multiple of it.
    """

    if not isinstance(profile, LogProfile):
        raise TypeError("profile must be a LogProfile")

    if not isinstance(sampling_interval, timedelta):
        raise TypeError("sampling_interval must be a timedelta")

    if sampling_interval <= timedelta(0) or sampling_interval.microseconds != 0:
        raise LogPlanningError("sampling_interval must be a positive whole number of seconds")

    sampling_seconds = int(sampling_interval.total_seconds())

    for field in ("summary_interval_s", "background_interval_s"):
        value = getattr(profile, field)

        if value % sampling_seconds != 0:
            raise LogPlanningError(
                f"{field} {value} s is not a whole multiple of the metric sampling "
                f"interval {sampling_seconds} s"
            )
