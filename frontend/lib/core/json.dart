/// Safe, typed reading of decoded JSON.
///
/// Every accessor checks the type of the value it reads and throws a
/// [FormatException] naming the JSON path on a mismatch, so a malformed API
/// response fails loudly at the boundary instead of deep inside a widget.
class JsonReader {
  JsonReader._(this._map, this.path);

  factory JsonReader(Object? value, [String path = r'$']) {
    if (value is! Map<String, dynamic>) {
      throw FormatException('$path: expected a JSON object');
    }
    return JsonReader._(value, path);
  }

  final Map<String, dynamic> _map;
  final String path;

  bool has(String key) => _map.containsKey(key) && _map[key] != null;

  T _value<T>(String key) {
    final value = _map[key];
    if (value is! T) {
      throw FormatException(
        '$path.$key: expected $T, got ${value.runtimeType}',
      );
    }
    return value;
  }

  String string(String key) => _value<String>(key);

  String? stringOrNull(String key) => has(key) ? string(key) : null;

  bool boolean(String key) => _value<bool>(key);

  int integer(String key) => _value<int>(key);

  double number(String key) => _value<num>(key).toDouble();

  double? numberOrNull(String key) => has(key) ? number(key) : null;

  DateTime dateTime(String key) {
    final text = string(key);
    final parsed = DateTime.tryParse(text);
    if (parsed == null) {
      throw FormatException('$path.$key: not an ISO 8601 timestamp');
    }
    return parsed.toUtc();
  }

  DateTime? dateTimeOrNull(String key) => has(key) ? dateTime(key) : null;

  JsonReader object(String key) => JsonReader(_map[key], '$path.$key');

  JsonReader? objectOrNull(String key) => has(key) ? object(key) : null;

  List<T> list<T>(String key, T Function(JsonReader item) parse) {
    final items = _value<List<dynamic>>(key);
    return [
      for (var i = 0; i < items.length; i++)
        parse(JsonReader(items[i], '$path.$key[$i]')),
    ];
  }

  List<String> strings(String key) {
    final items = _value<List<dynamic>>(key);
    return [
      for (var i = 0; i < items.length; i++)
        if (items[i] is String)
          items[i] as String
        else
          throw FormatException('$path.$key[$i]: expected String'),
    ];
  }

  Map<String, int> intMap(String key) {
    final value = _value<Map<String, dynamic>>(key);
    return value.map((k, v) {
      if (v is! int) throw FormatException('$path.$key.$k: expected int');
      return MapEntry(k, v);
    });
  }
}
