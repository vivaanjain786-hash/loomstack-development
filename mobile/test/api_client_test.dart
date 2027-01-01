import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:loomstack_mobile/api_client.dart';

void main() {
  const url = 'https://loomstack.example';
  LoomStackApi apiFor(Future<http.Response> Function(http.Request) handler,
      {Duration loginTimeout = const Duration(seconds: 15)}) {
    return LoomStackApi(
      baseUrl: url,
      clientFactory: () => MockClient(handler),
      loginTimeout: loginTimeout,
    );
  }

  Future<Map<String, dynamic>> login(LoomStackApi api) =>
      api.login(email: 'user@example.test', password: 'test-password');

  group('API configuration', () {
    test('debug defaults to emulator and supports physical device URLs', () {
      expect(resolveApiBaseUrl('', debug: true), 'http://10.0.2.2:5000');
      expect(resolveApiBaseUrl(' http://192.168.0.104:5000/ ', debug: true),
          'http://192.168.0.104:5000');
    });

    test('non-debug requires explicit HTTPS', () {
      for (final value in ['', 'http://192.168.0.104:5000', 'http://10.0.2.2:5000']) {
        expect(() => resolveApiBaseUrl(value, debug: false), throwsFormatException);
      }
      expect(resolveApiBaseUrl('$url/', debug: false), url);
    });

    test('rejects malformed or credential-bearing URLs', () {
      for (final value in [
        'not-a-url', 'ftp://example.test', 'https://', 'https://user:pass@example.test',
        '$url?token=secret', '$url#fragment', 'http://localhost:99999',
      ]) {
        expect(() => resolveApiBaseUrl(value, debug: true), throwsFormatException);
      }
    });
  });

  test('login sends existing contract; session and company returned unchanged', () async {
    final api = apiFor((request) async {
      expect(request.method, 'POST');
      expect(request.url.toString(), '$url/api/v1/auth/login');
      expect(request.followRedirects, isFalse);
      expect(request.headers['authorization'], isNull);
      expect(jsonDecode(request.body), {
        'email': 'user@example.test',
        'password': 'test-password',
        'principal_type': 'internal',
      });
      return http.Response(jsonEncode({
        'session': 'session-token',
        'companies': [{'company_id': 'company-1', 'display_name': 'Example'}],
      }), 200);
    });
    final result = await login(api);
    expect(api.session, 'session-token');
    expect(result['companies'][0]['company_id'], 'company-1');
    expect(api.companyId, isNull); // Workspace selection stays explicit.
    expect(api.tenantId, isNull);
  });

  test('customer principal remains supported', () async {
    final api = apiFor((request) async {
      expect(jsonDecode(request.body)['principal_type'], 'customer');
      return http.Response('{"session":"s","companies":[{"company_id":"c","customer_account_id":"a"}]}', 200);
    });
    final result = await api.login(email: 'user@example.test',
        password: 'test-password', principalType: 'customer');
    expect(result['companies'][0]['customer_account_id'], 'a');
  });

  for (final status in [302, 400, 401, 403, 429, 500, 503]) {
    test('HTTP $status is distinct from network failure; no token set', () async {
      final api = apiFor((_) async => http.Response(
        '{"error":{"message":"server detail"},"session":"not-valid"}', status,
      ));
      await expectLater(login(api),
          throwsA(isA<ApiException>().having((e) => e.statusCode, 'status', status)));
      expect(api.session, isNull);
    });
  }

  for (final body in [
    '<html>proxy page</html>', '[]', '{}',
    '{"session":"","companies":[{"company_id":"c"}]}',
    '{"session":"s","companies":[]}',
    '{"session":"s","companies":[{"display_name":"missing id"}]}',
  ]) {
    test('malformed success is rejected: $body', () async {
      final api = apiFor((_) async => http.Response(body, 200));
      await expectLater(login(api), throwsFormatException);
      expect(api.session, isNull);
    });
  }

  test('socket failure stays a transport failure and message is safe', () async {
    final api = apiFor((_) async => throw const SocketException(
        'Software caused connection abort', osError: OSError('abort', 103)));
    await expectLater(login(api), throwsA(isA<SocketException>()));
    expect(api.session, isNull);
    expect(loginErrorMessage(const SocketException('192.168.0.104:5000')),
        'Unable to connect to the server. Check your connection and try again.');
    expect(loginErrorMessage(http.ClientException('private endpoint')),
        contains('Unable to connect'));
  });

  test('timeout is bounded, with no retry or token assignment', () async {
    final response = Completer<http.Response>();
    var calls = 0;
    final api = apiFor((_) {
      calls++;
      return response.future;
    }, loginTimeout: const Duration(milliseconds: 5));
    await expectLater(login(api), throwsA(isA<TimeoutException>()));
    expect(calls, 1);
    expect(api.session, isNull);
    response.complete(http.Response('{"session":"late","companies":[{"company_id":"c"}]}', 200));
    await Future<void>.delayed(Duration.zero);
    expect(api.session, isNull);
  });

  test('HTTP error messages do not expose server details', () {
    expect(loginErrorMessage(ApiException('private', 401)), 'Invalid email or password.');
    expect(loginErrorMessage(ApiException('private', 403)), 'No active company access is available.');
    expect(loginErrorMessage(ApiException('private', 503)), contains('temporarily unavailable'));
    expect(loginErrorMessage(const FormatException('private')), contains('Unexpected server response'));
    expect(loginErrorMessage(TimeoutException('private')), contains('timed out'));
  });

  test('normal API preserves authorization, tenant and idempotency headers', () async {
    final api = apiFor((request) async {
      expect(request.headers['authorization'], 'Bearer token');
      expect(request.headers['x-company-id'], 'company');
      expect(request.headers['x-tenant-id'], 'tenant');
      expect(request.headers['x-customer-account-id'], 'account');
      expect(request.headers['idempotency-key'], 'operation');
      return http.Response('{}', 200);
    });
    api.session = 'token';
    api.companyId = 'company';
    api.tenantId = 'tenant';
    api.customerAccountId = 'account';
    await api.post('receipts', {}, idempotencyKey: 'operation');
  });
}
