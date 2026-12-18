import 'dart:math';

import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import '../../data/sentinel_repository.dart';
import '../../models/investigation.dart';

/// Starts investigations, one request at a time, with an idempotency key.
///
/// - While a start request is in flight, further [start] calls return `null`
///   without sending anything (a double click cannot submit twice).
/// - Each user action gets a new random key. If the request fails before an
///   answer arrives (network error, timeout), the key is kept: pressing Start
///   again for the same incident and strategy resends the *same* key, so a run
///   the server did accept is returned instead of a second one being created.
class InvestigationLauncher extends ChangeNotifier {
  InvestigationLauncher(this._repository, {String Function()? newKey})
    : _newKey = newKey ?? randomRequestKey;

  final SentinelRepository _repository;
  final String Function() _newKey;

  Strategy? _starting;
  ApiException? _error;
  ({String incidentId, Strategy strategy, String key})? _unconfirmed;
  bool _disposed = false;

  bool get isStarting => _starting != null;
  Strategy? get startingStrategy => _starting;
  ApiException? get error => _error;

  Future<InvestigationRun?> start(String incidentId, Strategy strategy) async {
    if (_starting != null) return null;
    final pending = _unconfirmed;
    final key =
        pending != null &&
            pending.incidentId == incidentId &&
            pending.strategy == strategy
        ? pending.key
        : _newKey();
    _unconfirmed = (incidentId: incidentId, strategy: strategy, key: key);
    _starting = strategy;
    _error = null;
    _notify();
    try {
      final run = await _repository.startInvestigation(
        incidentId,
        strategy,
        requestKey: key,
      );
      _unconfirmed = null; // answered: the next click is a new action
      return run;
    } on ApiException catch (error) {
      // No answer: the server may have accepted it, so keep the key for a retry.
      // Answered with an error (409, 422, ...): nothing was created for this key.
      if (!error.isNetwork) _unconfirmed = null;
      _error = error;
      return null;
    } finally {
      _starting = null;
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

/// 32 hex characters from a secure random source (matches the server's
/// `^[A-Za-z0-9_-]{8,64}$`).
String randomRequestKey() {
  final random = Random.secure();
  return List.generate(
    16,
    (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'),
  ).join();
}
