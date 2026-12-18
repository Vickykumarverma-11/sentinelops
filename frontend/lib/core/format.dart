/// Small, dependency-free formatters. Every timestamp is shown in UTC, as the
/// API sends it, so the dashboard and the stored evidence never disagree.
String formatUtc(DateTime? value) {
  if (value == null) return '—';
  final t = value.toUtc();
  String two(int n) => n.toString().padLeft(2, '0');
  return '${t.year}-${two(t.month)}-${two(t.day)} ${two(t.hour)}:${two(t.minute)}:${two(t.second)} UTC';
}

String formatTime(DateTime value) {
  final t = value.toUtc();
  String two(int n) => n.toString().padLeft(2, '0');
  return '${two(t.hour)}:${two(t.minute)} UTC';
}

String formatDuration(double? milliseconds) {
  if (milliseconds == null) return '—';
  if (milliseconds < 1000) return '${milliseconds.toStringAsFixed(0)} ms';
  final seconds = milliseconds / 1000;
  if (seconds < 120) return '${seconds.toStringAsFixed(1)} s';
  return '${(seconds / 60).toStringAsFixed(1)} min';
}

/// `redis_outage` → `Redis outage`.
String humanise(String value) {
  final words = value.replaceAll('_', ' ').replaceAll('-', ' ').trim();
  return words.isEmpty ? words : words[0].toUpperCase() + words.substring(1);
}

/// A running clock: `8 s`, `2 min 05 s`.
String formatElapsed(Duration? value) {
  if (value == null) return '—';
  final seconds = value.inSeconds;
  if (seconds < 60) return '$seconds s';
  return '${seconds ~/ 60} min ${(seconds % 60).toString().padLeft(2, '0')} s';
}
