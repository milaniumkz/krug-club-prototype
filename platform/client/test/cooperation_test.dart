import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/material.dart';
import 'package:qazaqmetal/api.dart';
import 'package:qazaqmetal/cooperation.dart';

void main() {
  testWidgets(
    'Agreement preview requires a fresh explicit choice and returns the exact edition',
    (tester) async {
      tester.view.physicalSize = const Size(360, 820);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      Json? result;
      final api = Api();
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () async {
                  result = await requestConsent(context, api, {
                    'company': 'Кафе',
                    'representative': 'Иван',
                    'edition': '1.0',
                    'text': 'Текст соглашения',
                    'terms': 'Правила клуба',
                    'data': {'name': 'Меню', 'percent': 15},
                    'version': 'version-1',
                  });
                },
                child: const Text('Начать'),
              ),
            ),
          ),
        ),
      );
      Future<void> tap(Finder f) async {
        await tester.ensureVisible(f);
        await tester.pumpAndSettle();
        await tester.tap(f);
        await tester.pumpAndSettle();
      }

      await tap(find.text('Начать'));
      final button = find.byWidgetPredicate((widget) => widget is FilledButton);
      expect(tester.widget<FilledButton>(button).onPressed, isNull);
      await tap(find.text(cooperationTitle));
      expect(find.text('Текст соглашения'), findsOneWidget);
      await tap(find.text('Условия использования'));
      expect(find.text('Правила клуба'), findsOneWidget);
      await tap(find.byType(Checkbox));
      await tap(button);
      expect(result, {'accepted': true, 'version': 'version-1'});
      await tap(find.text('Начать'));
      expect(tester.widget<FilledButton>(button).onPressed, isNull);
    },
  );
}
