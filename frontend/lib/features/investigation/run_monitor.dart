import 'dart:async';
import 'dart:math';

import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../data/sentinel_repository.dart';
import '../../models/investigation.dart';

/// Follows one investigation run until it ends.
///
/// - Polls `GET /investigations/{run_id}`, waiting the server's
///   `poll_after_ms` between polls (never less than [minimumInterval]).
/// - Stops polling as soon as the run is terminal, or the run does not exist.
/// - A failed poll (network down, server restarting) keeps the last known run
///   on screen, reports [connectionError], and retries with exponential
///   backoff up to [maximumBackoff]; the run continues on the server meanwhile.
/// - [elapsed] advances once a second while the run is active: the server's
///   `elapsed_ms` plus the seconds ticked since that answer. Every answer
///   re-bases it, so it never drifts by more than about a second, and it does
///   not depend on the browser clock agreeing with the server's.
class RunMonitor extends ChangeNotifier {
  RunMonitor(
    this._repository,
    this.runId, {
    InvestigationRun? initial,
    this.minimumInterval = const Duration(milliseconds: 500),
    this.maximumBackoff = const Duration(seconds: 15),
  }) : _run = initial;

  final SentinelRepository _repository;
  final String runId;
  final Duration minimumInterval;
  final Duration maximumBackoff;

  InvestigationRun? _run;
  ApiException? _fatal;
  ApiException? _connectionError;
  int _failures = 0;
  int _polls = 0;
  Timer? _poll;
  Timer? _tick;
  int _ticksSinceAnswer = 0;
  bool _disposed = false;

  /// The last run the server returned (kept while a poll is failing).
  InvestigationRun? get run => _run;

  /// The run cannot be shown (for example it does not exist); polling stopped.
  ApiException? get fatalError => _fatal;

  /// The latest poll failed; polling continues with backoff.
  ApiException? get connectionError => _connectionError;

  /// Requests sent so far (for tests and diagnostics).
  int get polls => _polls;

  bool get isPolling => _poll != null;

  Duration? get elapsed {
    final run = _run;
    final base = run?.elapsedMs;
    if (run == null || base == null) return null;
    final extra = run.terminal ? 0 : _ticksSinceAnswer * 1000;
    return Duration(milliseconds: base.round() + extra);
  }

  /// Fetch now (unless the run is already terminal), then keep polling.
  void start() {
    if (_run?.terminal ?? false) {
      _notify();
      return;
    }
    _fetch();
  }

  /// Poll immediately (the user pressed Retry after a connection error).
  void retryNow() {
    if (_disposed || (_run?.terminal ?? false)) return;
    _poll?.cancel();
    _poll = null;
    _fetch();
  }

  Future<void> _fetch() async {
    if (_disposed) return;
    _polls++;
    try {
      final run = await _repository.investigation(runId);
      if (_disposed) return;
      _run = run;
      _connectionError = null;
      _failures = 0;
      _ticksSinceAnswer = 0;
      if (run.terminal) {
        _stop();
      } else {
        final wait = Duration(milliseconds: run.pollAfterMs ?? 2000);
        _schedule(wait < minimumInterval ? minimumInterval : wait);
        _tick?.cancel(); // restart, so ticks count whole seconds since this answer
        _tick = Timer.periodic(const Duration(seconds: 1), (_) {
          _ticksSinceAnswer++;
          _notify();
        });
      }
    } on ApiException catch (error) {
      if (_disposed) return;
      if (error.isNetwork || (error.statusCode ?? 0) >= 500) {
        _connectionError = error;
        _failures++;
        final backoff = Duration(
          milliseconds: min(
            maximumBackoff.inMilliseconds,
            1000 * pow(2, _failures - 1).toInt(),
          ),
        );
        _schedule(backoff);
      } else {
        _fatal =
            error; // 404 and other client errors will not change by polling
        _stop();
      }
    }
    _notify();
  }

  void _schedule(Duration wait) {
    _poll?.cancel();
    _poll = Timer(wait, () {
      _poll = null;
      _fetch();
    });
  }

  void _stop() {
    _poll?.cancel();
    _poll = null;
    _tick?.cancel();
    _tick = null;
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _stop();
    super.dispose();
  }
}
