import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:qazaqmetal/club_dashboard.dart';

void main() {
  for (final width in [320, 390, 1024, 1440]) {
    testWidgets('Admin dashboard at $width', (tester) async {
      tester.view.physicalSize = Size(width.toDouble(), 2400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      String? target;
      final empty = width == 320;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: ListView(
              padding: const EdgeInsets.all(20),
              children: [
                ClubDashboard(
                  data: {
                    'today': '2026-12-20',
                    'trend': empty ? {} : {'2026-12-20': 33},
                    'members': empty ? 0 : 2054,
                    'accessible': empty ? 0 : 2001,
                    'organizations': 2,
                    'partners': 0,
                    'venues': 0,
                    'largest': [
                      if (!empty)
                        {
                          'name':
                              'Название промышленной организации с очень длинным названием на русском языке',
                          'members': 2054,
                        },
                    ],
                  },
                  refresh: () {},
                  navigate: (v) => target = v,
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('Обзор клуба'), findsOneWidget);
      expect(
        find.text(empty ? 'Пока нет операций' : '2\u202f054'),
        findsWidgets,
      );
      await tester.tap(find.text('Участники'));
      expect(target, 'accounts');
      expect(tester.takeException(), isNull);
    });
  }
}
