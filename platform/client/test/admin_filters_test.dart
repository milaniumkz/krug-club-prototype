import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:qazaqmetal/api.dart';
import 'package:qazaqmetal/workspace.dart';

http.Response reply(Object value) => http.Response.bytes(
  utf8.encode(jsonEncode(value)),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

void main() {
  testWidgets('filter employees by organization and reset on narrow screens', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(320, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final calls = <Uri>[];
    final api = Api(
      client: MockClient((request) async {
        if (request.url.path == '/api/admin/filter-options') {
          return reply({
            'organization_id': {'o1': 'First company'},
            'partner_id': {'p1': 'Cafe'},
          });
        }
        calls.add(request.url);
        return reply({'items': [], 'total': 0});
      }),
    )..user = {'role': 'admin'};
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(body: AccountsPage(api: api)),
      ),
    );
    await tester.pumpAndSettle();
    Future<void> tap(Finder target) async {
      await tester.ensureVisible(target);
      await tester.tap(target);
      await tester.pumpAndSettle();
    }

    await tap(find.text('Фильтры'));
    await tap(find.byType(DropdownButtonFormField<String>).first);
    await tap(find.text('First company').last);
    await tap(find.text('Применить'));
    expect(calls.last.queryParameters['organization_id'], 'o1');
    expect(calls.last.queryParameters['offset'], '0');
    await tap(find.text('Сбросить'));
    expect(calls.last.queryParameters.containsKey('organization_id'), isFalse);
  });
  testWidgets(
    'organization cannot change account role or organization, local block toggles',
    (tester) async {
      var blocked = false;
      final api =
          Api(
              client: MockClient((request) async {
                switch (request.url.path) {
                  case '/api/organization/accounts':
                    return reply({'items': [], 'total': 0});
                  case '/api/organization/directory':
                    return reply({
                      'partners': [
                        {'id': 'p1', 'name': 'Cafe', 'blocked': blocked},
                      ],
                    });
                  case '/api/organization/partners/p1/block':
                    expect(request.method, 'PUT');
                    blocked = jsonDecode(request.body)['blocked'];
                    if (blocked) {
                      expect(
                        jsonDecode(request.body)['reason'],
                        'Нарушение условий',
                      );
                    }
                    return reply({'blocked': blocked});
                  default:
                    throw StateError('Unexpected request ${request.url}');
                }
              }),
            )
            ..user = {
              'role': 'organization',
              'organization_id': 'o1',
              'name': 'My company',
            };
      await tester.pumpWidget(MaterialApp(home: OrganizationCabinet(api: api)));
      await tester.pumpAndSettle();
      Future<void> tap(String label) async {
        await tester.tap(find.text(label).first);
        await tester.pumpAndSettle();
      }

      await tap('Добавить');
      expect(find.text('Роль'), findsNothing);
      expect(find.text('Организация'), findsNothing);
      await tester.pageBack();
      await tester.pumpAndSettle();
      await tap('Партнёры');
      await tap('Блокировать');
      await tap('Продолжить');
      expect(blocked, isFalse);
      await tester.enterText(
        find.byType(TextFormField).last,
        'Нарушение условий',
      );
      await tap('Продолжить');
      expect(blocked, isTrue);
      await tap('Разблокировать');
      await tap('Продолжить');
      expect(blocked, isFalse);
    },
  );

  testWidgets('organization push opens the referenced partner profile', (
    tester,
  ) async {
    final api =
        Api(
            client: MockClient((r) async {
              switch (r.url.path) {
                case '/api/organization/accounts':
                  return reply({'items': [], 'total': 0});
                case '/api/me/notifications/event-1/read':
                  expect(r.method, 'POST');
                  return reply({'kind': 'new_partner', 'partner_id': 'cafe'});
                case '/api/organization/partners/cafe':
                  return reply({
                    'id': 'cafe',
                    'name': 'Coffee',
                    'city': 'Семей',
                    'contacts': 'info@example.com',
                    'venues': [],
                  });
                default:
                  throw StateError('Unexpected request ${r.url}');
              }
            }),
          )
          ..user = {
            'role': 'organization',
            'organization_id': 'o1',
            'name': 'Organization',
          };
    await tester.pumpWidget(MaterialApp(home: WorkspaceShell(api: api)));
    await tester.pumpAndSettle();
    api.openNotifications('event-1');
    await tester.pump();
    await tester.pumpAndSettle();
    expect(find.text('Coffee'), findsOneWidget);
    expect(find.text('Семей'), findsOneWidget);
    expect(find.text('info@example.com'), findsOneWidget);
  });
}
