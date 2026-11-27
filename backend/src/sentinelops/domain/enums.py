from enum import StrEnum


class Severity(StrEnum):
    SEV1 = "sev1"
    SEV2 = "sev2"
    SEV3 = "sev3"
    SEV4 = "sev4"


class IncidentStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    DIAGNOSED = "diagnosed"
    INCONCLUSIVE = "inconclusive"
    RESOLVED = "resolved"


class ServiceKind(StrEnum):
    APPLICATION = "application"
    DATABASE = "database"
    CACHE = "cache"


class DependencyKind(StrEnum):
    SYNC_RPC = "sync_rpc"
    DATABASE = "database"
    CACHE = "cache"


class Criticality(StrEnum):
    HARD = "hard"
    SOFT = "soft"
