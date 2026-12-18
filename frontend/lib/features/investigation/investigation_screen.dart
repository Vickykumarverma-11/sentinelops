import 'package:flutter/material.dart';

import '../../data/sentinel_repository.dart';
import '../../models/investigation.dart';
import '../../models/trace.dart';
import '../../state/load_state.dart';
import '../../widgets/common.dart';
import 'result_view.dart';
import 'trace_view.dart';

/// One investigation run: its result, and the recorded trace of how it got there.
class InvestigationScreen extends StatefulWidget {
  const InvestigationScreen({
    super.key,
    required this.repository,
    required this.runId,
    this.initialRun,
  });

  final SentinelRepository repository;
  final String runId;

  /// The run as the start request returned it, to avoid an immediate refetch.
  final InvestigationRun? initialRun;

  @override
  State<InvestigationScreen> createState() => _InvestigationScreenState();
}

class _InvestigationScreenState extends State<InvestigationScreen> {
  late final Loader<InvestigationRun> _run = Loader(() async {
    final initial = widget.initialRun;
    if (initial != null && initial.runId == widget.runId && _first) {
      _first = false;
      return initial;
    }
    return widget.repository.investigation(widget.runId);
  });
  late final Loader<InvestigationTrace> _trace = Loader(
    () => widget.repository.trace(widget.runId),
  );
  bool _first = true;
  bool _traceRequested = false;

  @override
  void initState() {
    super.initState();
    _run.load();
  }

  @override
  void dispose() {
    _run.dispose();
    _trace.dispose();
    super.dispose();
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
        listenable: _run,
        builder: (context, _) => LoadStateView(
          state: _run.state,
          onRetry: _run.load,
          builder: (context, run) => TabBarView(
            children: [
              ResultView(run: run),
              _traceTab(run),
            ],
          ),
        ),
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
