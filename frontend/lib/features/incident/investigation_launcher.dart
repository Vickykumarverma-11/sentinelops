import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../data/sentinel_repository.dart';
import '../../models/investigation.dart';

/// Starts one investigation at a time. While a run is in flight, further
/// [start] calls return `null` without sending a request, so a double click
/// cannot submit twice.
class InvestigationLauncher extends ChangeNotifier {
  InvestigationLauncher(this._repository);

  final SentinelRepository _repository;

  Strategy? _running;
  ApiException? _error;
  bool _disposed = false;

  bool get isRunning => _running != null;
  Strategy? get runningStrategy => _running;
  ApiException? get error => _error;

  Future<InvestigationRun?> start(String incidentId, Strategy strategy) async {
    if (_running != null) return null;
    _running = strategy;
    _error = null;
    _notify();
    try {
      return await _repository.startInvestigation(incidentId, strategy);
    } on ApiException catch (error) {
      _error = error;
      return null;
    } finally {
      _running = null;
      _notify();
    }
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
