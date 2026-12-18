/// Build-time configuration. No secrets live here: the API has no credentials.
///
/// Override the API URL with
/// `flutter run -d chrome --web-port 8080 --dart-define=SENTINELOPS_API_URL=http://127.0.0.1:8000`.
class AppConfig {
  const AppConfig({required this.apiBaseUrl});

  factory AppConfig.fromEnvironment() => AppConfig(
    apiBaseUrl: Uri.parse(
      const String.fromEnvironment(
        'SENTINELOPS_API_URL',
        defaultValue: 'http://127.0.0.1:8000',
      ),
    ),
  );

  final Uri apiBaseUrl;
}
