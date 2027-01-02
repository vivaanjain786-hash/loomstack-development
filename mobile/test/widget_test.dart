import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:loomstack_mobile/api_client.dart';
import 'package:loomstack_mobile/auth_screens.dart';
import 'package:loomstack_mobile/customer_experience.dart';
import 'package:loomstack_mobile/design/dynamic_color_engine.dart';
import 'package:loomstack_mobile/design/loom_tokens.dart';
import 'package:loomstack_mobile/fabric_detail_page.dart';
import 'package:loomstack_mobile/main.dart';
import 'package:loomstack_mobile/portal_onboarding_screens.dart';
import 'package:loomstack_mobile/session_storage.dart';

void main() {
  testWidgets('shows branded LoomStack login with Staff and Customer modes', (tester) async {
    final mockClient = MockClient((req) async {
      if (req.url.path.endsWith('/health/live')) {
        return http.Response('{"status":"ok"}', 200);
      }
      return http.Response('{}', 404);
    });
    final api = LoomStackApi(baseUrl: 'http://192.168.137.1:5000', client: mockClient);

    await tester.pumpWidget(MaterialApp(home: LoginPage(apiOverride: api)));
    await tester.pumpAndSettle();

    expect(find.text('LoomStack ERP'), findsOneWidget);
    expect(find.text('Staff sign in'), findsOneWidget);
    expect(find.text('Email'), findsOneWidget);
    expect(find.text('Password'), findsOneWidget);
    expect(find.text('Forgot password?'), findsOneWidget);
    expect(find.text('Activate account'), findsOneWidget);

    await tester.tap(find.text('Customer'));
    await tester.pumpAndSettle();
    expect(find.text('Customer sign in'), findsOneWidget);
    expect(find.text('Create customer account'), findsOneWidget);

    api.dispose();
  });

  testWidgets('renders login safely under large Android accessibility font scale', (tester) async {
    final mockClient = MockClient((_) async => http.Response('{"status":"ok"}', 200));
    final api = LoomStackApi(baseUrl: 'http://192.168.137.1:5000', client: mockClient);

    await tester.pumpWidget(
      MaterialApp(
        home: MediaQuery(
          data: const MediaQueryData(
            size: Size(360, 740),
            textScaler: TextScaler.linear(1.6),
          ),
          child: LoginPage(apiOverride: api),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('LoomStack ERP'), findsOneWidget);
    expect(tester.takeException(), isNull);
    api.dispose();
  });

  testWidgets('customer onboarding prompts sign-in when unauthenticated', (tester) async {
    final mockClient = MockClient((_) async => http.Response('{}', 200));
    final api = LoomStackApi(baseUrl: 'http://192.168.137.1:5000', client: mockClient);
    await tester.pumpWidget(
      MaterialApp(home: CustomerPortalOnboardingPage(api: api)),
    );
    await tester.pumpAndSettle();
    expect(find.text('Sign in required'), findsOneWidget);
    api.dispose();
  });

  testWidgets('workspace selector lists SOLO and MEGHAJI companies', (tester) async {
    final mockClient = MockClient((_) async => http.Response('{}', 200));
    final api = LoomStackApi(baseUrl: 'http://192.168.137.1:5000', client: mockClient);
    api.currentUser = {'full_name': 'Owner User'};
    api.workspaces = [
      {'company_id': 'c1', 'company_code': 'SOLO', 'display_name': 'Solo Fashion', 'tenant_id': 't1', 'role_codes': ['SUPER_ADMIN']},
      {'company_id': 'c2', 'company_code': 'MEGHAJI', 'display_name': 'Meghaji & Co.', 'tenant_id': 't1', 'role_codes': ['SUPER_ADMIN']},
    ];
    await tester.pumpWidget(MaterialApp(home: WorkspaceSelectorPage(api: api)));
    await tester.pumpAndSettle();
    expect(find.text('Solo Fashion'), findsOneWidget);
    expect(find.text('Meghaji & Co.'), findsOneWidget);
    api.dispose();
  });

  group('LoomStackApi networking & security', () {
    test('rejects invalid non-list JSON responses', () async {
      final client = MockClient((_) async => http.Response('{"oops": true}', 200));
      final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
      await expectLater(
        api.getList('customers'),
        throwsA(isA<ApiException>().having((e) => e.statusCode, 'status', 502)),
      );
      api.dispose();
    });

    test('sanitizes internal database errors and never exposes tracebacks', () async {
      final client = MockClient(
        (_) async => http.Response(
          '{"error":{"code":"INTERNAL_ERROR","message":"Traceback: psycopg.OperationalError postgresql://secret"}}',
          500,
        ),
      );
      final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
      await expectLater(
        api.getMap('dashboard/executive-summary'),
        throwsA(
          isA<ApiException>().having(
            (e) => e.message,
            'message',
            isNot(contains('psycopg')),
          ),
        ),
      );
      api.dispose();
    });

    test('never auto-retries non-idempotent POST writes', () async {
      var calls = 0;
      final client = MockClient((_) async {
        calls++;
        return http.Response('{"error":{"message":"down"}}', 503);
      });
      final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
      await expectLater(api.post('payments', {'amount': 100}), throwsA(isA<ApiException>()));
      expect(calls, 1);
      api.dispose();
    });

    test('retries idempotent GET once on 503', () async {
      var calls = 0;
      final client = MockClient((_) async {
        calls++;
        if (calls == 1) return http.Response('', 503);
        return http.Response('[{"id":1}]', 200);
      });
      final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
      final rows = await api.getList('mills');
      expect(calls, 2);
      expect(rows.length, 1);
      api.dispose();
    });

    test('maps timeout to friendly ApiException', () async {
      final client = MockClient((_) => throw TimeoutException('slow'));
      final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
      await expectLater(
        api.login(email: 'a@b.com', password: 'secret'),
        throwsA(isA<ApiException>().having((e) => e.code, 'code', 'TIMEOUT')),
      );
      api.dispose();
    });

    test('clears session on 401 and invokes onSessionExpired', () async {
      var expired = false;
      final client = MockClient((_) async => http.Response('{"error":{"message":"Unauthorized"}}', 401));
      final api = LoomStackApi(
        baseUrl: 'http://127.0.0.1:5000',
        client: client,
        onSessionExpired: () => expired = true,
      );
      api.session = 'tok_12345678901234567890';
      await expectLater(api.getMap('dashboard/executive-summary'), throwsA(isA<ApiException>()));
      expect(expired, isTrue);
      expect(api.session, isNull);
      api.dispose();
    });

    test('memory session storage drops expired auth snapshots', () async {
      final storage = MemorySessionStorage();
      await storage.saveAuthSnapshot({
        'session': 'abc',
        'expires_at': DateTime.now().subtract(const Duration(minutes: 5)).toIso8601String(),
      });
      expect(await storage.loadAuthSnapshot(), isNull);
    });
  });

  testWidgets('LoomStackApp boots without error', (tester) async {
    await tester.pumpWidget(const LoomStackApp(skipSplash: true));
    expect(find.text('LoomStack ERP'), findsOneWidget);
  });

  test('DynamicColorEngine generates contrast-safe palettes and caches them', () {
    final engine = DynamicColorEngine.instance;
    final p1 = engine.fromTextileLabel('Deep Navy', seedKey: 'D100');
    final p2 = engine.fromTextileLabel('Deep Navy', seedKey: 'D100');
    expect(p1.accent, p2.accent);
    // Semantic financial colours must remain untouched constants.
    expect(LoomTokens.errorFg, isNot(p1.accent));
    expect(LoomTokens.successFg, isNot(p1.accent));
  });

  testWidgets('CustomerShellPage renders luxury bottom navigation tabs', (tester) async {
    final client = MockClient((req) async {
      if (req.url.path.endsWith('verification/status')) {
        return http.Response('{"email_verified":true,"phone_verified":true,"mfa_enabled":true}', 200);
      }
      return http.Response('[]', 200);
    });
    final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
    api.session = 'tok_12345678901234567890';
    api.customerAccountId = 'acct-1';
    api.companyName = 'Meghaji & Co.';

    await tester.pumpWidget(
      MaterialApp(theme: buildLoomTheme(), home: CustomerShellPage(api: api)),
    );
    await tester.pumpAndSettle();

    expect(find.text('Home'), findsOneWidget);
    expect(find.text('Explore'), findsWidgets);
    expect(find.text('Saved'), findsOneWidget);
    expect(find.text('Orders'), findsOneWidget);
    expect(find.text('Account'), findsOneWidget);

    await tester.tap(
      find.descendant(of: find.byType(NavigationBar), matching: find.text('Explore')),
    );
    await tester.pumpAndSettle();
    expect(find.text('Lookbook'), findsOneWidget);

    await tester.tap(find.text('Account'));
    await tester.pumpAndSettle();
    expect(find.text('Email verified'), findsOneWidget);
    api.dispose();
  });

  testWidgets('FabricDetailPage displays real specs and animates swatch colour', (tester) async {
    final client = MockClient((_) async => http.Response('{}', 200));
    final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
    await tester.pumpWidget(
      MaterialApp(
        theme: buildLoomTheme(),
        home: FabricDetailPage(
          api: api,
          fabric: const {
            'design_id': 'd1',
            'design_number': 'RAY-402',
            'mill_name': 'Raymond',
            'quality_name': 'Super 120 Wool',
            'swatches': ['Charcoal', 'Burgundy'],
            'composition': '100% Merino Wool',
            'gsm': '260',
            'available_units': 14,
          },
          isSaved: false,
          onToggleSave: () async {},
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('Super 120 Wool'), findsWidgets);
    expect(find.text('100% Merino Wool'), findsOneWidget);
    await tester.tap(find.text('Burgundy'));
    await tester.pumpAndSettle();
    expect(find.text('Request quotation'), findsOneWidget);
    api.dispose();
  });

  testWidgets('customer onboarding removes mandatory invitation step', (tester) async {
    final client = MockClient((req) async {
      if (req.url.path.endsWith('verification/status')) {
        return http.Response(
          '{"email":"buyer@example.com","phone":"+919820112233","email_verified":true,"phone_verified":true,"mfa_enabled":false,"providers":{}}',
          200,
        );
      }
      return http.Response('{}', 200);
    });
    final api = LoomStackApi(baseUrl: 'http://127.0.0.1:5000', client: client);
    api.session = 'tok_12345678901234567890';
    await tester.pumpWidget(
      MaterialApp(theme: buildLoomTheme(), home: CustomerPortalOnboardingPage(api: api)),
    );
    await tester.pumpAndSettle();

    expect(find.textContaining('invitation'), findsNothing);
    expect(find.text('Claim customer account'), findsNothing);
    expect(find.text('Enter customer showroom'), findsOneWidget);
    expect(find.text('3. Authenticator MFA (optional)'), findsOneWidget);
    api.dispose();
  });
}
