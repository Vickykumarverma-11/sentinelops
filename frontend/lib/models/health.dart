import '../core/json.dart';

class ModelHealth {
  const ModelHealth({
    required this.runtime,
    required this.name,
    required this.available,
    required this.detail,
  });

  factory ModelHealth.fromJson(JsonReader json) => ModelHealth(
    runtime: json.string('runtime'),
    name: json.string('name'),
    available: json.boolean('available'),
    detail: json.string('detail'),
  );

  final String runtime;
  final String name;
  final bool available;
  final String detail;
}

class Health {
  const Health({
    required this.status,
    required this.version,
    required this.incidentsLoaded,
    required this.database,
    required this.model,
  });

  factory Health.fromJson(JsonReader json) => Health(
    status: json.string('status'),
    version: json.string('version'),
    incidentsLoaded: json.integer('incidents_loaded'),
    database: json.string('database'),
    model: ModelHealth.fromJson(json.object('model')),
  );

  final String status;
  final String version;
  final int incidentsLoaded;
  final String database;
  final ModelHealth model;

  bool get ok => status == 'ok';
}
