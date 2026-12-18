import '../core/json.dart';
import 'investigation.dart';

class StrategyInfo {
  const StrategyInfo({
    required this.strategy,
    required this.investigator,
    required this.label,
    required this.description,
    required this.requiresModel,
  });

  factory StrategyInfo.fromJson(JsonReader json) => StrategyInfo(
    strategy: Strategy.parse(json.string('id')),
    investigator: json.string('investigator'),
    label: json.string('label'),
    description: json.string('description'),
    requiresModel: json.boolean('requires_model'),
  );

  final Strategy strategy;
  final String investigator;
  final String label;
  final String description;
  final bool requiresModel;
}

class IncidentSummary {
  const IncidentSummary({
    required this.incidentId,
    required this.title,
    required this.severity,
    required this.status,
    required this.reportedServiceId,
    required this.detectedAt,
    required this.windowStart,
    required this.windowEnd,
    required this.availableStrategies,
    required this.latestRun,
  });

  factory IncidentSummary.fromJson(JsonReader json) => IncidentSummary(
    incidentId: json.string('incident_id'),
    title: json.string('title'),
    severity: json.string('severity'),
    status: json.string('status'),
    reportedServiceId: json.string('reported_service_id'),
    detectedAt: json.dateTime('detected_at'),
    windowStart: json.dateTime('window_start'),
    windowEnd: json.dateTime('window_end'),
    availableStrategies: json
        .strings('available_strategies')
        .map(Strategy.parse)
        .toList(),
    latestRun: json.has('latest_run')
        ? RunBrief.fromJson(json.object('latest_run'))
        : null,
  );

  final String incidentId;
  final String title;
  final String severity;
  final String status;
  final String reportedServiceId;
  final DateTime detectedAt;
  final DateTime windowStart;
  final DateTime windowEnd;
  final List<Strategy> availableStrategies;
  final RunBrief? latestRun;
}

class IncidentList {
  const IncidentList({required this.incidents, required this.strategies});

  factory IncidentList.fromJson(JsonReader json) => IncidentList(
    incidents: json.list('incidents', IncidentSummary.fromJson),
    strategies: json.list('strategies', StrategyInfo.fromJson),
  );

  final List<IncidentSummary> incidents;
  final List<StrategyInfo> strategies;
}

class EvidenceCounts {
  const EvidenceCounts({
    required this.metricSnapshots,
    required this.logEvents,
    required this.healthChecks,
    required this.total,
  });

  factory EvidenceCounts.fromJson(JsonReader json) => EvidenceCounts(
    metricSnapshots: json.integer('metric_snapshots'),
    logEvents: json.integer('log_events'),
    healthChecks: json.integer('health_checks'),
    total: json.integer('total'),
  );

  final int metricSnapshots;
  final int logEvents;
  final int healthChecks;
  final int total;
}

class ServiceEvidence {
  const ServiceEvidence({
    required this.serviceId,
    required this.displayName,
    required this.kind,
    required this.counts,
  });

  factory ServiceEvidence.fromJson(JsonReader json) {
    final metrics = json.integer('metric_snapshots');
    final logs = json.integer('log_events');
    final checks = json.integer('health_checks');
    return ServiceEvidence(
      serviceId: json.string('service_id'),
      displayName: json.string('display_name'),
      kind: json.string('kind'),
      counts: EvidenceCounts(
        metricSnapshots: metrics,
        logEvents: logs,
        healthChecks: checks,
        total: metrics + logs + checks,
      ),
    );
  }

  final String serviceId;
  final String displayName;
  final String kind;
  final EvidenceCounts counts;
}

class EvidenceSummary {
  const EvidenceSummary({
    required this.counts,
    required this.byService,
    required this.logLevels,
    required this.firstObservedAt,
    required this.lastObservedAt,
  });

  factory EvidenceSummary.fromJson(JsonReader json) => EvidenceSummary(
    counts: EvidenceCounts.fromJson(json.object('counts')),
    byService: json.list('by_service', ServiceEvidence.fromJson),
    logLevels: {
      for (final level in json.list(
        'log_levels',
        (j) => MapEntry(j.string('level'), j.integer('count')),
      ))
        level.key: level.value,
    },
    firstObservedAt: json.dateTimeOrNull('first_observed_at'),
    lastObservedAt: json.dateTimeOrNull('last_observed_at'),
  );

  final EvidenceCounts counts;
  final List<ServiceEvidence> byService;
  final Map<String, int> logLevels;
  final DateTime? firstObservedAt;
  final DateTime? lastObservedAt;
}

class TopologyEdge {
  const TopologyEdge({
    required this.sourceId,
    required this.targetId,
    required this.kind,
    required this.criticality,
  });

  factory TopologyEdge.fromJson(JsonReader json) => TopologyEdge(
    sourceId: json.string('source_id'),
    targetId: json.string('target_id'),
    kind: json.string('kind'),
    criticality: json.string('criticality'),
  );

  final String sourceId;
  final String targetId;
  final String kind;
  final String criticality;
}

class IncidentDetail {
  const IncidentDetail({
    required this.incident,
    required this.evidence,
    required this.dependencies,
    required this.recentRuns,
    required this.strategies,
  });

  factory IncidentDetail.fromJson(JsonReader json) => IncidentDetail(
    incident: IncidentSummary.fromJson(json.object('incident')),
    evidence: EvidenceSummary.fromJson(json.object('evidence')),
    dependencies: json
        .object('topology')
        .list('dependencies', TopologyEdge.fromJson),
    recentRuns: json.list('recent_runs', RunBrief.fromJson),
    strategies: json.list('strategies', StrategyInfo.fromJson),
  );

  final IncidentSummary incident;
  final EvidenceSummary evidence;
  final List<TopologyEdge> dependencies;
  final List<RunBrief> recentRuns;
  final List<StrategyInfo> strategies;
}
