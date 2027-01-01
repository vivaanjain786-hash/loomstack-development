import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

/// Resolve the build-time API URL; only debug builds may use local HTTP.
String resolveApiBaseUrl(String configured, {required bool debug}) {
  final value = configured.trim();
  final candidate = value.isEmpty && debug ? 'http://10.0.2.2:5000' : value;
  final uri = Uri.tryParse(candidate);
  if (uri == null ||
      !uri.hasAuthority ||
      uri.host.isEmpty ||
      (uri.scheme != 'http' && uri.scheme != 'https') ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      (uri.hasPort && (uri.port < 1 || uri.port > 65535))) {
    throw const FormatException('Configure a valid API_BASE_URL.');
  }
  if (!debug && uri.scheme != 'https') {
    throw const FormatException('HTTPS API_BASE_URL is required outside debug builds.');
  }
  return uri.toString().replaceFirst(RegExp(r'/+$'), '');
}

class LoomStackApi {
  LoomStackApi({
    required this.baseUrl,
    http.Client Function()? clientFactory,
    this.loginTimeout = const Duration(seconds: 15),
    this.requestTimeout = const Duration(seconds: 30),
  }) : _clientFactory = clientFactory ?? http.Client.new;

  final String baseUrl;
  final http.Client Function() _clientFactory;
  final Duration loginTimeout;
  final Duration requestTimeout;

  // Request-scoped clients close even on timeout. Preserve transport errors
  // separately from HTTP errors for the existing offline draft workflows.
  Future<http.Response> _request(
    Future<http.Response> Function(http.Client) send, {
    required Duration timeout,
  }) async {
    final client = _clientFactory();
    try {
      return await send(client).timeout(timeout);
    } finally {
      client.close();
    }
  }

  String? session;
  String? companyId;
  String? tenantId;
  String? customerAccountId;

  Map<String, String> get _headers {
    final headers = <String, String>{"Content-Type": "application/json"};
    if (session != null) headers["Authorization"] = "Bearer $session";
    if (companyId != null) headers["X-Company-Id"] = companyId!;
    if (tenantId != null) headers["X-Tenant-Id"] = tenantId!;
    if (customerAccountId != null) {
      headers["X-Customer-Account-Id"] = customerAccountId!;
    }
    return headers;
  }

  Future<Map<String, dynamic>> login({
    required String email,
    required String password,
    String principalType = "internal",
  }) async {
    final response = await _request(
      (client) async {
        final request = http.Request(
          'POST', Uri.parse("$baseUrl/api/v1/auth/login"),
        )
          ..followRedirects = false
          ..headers['Content-Type'] = 'application/json'
          ..body = jsonEncode({
            "email": email,
            "password": password,
            "principal_type": principalType,
          });
        return http.Response.fromStream(await client.send(request));
      },
      timeout: loginTimeout,
    );
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(_message(_decode(response)), response.statusCode);
    }
    final data = jsonDecode(utf8.decode(response.bodyBytes));
    if (data is! Map<String, dynamic>) {
      throw const FormatException('Invalid login response.');
    }
    final token = data['session'];
    final companies = data['companies'];
    if (token is! String ||
        token.trim().isEmpty ||
        companies is! List ||
        companies.isEmpty ||
        companies.any((company) =>
            company is! Map ||
            company['company_id'] is! String ||
            (company['company_id'] as String).trim().isEmpty)) {
      throw const FormatException('Invalid login response.');
    }
    session = token;
    return data;
  }

  Future<List<dynamic>> getList(String path) async {
    final response = await _request(
      (client) => client.get(
        Uri.parse("$baseUrl/api/v1/$path"),
        headers: _headers,
      ),
      timeout: requestTimeout,
    );
    if (response.statusCode >= 400) {
      final data = _decode(response);
      throw ApiException(_message(data), response.statusCode);
    }
    try {
      final data = jsonDecode(response.body);
      return data is List ? data : <dynamic>[];
    } catch (_) {
      return <dynamic>[];
    }
  }

  Future<Map<String, dynamic>> getMap(String path) async {
    final response = await _request(
      (client) => client.get(
        Uri.parse("$baseUrl/api/v1/$path"),
        headers: _headers,
      ),
      timeout: requestTimeout,
    );
    final data = _decode(response);
    if (response.statusCode >= 400) {
      throw ApiException(_message(data), response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> post(
    String path,
    Map<String, dynamic> body, {
    String? idempotencyKey,
    Duration? timeout,
  }) async {
    final headers = Map<String, String>.from(_headers);
    if (idempotencyKey != null) headers['Idempotency-Key'] = idempotencyKey;
    final response = await _request(
      (client) => client.post(
        Uri.parse("$baseUrl/api/v1/$path"),
        headers: headers,
        body: jsonEncode(body),
      ),
      timeout: timeout ?? requestTimeout,
    );
    final data = _decode(response);
    if (response.statusCode >= 400) {
      throw ApiException(_message(data), response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> uploadDocument(
    File file, {
    required String mimeType,
    String? idempotencyKey,
  }) async {
    final uploadId = idempotencyKey ?? const Uuid().v4();
    final bytes = await file.readAsBytes();
    final checksum = sha256.convert(bytes).toString();
    final name =
        file.uri.pathSegments.isEmpty ? 'document' : file.uri.pathSegments.last;
    final grant = await post(
      'documents/upload-url',
      {
        'mime_type': mimeType,
        'checksum_sha256': checksum,
        'byte_size': bytes.length,
        'original_filename': name,
      },
      idempotencyKey: uploadId,
    );
    final headers = Map<String, String>.from(grant['headers'] as Map);
    headers['x-amz-meta-sha256'] = checksum;
    headers['x-amz-meta-company-id'] = companyId!;
    // Retry the same signed request, so a transient interruption cannot create duplicate objects.
    http.Response? uploaded;
    for (var attempt = 0; attempt < 4; attempt++) {
      try {
        uploaded = await http
            .put(
              Uri.parse(grant['upload_url'] as String),
              headers: headers,
              body: bytes,
            )
            .timeout(const Duration(minutes: 2));
        if (uploaded.statusCode >= 200 && uploaded.statusCode < 300) break;
      } catch (_) {
        if (attempt == 3) rethrow;
      }
      await Future<void>.delayed(Duration(seconds: 1 << attempt));
    }
    if (uploaded == null ||
        uploaded.statusCode < 200 ||
        uploaded.statusCode >= 300) {
      throw ApiException(
        'Document upload failed; it can be retried safely.',
        uploaded?.statusCode ?? 503,
      );
    }
    return post(
      'documents/confirm-upload',
      {
        'storage_key': grant['storage_key'],
        'checksum_sha256': checksum,
        'mime_type': mimeType,
        'original_filename': name,
      },
      idempotencyKey: uploadId,
    );
  }

  Future<Map<String, dynamic>> uploadAndExtractOcr({
    required File file,
    required String mimeType,
    required String millName,
    required String rawText,
    String documentType = 'GENERIC',
    String? brand,
    String? barcodeRaw,
    String? workflowContext,
    String? idempotencyKey,
  }) async {
    final opId = idempotencyKey ?? const Uuid().v4();
    final bytes = await file.readAsBytes();
    final checksum = sha256.convert(bytes).toString();
    final originalFilename =
        file.uri.pathSegments.isEmpty ? 'document' : file.uri.pathSegments.last;

    // 1. Upload original document immutably to private object storage.
    final uploaded = await uploadDocument(
      file,
      mimeType: mimeType,
      idempotencyKey: opId,
    );

    // 2. Register OCR job with on-device ML Kit engine metadata.
    final job = await post(
      'ocr/jobs',
      {
        'mill_name': millName,
        'storage_key': uploaded['storage_key'],
        'checksum_sha256': checksum,
        'mime_type': mimeType,
        'byte_size': bytes.length,
        'original_filename': originalFilename,
        'engine': 'mlkit-android',
        'engine_version': 'google-mlkit-latin',
        if (workflowContext != null) 'workflow_context': workflowContext,
      },
      idempotencyKey: opId,
    );

    // If an identical SHA-256 document was already processed, return it cleanly.
    if (job['duplicate'] == true) {
      return job;
    }

    // 3. Submit on-device raw_text and barcode for deterministic mill parsing.
    return post(
      'ocr/jobs/${job['ocr_job_id']}/extract',
      {
        'mill_name': millName,
        'document_type': documentType,
        'raw_text': rawText,
        'engine_version': 'mlkit-android',
        if (brand != null) 'brand': brand,
        if (barcodeRaw != null) 'barcode_raw': barcodeRaw,
      },
      timeout: const Duration(minutes: 2),
    );
  }

  Future<Map<String, dynamic>> reviewOcrJob({
    required String jobId,
    required String decision, // 'APPROVE' or 'REJECT'
    Map<String, dynamic>? correctedPayload,
    String? reason,
  }) {
    return post('ocr/jobs/$jobId/review', {
      'decision': decision,
      if (correctedPayload != null) 'corrected_payload': correctedPayload,
      if (reason != null) 'reason': reason,
    });
  }

  Map<String, dynamic> _decode(http.Response response) {
    try {
      final value = jsonDecode(response.body);
      if (value is Map) return Map<String, dynamic>.from(value);
      return {"value": value};
    } catch (_) {
      return {
        "error": {"message": "Invalid server response"},
      };
    }
  }

  String _message(Map<String, dynamic> data) {
    final error = data["error"];
    if (error is Map) return error["message"]?.toString() ?? "Request failed";
    return data["message"]?.toString() ?? "Request failed";
  }
}

class ApiException implements Exception {
  ApiException(this.message, this.statusCode);

  final String message;
  final int statusCode;

  @override
  String toString() => message;
}

/// Safe user-facing login messages; never show raw exceptions or URLs.
String loginErrorMessage(Object error) {
  if (error is TimeoutException) {
    return 'Connection timed out. Please try again.';
  }
  if (error is SocketException || error is http.ClientException) {
    return 'Unable to connect to the server. Check your connection and try again.';
  }
  if (error is ApiException) {
    if (error.statusCode == 400) return 'Check your email and password and try again.';
    if (error.statusCode == 401) return 'Invalid email or password.';
    if (error.statusCode == 403) return 'No active company access is available.';
    if (error.statusCode == 429) return 'Too many attempts. Please try again later.';
    if (error.statusCode >= 500) return 'Server temporarily unavailable. Please try again.';
    return 'Unable to sign in. Please try again.';
  }
  if (error is FormatException) return 'Unexpected server response. Please try again.';
  return 'Unable to sign in. Please try again.';
}
