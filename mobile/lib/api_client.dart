import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

class ApiConfig {
  const ApiConfig._();

  static const Duration loginTimeout = Duration(seconds: 15);
  static const Duration standardTimeout = Duration(seconds: 30);
  static const Duration uploadTimeout = Duration(minutes: 2);
  static const Duration ocrTimeout = Duration(seconds: 90);
  static const Duration healthTimeout = Duration(seconds: 5);

  static String resolveBaseUrl({String? overrideUrl}) {
    const defined = String.fromEnvironment(
      'API_BASE_URL',
      defaultValue: 'http://10.0.2.2:5000',
    );
    final raw = (overrideUrl ?? defined).trim().replaceAll(RegExp(r'/+$'), '');
    if (kReleaseMode && !raw.startsWith('https://')) {
      throw const FormatException(
        'Production builds require an HTTPS server address.',
      );
    }
    return raw;
  }
}

class _CacheEntry {
  _CacheEntry(this.value, this.expiresAt);
  final Object value;
  final DateTime expiresAt;
  bool get isFresh => DateTime.now().isBefore(expiresAt);
}

class LoomStackApi {
  LoomStackApi({
    required String baseUrl,
    http.Client? client,
    this.onSessionExpired,
  })  : baseUrl = baseUrl.trim().replaceAll(RegExp(r'/+$'), ''),
        _client = client ?? http.Client(),
        _ownsClient = client == null;

  final String baseUrl;
  final http.Client _client;
  final bool _ownsClient;
  final VoidCallback? onSessionExpired;

  String? session;
  String? sessionExpiresAt;
  String? principalType;
  String? companyId;
  String? companyCode;
  String? companyName;
  String? tenantId;
  String? customerAccountId;
  Map<String, dynamic>? currentUser;
  List<Map<String, dynamic>> workspaces = <Map<String, dynamic>>[];

  final Map<String, _CacheEntry> _cache = <String, _CacheEntry>{};
  final Map<String, int> lastTimingsMs = <String, int>{};

  void dispose() {
    if (_ownsClient) {
      _client.close();
    }
  }

  void clearSession() {
    session = null;
    sessionExpiresAt = null;
    principalType = null;
    companyId = null;
    companyCode = null;
    companyName = null;
    tenantId = null;
    customerAccountId = null;
    currentUser = null;
    workspaces = <Map<String, dynamic>>[];
    _cache.clear();
  }

  void clearCache() => _cache.clear();

  void selectWorkspace(Map<String, dynamic> workspace) {
    companyId = workspace['company_id']?.toString();
    companyCode = workspace['company_code']?.toString();
    companyName = workspace['display_name']?.toString();
    final wsTenant = workspace['tenant_id']?.toString();
    const fallbackTenant = String.fromEnvironment(
      'LOOMSTACK_TENANT_ID',
      defaultValue: '',
    );
    tenantId = (wsTenant != null && wsTenant.isNotEmpty)
        ? wsTenant
        : (fallbackTenant.isNotEmpty ? fallbackTenant : null);
    customerAccountId = workspace['customer_account_id']?.toString();
    _cache.clear();
  }

  bool get isSessionExpired {
    final exp = sessionExpiresAt;
    if (exp == null || exp.isEmpty) return false;
    final parsed = DateTime.tryParse(exp);
    if (parsed == null) return false;
    return DateTime.now().isAfter(parsed);
  }

  Map<String, String> get _headers {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    if (session != null && session!.isNotEmpty) {
      headers['Authorization'] = 'Bearer $session';
    }
    if (companyId != null && companyId!.isNotEmpty) {
      headers['X-Company-Id'] = companyId!;
    }
    if (tenantId != null && tenantId!.isNotEmpty) {
      headers['X-Tenant-Id'] = tenantId!;
    }
    if (customerAccountId != null && customerAccountId!.isNotEmpty) {
      headers['X-Customer-Account-Id'] = customerAccountId!;
    }
    return headers;
  }

  Map<String, String> get _sessionOnlyHeaders {
    final headers = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    if (session != null && session!.isNotEmpty) {
      headers['Authorization'] = 'Bearer $session';
    }
    return headers;
  }

  Uri _uri(String path) {
    final clean = path.replaceFirst(RegExp(r'^/+'), '');
    return Uri.parse('$baseUrl/api/v1/$clean');
  }

  Future<http.Response> _send(
    String metricKey,
    Future<http.Response> Function() requestFn, {
    required Duration timeout,
    bool idempotentRetry = false,
    bool handleAuthExpiry = true,
  }) async {
    final sw = Stopwatch()..start();
    final maxAttempts = idempotentRetry ? 2 : 1;
    for (var attempt = 1; attempt <= maxAttempts; attempt++) {
      try {
        final response = await requestFn().timeout(timeout);
        sw.stop();
        lastTimingsMs[metricKey] = sw.elapsedMilliseconds;
        if (idempotentRetry &&
            attempt < maxAttempts &&
            (response.statusCode == 502 ||
                response.statusCode == 503 ||
                response.statusCode == 504)) {
          await Future<void>.delayed(const Duration(milliseconds: 350));
          continue;
        }
        if (handleAuthExpiry &&
            response.statusCode == 401 &&
            session != null &&
            session!.isNotEmpty) {
          clearSession();
          onSessionExpired?.call();
          throw ApiException(
            'Your session has expired. Please sign in again.',
            401,
            code: 'SESSION_EXPIRED',
          );
        }
        return response;
      } on TimeoutException {
        if (idempotentRetry && attempt < maxAttempts) {
          continue;
        }
        throw ApiException(
          'The server took too long to respond. Check your connection and try again.',
          408,
          code: 'TIMEOUT',
          isNetworkError: true,
        );
      } on SocketException {
        if (idempotentRetry && attempt < maxAttempts) {
          await Future<void>.delayed(const Duration(milliseconds: 350));
          continue;
        }
        throw ApiException(
          'Cannot reach the LoomStack server. Check Wi-Fi/hotspot and try again.',
          0,
          code: 'OFFLINE',
          isNetworkError: true,
        );
      } on HandshakeException {
        throw ApiException(
          'Secure connection to the server failed. Verify HTTPS configuration.',
          0,
          code: 'TLS_ERROR',
          isNetworkError: true,
        );
      } on http.ClientException {
        if (idempotentRetry && attempt < maxAttempts) {
          continue;
        }
        throw ApiException(
          'Network connection was interrupted. Please try again.',
          0,
          code: 'NETWORK_ERROR',
          isNetworkError: true,
        );
      }
    }
    throw ApiException(
      'Unable to complete the request. Please try again.',
      503,
      code: 'UNAVAILABLE',
    );
  }

  Future<bool> checkHealth() async {
    try {
      final response = await _send(
        'health',
        () => _client.get(_uri('health/live'), headers: const {'Accept': 'application/json'}),
        timeout: ApiConfig.healthTimeout,
        idempotentRetry: false,
        handleAuthExpiry: false,
      );
      return response.statusCode >= 200 && response.statusCode < 300;
    } catch (_) {
      return false;
    }
  }

  // ---------------------------------------------------------------------------
  // Authentication & session lifecycle
  // ---------------------------------------------------------------------------

  Future<Map<String, dynamic>> login({
    required String email,
    required String password,
    String principalType = 'internal',
  }) async {
    final response = await _send(
      'auth/login',
      () => _client.post(
        _uri('auth/login'),
        headers: const {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: jsonEncode({
          'email': email,
          'password': password,
          'principal_type': principalType,
        }),
      ),
      timeout: ApiConfig.loginTimeout,
      idempotentRetry: false,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Sign-in failed.');
    }
    _applyAuthPayload(data);
    return data;
  }

  Future<Map<String, dynamic>> registerCustomer({
    required String fullName,
    required String email,
    required String password,
    String? phone,
  }) async {
    final response = await _send(
      'auth/customer/register',
      () => _client.post(
        _uri('auth/customer/register'),
        headers: const {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
        },
        body: jsonEncode({
          'full_name': fullName,
          'email': email,
          'password': password,
          if (phone != null && phone.trim().isNotEmpty) 'phone': phone.trim(),
        }),
      ),
      timeout: ApiConfig.loginTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Registration failed.');
    }
    if (data['session'] != null && data['session'].toString().isNotEmpty) {
      _applyAuthPayload(data);
    }
    return data;
  }

  Future<Map<String, dynamic>> getPendingRegistrationStatus(
    String registrationToken,
  ) async {
    final response = await _send(
      'auth/customer/registration/status',
      () => _client.get(
        _uri('auth/customer/registration/status'),
        headers: {
          'Accept': 'application/json',
          'X-Registration-Token': registrationToken,
        },
      ),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Could not load registration status.');
    }
    return data;
  }

  Future<Map<String, dynamic>> resendPendingRegistrationOtp({
    required String registrationToken,
    required String channel,
  }) async {
    final response = await _send(
      'auth/customer/registration/resend',
      () => _client.post(
        _uri('auth/customer/registration/resend'),
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-Registration-Token': registrationToken,
        },
        body: jsonEncode({'channel': channel}),
      ),
      timeout: ApiConfig.standardTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Could not resend verification code.');
    }
    return data;
  }

  Future<Map<String, dynamic>> verifyPendingRegistrationOtp({
    required String registrationToken,
    required String channel,
    required String challengeId,
    required String code,
  }) async {
    final response = await _send(
      'auth/customer/registration/verify',
      () => _client.post(
        _uri('auth/customer/registration/verify'),
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-Registration-Token': registrationToken,
        },
        body: jsonEncode({
          'channel': channel,
          'challenge_id': challengeId,
          'code': code,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Verification failed.');
    }
    if (data['account_created'] == true &&
        data['session'] != null &&
        data['session'].toString().isNotEmpty) {
      _applyAuthPayload(data);
    }
    return data;
  }

  Future<Map<String, dynamic>> getPortalProfile() async {
    final response = await _send(
      'auth/portal/profile',
      () => _client.get(_uri('auth/portal/profile'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Could not load profile.');
    }
    return data;
  }

  Future<List<dynamic>> getSelfServiceCatalogue() async {
    final response = await _send(
      'auth/portal/catalogue',
      () => _client.get(_uri('auth/portal/catalogue'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    if (response.statusCode >= 400) {
      throw _buildError(_decodeMap(response), response.statusCode, fallback: 'Could not load catalogue.');
    }
    final decoded = jsonDecode(response.body);
    return decoded is List ? decoded : <dynamic>[];
  }

  Future<List<dynamic>> getSelfServiceEnquiries() async {
    final response = await _send(
      'auth/portal/enquiries',
      () => _client.get(_uri('auth/portal/enquiries'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    if (response.statusCode >= 400) {
      throw _buildError(_decodeMap(response), response.statusCode, fallback: 'Could not load enquiries.');
    }
    final decoded = jsonDecode(response.body);
    return decoded is List ? decoded : <dynamic>[];
  }

  Future<Map<String, dynamic>> submitSelfServiceEnquiry(Map<String, dynamic> body) async {
    final response = await _send(
      'auth/portal/enquiries',
      () => _client.post(
        _uri('auth/portal/enquiries'),
        headers: {..._sessionOnlyHeaders, 'Content-Type': 'application/json'},
        body: jsonEncode(body),
      ),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Could not submit enquiry.');
    }
    return data;
  }

  Future<Map<String, dynamic>> changePendingRegistrationContact({
    required String registrationToken,
    required String channel,
    String? email,
    String? phone,
  }) async {
    final response = await _send(
      'auth/customer/registration/change-contact',
      () => _client.post(
        _uri('auth/customer/registration/change-contact'),
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-Registration-Token': registrationToken,
        },
        body: jsonEncode({
          'channel': channel,
          if (email != null) 'email': email,
          if (phone != null) 'phone': phone,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode, fallback: 'Could not update contact details.');
    }
    return data;
  }

  void _applyAuthPayload(Map<String, dynamic> data) {
    session = data['session']?.toString();
    sessionExpiresAt = data['expires_at']?.toString();
    principalType = data['principal_type']?.toString();
    if (data['user'] is Map) {
      currentUser = Map<String, dynamic>.from(data['user'] as Map);
    }
    if (data['companies'] is List) {
      workspaces = (data['companies'] as List)
          .whereType<Map>()
          .map((e) => Map<String, dynamic>.from(e))
          .toList();
    } else {
      workspaces = <Map<String, dynamic>>[];
    }
    _cache.clear();
  }

  Future<void> logout() async {
    try {
      if (session != null && session!.isNotEmpty) {
        await _send(
          'auth/logout',
          () => _client.post(_uri('auth/logout'), headers: _sessionOnlyHeaders),
          timeout: ApiConfig.healthTimeout,
          handleAuthExpiry: false,
        );
      }
    } catch (_) {
      // Best-effort server revocation; local session is always cleared.
    } finally {
      clearSession();
    }
  }

  Future<Map<String, dynamic>> refreshSession() async {
    final response = await _send(
      'auth/refresh',
      () => _client.post(_uri('auth/refresh'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.loginTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    session = data['session']?.toString();
    sessionExpiresAt = data['expires_at']?.toString();
    return data;
  }

  Future<List<Map<String, dynamic>>> fetchWorkspaces() async {
    final response = await _send(
      'auth/workspaces',
      () => _client.get(_uri('auth/workspaces'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    final list = (data['companies'] as List? ?? <dynamic>[])
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList();
    workspaces = list;
    return list;
  }

  Future<Map<String, dynamic>> activateAccount({
    required String token,
    required String password,
    String purpose = 'STAFF_ACTIVATION',
  }) async {
    final response = await _send(
      'auth/activate',
      () => _client.post(
        _uri('auth/activate'),
        headers: const {'Content-Type': 'application/json', 'Accept': 'application/json'},
        body: jsonEncode({'token': token, 'password': password, 'purpose': purpose}),
      ),
      timeout: ApiConfig.loginTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> forgotPassword(String email) async {
    final response = await _send(
      'auth/forgot-password',
      () => _client.post(
        _uri('auth/forgot-password'),
        headers: const {'Content-Type': 'application/json', 'Accept': 'application/json'},
        body: jsonEncode({'email': email}),
      ),
      timeout: ApiConfig.loginTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> resetPassword({
    String? token,
    String? email,
    String? otp,
    required String password,
  }) async {
    final payload = <String, dynamic>{'password': password};
    if (email != null && otp != null && email.isNotEmpty && otp.isNotEmpty) {
      payload['email'] = email.trim().toLowerCase();
      payload['otp'] = otp.trim();
    } else if (token != null) {
      payload['token'] = token.trim();
    }
    final response = await _send(
      'auth/reset-password',
      () => _client.post(
        _uri('auth/reset-password'),
        headers: const {'Content-Type': 'application/json', 'Accept': 'application/json'},
        body: jsonEncode(payload),
      ),
      timeout: ApiConfig.loginTimeout,
      handleAuthExpiry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> changePassword({
    required String currentPassword,
    required String newPassword,
  }) async {
    final response = await _send(
      'auth/change-password',
      () => _client.post(
        _uri('auth/change-password'),
        headers: _sessionOnlyHeaders,
        body: jsonEncode({
          'current_password': currentPassword,
          'new_password': newPassword,
        }),
      ),
      timeout: ApiConfig.loginTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> getVerificationStatus() async {
    final response = await _send(
      'auth/verification/status',
      () => _client.get(_uri('auth/verification/status'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  Future<Map<String, dynamic>> requestVerificationCode({
    required String channel,
    String? phone,
    String? purpose,
  }) async {
    final response = await _send(
      'auth/verification/request',
      () => _client.post(
        _uri('auth/verification/request'),
        headers: _sessionOnlyHeaders,
        body: jsonEncode({
          'channel': channel,
          if (phone != null && phone.trim().isNotEmpty) 'phone': phone.trim(),
          if (purpose != null && purpose.isNotEmpty) 'purpose': purpose,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  Future<Map<String, dynamic>> confirmVerificationCode({
    required String challengeId,
    required String channel,
    required String destination,
    required String code,
    String? purpose,
  }) async {
    final response = await _send(
      'auth/verification/confirm',
      () => _client.post(
        _uri('auth/verification/confirm'),
        headers: _sessionOnlyHeaders,
        body: jsonEncode({
          'challenge_id': challengeId,
          'channel': channel,
          'destination': destination,
          'code': code,
          if (purpose != null && purpose.isNotEmpty) 'purpose': purpose,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  Future<Map<String, dynamic>> getEmailProviderStatus() =>
      getMap('notifications/email/status');

  Future<Map<String, dynamic>> enrollMfa() async {
    final response = await _send(
      'auth/mfa/enroll',
      () => _client.post(_uri('auth/mfa/enroll'), headers: _sessionOnlyHeaders),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  Future<Map<String, dynamic>> confirmMfa({
    required String code,
    String? customerAccountId,
  }) async {
    final response = await _send(
      'auth/mfa/confirm',
      () => _client.post(
        _uri('auth/mfa/confirm'),
        headers: _sessionOnlyHeaders,
        body: jsonEncode({
          'code': code,
          if (customerAccountId != null && customerAccountId.isNotEmpty)
            'customer_account_id': customerAccountId,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  Future<Map<String, dynamic>> claimInvitation({
    required String claimToken,
    required String email,
    required String phone,
  }) async {
    final response = await _send(
      'auth/portal/claim-invitation',
      () => _client.post(
        _uri('auth/portal/claim-invitation'),
        headers: _sessionOnlyHeaders,
        body: jsonEncode({
          'claim_token': claimToken,
          'email': email,
          'phone': phone,
        }),
      ),
      timeout: ApiConfig.standardTimeout,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) throw _buildError(data, response.statusCode);
    return data;
  }

  // ---------------------------------------------------------------------------
  // Staff portal invitation management
  // ---------------------------------------------------------------------------

  Future<List<dynamic>> listPortalInvitations() =>
      getList('customers/portal-invitations');

  Future<Map<String, dynamic>> createPortalInvitation({
    required String customerAccountId,
    int expiresHours = 72,
    String? notes,
  }) =>
      post(
        'customers/$customerAccountId/portal-invitations',
        {
          'expires_hours': expiresHours,
          if (notes != null && notes.trim().isNotEmpty) 'notes': notes.trim(),
        },
      );

  Future<Map<String, dynamic>> revokePortalInvitation(String invitationId) =>
      post('customers/portal-invitations/$invitationId/revoke', const {});

  Future<Map<String, dynamic>> getExecutiveSummary({bool forceRefresh = false}) =>
      getCachedMap(
        'dashboard/executive-summary',
        ttl: const Duration(seconds: 20),
        forceRefresh: forceRefresh,
      );

  // ---------------------------------------------------------------------------
  // Generic REST helpers (strict JSON validation, safe idempotent retries)
  // ---------------------------------------------------------------------------

  Future<List<dynamic>> getList(String path, {Duration? timeout}) async {
    final response = await _send(
      path,
      () => _client.get(_uri(path), headers: _headers),
      timeout: timeout ?? ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    if (response.statusCode >= 400) {
      throw _buildError(_decodeMap(response), response.statusCode);
    }
    try {
      final data = jsonDecode(response.body);
      if (data is List) return data;
      throw const FormatException('Expected list');
    } catch (_) {
      throw ApiException(
        'The server returned an unexpected data format. Please try again.',
        502,
        code: 'INVALID_RESPONSE',
      );
    }
  }

  Future<Map<String, dynamic>> getMap(String path, {Duration? timeout}) async {
    final response = await _send(
      path,
      () => _client.get(_uri(path), headers: _headers),
      timeout: timeout ?? ApiConfig.standardTimeout,
      idempotentRetry: true,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
    }
    return data;
  }

  Future<Map<String, dynamic>> getCachedMap(
    String path, {
    Duration ttl = const Duration(seconds: 30),
    bool forceRefresh = false,
  }) async {
    final key = '$companyId:$path';
    if (!forceRefresh) {
      final hit = _cache[key];
      if (hit != null && hit.isFresh) {
        return hit.value as Map<String, dynamic>;
      }
    }
    final data = await getMap(path);
    _cache[key] = _CacheEntry(data, DateTime.now().add(ttl));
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
    final response = await _send(
      path,
      () => _client.post(
        _uri(path),
        headers: headers,
        body: jsonEncode(body),
      ),
      timeout: timeout ?? ApiConfig.standardTimeout,
      // Never auto-retry non-idempotent POST requests (prevents duplicate financial writes).
      idempotentRetry: false,
    );
    final data = _decodeMap(response);
    if (response.statusCode >= 400) {
      throw _buildError(data, response.statusCode);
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
    if (companyId != null) headers['x-amz-meta-company-id'] = companyId!;
    http.Response? uploaded;
    for (var attempt = 0; attempt < 3; attempt++) {
      try {
        uploaded = await _client
            .put(
              Uri.parse(grant['upload_url'] as String),
              headers: headers,
              body: bytes,
            )
            .timeout(ApiConfig.uploadTimeout);
        if (uploaded.statusCode >= 200 && uploaded.statusCode < 300) break;
      } catch (_) {
        if (attempt == 2) {
          throw ApiException(
            'Document upload failed. Please check your connection and retry.',
            503,
            code: 'UPLOAD_FAILED',
            isNetworkError: true,
          );
        }
      }
      await Future<void>.delayed(Duration(seconds: 1 << attempt));
    }
    if (uploaded == null || uploaded.statusCode < 200 || uploaded.statusCode >= 300) {
      throw ApiException(
        'Document upload failed; it can be retried safely.',
        uploaded?.statusCode ?? 503,
        code: 'UPLOAD_FAILED',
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

    final uploaded = await uploadDocument(
      file,
      mimeType: mimeType,
      idempotencyKey: opId,
    );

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
      timeout: ApiConfig.ocrTimeout,
    );

    if (job['duplicate'] == true) {
      return job;
    }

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
      timeout: ApiConfig.ocrTimeout,
    );
  }

  Future<Map<String, dynamic>> reviewOcrJob({
    required String jobId,
    required String decision,
    Map<String, dynamic>? correctedPayload,
    String? reason,
  }) {
    return post('ocr/jobs/$jobId/review', {
      'decision': decision,
      if (correctedPayload != null) 'corrected_payload': correctedPayload,
      if (reason != null) 'reason': reason,
    });
  }

  // ---------------------------------------------------------------------------
  // Safe response decoding & friendly error messages (zero raw internals)
  // ---------------------------------------------------------------------------

  Map<String, dynamic> _decodeMap(http.Response response) {
    if (response.body.trim().isEmpty) {
      return <String, dynamic>{};
    }
    try {
      final value = jsonDecode(response.body);
      if (value is Map) return Map<String, dynamic>.from(value);
      return <String, dynamic>{'value': value};
    } catch (_) {
      return <String, dynamic>{
        'error': {
          'code': 'INVALID_RESPONSE',
          'message': 'The server returned an unexpected response.',
        },
      };
    }
  }

  ApiException _buildError(
    Map<String, dynamic> data,
    int statusCode, {
    String? fallback,
  }) {
    String? code;
    String? rawMessage;
    final error = data['error'];
    if (error is Map) {
      code = error['code']?.toString();
      rawMessage = error['message']?.toString();
    } else if (data['message'] != null) {
      rawMessage = data['message'].toString();
    }

    final friendly = _sanitizeMessage(rawMessage, statusCode, fallback: fallback);
    return ApiException(friendly, statusCode, code: code);
  }

  String _sanitizeMessage(String? raw, int statusCode, {String? fallback}) {
    final cleaned = (raw ?? '').trim();
    final looksInternal = cleaned.contains('Traceback') ||
        cleaned.contains('psycopg') ||
        cleaned.contains('sqlalchemy') ||
        cleaned.contains('OperationalError') ||
        cleaned.contains('SELECT ') ||
        cleaned.contains('postgres://') ||
        cleaned.contains('postgresql://') ||
        cleaned.contains('<!doctype') ||
        cleaned.contains('<html');

    if (statusCode >= 500 || looksInternal || cleaned.isEmpty) {
      return switch (statusCode) {
        400 => fallback ?? 'Please check the details entered and try again.',
        401 => fallback ?? 'Invalid credentials or expired session.',
        403 => fallback ?? 'You do not have permission for this action.',
        404 => fallback ?? 'The requested item was not found.',
        409 => fallback ?? 'This action conflicts with the current record state.',
        429 => 'Too many requests. Please wait a moment and try again.',
        503 => 'Service temporarily unavailable. Please try again shortly.',
        _ => fallback ?? 'Something went wrong on the server. Please try again.',
      };
    }
    return cleaned;
  }
}

class ApiException implements Exception {
  ApiException(
    this.message,
    this.statusCode, {
    this.code,
    this.isNetworkError = false,
  });

  final String message;
  final int statusCode;
  final String? code;
  final bool isNetworkError;

  @override
  String toString() => message;
}
