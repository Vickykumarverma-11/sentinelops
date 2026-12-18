import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:sentinelops_dashboard/core/routes.dart';
import 'package:sentinelops_dashboard/data/sentinel_repository.dart';
import 'package:sentinelops_dashboard/features/dashboard/dashboard_screen.dart';
import 'package:sentinelops_dashboard/features/incident/incident_screen.dart';
import 'package:sentinelops_dashboard/features/investigation/investigation_screen.dart';
import 'package:sentinelops_dashboard/main.dart';

import 'support.dart';

/// One screen inside an app with the real named routes, so screens can navigate.
Widget host(Widget child, SentinelRepository repository) =>
    MaterialApp(home: child, onGenerateRoute: Routes.generator(repository));

Future<void> pumpApp(WidgetTester tester, FakeApi api) async {
  useLargeScreen(tester);
  await tester.pumpWidget(SentinelOpsApp(repository: api.repository()));
  await tester.pumpAndSettle();
}

Future<void> pumpRun(
  WidgetTester tester,
  FakeApi api,
  String fixtureName,
) async {
  useLargeScreen(tester);
  final repository = api.repository();
  await tester.pumpWidget(
    host(
      InvestigationScreen(repository: repository, runId: runIdOf(fixtureName)),
      repository,
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  group('dashboard', () {
    testWidgets('shows incidents, recent runs and health from the API', (
      tester,
    ) async {
      await pumpApp(tester, FakeApi());
      expect(
        find.text('Elevated response times on order-service'),
        findsOneWidget,
      );
      expect(find.textContaining('INC-AB4B24 · order-service'), findsOneWidget);
      // S11: all four incidents come from the API; two of them are sev3.
      for (final title in [
        'Checkout errors on order-service',
        'Slow responses on order-service',
        'Request failures on order-service',
      ]) {
        expect(find.text(title), findsOneWidget);
      }
      expect(find.text('SEV3'), findsNWidgets(2));
      expect(find.byType(RunTile), findsNWidgets(2));
      expect(find.text('Incidents available'), findsOneWidget);
      expect(find.text('API online · AI model ready'), findsOneWidget);
    });

    testWidgets('shows a spinner while loading', (tester) async {
      final pending = Completer<http.Response>();
      final api = FakeApi(
        routes: {'GET /api/v1/incidents': (_) => pending.future},
      );
      useLargeScreen(tester);
      await tester.pumpWidget(SentinelOpsApp(repository: api.repository()));
      await tester.pump();
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      pending.complete(FakeApi.file('incidents'));
      await tester.pumpAndSettle();
      expect(find.byType(CircularProgressIndicator), findsNothing);
    });

    testWidgets('shows a retryable error when the API is down', (tester) async {
      var down = true;
      final api = FakeApi(
        routes: {
          'GET /api/v1/incidents': (_) {
            if (down) throw http.ClientException('refused');
            return FakeApi.file('incidents');
          },
          'GET /api/v1/health': (_) => throw http.ClientException('refused'),
        },
      );
      await pumpApp(tester, api);
      expect(
        find.textContaining('Cannot reach the SentinelOps API'),
        findsOneWidget,
      );
      expect(find.text('API unreachable'), findsOneWidget);
      down = false;
      await tester.tap(find.text('Retry'));
      await tester.pumpAndSettle();
      expect(
        find.text('Elevated response times on order-service'),
        findsOneWidget,
      );
    });

    testWidgets('shows empty states', (tester) async {
      final api = FakeApi(
        routes: {
          'GET /api/v1/incidents': (_) =>
              FakeApi.json({'incidents': [], 'strategies': []}),
          'GET /api/v1/investigations': (_) => FakeApi.json({'runs': []}),
        },
      );
      await pumpApp(tester, api);
      expect(
        find.textContaining('No incidents in the catalog'),
        findsOneWidget,
      );
      expect(find.textContaining('No investigations yet'), findsOneWidget);
    });

    testWidgets('shows that the AI model is unavailable', (tester) async {
      final api = FakeApi(
        routes: {
          'GET /api/v1/health': (_) => FakeApi.file('health_model_down'),
        },
      );
      await pumpApp(tester, api);
      expect(find.text('API online · AI model unavailable'), findsOneWidget);
    });

    testWidgets('opens an incident', (tester) async {
      await pumpApp(tester, FakeApi());
      await tester.tap(find.text('Elevated response times on order-service'));
      await tester.pumpAndSettle();
      expect(find.byType(IncidentScreen), findsOneWidget);
      expect(find.text('Available evidence'), findsOneWidget);
    });
  });

  group('incident details', () {
    Future<void> pumpIncident(WidgetTester tester, FakeApi api) async {
      useLargeScreen(tester);
      final repository = api.repository();
      await tester.pumpWidget(
        host(
          IncidentScreen(repository: repository, incidentId: 'INC-AB4B24'),
          repository,
        ),
      );
      await tester.pumpAndSettle();
    }

    testWidgets('shows the incident, evidence and both investigators', (
      tester,
    ) async {
      await pumpIncident(tester, FakeApi());
      expect(
        find.text('Elevated response times on order-service'),
        findsOneWidget,
      );
      expect(find.text('653 records'), findsOneWidget);
      expect(find.text('redis-cache'), findsOneWidget);
      expect(find.text('Rules investigator'), findsOneWidget);
      expect(find.text('AI investigator'), findsOneWidget);
      expect(find.textContaining('rules-v1:'), findsOneWidget);
      await tester.tap(find.text('AI investigator'));
      await tester.pumpAndSettle();
      expect(find.textContaining('graph-v2:'), findsOneWidget);
    });

    testWidgets('runs one investigation per click, even when clicked twice', (
      tester,
    ) async {
      final pending = Completer<http.Response>();
      final api = FakeApi(
        routes: {'POST /api/v1/investigations': (_) => pending.future},
      );
      await pumpIncident(tester, api);
      final button = find.byKey(const Key('start-investigation'));
      await tester.tap(button);
      await tester.pump();
      expect(find.text('Starting…'), findsOneWidget);
      expect(
        tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
        isNull,
      );
      await tester.tap(button, warnIfMissed: false);
      await tester.pump();
      expect(api.count('POST', '/api/v1/investigations'), 1);

      pending.complete(FakeApi.file('run_queued', 202));
      await tester.pumpAndSettle(); // queued -> polled -> completed
      expect(find.byType(InvestigationScreen), findsOneWidget);
      expect(find.text('Accepted root cause'), findsOneWidget);
      expect(api.count('POST', '/api/v1/investigations'), 1);
    });

    testWidgets('sends the selected strategy', (tester) async {
      final running = runIdOf('run_running');
      final api = FakeApi(
        routes: {
          // The accepted AI run has finished by the first poll.
          'GET /api/v1/investigations/$running': (_) =>
              FakeApi.json(fixtureAs('run_ai', running)),
        },
      );
      await pumpIncident(tester, api);
      await tester.tap(find.text('AI investigator'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('start-investigation')));
      await tester.pumpAndSettle();
      final post = api.requests.lastWhere((r) => r.method == 'POST');
      expect(post.body, contains('"strategy":"ai"'));
      expect(find.text('scripted-double (test_double)'), findsOneWidget);
    });

    testWidgets('shows why a start request was refused', (tester) async {
      final api = FakeApi(
        routes: {
          'POST /api/v1/investigations': (_) => FakeApi.json({
            'error': {
              'code': 'investigation_in_progress',
              'message': 'An AI investigation is already running. Wait for it to finish.',
              'fields': [],
            },
          }, 409),
        },
      );
      await pumpIncident(tester, api);
      await tester.tap(find.byKey(const Key('start-investigation')));
      await tester.pumpAndSettle();
      expect(find.textContaining('already running'), findsOneWidget);
      expect(find.byType(InvestigationScreen), findsNothing);
      expect(
        tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
        isNotNull,
      );
    });

    testWidgets('an unknown incident shows the API error', (tester) async {
      useLargeScreen(tester);
      final repository = FakeApi().repository();
      await tester.pumpWidget(
        host(
          IncidentScreen(repository: repository, incidentId: 'INC-000000'),
          repository,
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('No incident with this ID.'), findsOneWidget);
    });
  });

  group('investigation result', () {
    testWidgets(
      'a diagnosis shows the accepted root cause and qualified confidence',
      (tester) async {
        await pumpRun(tester, FakeApi(), 'run_rules');
        expect(find.text('Diagnosed'), findsOneWidget);
        expect(find.text('Accepted root cause'), findsOneWidget);
        expect(find.text('Redis outage'), findsOneWidget);
        expect(find.text('redis-cache'), findsOneWidget);
        expect(find.text('0.83'), findsOneWidget);
        expect(
          find.textContaining('not a calibrated probability'),
          findsOneWidget,
        );
        expect(find.text('Evidence-backed explanation'), findsOneWidget);
      },
    );

    testWidgets(
      'a rejected proposal is shown as failed, never as a root cause',
      (tester) async {
        await pumpRun(tester, FakeApi(), 'run_rejected');
        expect(find.text('Failed'), findsOneWidget);
        expect(
          find.text('Failure reason: Validation rejected'),
          findsOneWidget,
        );
        expect(find.text('Accepted root cause'), findsNothing);
        expect(find.text('Redis outage'), findsNothing);
        expect(find.text('Confidence score'), findsNothing);
      },
    );

    testWidgets('an abstention is shown as abstained', (tester) async {
      await pumpRun(tester, FakeApi(), 'run_abstained');
      expect(find.text('Abstained'), findsOneWidget);
      expect(find.text('Reason: Insufficient evidence'), findsOneWidget);
      expect(find.text('Accepted root cause'), findsNothing);
    });

    testWidgets('model unavailable is distinct and has no trace', (
      tester,
    ) async {
      await pumpRun(tester, FakeApi(), 'run_model_unavailable');
      expect(find.text('Model unavailable'), findsOneWidget);
      expect(find.textContaining('ollama serve'), findsOneWidget);
      expect(find.text('Accepted root cause'), findsNothing);
      await tester.tap(find.text('Agent trace'));
      await tester.pumpAndSettle();
      expect(find.textContaining('No trace was recorded'), findsOneWidget);
    });
  });

  group('agent trace', () {
    Future<void> openTrace(WidgetTester tester, String run) async {
      await pumpRun(tester, FakeApi(), run);
      await tester.tap(find.text('Agent trace'));
      await tester.pumpAndSettle();
    }

    testWidgets('lists real events in order, model and deterministic apart', (
      tester,
    ) async {
      await openTrace(tester, 'run_ai');
      expect(find.text('Agent trace · graph-v2'), findsOneWidget);
      expect(find.text('Model review'), findsNWidgets(2));
      expect(find.text('Tool call: get_incident_details'), findsOneWidget);
      expect(find.text('Final outcome: diagnosed'), findsOneWidget);
      expect(find.text('Model'), findsWidgets);
      expect(find.text('Deterministic'), findsWidgets);
      expect(
        find.textContaining('Model reasoning (unverified)'),
        findsNWidgets(2),
      );
    });

    testWidgets('filters model turns and deterministic steps', (tester) async {
      await openTrace(tester, 'run_ai');
      await tester.tap(find.byKey(const Key('trace-filter-model')));
      await tester.pumpAndSettle();
      expect(find.text('Model review'), findsNWidgets(2));
      expect(find.text('Tool call: get_incident_details'), findsNothing);
      await tester.tap(find.byKey(const Key('trace-filter-deterministic')));
      await tester.pumpAndSettle();
      expect(find.text('Model review'), findsNothing);
      expect(find.text('Tool call: get_incident_details'), findsOneWidget);
    });

    testWidgets('expands an event to show its recorded details', (
      tester,
    ) async {
      await openTrace(tester, 'run_rules');
      await tester.tap(find.text('Evidence validation'));
      await tester.pumpAndSettle();
      expect(find.text('Evidence types'), findsOneWidget);
    });

    testWidgets('a rejected construction is visible in the trace', (
      tester,
    ) async {
      await openTrace(tester, 'run_rejected');
      expect(
        find.text('Claim construction from stored records'),
        findsOneWidget,
      );
      expect(find.text('rejected'), findsOneWidget);
      expect(find.text('Proposed diagnosis (unvalidated)'), findsNothing);
    });
  });
}
