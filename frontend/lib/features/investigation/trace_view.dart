import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../models/trace.dart';
import '../../widgets/common.dart';

enum _Filter { all, deterministic, model }

/// The recorded trace, in execution order. Model turns and deterministic steps
/// are labelled apart; model text is shown as the model's unverified words.
class TraceView extends StatefulWidget {
  const TraceView({super.key, required this.trace});

  final InvestigationTrace trace;

  @override
  State<TraceView> createState() => _TraceViewState();
}

class _TraceViewState extends State<TraceView> {
  _Filter _filter = _Filter.all;

  @override
  Widget build(BuildContext context) {
    final trace = widget.trace;
    final events = trace.events.where(
      (e) => switch (_filter) {
        _Filter.all => true,
        _Filter.deterministic => !e.isModel,
        _Filter.model => e.isModel,
      },
    );
    return PageBody(
      children: [
        SectionCard(
          title: 'Agent trace · ${trace.investigator ?? 'not started'}',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (!trace.complete) ...[
                Container(
                  key: const Key('partial-trace-notice'),
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  color: Theme.of(context).colorScheme.secondaryContainer,
                  child: Text(
                    trace.runStatus == 'error'
                        ? 'Partial trace: the steps recorded before this run stopped. '
                              'There is no result.'
                        : 'Partial trace: the steps recorded so far. It updates while '
                              'the investigation runs.',
                  ),
                ),
                const SizedBox(height: 12),
              ],
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final entry in trace.counts.entries)
                    Chip(label: Text('${humanise(entry.key)}: ${entry.value}')),
                  if (trace.modelName != null)
                    Chip(label: Text('Model: ${trace.modelName}')),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                trace.ordering,
                style: Theme.of(context).textTheme.bodySmall,
              ),
              const SizedBox(height: 12),
              SegmentedButton<_Filter>(
                segments: const [
                  ButtonSegment(
                    value: _Filter.all,
                    label: Text('All', key: Key('trace-filter-all')),
                  ),
                  ButtonSegment(
                    value: _Filter.deterministic,
                    label: Text(
                      'Deterministic',
                      key: Key('trace-filter-deterministic'),
                    ),
                    icon: Icon(Icons.settings_suggest_outlined),
                  ),
                  ButtonSegment(
                    value: _Filter.model,
                    label: Text('Model', key: Key('trace-filter-model')),
                    icon: Icon(Icons.psychology_outlined),
                  ),
                ],
                selected: {_filter},
                onSelectionChanged: (v) => setState(() => _filter = v.first),
              ),
            ],
          ),
        ),
        if (trace.candidates.isNotEmpty) _CandidatesCard(trace),
        Card(
          margin: const EdgeInsets.only(bottom: 16),
          child: Column(
            children: [
              for (final event in events) TraceEventTile(event: event),
            ],
          ),
        ),
      ],
    );
  }
}

class _CandidatesCard extends StatelessWidget {
  const _CandidatesCard(this.trace);

  final InvestigationTrace trace;

  @override
  Widget build(BuildContext context) => SectionCard(
    title: 'Candidates and model reviews',
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final c in trace.candidates)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              '${c.candidateId}: ${humanise(c.category)} on ${c.componentId} · rules '
              'decision: ${c.rulesDecision} · ${c.supportingFacts} supporting / '
              '${c.contradictingFacts} contradicting facts',
            ),
          ),
        const Divider(),
        Text(
          'Reviews are the model\'s opinions. They count only through claims that the '
          'deterministic constructor builds and the validator accepts.',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: 8),
        for (final (i, r) in trace.reviews.indexed)
          ListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            leading: const Icon(Icons.psychology_outlined),
            title: Text(
              'Review ${i + 1} of ${r.candidateId}: ${r.verdict}, next step '
              '${humanise(r.nextStep).toLowerCase()}'
              '${r.requestedTool == null ? '' : ' (${r.requestedTool})'}',
            ),
            subtitle: Text(
              'Model reasoning (unverified): ${r.reasoning}'
              '${r.acceptedByHarness ? '' : '\nRefused by the harness: ${r.problems.join('; ')}'}',
            ),
          ),
      ],
    ),
  );
}

class TraceEventTile extends StatelessWidget {
  const TraceEventTile({super.key, required this.event});

  final TraceEvent event;

  static IconData _icon(TraceEventKind kind) => switch (kind) {
    TraceEventKind.toolCall => Icons.build_outlined,
    TraceEventKind.modelTurn => Icons.psychology_outlined,
    TraceEventKind.candidateAnalysis => Icons.inventory_2_outlined,
    TraceEventKind.ruleEvaluation => Icons.rule,
    TraceEventKind.claimConstruction => Icons.construction,
    TraceEventKind.proposedDiagnosis => Icons.lightbulb_outline,
    TraceEventKind.validation => Icons.verified_user_outlined,
    TraceEventKind.finalDecision => Icons.flag_outlined,
    TraceEventKind.runError => Icons.report_outlined,
    TraceEventKind.unknown => Icons.circle_outlined,
  };

  Color _statusColor() => switch (event.status) {
    'accepted' => Colors.green.shade700,
    'rejected' || 'error' => Colors.red.shade700,
    'ok' => Colors.blueGrey,
    _ => Colors.indigo,
  };

  @override
  Widget build(BuildContext context) {
    final actorColor = event.isModel
        ? Colors.purple.shade600
        : Colors.teal.shade700;
    return ExpansionTile(
      key: ValueKey('trace-event-${event.sequence}'),
      leading: CircleAvatar(
        radius: 16,
        backgroundColor: actorColor.withValues(alpha: 0.12),
        child: Icon(_icon(event.kind), size: 18, color: actorColor),
      ),
      title: Row(
        children: [
          Text(
            '#${event.sequence}  ',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          Expanded(child: Text(event.title)),
          Pill(
            label: event.isModel ? 'Model' : 'Deterministic',
            color: actorColor,
          ),
          const SizedBox(width: 6),
          Pill(label: event.status, color: _statusColor()),
        ],
      ),
      subtitle: Text(
        '${event.kind.label} · ${event.summary}',
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      childrenPadding: const EdgeInsets.fromLTRB(72, 0, 16, 16),
      expandedCrossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ReadableText(event.summary),
        const SizedBox(height: 8),
        for (final d in event.details) InfoRow(d.label, d.value),
        if (event.evidenceCount > 0) ...[
          const SizedBox(height: 8),
          Text(
            'Evidence referenced: ${event.evidenceCount}'
            '${event.evidenceCount > event.evidenceIds.length ? ' (first ${event.evidenceIds.length} shown)' : ''}',
            style: Theme.of(context).textTheme.bodySmall,
          ),
          const SizedBox(height: 4),
          ReadableText(
            event.evidenceIds.join(', '),
            style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
          ),
        ],
      ],
    );
  }
}
