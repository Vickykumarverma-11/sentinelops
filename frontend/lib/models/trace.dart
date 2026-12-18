import '../core/json.dart';

enum TraceEventKind {
  toolCall('tool_call', 'Tool call'),
  modelTurn('model_turn', 'Model turn'),
  candidateAnalysis('candidate_analysis', 'Evidence collection'),
  ruleEvaluation('rule_evaluation', 'Rule evaluation'),
  claimConstruction('claim_construction', 'Claim construction'),
  proposedDiagnosis('proposed_diagnosis', 'Proposed diagnosis'),
  validation('validation', 'Validation'),
  finalDecision('final_decision', 'Final decision'),
  runError('run_error', 'Run stopped'),
  unknown('unknown', 'Event');

  const TraceEventKind(this.wire, this.label);

  final String wire;
  final String label;

  static TraceEventKind parse(String value) => values.firstWhere(
    (k) => k.wire == value,
    orElse: () => TraceEventKind.unknown,
  );
}

class TraceDetail {
  const TraceDetail(this.label, this.value);

  final String label;
  final String value;
}

class TraceEvent {
  const TraceEvent({
    required this.sequence,
    required this.kind,
    required this.isModel,
    required this.title,
    required this.summary,
    required this.status,
    required this.evidenceIds,
    required this.evidenceCount,
    required this.details,
  });

  factory TraceEvent.fromJson(JsonReader json) {
    final actor = json.string('actor');
    if (actor != 'model' && actor != 'deterministic') {
      throw FormatException('${json.path}.actor: unknown actor "$actor"');
    }
    return TraceEvent(
      sequence: json.integer('sequence'),
      kind: TraceEventKind.parse(json.string('kind')),
      isModel: actor == 'model',
      title: json.string('title'),
      summary: json.string('summary'),
      status: json.string('status'),
      evidenceIds: json.strings('evidence_ids'),
      evidenceCount: json.integer('evidence_count'),
      details: json.list(
        'details',
        (d) => TraceDetail(d.string('label'), d.string('value')),
      ),
    );
  }

  final int sequence;
  final TraceEventKind kind;
  final bool isModel;
  final String title;
  final String summary;
  final String status;
  final List<String> evidenceIds;
  final int evidenceCount;
  final List<TraceDetail> details;
}

class CandidateView {
  const CandidateView({
    required this.candidateId,
    required this.category,
    required this.componentId,
    required this.anchored,
    required this.rulesDecision,
    required this.rulesDetail,
    required this.groupAssessments,
    required this.supportingFacts,
    required this.contradictingFacts,
  });

  factory CandidateView.fromJson(JsonReader json) => CandidateView(
    candidateId: json.string('candidate_id'),
    category: json.string('category'),
    componentId: json.string('component_id'),
    anchored: json.boolean('anchored'),
    rulesDecision: json.string('rules_decision'),
    rulesDetail: json.string('rules_detail'),
    groupAssessments: {
      for (final g in json.list(
        'group_assessments',
        (j) => MapEntry(j.string('signal_group'), j.string('assessment')),
      ))
        g.key: g.value,
    },
    supportingFacts: json.integer('supporting_facts'),
    contradictingFacts: json.integer('contradicting_facts'),
  );

  final String candidateId;
  final String category;
  final String componentId;
  final bool anchored;
  final String rulesDecision;
  final String rulesDetail;
  final Map<String, String> groupAssessments;
  final int supportingFacts;
  final int contradictingFacts;
}

/// A model's review of a candidate: its opinion, never a validated finding.
class ReviewView {
  const ReviewView({
    required this.candidateId,
    required this.verdict,
    required this.nextStep,
    required this.recommendation,
    required this.requestedTool,
    required this.claimCount,
    required this.reasoning,
    required this.acceptedByHarness,
    required this.problems,
  });

  factory ReviewView.fromJson(JsonReader json) => ReviewView(
    candidateId: json.string('candidate_id'),
    verdict: json.string('verdict'),
    nextStep: json.string('next_step'),
    recommendation: json.string('recommendation'),
    requestedTool: json.stringOrNull('requested_tool'),
    claimCount: json.integer('claim_count'),
    reasoning: json.string('reasoning'),
    acceptedByHarness: json.boolean('accepted_by_harness'),
    problems: json.strings('problems'),
  );

  final String candidateId;
  final String verdict;
  final String nextStep;
  final String recommendation;
  final String? requestedTool;
  final int claimCount;
  final String reasoning;
  final bool acceptedByHarness;
  final List<String> problems;
}

class InvestigationTrace {
  const InvestigationTrace({
    required this.runId,
    required this.runStatus,
    required this.complete,
    required this.investigationId,
    required this.investigator,
    required this.finalOutcome,
    required this.ordering,
    required this.events,
    required this.candidates,
    required this.reviews,
    required this.modelName,
    required this.counts,
  });

  factory InvestigationTrace.fromJson(JsonReader json) => InvestigationTrace(
    runId: json.string('run_id'),
    runStatus: json.string('run_status'),
    complete: json.boolean('complete'),
    investigationId: json.stringOrNull('investigation_id'),
    investigator: json.stringOrNull('investigator'),
    finalOutcome: json.stringOrNull('final_outcome'),
    ordering: json.string('ordering'),
    events: json.list('events', TraceEvent.fromJson),
    candidates: json.list('candidates', CandidateView.fromJson),
    reviews: json.list('reviews', ReviewView.fromJson),
    modelName: json.objectOrNull('model_settings')?.string('name'),
    counts: json.intMap('counts'),
  );

  final String runId;
  final String runStatus;

  /// False: the steps recorded so far by a running or stopped run, no result.
  final bool complete;
  final String? investigationId;
  final String? investigator;
  final String? finalOutcome;
  final String ordering;
  final List<TraceEvent> events;
  final List<CandidateView> candidates;
  final List<ReviewView> reviews;
  final String? modelName;
  final Map<String, int> counts;
}
