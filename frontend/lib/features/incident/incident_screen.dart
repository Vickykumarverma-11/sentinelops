import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../data/sentinel_repository.dart';
import '../../models/incident.dart';
import '../../models/investigation.dart';
import '../../state/load_state.dart';
import '../../widgets/common.dart';
import '../dashboard/dashboard_screen.dart' show RunTile;
import '../../core/routes.dart';
import 'investigation_launcher.dart';

/// Incident details, the observable evidence summary, and investigation launch.
class IncidentScreen extends StatefulWidget {
  const IncidentScreen({
    super.key,
    required this.repository,
    required this.incidentId,
  });

  final SentinelRepository repository;
  final String incidentId;

  @override
  State<IncidentScreen> createState() => _IncidentScreenState();
}

class _IncidentScreenState extends State<IncidentScreen> {
  late final Loader<IncidentDetail> _detail = Loader(
    () => widget.repository.incident(widget.incidentId),
  );
  late final InvestigationLauncher _launcher = InvestigationLauncher(
    widget.repository,
  );
  Strategy _strategy = Strategy.rules;

  @override
  void initState() {
    super.initState();
    _detail.load();
  }

  @override
  void dispose() {
    _detail.dispose();
    _launcher.dispose();
    super.dispose();
  }

  Future<void> _openRun(String runId, [InvestigationRun? run]) async {
    await Navigator.of(context)
        .pushNamed<void>(Routes.investigation(runId), arguments: run);
    if (mounted) await _detail.load();
  }

  /// The server accepts the run at once; the run screen follows it to the end.
  Future<void> _start() async {
    final run = await _launcher.start(widget.incidentId, _strategy);
    if (run != null && mounted) await _openRun(run.runId, run);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: Text('Incident ${widget.incidentId}')),
    body: ListenableBuilder(
      listenable: _detail,
      builder: (context, _) => LoadStateView(
        state: _detail.state,
        onRetry: _detail.load,
        builder: (context, detail) => LayoutBuilder(
          builder: (context, constraints) {
            final wide = constraints.maxWidth >= 960;
            final left = [_Header(detail.incident), _EvidenceCard(detail)];
            final right = [_launchCard(detail), _recentRuns(detail)];
            if (!wide) return PageBody(children: [...left, ...right]);
            return Align(
              alignment: Alignment.topCenter,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 1200),
                child: SingleChildScrollView(
                  padding: const EdgeInsets.all(16),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Expanded(flex: 3, child: Column(children: left)),
                      const SizedBox(width: 16),
                      Expanded(flex: 2, child: Column(children: right)),
                    ],
                  ),
                ),
              ),
            );
          },
        ),
      ),
    ),
  );

  Widget _launchCard(IncidentDetail detail) => ListenableBuilder(
    listenable: _launcher,
    builder: (context, _) {
      final running = _launcher.isStarting;
      final active = detail.recentRuns.where((r) => r.verdict.isActive);
      final selected = detail.strategies
          .where((s) => s.strategy == _strategy)
          .firstOrNull;
      return SectionCard(
        title: 'Investigate',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SegmentedButton<Strategy>(
              segments: [
                for (final info in detail.strategies)
                  ButtonSegment(
                    value: info.strategy,
                    label: Text(info.label),
                    icon: Icon(
                      info.requiresModel
                          ? Icons.psychology_outlined
                          : Icons.rule,
                    ),
                  ),
              ],
              selected: {_strategy},
              onSelectionChanged: running
                  ? null
                  : (value) => setState(() => _strategy = value.first),
            ),
            if (selected != null) ...[
              const SizedBox(height: 8),
              Text(
                '${selected.investigator}: ${selected.description}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
            const SizedBox(height: 16),
            FilledButton.icon(
              key: const Key('start-investigation'),
              onPressed: running ? null : _start,
              icon: running
                  ? const SizedBox.square(
                      dimension: 16,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.play_arrow),
              label: Text(running ? 'Starting…' : 'Start investigation'),
            ),
            for (final run in active) ...[
              const SizedBox(height: 12),
              OutlinedButton.icon(
                key: Key('active-run-${run.runId}'),
                onPressed: () => _openRun(run.runId),
                icon: const Icon(Icons.hourglass_top),
                label: Text(
                  'Open the ${run.verdict.label.toLowerCase()} '
                  '${run.strategy == Strategy.ai ? 'AI' : 'rules'} investigation',
                ),
              ),
            ],
            if (_launcher.error case final error?) ...[
              const SizedBox(height: 12),
              Container(
                padding: const EdgeInsets.all(12),
                color: Theme.of(context).colorScheme.errorContainer,
                child: Text(
                  'Could not start the investigation: ${error.message}',
                  style: TextStyle(
                    color: Theme.of(context).colorScheme.onErrorContainer,
                  ),
                ),
              ),
            ],
          ],
        ),
      );
    },
  );

  Widget _recentRuns(IncidentDetail detail) => SectionCard(
    title: 'Investigations of this incident',
    child: detail.recentRuns.isEmpty
        ? const EmptyState(
            icon: Icons.manage_search,
            message: 'Not investigated yet.',
          )
        : Column(
            children: [
              for (final run in detail.recentRuns)
                RunTile(run: run, onTap: () => _openRun(run.runId)),
            ],
          ),
  );
}

class _Header extends StatelessWidget {
  const _Header(this.incident);

  final IncidentSummary incident;

  @override
  Widget build(BuildContext context) => SectionCard(
    title: incident.title,
    trailing: SeverityPill(incident.severity),
    child: Column(
      children: [
        InfoRow('Incident ID', incident.incidentId),
        InfoRow('Status', incident.status),
        InfoRow('Reported service', incident.reportedServiceId),
        InfoRow('Detected', formatUtc(incident.detectedAt)),
        InfoRow(
          'Time window',
          '${formatUtc(incident.windowStart)} → ${formatUtc(incident.windowEnd)}',
        ),
      ],
    ),
  );
}

class _EvidenceCard extends StatelessWidget {
  const _EvidenceCard(this.detail);

  final IncidentDetail detail;

  @override
  Widget build(BuildContext context) {
    final evidence = detail.evidence;
    final counts = evidence.counts;
    return SectionCard(
      title: 'Available evidence',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              Chip(label: Text('${counts.total} records')),
              Chip(label: Text('${counts.healthChecks} health checks')),
              Chip(label: Text('${counts.logEvents} log events')),
              Chip(label: Text('${counts.metricSnapshots} metric snapshots')),
            ],
          ),
          const SizedBox(height: 8),
          InfoRow(
            'Observed between',
            '${formatUtc(evidence.firstObservedAt)} → ${formatUtc(evidence.lastObservedAt)}',
          ),
          InfoRow(
            'Log levels',
            evidence.logLevels.entries
                .where((e) => e.value > 0)
                .map((e) => '${e.key} ${e.value}')
                .join(' · '),
          ),
          const SizedBox(height: 12),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: DataTable(
              headingRowHeight: 36,
              dataRowMinHeight: 32,
              dataRowMaxHeight: 40,
              columns: const [
                DataColumn(label: Text('Service')),
                DataColumn(label: Text('Kind')),
                DataColumn(label: Text('Health'), numeric: true),
                DataColumn(label: Text('Logs'), numeric: true),
                DataColumn(label: Text('Metrics'), numeric: true),
              ],
              rows: [
                for (final s in evidence.byService)
                  DataRow(
                    cells: [
                      DataCell(Text(s.serviceId)),
                      DataCell(Text(s.kind)),
                      DataCell(Text('${s.counts.healthChecks}')),
                      DataCell(Text('${s.counts.logEvents}')),
                      DataCell(Text('${s.counts.metricSnapshots}')),
                    ],
                  ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          Text('Dependencies', style: Theme.of(context).textTheme.titleSmall),
          const SizedBox(height: 4),
          for (final d in detail.dependencies)
            Text(
              '${d.sourceId} → ${d.targetId}  (${d.kind}, ${d.criticality})',
              style: Theme.of(context).textTheme.bodySmall,
            ),
        ],
      ),
    );
  }
}
