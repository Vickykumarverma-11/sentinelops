import 'package:flutter/material.dart';

import '../../data/sentinel_repository.dart';
import '../../models/investigation.dart';
import '../../models/trace.dart';
import '../../state/load_state.dart';
import '../../widgets/common.dart';
import 'result_view.dart';
import 'run_monitor.dart';
import 'trace_view.dart';

/// One investigation run: its live status, its result, and the recorded
/// trace. The run ID is in the URL (`#/investigations/RUN-…`), so a browser
/// refresh reopens this screen and resumes following the run.
class InvestigationScreen extends StatefulWidget {
  const InvestigationScreen({
    super.key,
    required this.repository,
    required this.runId,
    this.initialRun,
  });

  final SentinelRepository repository;
  final String runId;

  /// The run as the start request returned it (shown until the first poll).
  final InvestigationRun? initialRun;

  @override
  State<InvestigationScreen> createState() => _InvestigationScreenState();
}

class _InvestigationScreenState extends State<InvestigationScreen> {
  late final RunMonitor _monitor = RunMonitor(
    widget.repository,
    widget.runId,
    initial: widget.initialRun?.runId == widget.runId
        ? widget.initialRun
        : null,
  );
  late final Loader<InvestigationTrace> _trace = Loader(
    () => widget.repository.trace(widget.runId),
  );
  bool _traceRequested = false;
  ({RunProgress progress, bool terminal})? _traceLoadedFor;

  @override
  void initState() {
    super.initState();
    _monitor.addListener(_refreshTraceIfChanged);
    _monitor.start();
  }

  @override
  void dispose() {
    _monitor.removeListener(_refreshTraceIfChanged);
    _monitor.dispose();
    _trace.dispose();
    super.dispose();
  }

  /// Reload an open trace when the run has recorded more, or has ended.
  void _refreshTraceIfChanged() {
    final run = _monitor.run;
    if (!_traceRequested || run == null || !run.traceAvailable) return;
    final now = (progress: run.progress, terminal: run.terminal);
    if (_traceLoadedFor == now) return;
    _traceLoadedFor = now;
    _trace.load();
  }

  @override
  Widget build(BuildContext context) => DefaultTabController(
    length: 2,
    child: Scaffold(
      appBar: AppBar(
        title: Text('Investigation ${widget.runId}'),
        bottom: const TabBar(
          tabs: [
            Tab(icon: Icon(Icons.fact_check_outlined), text: 'Result'),
            Tab(icon: Icon(Icons.timeline), text: 'Agent trace'),
          ],
        ),
      ),
      body: ListenableBuilder(
        listenable: _monitor,
        builder: (context, _) {
          final run = _monitor.run;
          if (_monitor.fatalError case final error?) {
            return ErrorPanel(error: error, onRetry: null);
          }
          if (run == null) {
            if (_monitor.connectionError case final error?) {
              return ErrorPanel(error: error, onRetry: _monitor.retryNow);
            }
            return const Center(child: CircularProgressIndicator());
          }
          return Column(
            children: [
              if (_monitor.connectionError case final error?)
                _ConnectionBanner(error: error, onRetry: _monitor.retryNow),
              Expanded(
                child: TabBarView(
                  children: [
                    ResultView(run: run, elapsed: _monitor.elapsed),
                    _traceTab(run),
                  ],
                ),
              ),
            ],
          );
        },
      ),
    ),
  );

  Widget _traceTab(InvestigationRun run) {
    if (!run.traceAvailable) {
      return EmptyState(
        icon: Icons.timeline,
        message:
            'No trace was recorded: this run ended before the investigation started'
            '${run.error == null ? '' : ' (${run.error!.message})'}',
      );
    }
    if (!_traceRequested) {
      _traceRequested = true;
      _traceLoadedFor = (progress: run.progress, terminal: run.terminal);
      _trace.load();
    }
    return ListenableBuilder(
      listenable: _trace,
      builder: (context, _) => LoadStateView(
        state: _trace.state,
        onRetry: _trace.load,
        builder: (context, trace) => TraceView(trace: trace),
      ),
    );
  }
}

class _ConnectionBanner extends StatelessWidget {
  const _ConnectionBanner({required this.error, required this.onRetry});

  final Object error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return MaterialBanner(
      key: const Key('connection-banner'),
      backgroundColor: scheme.errorContainer,
      leading: Icon(Icons.wifi_off, color: scheme.onErrorContainer),
      content: Text(
        'Lost contact with the API; retrying. The investigation keeps running '
        'on the server.',
        style: TextStyle(color: scheme.onErrorContainer),
      ),
      actions: [TextButton(onPressed: onRetry, child: const Text('Retry now'))],
    );
  }
}
