import 'package:flutter_test/flutter_test.dart';
import 'package:loomstack_mobile/main.dart';

void main() {
  testWidgets('shows LoomStack login screen', (tester) async {
    await tester.pumpWidget(const LoomStackApp());
    expect(find.text('Sign in'), findsWidgets);
    expect(find.text('Email'), findsOneWidget);
    expect(find.text('Password'), findsOneWidget);
  });
}
