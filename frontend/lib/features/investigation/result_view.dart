import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../models/investigation.dart';
import '../../widgets/common.dart';

/// The outcome of a run. A root cause is shown only when the server reports a
/// validator-accepted diagnosis; every other ending says why there is none.
class ResultView extends StatelessWidget {
  const ResultView({super.key, required this.run, this.elapsed});

  final InvestigationRun run;

  /// The live elapsed time of an active run (ticks while it runs).
  final Duration? elapsed;

  @override
  Widget build(BuildContext context) => PageBody(
    children: [
      _VerdictBanner(run: run),
      if (!run.terminal) _ProgressCard(run: run, elapsed: elapsed),
      if (run.diagnosis case final diagnosis?)
        _DiagnosisCard(diagnosis, run.confidence),
      if (run.explanation case final explanation?)
        SectionCard(
          title: run.verdict == Verdict.diagnosed
              ? 'Evidence-backed explanation'
              : 'Explanation',
          child: ReadableText(explanation),
        ),
      if (run.outcome != null) _EvidenceCard(run),
      SectionCard(
        title: 'Run details',
        child: Column(
          children: [
            InfoRow('Run ID', run.runId),
            InfoRow('Incident', run.incidentId),
            InfoRow('Investigator', run.investigator ?? '—'),
            InfoRow('Strategy', run.strategy == Strategy.ai ? 'AI' : 'Rules'),
            if (run.model case final model?)
              InfoRow('Model', '${model.name} (${model.runtime})'),
            InfoRow('Investigation ID', run.investigationId ?? '—'),
            InfoRow('Accepted', formatUtc(run.createdAt)),
            InfoRow('Started', formatUtc(run.startedAt)),
            InfoRow('Completed', formatUtc(run.completedAt)),
            InfoRow('Duration', formatDuration(run.durationMs)),
          ],
        ),
      ),
    ],
  );
}

class _VerdictBanner extends StatelessWidget {
  const _VerdictBanner({required this.run});

  final InvestigationRun run;

  String get _headline => switch (run.verdict) {
    Verdict.diagnosed =>
      'Root cause diagnosed and accepted by the evidence validator',
    Verdict.abstained =>
      'The investigator abstained: no root cause is asserted',
    Verdict.failed => 'The investigation failed: no root cause is asserted',
    Verdict.modelUnavailable =>
      'The local AI model was unavailable: no root cause is asserted',
    Verdict.error => 'The run stopped before producing a result',
    Verdict.queued => 'The investigation is queued and will start shortly',
    Verdict.running => 'The investigation is running',
    Verdict.unknown => 'Unrecognised result',
  };

  String? get _reason {
    if (run.abstentionReason case final reason?) {
      return 'Reason: ${humanise(reason)}';
    }
    if (run.failureReason case final reason?) {
      return 'Failure reason: ${humanise(reason)}';
    }
    return run.error?.message;
  }

  @override
  Widget build(BuildContext context) {
    final style = verdictStyle(run.verdict);
    return Card(
      key: const Key('verdict-banner'),
      color: style.color.withValues(alpha: 0.08),
      margin: const EdgeInsets.only(bottom: 16),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          children: [
            Icon(style.icon, color: style.color, size: 36),
            const SizedBox(width: 16),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  VerdictPill(run.verdict),
                  const SizedBox(height: 6),
                  Text(
                    _headline,
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  if (_reason case final reason?) ...[
                    const SizedBox(height: 4),
                    Text(reason),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _DiagnosisCard extends StatelessWidget {
  const _DiagnosisCard(this.diagnosis, this.confidence);

  final Diagnosis diagnosis;
  final Confidence? confidence;

  @override
  Widget build(BuildContext context) {
    final c = confidence;
    return SectionCard(
      title: 'Accepted root cause',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          InfoRow('Category', humanise(diagnosis.category)),
          InfoRow('Affected component', diagnosis.componentId),
          if (c != null) ...[
            InfoRow('Confidence score', c.score.toStringAsFixed(2)),
            InfoRow(
              'Score basis',
              '${c.basis.supportedGroups} of ${c.basis.signalGroupsTotal} signal groups support · '
                  '${c.basis.contradictingGroups} contradict · '
                  '${c.basis.validClaims}/${c.basis.uniqueClaims} claims valid',
            ),
            const SizedBox(height: 6),
            Text(
              c.interpretation,
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ],
      ),
    );
  }
}

class _EvidenceCard extends StatelessWidget {
  const _EvidenceCard(this.run);

  final InvestigationRun run;

  @override
  Widget build(BuildContext context) => SectionCard(
    title: 'Validated evidence',
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _IdList('Supporting evidence', run.supportingEvidenceIds),
        _IdList('Contradicting evidence', run.contradictingEvidenceIds),
      ],
    ),
  );
}

class _IdList extends StatelessWidget {
  const _IdList(this.label, this.ids);

  final String label;
  final List<String> ids;

  @override
  Widget build(BuildContext context) => ExpansionTile(
    tilePadding: EdgeInsets.zero,
    title: Text('$label (${ids.length})'),
    enabled: ids.isNotEmpty,
    children: [
      Align(
        alignment: Alignment.centerLeft,
        child: Wrap(
          spacing: 6,
          runSpacing: 6,
          children: [
            for (final id in ids)
              Chip(
                label: Text(
                  id,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                ),
              ),
          ],
        ),
      ),
    ],
  );
}

class _ProgressCard extends StatelessWidget {
  const _ProgressCard({required this.run, required this.elapsed});

  final InvestigationRun run;
  final Duration? elapsed;

  @override
  Widget build(BuildContext context) => SectionCard(
    title: 'Progress',
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const LinearProgressIndicator(key: Key('run-progress')),
        const SizedBox(height: 12),
        InfoRow(
          'Elapsed',
          run.startedAt == null ? 'Waiting to start' : formatElapsed(elapsed),
        ),
        InfoRow('Tool calls recorded', '${run.progress.toolCalls}'),
        if (run.strategy == Strategy.ai)
          InfoRow('Model turns recorded', '${run.progress.modelTurns}'),
        const SizedBox(height: 8),
        Text(
          run.strategy == Strategy.ai
              ? 'The local model is reviewing the evidence; this can take several '
                    'minutes. The run continues on the server: you can leave or '
                    'refresh this page and come back to it.'
              : 'The rules investigator usually finishes in well under a second.',
          style: Theme.of(context).textTheme.bodySmall,
        ),
      ],
    ),
  );
}
