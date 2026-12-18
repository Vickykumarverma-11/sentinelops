import 'package:flutter_test/flutter_test.dart';
import 'package:sentinelops_dashboard/core/json.dart';
import 'package:sentinelops_dashboard/models/health.dart';
import 'package:sentinelops_dashboard/models/incident.dart';
import 'package:sentinelops_dashboard/models/investigation.dart';
import 'package:sentinelops_dashboard/models/trace.dart';

import 'support.dart';

void main() {
  group('health', () {
    test('parses an available model', () {
      final health = Health.fromJson(fixtureReader('health'));
      expect(health.ok, isTrue);
      expect(health.incidentsLoaded, 4); // S11: four scenarios
      expect(health.model.available, isTrue);
    });

    test('parses an unavailable model without becoming unhealthy', () {
      final health = Health.fromJson(fixtureReader('health_model_down'));
      expect(health.ok, isTrue);
      expect(health.model.available, isFalse);
    });
  });

  group('incidents', () {
    test('parses the incident list and strategies', () {
      final list = IncidentList.fromJson(fixtureReader('incidents'));
      // S11: every exported scenario's incident, in the API's order.
      expect(list.incidents.map((i) => i.incidentId), [
        'INC-012104',
        'INC-1D23BF',
        'INC-4C4B7E',
        'INC-AB4B24',
      ]);
      final incident = list.incidents.last;
      expect(incident.incidentId, 'INC-AB4B24');
      expect(incident.severity, 'sev3');
      expect(incident.detectedAt, DateTime.utc(2026, 12, 3, 10, 35));
      expect(incident.detectedAt.isUtc, isTrue);
      expect(incident.availableStrategies, [Strategy.rules, Strategy.ai]);
      expect(incident.latestRun, isNotNull);
      expect(list.strategies.map((s) => s.investigator), [
        'rules-v1',
        'graph-v2',
      ]);
    });

    test('a never-investigated incident has no latest run', () {
      final list = IncidentList.fromJson(fixtureReader('incidents_empty'));
      expect(list.incidents, hasLength(4));
      expect(list.incidents.every((i) => i.latestRun == null), isTrue);
    });

    test('parses the incident detail and evidence summary', () {
      final detail = IncidentDetail.fromJson(fixtureReader('incident_detail'));
      final counts = detail.evidence.counts;
      expect(
        counts.total,
        counts.healthChecks + counts.logEvents + counts.metricSnapshots,
      );
      expect(detail.evidence.byService, hasLength(5));
      expect(
        detail.evidence.byService.fold<int>(
          0,
          (sum, s) => sum + s.counts.total,
        ),
        counts.total,
      );
      expect(detail.dependencies, hasLength(7));
      expect(detail.strategies, hasLength(2));
      expect(detail.recentRuns, hasLength(2));
    });
  });

  group('investigation runs', () {
    InvestigationRun run(String name) =>
        InvestigationRun.fromJson(fixtureReader(name));

    test(
      'a rules diagnosis carries the accepted root cause and confidence',
      () {
        final r = run('run_rules');
        expect(r.verdict, Verdict.diagnosed);
        expect(r.diagnosis!.category, 'redis_outage');
        expect(r.diagnosis!.componentId, 'redis-cache');
        expect(r.confidence!.score, closeTo(0.8333, 1e-4));
        expect(
          r.confidence!.interpretation,
          contains('not a calibrated probability'),
        );
        expect(r.traceAvailable, isTrue);
        expect(r.model, isNull);
      },
    );

    test('an AI diagnosis names its model', () {
      final r = run('run_ai');
      expect(r.investigator, 'graph-v2');
      expect(r.model!.runtime, 'test_double');
      expect(r.verdict, Verdict.diagnosed);
    });

    test('a validation rejection has no diagnosis', () {
      final r = run('run_rejected');
      expect(r.verdict, Verdict.failed);
      expect(r.failureReason, 'validation_rejected');
      expect(r.diagnosis, isNull);
      expect(r.confidence, isNull);
    });

    test('an abstention has a reason and no diagnosis', () {
      final r = run('run_abstained');
      expect(r.verdict, Verdict.abstained);
      expect(r.abstentionReason, 'insufficient_evidence');
      expect(r.diagnosis, isNull);
    });

    test('model unavailable is an error run without a trace', () {
      final r = run('run_model_unavailable');
      expect(r.verdict, Verdict.modelUnavailable);
      expect(r.status, 'error');
      expect(r.error!.code, 'model_unavailable');
      expect(r.traceAvailable, isFalse);
      expect(r.outcome, isNull);
    });

    test('a diagnosis on a non-diagnosed outcome is refused', () {
      final json = Map<String, dynamic>.from(
        fixture('run_rejected')! as Map<String, dynamic>,
      );
      json['diagnosis'] = {
        'category': 'redis_outage',
        'component_id': 'redis-cache',
      };
      expect(
        () => InvestigationRun.fromJson(JsonReader(json)),
        throwsFormatException,
      );
    });

    test('an unknown verdict parses as unknown, never as diagnosed', () {
      expect(Verdict.parse('confirmed'), Verdict.unknown);
    });
  });

  group('traces', () {
    InvestigationTrace trace(String name) =>
        InvestigationTrace.fromJson(fixtureReader(name));

    test('a rules trace has only deterministic events in sequence', () {
      final t = trace('trace_rules');
      expect(
        t.events.map((e) => e.sequence),
        List.generate(t.events.length, (i) => i + 1),
      );
      expect(t.events.any((e) => e.isModel), isFalse);
      expect(t.events.last.kind, TraceEventKind.finalDecision);
      expect(t.counts['tool_calls'], 12);
      expect(t.modelName, isNull);
    });

    test('an AI trace separates model turns from tool calls', () {
      final t = trace('trace_ai');
      final turns = t.events
          .where((e) => e.kind == TraceEventKind.modelTurn)
          .toList();
      expect(turns, hasLength(2));
      expect(turns.every((e) => e.isModel), isTrue);
      expect(
        t.events
            .where((e) => e.kind == TraceEventKind.toolCall)
            .every((e) => !e.isModel),
        isTrue,
      );
      final requested = t.events[t.events.indexOf(turns.first) + 1];
      expect(requested.kind, TraceEventKind.toolCall);
      expect(t.candidates.single.candidateId, 'C1');
      expect(t.reviews.map((r) => r.nextStep), [
        'request_evidence',
        'conclude',
      ]);
    });

    test('a rejected trace shows the refused construction', () {
      final t = trace('trace_rejected');
      final construction = t.events.firstWhere(
        (e) => e.kind == TraceEventKind.claimConstruction,
      );
      expect(construction.status, 'rejected');
      expect(t.finalOutcome, 'failed');
    });
  });

  group('JsonReader', () {
    test('names the path of a type mismatch', () {
      final reader = JsonReader({
        'a': {'b': 1},
      });
      expect(
        () => reader.object('a').string('b'),
        throwsA(
          isA<FormatException>().having(
            (e) => e.message,
            'message',
            contains(r'$.a.b'),
          ),
        ),
      );
    });

    test('rejects a non-object root, bad timestamps and mixed lists', () {
      expect(() => JsonReader([1]), throwsFormatException);
      expect(
        () => JsonReader({'t': 'yesterday'}).dateTime('t'),
        throwsFormatException,
      );
      expect(
        () => JsonReader({
          'l': ['a', 1],
        }).strings('l'),
        throwsFormatException,
      );
    });
  });
}
