import '../core/json.dart';

enum Strategy {
  rules('rules'),
  ai('ai');

  const Strategy(this.wire);

  final String wire;

  static Strategy parse(String value) => Strategy.values.firstWhere(
    (s) => s.wire == value,
    orElse: () => throw FormatException('unknown strategy "$value"'),
  );
}

/// What a run amounts to. Diagnosed is only ever set by the server for a
/// root cause the deterministic validator accepted.
enum Verdict {
  queued('queued', 'Queued'),
  running('running', 'Running'),
  diagnosed('diagnosed', 'Diagnosed'),
  abstained('abstained', 'Abstained'),
  failed('failed', 'Failed'),
  modelUnavailable('model_unavailable', 'Model unavailable'),
  error('error', 'Run error'),
  unknown('unknown', 'Unknown');

  const Verdict(this.wire, this.label);

  final String wire;
  final String label;

  static Verdict parse(String value) => Verdict.values.firstWhere(
    (v) => v.wire == value,
    orElse: () => Verdict.unknown,
  );

  bool get isActive => this == queued || this == running;
}

class RunBrief {
  const RunBrief({
    required this.runId,
    required this.strategy,
    required this.status,
    required this.verdict,
    required this.createdAt,
    required this.startedAt,
    required this.completedAt,
    this.incidentId,
    this.investigator,
  });

  factory RunBrief.fromJson(JsonReader json) => RunBrief(
    runId: json.string('run_id'),
    strategy: Strategy.parse(json.string('strategy')),
    status: json.string('status'),
    verdict: Verdict.parse(json.string('verdict')),
    createdAt: json.dateTime('created_at'),
    startedAt: json.dateTimeOrNull('started_at'),
    completedAt: json.dateTimeOrNull('completed_at'),
    incidentId: json.stringOrNull('incident_id'),
    investigator: json.stringOrNull('investigator'),
  );

  final String runId;
  final Strategy strategy;
  final String status;
  final Verdict verdict;
  final DateTime createdAt;
  final DateTime? startedAt; // null while queued
  final DateTime? completedAt;
  final String? incidentId; // set in run lists
  final String? investigator;
}

class Diagnosis {
  const Diagnosis({required this.category, required this.componentId});

  factory Diagnosis.fromJson(JsonReader json) => Diagnosis(
    category: json.string('category'),
    componentId: json.string('component_id'),
  );

  final String category;
  final String componentId;
}

class ConfidenceBasis {
  const ConfidenceBasis({
    required this.signalGroupsTotal,
    required this.supportedGroups,
    required this.contradictingGroups,
    required this.uniqueClaims,
    required this.validClaims,
  });

  factory ConfidenceBasis.fromJson(JsonReader json) => ConfidenceBasis(
    signalGroupsTotal: json.integer('signal_groups_total'),
    supportedGroups: json.integer('supported_groups'),
    contradictingGroups: json.integer('contradicting_groups'),
    uniqueClaims: json.integer('unique_claims'),
    validClaims: json.integer('valid_claims'),
  );

  final int signalGroupsTotal;
  final int supportedGroups;
  final int contradictingGroups;
  final int uniqueClaims;
  final int validClaims;
}

class Confidence {
  const Confidence({
    required this.score,
    required this.interpretation,
    required this.basis,
  });

  factory Confidence.fromJson(JsonReader json) => Confidence(
    score: json.number('score'),
    interpretation: json.string('interpretation'),
    basis: ConfidenceBasis.fromJson(json.object('basis')),
  );

  final double score;
  final String interpretation;
  final ConfidenceBasis basis;
}

class RunError {
  const RunError({required this.code, required this.message});

  factory RunError.fromJson(JsonReader json) =>
      RunError(code: json.string('code'), message: json.string('message'));

  final String code;
  final String message;
}

class ModelInfo {
  const ModelInfo({required this.runtime, required this.name});

  factory ModelInfo.fromJson(JsonReader json) =>
      ModelInfo(runtime: json.string('runtime'), name: json.string('name'));

  final String runtime;
  final String name;
}

/// Counts of what a run has recorded so far (no content).
class RunProgress {
  const RunProgress({required this.toolCalls, required this.modelTurns});

  factory RunProgress.fromJson(JsonReader json) => RunProgress(
    toolCalls: json.integer('tool_calls'),
    modelTurns: json.integer('model_turns'),
  );

  final int toolCalls;
  final int modelTurns;

  @override
  bool operator ==(Object other) =>
      other is RunProgress &&
      other.toolCalls == toolCalls &&
      other.modelTurns == modelTurns;

  @override
  int get hashCode => Object.hash(toolCalls, modelTurns);
}

class InvestigationRun {
  const InvestigationRun({
    required this.runId,
    required this.incidentId,
    required this.strategy,
    required this.investigator,
    required this.investigationId,
    required this.status,
    required this.verdict,
    required this.terminal,
    required this.createdAt,
    required this.startedAt,
    required this.completedAt,
    required this.durationMs,
    required this.elapsedMs,
    required this.pollAfterMs,
    required this.progress,
    required this.outcome,
    required this.diagnosis,
    required this.confidence,
    required this.explanation,
    required this.supportingEvidenceIds,
    required this.contradictingEvidenceIds,
    required this.abstentionReason,
    required this.failureReason,
    required this.error,
    required this.model,
    required this.traceAvailable,
    required this.traceComplete,
  });

  factory InvestigationRun.fromJson(JsonReader json) {
    final outcome = json.stringOrNull('outcome');
    final diagnosis = json.objectOrNull('diagnosis');
    // Defence in depth: a diagnosis is shown only for a diagnosed outcome.
    if (diagnosis != null && outcome != 'diagnosed') {
      throw FormatException(
        '${json.path}: a diagnosis requires the outcome "diagnosed"',
      );
    }
    return InvestigationRun(
      runId: json.string('run_id'),
      incidentId: json.string('incident_id'),
      strategy: Strategy.parse(json.string('strategy')),
      investigator: json.stringOrNull('investigator'),
      investigationId: json.stringOrNull('investigation_id'),
      status: json.string('status'),
      verdict: Verdict.parse(json.string('verdict')),
      terminal: json.boolean('terminal'),
      createdAt: json.dateTime('created_at'),
      startedAt: json.dateTimeOrNull('started_at'),
      completedAt: json.dateTimeOrNull('completed_at'),
      durationMs: json.numberOrNull('duration_ms'),
      elapsedMs: json.numberOrNull('elapsed_ms'),
      pollAfterMs: json.numberOrNull('poll_after_ms')?.round(),
      progress: RunProgress.fromJson(json.object('progress')),
      outcome: outcome,
      diagnosis: diagnosis == null ? null : Diagnosis.fromJson(diagnosis),
      confidence: json.has('confidence')
          ? Confidence.fromJson(json.object('confidence'))
          : null,
      explanation: json.stringOrNull('explanation'),
      supportingEvidenceIds: json.strings('supporting_evidence_ids'),
      contradictingEvidenceIds: json.strings('contradicting_evidence_ids'),
      abstentionReason: json.stringOrNull('abstention_reason'),
      failureReason: json.stringOrNull('failure_reason'),
      error: json.has('error') ? RunError.fromJson(json.object('error')) : null,
      model: json.has('model')
          ? ModelInfo.fromJson(json.object('model'))
          : null,
      traceAvailable: json.boolean('trace_available'),
      traceComplete: json.boolean('trace_complete'),
    );
  }

  final String runId;
  final String incidentId;
  final Strategy strategy;
  final String? investigator;
  final String? investigationId;
  final String status;
  final Verdict verdict;

  /// Completed or error: the server will not change this run again.
  final bool terminal;
  final DateTime createdAt;
  final DateTime? startedAt; // null while queued
  final DateTime? completedAt;
  final double? durationMs;

  /// Server-measured time since the start (the duration once terminal).
  final double? elapsedMs;

  /// The server's suggested wait before the next poll; null when terminal.
  final int? pollAfterMs;
  final RunProgress progress;
  final String? outcome;
  final Diagnosis? diagnosis;
  final Confidence? confidence;
  final String? explanation;
  final List<String> supportingEvidenceIds;
  final List<String> contradictingEvidenceIds;
  final String? abstentionReason;
  final String? failureReason;
  final RunError? error;
  final ModelInfo? model;
  final bool traceAvailable;

  /// The full trace of a completed run (otherwise partial, or none).
  final bool traceComplete;
}
