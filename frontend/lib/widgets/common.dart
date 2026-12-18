import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../models/investigation.dart';
import '../state/load_state.dart';

/// Renders a [LoadState]: a spinner, a retryable error, or [builder].
class LoadStateView<T> extends StatelessWidget {
  const LoadStateView({
    super.key,
    required this.state,
    required this.builder,
    this.onRetry,
  });

  final LoadState<T> state;
  final Widget Function(BuildContext context, T value) builder;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) => switch (state) {
    Loading<T>() => const Center(
      child: Padding(
        padding: EdgeInsets.all(32),
        child: CircularProgressIndicator(),
      ),
    ),
    LoadFailed<T>(:final error) => ErrorPanel(error: error, onRetry: onRetry),
    Loaded<T>(:final value) => builder(context, value),
  };
}

class ErrorPanel extends StatelessWidget {
  const ErrorPanel({super.key, required this.error, this.onRetry});

  final ApiException error;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              error.isNetwork ? Icons.cloud_off : Icons.error_outline,
              size: 40,
              color: scheme.error,
            ),
            const SizedBox(height: 12),
            Text(error.message, textAlign: TextAlign.center),
            const SizedBox(height: 4),
            Text(
              error.code,
              style: Theme.of(context).textTheme.bodySmall
                  ?.copyWith(color: scheme.outline),
            ),
            if (onRetry != null) ...[
              const SizedBox(height: 16),
              OutlinedButton.icon(
                onPressed: onRetry,
                icon: const Icon(Icons.refresh),
                label: const Text('Retry'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class EmptyState extends StatelessWidget {
  const EmptyState({super.key, required this.icon, required this.message});

  final IconData icon;
  final String message;

  @override
  Widget build(BuildContext context) {
    final color = Theme.of(context).colorScheme.outline;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 24),
      child: Column(
        children: [
          Icon(icon, color: color, size: 32),
          const SizedBox(height: 8),
          Text(
            message,
            style: TextStyle(color: color),
            textAlign: TextAlign.center,
          ),
        ],
      ),
    );
  }
}

class SectionCard extends StatelessWidget {
  const SectionCard({
    super.key,
    required this.title,
    required this.child,
    this.trailing,
  });

  final String title;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) => Card(
    margin: const EdgeInsets.only(bottom: 16),
    child: Padding(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  title,
                  style: Theme.of(context).textTheme.titleMedium,
                ),
              ),
              ?trailing,
            ],
          ),
          const SizedBox(height: 12),
          child,
        ],
      ),
    ),
  );
}

class InfoRow extends StatelessWidget {
  const InfoRow(this.label, this.value, {super.key});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => Semantics(
    // SelectableText is not exposed to assistive technology on the web: name the
    // row and its value explicitly so screen readers (and browser tests) read them.
    label: '$label: $value',
    excludeSemantics: true,
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 160,
            child: Text(
              label,
              style: TextStyle(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            ),
          ),
          Expanded(child: SelectableText(value)),
        ],
      ),
    ),
  );
}

/// Selectable text that assistive technology can also read.
class ReadableText extends StatelessWidget {
  const ReadableText(this.text, {super.key, this.style});

  final String text;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) => Semantics(
    label: text,
    excludeSemantics: true,
    child: SelectableText(text, style: style),
  );
}

class Pill extends StatelessWidget {
  const Pill({super.key, required this.label, required this.color, this.icon});

  final String label;
  final Color color;
  final IconData? icon;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
    decoration: BoxDecoration(
      color: color.withValues(alpha: 0.12),
      borderRadius: BorderRadius.circular(12),
      border: Border.all(color: color.withValues(alpha: 0.5)),
    ),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (icon != null) ...[
          Icon(icon, size: 14, color: color),
          const SizedBox(width: 4),
        ],
        Text(
          label,
          style: TextStyle(
            color: color,
            fontWeight: FontWeight.w600,
            fontSize: 12,
          ),
        ),
      ],
    ),
  );
}

class SeverityPill extends StatelessWidget {
  const SeverityPill(this.severity, {super.key});

  final String severity;

  @override
  Widget build(BuildContext context) {
    final color = switch (severity) {
      'sev1' => Colors.red.shade700,
      'sev2' => Colors.deepOrange.shade700,
      'sev3' => Colors.amber.shade800,
      _ => Colors.blueGrey,
    };
    return Pill(label: severity.toUpperCase(), color: color);
  }
}

({Color color, IconData icon}) verdictStyle(
  Verdict verdict,
) => switch (verdict) {
  Verdict.diagnosed => (color: Colors.green.shade700, icon: Icons.verified),
  Verdict.abstained => (color: Colors.amber.shade800, icon: Icons.help_outline),
  Verdict.failed => (color: Colors.red.shade700, icon: Icons.cancel_outlined),
  Verdict.modelUnavailable => (
    color: Colors.blueGrey.shade600,
    icon: Icons.power_off,
  ),
  Verdict.error => (color: Colors.red.shade900, icon: Icons.report_outlined),
  Verdict.queued => (color: Colors.blueGrey, icon: Icons.schedule),
  Verdict.running => (color: Colors.indigo, icon: Icons.hourglass_top),
  Verdict.unknown => (color: Colors.grey, icon: Icons.help),
};

class VerdictPill extends StatelessWidget {
  const VerdictPill(this.verdict, {super.key});

  final Verdict verdict;

  @override
  Widget build(BuildContext context) {
    final style = verdictStyle(verdict);
    return Pill(label: verdict.label, color: style.color, icon: style.icon);
  }
}

/// Centres content and caps its width on wide screens.
class PageBody extends StatelessWidget {
  const PageBody({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Align(
    alignment: Alignment.topCenter,
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 1200),
      child: ListView(padding: const EdgeInsets.all(16), children: children),
    ),
  );
}
