import '../core/api_client.dart';
import '../core/json.dart';
import '../models/health.dart';
import '../models/incident.dart';
import '../models/investigation.dart';
import '../models/trace.dart';

/// Typed access to the SentinelOps API (`/api/v1`). Screens depend on this,
/// never on HTTP or JSON. A response that does not match the contract becomes
/// an [ApiException] with code `invalid_response`.
class SentinelRepository {
  SentinelRepository(this._client);

  final ApiClient _client;

  /// A local model may need several minutes; the server bounds a run at 15.
  static const investigationTimeout = Duration(minutes: 20);

  Future<Health> health() =>
      _read(_client.get('/api/v1/health'), Health.fromJson);

  Future<IncidentList> incidents() =>
      _read(_client.get('/api/v1/incidents'), IncidentList.fromJson);

  Future<IncidentDetail> incident(String incidentId) => _read(
    _client.get('/api/v1/incidents/${Uri.encodeComponent(incidentId)}'),
    IncidentDetail.fromJson,
  );

  Future<List<RunBrief>> recentRuns({int limit = 10}) => _read(
    _client.get('/api/v1/investigations', query: {'limit': '$limit'}),
    (json) => json.list('runs', RunBrief.fromJson),
  );

  Future<InvestigationRun> startInvestigation(
    String incidentId,
    Strategy strategy,
  ) => _read(
    _client.post('/api/v1/investigations', {
      'incident_id': incidentId,
      'strategy': strategy.wire,
    }, timeout: investigationTimeout),
    InvestigationRun.fromJson,
  );

  Future<InvestigationRun> investigation(String runId) => _read(
    _client.get('/api/v1/investigations/${Uri.encodeComponent(runId)}'),
    InvestigationRun.fromJson,
  );

  Future<InvestigationTrace> trace(String runId) => _read(
    _client.get('/api/v1/investigations/${Uri.encodeComponent(runId)}/trace'),
    InvestigationTrace.fromJson,
  );

  static Future<T> _read<T>(
    Future<Object?> body,
    T Function(JsonReader json) parse,
  ) async {
    final decoded = await body;
    try {
      return parse(JsonReader(decoded));
    } on FormatException catch (error) {
      throw ApiException(
        code: 'invalid_response',
        message:
            'The API response did not match the expected format (${error.message}).',
      );
    }
  }
}
