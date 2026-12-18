import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:sentinelops_dashboard/core/api_client.dart';
import 'package:sentinelops_dashboard/models/investigation.dart';

import 'support.dart';

ApiClient clientWith(
  Future<http.Response> Function(http.Request) handler, {
  Duration timeout = const Duration(seconds: 5),
}) => ApiClient(
  baseUrl: Uri.parse('http://127.0.0.1:8000'),
  httpClient: MockClient(handler),
  timeout: timeout,
);

Matcher apiError(String code, {int? status}) => isA<ApiException>()
    .having((e) => e.code, 'code', code)
    .having((e) => e.statusCode, 'statusCode', status);

void main() {
  group('ApiClient', () {
    test('builds URLs under the base URL and decodes JSON', () async {
      late Uri seen;
      final client = clientWith((request) async {
        seen = request.url;
        return FakeApi.file('health');
      });
      final body = await client.get(
        '/api/v1/investigations',
        query: {'limit': '5'},
      );
      expect(
        seen.toString(),
        'http://127.0.0.1:8000/api/v1/investigations?limit=5',
      );
      expect(body, isA<Map<String, dynamic>>());
    });

    test('posts JSON', () async {
      late http.Request seen;
      final client = clientWith((request) async {
        seen = request;
        return FakeApi.file('run_rules', 201);
      });
      await client.post('/api/v1/investigations', {
        'incident_id': 'INC-AB4B24',
      });
      expect(seen.method, 'POST');
      expect(seen.headers['Content-Type'], startsWith('application/json'));
      expect(jsonDecode(seen.body), {'incident_id': 'INC-AB4B24'});
    });

    test('maps the structured API error', () async {
      final client = clientWith((_) async => FakeApi.file('error_422', 422));
      await expectLater(
        client.get('/x'),
        throwsA(apiError('invalid_request', status: 422)),
      );
      final notFound = clientWith((_) async => FakeApi.file('error_404', 404));
      await expectLater(
        notFound.get('/x'),
        throwsA(apiError('incident_not_found', status: 404)),
      );
    });

    test('maps an unstructured error body to a generic error', () async {
      final client = clientWith(
        (_) async => http.Response('<html>oops</html>', 502),
      );
      await expectLater(
        client.get('/x'),
        throwsA(apiError('invalid_response', status: 502)),
      );
      final json = clientWith((_) async => FakeApi.json({'detail': 'x'}, 500));
      await expectLater(
        json.get('/x'),
        throwsA(apiError('http_500', status: 500)),
      );
    });

    test('maps network failures and timeouts', () async {
      final down = clientWith(
        (_) async => throw http.ClientException('refused'),
      );
      await expectLater(down.get('/x'), throwsA(apiError('network_error')));
      final slow = clientWith(
        (_) => Completer<http.Response>().future,
        timeout: const Duration(milliseconds: 10),
      );
      await expectLater(slow.get('/x'), throwsA(apiError('timeout')));
    });
  });

  group('SentinelRepository', () {
    test('reads every resource through typed models', () async {
      final repository = FakeApi().repository();
      expect((await repository.health()).model.name, 'scripted-double');
      expect((await repository.incidents()).incidents, hasLength(4));
      expect(
        (await repository.incident('INC-AB4B24')).incident.title,
        isNotEmpty,
      );
      expect(await repository.recentRuns(), hasLength(2));
      final accepted = await repository.startInvestigation(
        'INC-AB4B24',
        Strategy.rules,
        requestKey: 'key-00000001',
      );
      expect(accepted.verdict, Verdict.queued);
      expect(accepted.terminal, isFalse);
      final run = await repository.investigation(accepted.runId);
      expect(run.verdict, Verdict.diagnosed);
      expect((await repository.trace(run.runId)).events, isNotEmpty);
    });

    test('sends the strategy and the idempotency key on the wire', () async {
      final api = FakeApi();
      await api.repository().startInvestigation(
        'INC-AB4B24',
        Strategy.ai,
        requestKey: 'key-00000002',
      );
      final request = api.requests.single;
      expect(jsonDecode(request.body), {
        'incident_id': 'INC-AB4B24',
        'strategy': 'ai',
      });
      expect(request.headers['Idempotency-Key'], 'key-00000002');
    });

    test(
      'a response that breaks the contract is an invalid_response error',
      () async {
        final api = FakeApi(
          routes: {
            'GET /api/v1/health': (_) => FakeApi.json({'status': 'ok'}),
          },
        );
        await expectLater(
          api.repository().health(),
          throwsA(apiError('invalid_response')),
        );
      },
    );
  });
}
