import 'package:flutter/foundation.dart';

import '../core/api_client.dart';

/// The state of one asynchronous load.
sealed class LoadState<T> {
  const LoadState();
}

class Loading<T> extends LoadState<T> {
  const Loading();
}

class Loaded<T> extends LoadState<T> {
  const Loaded(this.value);

  final T value;
}

class LoadFailed<T> extends LoadState<T> {
  const LoadFailed(this.error);

  final ApiException error;
}

/// Loads a value, exposes [LoadState] and notifies listeners. A newer load
/// supersedes an older one that is still in flight.
class Loader<T> extends ChangeNotifier {
  Loader(this._fetch);

  final Future<T> Function() _fetch;
  LoadState<T> _state = const Loading();
  int _generation = 0;
  bool _disposed = false;

  LoadState<T> get state => _state;

  Future<void> load() async {
    final generation = ++_generation;
    _set(const Loading());
    try {
      final value = await _fetch();
      if (generation == _generation) _set(Loaded(value));
    } on ApiException catch (error) {
      if (generation == _generation) _set(LoadFailed(error));
    }
  }

  void _set(LoadState<T> state) {
    if (_disposed) return;
    _state = state;
    notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    super.dispose();
  }
}
