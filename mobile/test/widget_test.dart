import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:loomstack_mobile/api_client.dart';
import 'package:loomstack_mobile/main.dart';

void main() {
  testWidgets('shows LoomStack login screen', (tester) async {
    await tester.pumpWidget(const LoomStackApp());
    expect(find.text('Sign in'), findsWidgets);
    expect(find.text('Email'), findsOneWidget);
    expect(find.text('Password'), findsOneWidget);
  });

  testWidgets('network failure shows a safe message and enables retry', (tester) async {
    var attempts = 0;
    final api = LoomStackApi(
      baseUrl: 'http://192.168.0.104:5000',
      clientFactory: () => MockClient((_) async {
        attempts++;
        throw http.ClientException('SocketException errno 103: 192.168.0.104:5000');
      }),
    );
    await tester.pumpWidget(MaterialApp(home: LoginPage(api: api)));
    await tester.enterText(find.byType(TextField).at(0), 'user@example.test');
    await tester.enterText(find.byType(TextField).at(1), 'test-password');
    await tester.tap(find.widgetWithText(FilledButton, 'Sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Unable to connect to the server. Check your connection and try again.'), findsOneWidget);
    expect(find.textContaining('192.168.0.104'), findsNothing);
    expect(tester.widget<FilledButton>(find.widgetWithText(FilledButton, 'Sign in')).onPressed, isNotNull);
    await tester.tap(find.widgetWithText(FilledButton, 'Sign in'));
    await tester.pumpAndSettle();
    expect(attempts, 2);
  });

  testWidgets('successful login still shows workspace selection', (tester) async {
    final api = LoomStackApi(
      baseUrl: 'https://loomstack.example',
      clientFactory: () => MockClient((_) async => http.Response(
        '{"session":"token","companies":[{"company_id":"c","display_name":"Example company"}]}', 200,
      )),
    );
    await tester.pumpWidget(MaterialApp(home: LoginPage(api: api)));
    await tester.enterText(find.byType(TextField).at(0), 'user@example.test');
    await tester.enterText(find.byType(TextField).at(1), 'test-password');
    await tester.tap(find.widgetWithText(FilledButton, 'Sign in'));
    await tester.pumpAndSettle();
    expect(find.text('Choose workspace'), findsOneWidget);
    expect(find.text('Example company'), findsOneWidget);
    expect(api.session, 'token');
    expect(api.companyId, isNull);
  });
}
