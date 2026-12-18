import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import 'json.dart';

/// A failed API call, with the server's structured error when there is one.
class ApiException implements Exception {
  const ApiException({
    required this.code,
    required this.message,
    this.statusCode,
  });

  final String code;
  final String message;
  final int? statusCode;

  bool get isNetwork => code == 'network_error' || code == 'timeout';

  @override
  String toString() => 'ApiException($code, $statusCode): $message';
}

/// The single HTTP entry point. Decodes JSON and maps every failure, including
/// network errors, timeouts and unexpected bodies, to an [ApiException].
class ApiClient {
  ApiClient({
    required this.baseUrl,
    http.Client? httpClient,
    this.timeout = const Duration(seconds: 20),
  }) : _http = httpClient ?? http.Client();

  final Uri baseUrl;
  final Duration timeout;
  final http.Client _http;

  static const _headers = {'Accept': 'application/json'};

  Uri _uri(String path, [Map<String, String>? query]) => baseUrl.replace(
    path: '${baseUrl.path}$path'.replaceAll('//', '/'),
    queryParameters: query,
  );

  Future<Object?> get(String path, {Map<String, String>? query}) =>
      _send(() => _http.get(_uri(path, query), headers: _headers), timeout);

  Future<Object?> post(
    String path,
    Object body, {
    Duration? timeout,
    Map<String, String> headers = const {},
  }) => _send(
    () => _http.post(
      _uri(path),
      headers: {..._headers, 'Content-Type': 'application/json', ...headers},
      body: jsonEncode(body),
    ),
    timeout ?? this.timeout,
  );

  Future<Object?> _send(
    Future<http.Response> Function() request,
    Duration limit,
  ) async {
    final http.Response response;
    try {
      response = await request().timeout(limit);
    } on TimeoutException {
      throw const ApiException(
        code: 'timeout',
        message: 'The SentinelOps API did not answer in time.',
      );
    } on http.ClientException {
      throw ApiException(
        code: 'network_error',
        message:
            'Cannot reach the SentinelOps API at $baseUrl. Is the backend running?',
      );
    }

    final Object? decoded;
    try {
      decoded = response.body.isEmpty ? null : jsonDecode(response.body);
    } on FormatException {
      throw ApiException(
        code: 'invalid_response',
        message: 'The API returned a response that is not JSON.',
        statusCode: response.statusCode,
      );
    }

    if (response.statusCode >= 200 && response.statusCode < 300) return decoded;
    throw _error(response.statusCode, decoded);
  }

  static ApiException _error(int status, Object? body) {
    try {
      final error = JsonReader(body).object('error');
      return ApiException(
        code: error.string('code'),
        message: error.string('message'),
        statusCode: status,
      );
    } on FormatException {
      return ApiException(
        code: 'http_$status',
        message: 'The API request failed (HTTP $status).',
        statusCode: status,
      );
    }
  }

  void close() => _http.close();
}
