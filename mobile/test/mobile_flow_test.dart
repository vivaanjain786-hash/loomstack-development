import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:loomstack_mobile/preview.dart';

void main() {
  testWidgets(
      'preview changes role and brand, validates quantity and never submits',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(const Preview());
    await tester.pumpAndSettle();
    expect(find.text('Scan document'), findsOneWidget);
    await tester.tap(find.text('Switch brand'));
    await tester.pumpAndSettle();
    expect(find.text('Meghaji & Co.'), findsOneWidget);
    await tester.tap(find.text('Show customer'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Browse fabrics'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Request availability').first);
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, '1.5');
    await tester.tap(find.text('Rolls'));
    await tester.tap(find.text('Review enquiry'));
    await tester.pumpAndSettle();
    expect(find.textContaining('whole'), findsOneWidget);
    await tester.tap(find.text('Metres'));
    await tester.tap(find.text('Review enquiry'));
    await tester.pumpAndSettle();
    expect(find.text('Preview only · Not sent'), findsOneWidget);
  });
}
