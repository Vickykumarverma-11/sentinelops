// S10.1: asynchronous runs in the dashboard — starting, polling, elapsed time,
// terminal transitions, network failures, refresh recovery, duplicate
// submission, partial traces and previous runs. Fixtures are real API responses.
//
// A running run keeps a progress animation and a 1 s ticker alive, so these
// tests advance fake time with `pump(duration)` instead of `pumpAndSettle`.

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:sentinelops_dashboard/core/json.dart';
import 'package:sentinelops_dashboard/core/routes.dart';
import 'package:sentinelops_dashboard/features/dashboard/dashboard_screen.dart';
import 'package:sentinelops_dashboard/features/incident/incident_screen.dart';
import 'package:sentinelops_dashboard/features/incident/investigation_launcher.dart';
import 'package:sentinelops_dashboard/features/investigation/investigation_screen.dart';
import 'package:sentinelops_dashboard/features/investigation/run_monitor.dart';
import 'package:sentinelops_dashboard/main.dart';
import 'package:sentinelops_dashboard/models/investigation.dart';
import 'package:sentinelops_dashboard/models/trace.dart';

import 'support.dart';

final running = runIdOf('run_running');
final runPath = '/api/v1/investigations/$running';

/// GET of the running run answers from [states] in order (the last repeats).
FakeApi apiWithStates(List<Object> states, {Map<String, Handler>? extra}) {
  var index = 0;
  return FakeApi(
    routes: {
      'GET $runPath': (_) {
        final state = states[index < states.length ? index : states.length - 1];
        index++;
        if (state is Exception) throw state;
        return state as http.Response;
      },
      ...?extra,
    },
  );
}

typedef Handler = Future<http.Response> Function(http.Request);

http.Response runningResponse() => FakeApi.file('run_running');
http.Response finishedResponse() => FakeApi.json(fixtureAs('run_ai', running));

Future<void> openRunning(WidgetTester tester, FakeApi api) async {
  useLargeScreen(tester);
  final repository = api.repository();
  await tester.pumpWidget(
    MaterialApp(
      home: InvestigationScreen(repository: repository, runId: running),
      onGenerateRoute: Routes.generator(repository),
    ),
  );
  await tester.pump(); // the first poll answers
}

void main() {
  group('models', () {
    test('an accepted run is queued, active and not terminal', () {
      final run = InvestigationRun.fromJson(fixtureReader('run_queued'));
      expect(run.verdict, Verdict.queued);
      expect(run.verdict.isActive, isTrue);
      expect(run.terminal, isFalse);
      expect(run.startedAt, isNull);
      expect(run.pollAfterMs, 500);
      expect(run.diagnosis, isNull);
    });

    test('a running run reports progress and a poll interval', () {
      final run = InvestigationRun.fromJson(fixtureReader('run_running'));
      expect(run.verdict, Verdict.running);
      expect(run.progress.toolCalls, greaterThan(0));
      expect(run.pollAfterMs, 2000);
      expect(run.elapsedMs, isNotNull);
      expect(run.traceAvailable, isTrue);
      expect(run.traceComplete, isFalse);
    });

    test('a crashed run is terminal with a partial trace', () {
      final run = InvestigationRun.fromJson(fixtureReader('run_crashed'));
      expect(run.terminal, isTrue);
      expect(run.verdict, Verdict.error);
      expect(run.error!.code, 'investigation_error');
      expect(run.pollAfterMs, isNull);
      expect(run.traceAvailable && !run.traceComplete, isTrue);
    });

    test('a partial trace has no outcome and ends with the recorded error', () {
      final partial = InvestigationTrace.fromJson(
        fixtureReader('trace_partial'),
      );
      expect(partial.complete, isFalse);
      expect(partial.finalOutcome, isNull);
      expect(partial.runStatus, 'running');
      final crashed = InvestigationTrace.fromJson(
        fixtureReader('trace_crashed'),
      );
      expect(crashed.events.last.kind, TraceEventKind.runError);
      expect(
        crashed.events.map((e) => e.kind),
        isNot(contains(TraceEventKind.finalDecision)),
      );
    });

    test('a completed rules run in a list is not active', () {
      final runs = JsonReader(fixture('investigations'))
          .list('runs', RunBrief.fromJson);
      expect(runs.every((r) => !r.verdict.isActive), isTrue);
    });
  });

  group('starting', () {
    testWidgets('start returns the accepted run and opens it by URL', (
      tester,
    ) async {
      final api = FakeApi();
      useLargeScreen(tester);
      await tester.pumpWidget(SentinelOpsApp(repository: api.repository()));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Elevated response times on order-service'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('start-investigation')));
      await tester.pumpAndSettle();

      expect(find.byType(InvestigationScreen), findsOneWidget);
      final route = ModalRoute.of(
        tester.element(find.byType(InvestigationScreen)),
      )!;
      expect(route.settings.name, '/investigations/${runIdOf('run_queued')}');
      expect(
        find.text('Accepted root cause'),
        findsOneWidget,
      ); // polled to the end
      expect(api.count('POST', '/api/v1/investigations'), 1);
    });

    testWidgets('a retry after a lost answer resends the same key', (
      tester,
    ) async {
      var attempts = 0;
      final api = FakeApi(
        routes: {
          'POST /api/v1/investigations': (_) async {
            attempts++;
            if (attempts == 1) throw http.ClientException('connection reset');
            return FakeApi.file('run_queued', 202);
          },
        },
      );
      useLargeScreen(tester);
      final repository = api.repository();
      await tester.pumpWidget(
        MaterialApp(
          home: IncidentScreen(
            repository: repository,
            incidentId: 'INC-AB4B24',
          ),
          onGenerateRoute: Routes.generator(repository),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('start-investigation')));
      await tester.pumpAndSettle();
      expect(find.textContaining('Cannot reach the SentinelOps API'), findsOne);

      await tester.tap(find.byKey(const Key('start-investigation')));
      await tester.pumpAndSettle();
      final keys = api.requests
          .where((r) => r.method == 'POST')
          .map((r) => r.headers['Idempotency-Key'])
          .toList();
      expect(keys, hasLength(2));
      expect(
        keys[0],
        keys[1],
      ); // the server returns the first run, not a second
      expect(keys[0], matches(RegExp(r'^[0-9a-f]{32}$')));
      expect(find.byType(InvestigationScreen), findsOneWidget);
    });

    test(
      'each new action gets a new key; a refused one is not reused',
      () async {
        var n = 0;
        final statuses = [202, 409, 202];
        final api = FakeApi(
          routes: {
            'POST /api/v1/investigations': (_) async {
              final status = statuses[n++];
              return status == 202
                  ? FakeApi.file('run_queued', 202)
                  : FakeApi.file('error_409', 409);
            },
          },
        );
        var keyNumber = 0;
        final launcher = InvestigationLauncher(
          api.repository(),
          newKey: () => 'key-${(++keyNumber).toString().padLeft(8, '0')}',
        );
        expect(await launcher.start('INC-AB4B24', Strategy.rules), isNotNull);
        expect(await launcher.start('INC-AB4B24', Strategy.ai), isNull);
        expect(launcher.error!.code, 'investigation_in_progress');
        expect(await launcher.start('INC-AB4B24', Strategy.ai), isNotNull);
        expect(api.requests.map((r) => r.headers['Idempotency-Key']), [
          'key-00000001',
          'key-00000002',
          'key-00000003',
        ]);
        launcher.dispose();
      },
    );

    testWidgets('an active run is offered on the incident page', (
      tester,
    ) async {
      final api = FakeApi(
        routes: {
          'GET /api/v1/incidents/INC-AB4B24': (_) async =>
              FakeApi.file('incident_detail_active'),
        },
      );
      useLargeScreen(tester);
      final repository = api.repository();
      await tester.pumpWidget(
        MaterialApp(
          home: IncidentScreen(
            repository: repository,
            incidentId: 'INC-AB4B24',
          ),
          onGenerateRoute: Routes.generator(repository),
        ),
      );
      await tester.pumpAndSettle();
      final active = find.byKey(Key('active-run-$running'));
      expect(active, findsOneWidget);
      expect(find.text('Open the running AI investigation'), findsOneWidget);
      await tester.tap(active);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byType(InvestigationScreen), findsOneWidget);
    });
  });

  group('polling', () {
    testWidgets('shows the running state, progress and a ticking clock', (
      tester,
    ) async {
      // The server's elapsed time grows between polls, as a real run's does.
      http.Response at(int ms) => FakeApi.json(
        fixtureAs('run_running', running)..['elapsed_ms'] = ms.toDouble(),
      );
      await openRunning(tester, apiWithStates([at(0), at(2000), at(4000)]));
      expect(find.text('Running'), findsOneWidget);
      expect(find.text('The investigation is running'), findsOneWidget);
      expect(find.byKey(const Key('run-progress')), findsOneWidget);
      expect(find.text('Tool calls recorded'), findsOneWidget);
      expect(find.text('12'), findsOneWidget);
      expect(find.text('0 s'), findsOneWidget);
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('1 s'), findsOneWidget); // the UI is not frozen
      // Screen readers (and browser automation) read the value too.
      final semantics = tester.ensureSemantics();
      await tester.pump();
      expect(find.bySemanticsLabel(RegExp(r'Elapsed: 1 s\b')), findsOneWidget);
      semantics.dispose();
      await tester.pump(
        const Duration(seconds: 1),
      ); // ticks, then the poll re-bases
      expect(find.text('2 s'), findsOneWidget);
      await tester.pump(const Duration(seconds: 1));
      expect(find.text('3 s'), findsOneWidget);
      expect(find.text('Accepted root cause'), findsNothing);
    });

    testWidgets('waits the server interval between polls', (tester) async {
      final api = apiWithStates([runningResponse()]);
      await openRunning(tester, api);
      expect(api.count('GET', runPath), 1);
      await tester.pump(const Duration(milliseconds: 1900));
      expect(api.count('GET', runPath), 1); // poll_after_ms is 2000
      await tester.pump(const Duration(milliseconds: 200));
      expect(api.count('GET', runPath), 2);
      await tester.pump(const Duration(seconds: 10));
      expect(api.count('GET', runPath), 7); // one per 2 s, not more
    });

    testWidgets('stops polling at a terminal state and shows the result', (
      tester,
    ) async {
      final api = apiWithStates([
        runningResponse(),
        runningResponse(),
        finishedResponse(),
      ]);
      await openRunning(tester, api);
      await tester.pump(const Duration(seconds: 2));
      expect(find.text('Running'), findsOneWidget);
      await tester.pump(const Duration(seconds: 2));
      await tester.pumpAndSettle(); // no ticker, no animation: it settles
      expect(find.text('Diagnosed'), findsOneWidget);
      expect(find.text('Accepted root cause'), findsOneWidget);
      expect(find.byKey(const Key('run-progress')), findsNothing);
      final polls = api.count('GET', runPath);
      await tester.pump(const Duration(seconds: 30));
      expect(api.count('GET', runPath), polls);
    });

    for (final (fixtureName, label) in [
      ('run_abstained', 'Abstained'),
      ('run_rejected', 'Failed'),
      ('run_model_unavailable', 'Model unavailable'),
      ('run_crashed', 'Run error'),
    ]) {
      testWidgets('running becomes $label', (tester) async {
        final api = apiWithStates([
          runningResponse(),
          FakeApi.json(fixtureAs(fixtureName, running)),
        ]);
        await openRunning(tester, api);
        await tester.pump(const Duration(seconds: 2));
        await tester.pumpAndSettle();
        expect(find.text(label), findsOneWidget);
        expect(find.text('Accepted root cause'), findsNothing);
      });
    }

    testWidgets('a network failure keeps the run, backs off and recovers', (
      tester,
    ) async {
      final api = apiWithStates([
        runningResponse(),
        http.ClientException('offline'),
        http.ClientException('offline'),
        finishedResponse(),
      ]);
      await openRunning(tester, api);
      await tester.pump(const Duration(seconds: 2)); // first failure
      expect(find.byKey(const Key('connection-banner')), findsOneWidget);
      expect(find.text('Running'), findsOneWidget); // last known state kept
      await tester.pump(const Duration(seconds: 1)); // retry after 1 s fails
      expect(api.count('GET', runPath), 3);
      await tester.pump(const Duration(milliseconds: 1500));
      expect(api.count('GET', runPath), 3); // backoff is now 2 s
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('connection-banner')), findsNothing);
      expect(find.text('Diagnosed'), findsOneWidget);
    });

    testWidgets('the server error message is shown for a missing run', (
      tester,
    ) async {
      final api = FakeApi(
        routes: {'GET $runPath': (_) async => FakeApi.file('error_404', 404)},
      );
      await openRunning(tester, api);
      await tester.pumpAndSettle();
      expect(find.text('No incident with this ID.'), findsOneWidget);
      await tester.pump(const Duration(seconds: 30));
      expect(api.count('GET', runPath), 1); // a 404 is not polled again
    });

    test('the monitor never polls faster than its minimum', () async {
      final api = FakeApi(
        routes: {
          'GET $runPath': (_) async {
            final body = fixtureAs('run_running', running)
              ..['poll_after_ms'] = 0;
            return FakeApi.json(body);
          },
        },
      );
      final monitor = RunMonitor(
        api.repository(),
        running,
        minimumInterval: const Duration(milliseconds: 200),
      )..start();
      await Future<void>.delayed(const Duration(milliseconds: 500));
      monitor.dispose();
      expect(api.count('GET', runPath), lessThanOrEqualTo(4));
    });
  });

  group('refresh and previous runs', () {
    testWidgets('a refreshed URL reopens the run and resumes polling', (
      tester,
    ) async {
      tester.binding.platformDispatcher.defaultRouteNameTestValue =
          '/investigations/$running';
      addTearDown(
        tester.binding.platformDispatcher.clearDefaultRouteNameTestValue,
      );
      final api = apiWithStates([runningResponse(), finishedResponse()]);
      useLargeScreen(tester);
      await tester.pumpWidget(SentinelOpsApp(repository: api.repository()));
      await tester.pump();
      expect(find.byType(InvestigationScreen), findsOneWidget);
      expect(find.text('Running'), findsOneWidget);
      await tester.pump(const Duration(seconds: 2));
      await tester.pumpAndSettle();
      expect(find.text('Diagnosed'), findsOneWidget);

      await tester.pageBack(); // the dashboard is underneath
      await tester.pumpAndSettle();
      expect(find.byType(DashboardScreen), findsOneWidget);
    });

    testWidgets('an unknown URL offers the dashboard', (tester) async {
      tester.binding.platformDispatcher.defaultRouteNameTestValue =
          '/investigations/not-a-run';
      addTearDown(
        tester.binding.platformDispatcher.clearDefaultRouteNameTestValue,
      );
      useLargeScreen(tester);
      await tester.pumpWidget(
        SentinelOpsApp(repository: FakeApi().repository()),
      );
      await tester.pumpAndSettle();
      // Flutter reports the unroutable URL (debug builds) and falls back to "/".
      expect(
        tester.takeException().toString(),
        contains('Could not navigate to initial route'),
      );
      expect(find.byType(InvestigationScreen), findsNothing);
      expect(find.byType(DashboardScreen), findsOneWidget);
    });

    testWidgets('a previous run opens from the dashboard', (tester) async {
      final api = FakeApi();
      useLargeScreen(tester);
      await tester.pumpWidget(SentinelOpsApp(repository: api.repository()));
      await tester.pumpAndSettle();
      await tester.tap(find.byType(RunTile).last); // the rules run
      await tester.pumpAndSettle();
      expect(find.byType(InvestigationScreen), findsOneWidget);
      expect(find.text('Diagnosed'), findsWidgets);
    });
  });

  group('trace while running and after', () {
    testWidgets('the partial trace is labelled and replaced when it ends', (
      tester,
    ) async {
      final api = apiWithStates(
        [runningResponse(), finishedResponse()],
        extra: {'GET $runPath/trace': (_) async => api0Trace()},
      );
      await openRunning(tester, api);
      await tester.tap(find.text('Agent trace'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('partial-trace-notice')), findsOneWidget);
      expect(find.textContaining('Final outcome'), findsNothing);

      _traceAnswers++;
      await tester.pump(const Duration(seconds: 2)); // the run completes
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('partial-trace-notice')), findsNothing);
      expect(find.text('Final outcome: diagnosed'), findsOneWidget);
    });

    testWidgets('a crashed run shows its partial trace and the stop', (
      tester,
    ) async {
      final crashed = runIdOf('run_crashed');
      useLargeScreen(tester);
      final repository = FakeApi().repository();
      await tester.pumpWidget(
        MaterialApp(
          home: InvestigationScreen(repository: repository, runId: crashed),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Run error'), findsOneWidget);
      expect(find.textContaining('steps recorded before the error'), findsOne);
      await tester.tap(find.text('Agent trace'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('partial-trace-notice')), findsOneWidget);
      expect(find.textContaining('before this run stopped'), findsOneWidget);
      expect(find.text('Run stopped: investigation error'), findsOneWidget);
    });
  });
}

var _traceAnswers = 0;

/// The trace route: partial until the test says the run has finished.
http.Response api0Trace() => _traceAnswers == 0
    ? FakeApi.file('trace_partial')
    : FakeApi.json(
        Map<String, Object?>.of(fixture('trace_ai')! as Map<String, Object?>)
          ..['run_id'] = running,
      );
