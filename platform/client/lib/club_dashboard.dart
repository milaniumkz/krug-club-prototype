import 'dart:math' as math;
import 'package:flutter/material.dart';
import 'api.dart';
import 'i18n.dart';
import 'ui.dart';

String clubNumber(dynamic n) =>
    s(n).replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[0]}\u202f');
const _mint = Color(0xff087b68),
    _blue = Color(0xff275fad),
    _orange = Color(0xffa95118);
const _label = TextStyle(
  fontSize: 13,
  color: muted,
  fontWeight: FontWeight.w500,
);

class ClubDashboard extends StatelessWidget {
  final Json data;
  final ValueChanged<String>? navigate;
  final VoidCallback refresh;
  const ClubDashboard({
    super.key,
    required this.data,
    required this.refresh,
    this.navigate,
  });

  @override
  Widget build(BuildContext context) {
    final date = DateTime.parse(data['today']);
    final trend = data['trend'] as Map;
    final days = List.generate(
      30,
      (i) => date.subtract(Duration(days: 29 - i)),
    );
    final values = [
      for (final d in days)
        (trend[d.toIso8601String().split('T').first] ?? 0) as int,
    ];
    final peak = values.reduce(math.max);
    final sum = values.fold(0, (int a, int b) => a + b);
    final total = data['members'] as int;
    final ready = data['accessible'] as int;
    final percent = total == 0 ? 0 : 100 * ready / total;
    String fmt(DateTime d) =>
        '${d.day.toString().padLeft(2, "0")}.${d.month.toString().padLeft(2, "0")}';
    Widget heading(String name) => AppText(name, style: titleStyle(19));
    Widget line(String name, dynamic v, {Color? color}) => Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Row(
        children: [
          Expanded(child: AppText(name, style: _label)),
          const SizedBox(width: 8),
          Text(
            clubNumber(v),
            style: TextStyle(
              fontWeight: FontWeight.w800,
              color: color ?? ink,
              fontSize: 15,
            ),
          ),
        ],
      ),
    );
    Widget tile(
      String key,
      String title,
      String section,
      IconData icon,
      Color color,
      String sub,
      String count,
    ) {
      final main = key == 'members';
      return Material(
        clipBehavior: Clip.antiAlias,
        color: Colors.white,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(19),
          side: BorderSide(color: main ? purple : paleBorder),
        ),
        child: Ink(
          decoration: BoxDecoration(
            gradient: main
                ? LinearGradient(
                    colors: [deepPurple, purple],
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                  )
                : null,
          ),
          child: InkWell(
            onTap: navigate == null ? null : () => navigate!(section),
            child: Padding(
              padding: const EdgeInsets.all(15),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Container(
                        padding: const EdgeInsets.all(8),
                        decoration: BoxDecoration(
                          color: main
                              ? Colors.white24
                              : color.withValues(alpha: .09),
                          borderRadius: BorderRadius.circular(12),
                        ),
                        child: Icon(
                          icon,
                          size: 21,
                          color: main ? Colors.white : color,
                        ),
                      ),
                      Icon(
                        Icons.north_east_rounded,
                        size: 17,
                        color: main ? Colors.white70 : muted,
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  AppText(
                    title,
                    style: TextStyle(
                      color: main ? Colors.white : ink,
                      fontSize: 14,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      clubNumber(data[key]),
                      style: TextStyle(
                        color: main ? Colors.white : ink,
                        fontSize: 32,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '${tx(sub)} · ${clubNumber(data[count])}',
                    style: _label.copyWith(
                      color: main ? Colors.white : color,
                      fontSize: 12,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    final chart = Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          heading('Использование скидок'),
          const SizedBox(height: 5),
          AppText('Последние 30 дней', style: _label),
          const SizedBox(height: 12),
          Wrap(
            spacing: 26,
            runSpacing: 12,
            children: [
              for (final e in [
                ('Сегодня', values.last),
                ('За 7 дней', values.skip(23).fold(0, (int a, int b) => a + b)),
                ('За 30 дней', sum),
              ])
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      clubNumber(e.$2),
                      style: const TextStyle(
                        fontSize: 22,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    AppText(e.$1, style: _label),
                  ],
                ),
            ],
          ),
          const SizedBox(height: 14),
          SizedBox(
            height: 98,
            child: Stack(
              alignment: Alignment.center,
              children: [
                for (final a in [-1.0, 0.0, 1.0])
                  Align(
                    alignment: Alignment(0, a),
                    child: const Divider(height: 1, color: paleBorder),
                  ),
                Row(
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    for (int i = 0; i < 30; i++)
                      Expanded(
                        child: Tooltip(
                          triggerMode: TooltipTriggerMode.tap,
                          message: '${fmt(days[i])} · ${clubNumber(values[i])}',
                          child: Container(
                            color: Colors.transparent,
                            alignment: Alignment.bottomCenter,
                            child: FractionallySizedBox(
                              widthFactor: .69,
                              child: Container(
                                height: values[i] == 0
                                    ? 3
                                    : math.max(6, 98 * values[i] / peak),
                                decoration: BoxDecoration(
                                  color: values[i] == 0
                                      ? paleBorder
                                      : i == 29
                                      ? _mint
                                      : purple.withValues(
                                          alpha: i < 23 ? .53 : 1,
                                        ),
                                  borderRadius: BorderRadius.circular(5),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
                if (sum == 0)
                  const IgnorePointer(
                    child: ColoredBox(
                      color: Colors.white,
                      child: Padding(
                        padding: EdgeInsets.all(6),
                        child: AppText('Пока нет операций', style: _label),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 7),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              for (final i in [0, 14, 29])
                Text(fmt(days[i]), style: _label.copyWith(fontSize: 11)),
            ],
          ),
          line('Уникальных участников', data['unique_month'], color: purple),
        ],
      ),
    );
    final access = Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          heading('Доступ участников'),
          const SizedBox(height: 14),
          Row(
            children: [
              SizedBox.square(
                dimension: 82,
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    Positioned.fill(
                      child: Padding(
                        padding: const EdgeInsets.all(5),
                        child: CircularProgressIndicator(
                          value: percent / 100,
                          color: _mint,
                          backgroundColor: lavender,
                          strokeWidth: 8,
                          strokeCap: StrokeCap.round,
                        ),
                      ),
                    ),
                    Text(
                      total == 0 ? '—' : '${percent.round()}%',
                      style: const TextStyle(
                        fontWeight: FontWeight.w800,
                        fontSize: 18,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 16),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(clubNumber(ready), style: titleStyle(25)),
                    const AppText('Могут войти в клуб', style: _label),
                  ],
                ),
              ),
            ],
          ),
          line('Заблокированы', data['blocked'], color: _orange),
          line('Членство истекло', data['expired']),
          line('Временный пароль', data['temporary']),
          line('Новые за 30 дней', data['new_month'], color: _mint),
          line('Уволены · вне итога', data['dismissed']),
        ],
      ),
    );
    final tasks = Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          heading('Работа клуба'),
          for (final r in [
            ('На модерации', 'moderation', 'moderation'),
            ('Открытые обращения', 'tickets', 'tickets'),
            ('Закрытые обращения', 'closed', 'tickets'),
            ('Локальные блокировки', 'restrictions', 'partners'),
            ('Организации с логином', 'org_login', 'organizations'),
            ('Партнёры с доступом', 'partner_login', 'partners'),
            ('Баннеры включены', 'enabled_banners', 'banner'),
          ])
            InkWell(
              onTap: navigate == null ? null : () => navigate!(r.$3),
              child: line(r.$1, data[r.$2], color: purple),
            ),
          line('Баннеры всего', data['banners']),
        ],
      ),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  AppText('Обзор клуба', style: titleStyle(30)),
                  Text(
                    '${tx("На сегодня")} · ${fmt(date)}.${date.year}',
                    style: _label,
                  ),
                ],
              ),
            ),
            IconButton.filledTonal(
              onPressed: refresh,
              tooltip: tx('Обновить'),
              icon: const Icon(Icons.refresh_rounded),
            ),
          ],
        ),
        const SizedBox(height: 18),
        LayoutBuilder(
          builder: (context, c) {
            final cols = c.maxWidth >= 790
                ? 4
                : c.maxWidth >= 310
                ? 2
                : 1;
            return Wrap(
              spacing: 12,
              runSpacing: 12,
              children: [
                for (final w in [
                  tile(
                    'members',
                    'Участники',
                    'accounts',
                    Icons.groups_rounded,
                    purple,
                    'Есть доступ',
                    'accessible',
                  ),
                  tile(
                    'organizations',
                    'Организации',
                    'organizations',
                    Icons.apartment_rounded,
                    _blue,
                    'Активные',
                    'org_active',
                  ),
                  tile(
                    'partners',
                    'Партнёры',
                    'partners',
                    Icons.handshake_outlined,
                    _mint,
                    'Активные',
                    'partner_active',
                  ),
                  tile(
                    'venues',
                    'Заведения',
                    'venue',
                    Icons.storefront_rounded,
                    _orange,
                    'Опубликовано',
                    'published',
                  ),
                ])
                  SizedBox(
                    width: (c.maxWidth - 12 * (cols - 1)) / cols,
                    child: w,
                  ),
              ],
            );
          },
        ),
        const SizedBox(height: 14),
        DashboardPair(left: chart, right: access),
        const SizedBox(height: 14),
        DashboardPair(
          left: ClubRanking(
            title: 'Крупнейшие организации',
            entries: rows(data['largest']),
            field: 'members',
          ),
          right: tasks,
        ),
        const SizedBox(height: 26),
      ],
    );
  }
}

class DashboardPair extends StatelessWidget {
  final Widget left, right;
  const DashboardPair({super.key, required this.left, required this.right});
  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, c) => c.maxWidth < 720
        ? Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [left, const SizedBox(height: 14), right],
          )
        : Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(flex: 6, child: left),
              const SizedBox(width: 14),
              Expanded(flex: 4, child: right),
            ],
          ),
  );
}

class ClubRanking extends StatelessWidget {
  final String title, field;
  final List<Json> entries;
  const ClubRanking({
    super.key,
    required this.title,
    required this.entries,
    this.field = 'uses',
  });
  @override
  Widget build(BuildContext context) => Panel(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        AppText(title, style: titleStyle(19)),
        const SizedBox(height: 5),
        AppText(
          field == 'members'
              ? 'Топ-5 по числу участников'
              : 'Топ-5 по числу скидок',
          style: _label,
        ),
        if (entries.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 12),
            child: AppText('Нет данных', style: _label),
          ),
        for (final e in entries) ...[
          const SizedBox(height: 15),
          Row(
            children: [
              Expanded(
                child: Text(
                  s(e['name']),
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                clubNumber(e[field]),
                style: const TextStyle(fontWeight: FontWeight.w800),
              ),
            ],
          ),
          const SizedBox(height: 6),
          LinearProgressIndicator(
            value: e[field] / math.max(1, entries.first[field]),
            minHeight: 6,
            borderRadius: BorderRadius.circular(6),
            color: purple,
            backgroundColor: lavender,
          ),
        ],
      ],
    ),
  );
}
