import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:qazaqmetal/api.dart';
import 'package:qazaqmetal/workspace.dart';

void main() {
  testWidgets('admin creates, edits and confirms partner removal on mobile', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final partners = <Json>[];
    final writes = <String>[];
    final api = Api(
      client: MockClient((request) async {
        if (request.method == 'GET') {
          final options = [
            ...partners,
            {'id': 'p2', 'name': 'Other'},
          ];
          final body = switch (request.url.path) {
            '/api/workspace/options' => {
              'partners': options,
              'organizations': [],
            },
            '/api/admin/partners' => partners,
            _ => [],
          };
          return http.Response(jsonEncode(body), 200);
        }
        writes.add('${request.method} ${request.url.path}');
        if (request.method == 'DELETE') {
          partners.clear();
        } else {
          partners
            ..clear()
            ..add({
              'id': 'p1',
              ...jsonDecode(request.body) as Map<String, dynamic>,
            });
        }
        return http.Response('{}', 200);
      }),
    )..user = {'id': 'a', 'role': 'admin'};
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: EntitiesPage(api: api, kind: 'partners'),
        ),
      ),
    );
    await tester.pumpAndSettle();
    Future<void> tap(String label) async {
      await tester.tap(find.text(label));
      await tester.pumpAndSettle();
    }

    await tap('Добавить');
    await tester.enterText(find.byType(TextField).first, 'Cafe');
    await tap('Сохранить');
    expect(find.text('Cafe'), findsOneWidget);
    expect(find.text('Добавить заведение'), findsOneWidget);
    expect(find.text('Новый доступ'), findsOneWidget);
    for (final label in ['Добавить заведение', 'Новый доступ']) {
      await tap(label);
      expect(find.text('Cafe'), findsOneWidget);
      await tester.pageBack();
      await tester.pumpAndSettle();
    }
    await tap('Редактировать');
    await tester.enterText(find.byType(TextField).first, 'New cafe');
    await tap('Сохранить');
    expect(find.text('New cafe'), findsOneWidget);
    await tap('Удалить');
    await tap('Отмена');
    expect(find.text('New cafe'), findsOneWidget);
    await tap('Удалить');
    await tap('Продолжить');
    expect(find.text('New cafe'), findsNothing);
    expect(writes, [
      'POST /api/admin/partners',
      'PUT /api/admin/partners/p1',
      'DELETE /api/admin/partners/p1',
    ]);
  });
}
