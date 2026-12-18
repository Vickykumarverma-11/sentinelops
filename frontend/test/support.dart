import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:sentinelops_dashboard/core/api_client.dart';
import 'package:sentinelops_dashboard/core/json.dart';
import 'package:sentinelops_dashboard/data/sentinel_repository.dart';

/// Fixtures are real API responses captured from the FastAPI app
/// (TestClient + deterministic model doubles), not hand-written JSON.
String fixtureText(String name) =>
    File('test/fixtures/$name.json').readAsStringSync();

Object? fixture(String name) => jsonDecode(fixtureText(name));

JsonReader fixtureReader(String name) => JsonReader(fixture(name));

String runIdOf(String name) => fixtureReader(name).string('run_id');

/// An in-memory API backed by the fixtures. Override any route with [routes];
/// every request is recorded in [requests].
class FakeApi {
  FakeApi({Map<String, FutureOr<http.Response> Function(http.Request)>? routes})
    : routes = routes ?? {};

  final Map<String, FutureOr<http.Response> Function(http.Request)> routes;
  final List<http.Request> requests = [];

  static http.Response json(Object? body, [int status = 200]) => http.Response(
    jsonEncode(body),
    status,
    headers: {'content-type': 'application/json'},
  );

  static http.Response file(String name, [int status = 200]) =>
      json(fixture(name), status);

  static final _runs = {
    for (final name in [
      'run_rules',
      'run_ai',
      'run_rejected',
      'run_abstained',
      'run_model_unavailable',
    ])
      runIdOf(name): name,
  };
  static final _traces = {
    runIdOf('run_rules'): 'trace_rules',
    runIdOf('run_ai'): 'trace_ai',
    runIdOf('run_rejected'): 'trace_rejected',
  };

  Future<http.Response> handle(http.Request request) async {
    requests.add(request);
    final key = '${request.method} ${request.url.path}';
    final override = routes[key];
    if (override != null) return override(request);
    const fixed = {
      'GET /api/v1/health': 'health',
      'GET /api/v1/incidents': 'incidents',
      'GET /api/v1/incidents/INC-AB4B24': 'incident_detail',
      'GET /api/v1/investigations': 'investigations',
    };
    if (fixed[key] case final name?) return file(name);
    if (key == 'POST /api/v1/investigations') {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      return file(body['strategy'] == 'ai' ? 'run_ai' : 'run_rules', 201);
    }
    final name = switch (request.url.pathSegments) {
      ['api', 'v1', 'investigations', final id] => _runs[id],
      ['api', 'v1', 'investigations', final id, 'trace'] => _traces[id],
      _ => null,
    };
    return request.method == 'GET' && name != null
        ? file(name)
        : file('error_404', 404);
  }

  int count(String method, String path) =>
      requests.where((r) => r.method == method && r.url.path == path).length;

  SentinelRepository repository() => SentinelRepository(
    ApiClient(
      baseUrl: Uri.parse('http://127.0.0.1:8000'),
      httpClient: MockClient(handle),
    ),
  );
}

/// A large test surface so that list content is laid out, not lazily skipped.
void useLargeScreen(WidgetTester tester, {Size size = const Size(1400, 2600)}) {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
}
