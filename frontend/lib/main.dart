import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/config.dart';
import 'core/routes.dart';
import 'data/sentinel_repository.dart';

void main() {
  final config = AppConfig.fromEnvironment();
  final repository = SentinelRepository(ApiClient(baseUrl: config.apiBaseUrl));
  runApp(SentinelOpsApp(repository: repository));
}

class SentinelOpsApp extends StatelessWidget {
  const SentinelOpsApp({super.key, required this.repository});

  final SentinelRepository repository;

  @override
  Widget build(BuildContext context) => MaterialApp(
    title: 'SentinelOps',
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF1F4E79)),
      cardTheme: const CardThemeData(elevation: 0.5),
      visualDensity: VisualDensity.standard,
    ),
    initialRoute: Routes.home,
    onGenerateRoute: Routes.generator(repository),
    onUnknownRoute: Routes.unknown,
  );
}
