import 'package:flutter/material.dart';

import '../../core/format.dart';
import '../../data/sentinel_repository.dart';
import '../../models/health.dart';
import '../../models/incident.dart';
import '../../models/investigation.dart';
import '../../state/load_state.dart';
import '../../widgets/common.dart';
import '../incident/incident_screen.dart';
import '../investigation/investigation_screen.dart';

typedef DashboardData = ({IncidentList incidents, List<RunBrief> runs});

/// Incident list, recent investigations and service health, all from the API.
class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key, required this.repository});

  final SentinelRepository repository;

  static const recentLimit = 10;

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  late final Loader<DashboardData> _data = Loader(() async {
    final results = await Future.wait([
      widget.repository.incidents(),
      widget.repository.recentRuns(limit: DashboardScreen.recentLimit),
    ]);
    return (
      incidents: results[0] as IncidentList,
      runs: results[1] as List<RunBrief>,
    );
  });
  late final Loader<Health> _health = Loader(widget.repository.health);

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  void _refresh() {
    _data.load();
    _health.load();
  }

  @override
  void dispose() {
    _data.dispose();
    _health.dispose();
    super.dispose();
  }

  Future<void> _open(Widget screen) async {
    await Navigator.of(context)
        .push(MaterialPageRoute<void>(builder: (_) => screen));
    if (mounted) _refresh();
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('SentinelOps · Incident investigations'),
      actions: [
        ListenableBuilder(
          listenable: _health,
          builder: (_, _) => HealthChip(_health.state),
        ),
        IconButton(
          tooltip: 'Refresh',
          onPressed: _refresh,
          icon: const Icon(Icons.refresh),
        ),
        const SizedBox(width: 8),
      ],
    ),
    body: ListenableBuilder(
      listenable: _data,
      builder: (context, _) => LoadStateView(
        state: _data.state,
        onRetry: _refresh,
        builder: (context, data) => PageBody(
          children: [
            _Overview(data: data),
            SectionCard(
              title: 'Incidents',
              child: data.incidents.incidents.isEmpty
                  ? const EmptyState(
                      icon: Icons.inbox_outlined,
                      message: 'No incidents in the catalog. Run scripts/export_incidents.py.',
                    )
                  : Column(
                      children: [
                        for (final incident in data.incidents.incidents)
                          IncidentTile(
                            incident: incident,
                            onTap: () => _open(
                              IncidentScreen(
                                repository: widget.repository,
                                incidentId: incident.incidentId,
                              ),
                            ),
                          ),
                      ],
                    ),
            ),
            SectionCard(
              title: 'Recent investigations',
              child: data.runs.isEmpty
                  ? const EmptyState(
                      icon: Icons.manage_search,
                      message: 'No investigations yet. Open an incident to start one.',
                    )
                  : Column(
                      children: [
                        for (final run in data.runs)
                          RunTile(
                            run: run,
                            onTap: () => _open(
                              InvestigationScreen(
                                repository: widget.repository,
                                runId: run.runId,
                              ),
                            ),
                          ),
                      ],
                    ),
            ),
          ],
        ),
      ),
    ),
  );
}

class _Overview extends StatelessWidget {
  const _Overview({required this.data});

  final DashboardData data;

  @override
  Widget build(BuildContext context) {
    final runs = data.runs;
    int count(Verdict v) => runs.where((r) => r.verdict == v).length;
    final tiles = [
      ('Incidents available', '${data.incidents.incidents.length}'),
      ('Recent investigations', '${runs.length}'),
      ('Diagnosed', '${count(Verdict.diagnosed)}'),
      ('Abstained', '${count(Verdict.abstained)}'),
      (
        'Failed or unavailable',
        '${runs.length - count(Verdict.diagnosed) - count(Verdict.abstained)}',
      ),
    ];
    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 12,
            runSpacing: 12,
            children: [
              for (final (label, value) in tiles)
                _StatTile(label: label, value: value),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            'Run counts cover the ${DashboardScreen.recentLimit} most recent investigations.',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ],
      ),
    );
  }
}

class _StatTile extends StatelessWidget {
  const _StatTile({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => SizedBox(
    width: 200,
    child: Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(value, style: Theme.of(context).textTheme.headlineMedium),
            Text(label, style: Theme.of(context).textTheme.bodySmall),
          ],
        ),
      ),
    ),
  );
}

class HealthChip extends StatelessWidget {
  const HealthChip(this.state, {super.key});

  final LoadState<Health> state;

  @override
  Widget build(BuildContext context) {
    final (label, color, icon) = switch (state) {
      Loading<Health>() => ('Checking API…', Colors.grey, Icons.hourglass_top),
      LoadFailed<Health>() => (
        'API unreachable',
        Colors.red.shade700,
        Icons.cloud_off,
      ),
      Loaded<Health>(:final value) when !value.ok => (
        'API degraded',
        Colors.orange.shade800,
        Icons.warning_amber,
      ),
      Loaded<Health>(:final value) when value.model.available => (
        'API online · AI model ready',
        Colors.green.shade700,
        Icons.check_circle,
      ),
      Loaded<Health>() => (
        'API online · AI model unavailable',
        Colors.blueGrey,
        Icons.power_off,
      ),
    };
    return Pill(label: label, color: color, icon: icon);
  }
}

class IncidentTile extends StatelessWidget {
  const IncidentTile({super.key, required this.incident, required this.onTap});

  final IncidentSummary incident;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => ListTile(
    contentPadding: EdgeInsets.zero,
    onTap: onTap,
    leading: SeverityPill(incident.severity),
    title: Text(incident.title),
    subtitle: Text(
      '${incident.incidentId} · ${incident.reportedServiceId} · detected '
      '${formatUtc(incident.detectedAt)} · status ${incident.status}',
    ),
    trailing: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (incident.latestRun != null)
          VerdictPill(incident.latestRun!.verdict),
        const Icon(Icons.chevron_right),
      ],
    ),
  );
}

class RunTile extends StatelessWidget {
  const RunTile({super.key, required this.run, required this.onTap});

  final RunBrief run;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => ListTile(
    contentPadding: EdgeInsets.zero,
    dense: true,
    onTap: onTap,
    leading: Icon(
      run.strategy == Strategy.ai ? Icons.psychology_outlined : Icons.rule,
    ),
    title: Text(
      '${run.runId}${run.incidentId == null ? '' : ' · ${run.incidentId}'}',
    ),
    subtitle: Text(
      '${run.investigator ?? run.strategy.wire} · started ${formatUtc(run.startedAt)}',
    ),
    trailing: VerdictPill(run.verdict),
  );
}
