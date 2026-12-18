import 'package:flutter/material.dart';

import '../data/sentinel_repository.dart';
import '../features/dashboard/dashboard_screen.dart';
import '../features/incident/incident_screen.dart';
import '../features/investigation/investigation_screen.dart';
import '../models/investigation.dart';

/// Named routes, so the browser URL names what is on screen
/// (`#/investigations/RUN-…`) and a refresh or a bookmark reopens it.
///
/// On a refresh Flutter rebuilds the stack from the URL's prefixes
/// (`/`, `/investigations`, `/investigations/RUN-…`); unknown prefixes are
/// skipped, so Back from a reopened run returns to the dashboard.
abstract final class Routes {
  static const home = '/';
  static String incident(String incidentId) => '/incidents/$incidentId';
  static String investigation(String runId) => '/investigations/$runId';

  static final _incident = RegExp(r'^/incidents/(INC-[0-9A-F]{6})$');
  static final _investigation = RegExp(r'^/investigations/(RUN-[0-9A-F]{16})$');

  static RouteFactory generator(SentinelRepository repository) => (settings) {
    final name = settings.name ?? home;
    Widget? screen;
    if (name == home) {
      screen = DashboardScreen(repository: repository);
    } else if (_incident.firstMatch(name) case final match?) {
      screen = IncidentScreen(repository: repository, incidentId: match[1]!);
    } else if (_investigation.firstMatch(name) case final match?) {
      final initial = settings.arguments;
      screen = InvestigationScreen(
        repository: repository,
        runId: match[1]!,
        initialRun: initial is InvestigationRun ? initial : null,
      );
    }
    if (screen == null) return null;
    return MaterialPageRoute<void>(
      settings: RouteSettings(name: name, arguments: settings.arguments),
      builder: (_) => screen!,
    );
  };

  static Route<void> unknown(RouteSettings settings) => MaterialPageRoute<void>(
    settings: settings,
    builder: (context) => Scaffold(
      appBar: AppBar(title: const Text('Not found')),
      body: Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text('There is nothing at this address.'),
            const SizedBox(height: 12),
            FilledButton(
              onPressed: () =>
                  Navigator.of(context)
                      .pushNamedAndRemoveUntil(home, (_) => false),
              child: const Text('Open the dashboard'),
            ),
          ],
        ),
      ),
    ),
  );
}
