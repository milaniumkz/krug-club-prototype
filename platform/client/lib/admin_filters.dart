import 'package:flutter/material.dart';
import 'api.dart';
import 'date_field.dart';
import 'i18n.dart';
import 'ui.dart';

typedef Filters = Map<String, String>;
typedef Choices = Map<String, Filters>;

const roles = {
  'member': 'Участник',
  'organization': 'Организация',
  'partner': 'Партнёр',
  'admin': 'Администратор',
};
const accountStatuses = {
  'active': 'Активные',
  'blocked': 'Заблокированы',
  'dismissed': 'Уволены',
};
const enabledStates = {'yes': 'Активные', 'no': 'Отключены'};
const filterLabels = {
  'organization_id': 'Организация',
  'partner_id': 'Партнёр',
  'role': 'Роль',
  'status': 'Статус',
  'membership': 'Срок членства',
  'password': 'Пароль',
  'sort': 'Сортировка',
  'login': 'Логин',
  'kind': 'Тип',
  'action': 'Действие',
  'read': 'Прочтение',
  'enabled': 'Видимость',
  'category': 'Категория',
  'discount': 'Скидка',
  'audience': 'Доступность',
  'image': 'Изображение',
  'employees': 'Сотрудники',
  'venues': 'Заведения',
  'access': 'Доступ партнёра',
  'active': 'Статус',
  'venue_id': 'Заведение',
};

class FilterBar extends StatelessWidget {
  final Api api;
  final Filters values;
  final Choices choices;
  final bool dates;
  final String? search;
  final ValueChanged<Filters> apply;
  const FilterBar({
    super.key,
    required this.api,
    required this.values,
    required this.choices,
    required this.apply,
    this.dates = false,
    this.search = 'Поиск',
  });

  Future<void> open(BuildContext context) async {
    final options = {...choices};
    try {
      if (options.values.any((v) => v.isEmpty)) {
        final data = await api.get('/admin/filter-options');
        for (final key in choices.keys.where((key) => choices[key]!.isEmpty)) {
          options[key] = key == 'action'
              ? {for (final action in data[key]) s(action): human(action)}
              : Map<String, String>.from(data[key] as Map);
          api.filterNames[key] = options[key]!;
        }
      }
      if (!context.mounted) return;
      final result = await showDialog<Filters>(
        context: context,
        builder: (_) => _FilterDialog(
          initial: values,
          choices: options,
          dates: dates,
          search: search,
        ),
      );
      if (result != null && context.mounted) apply(result);
    } catch (e) {
      if (context.mounted) toast(context, e);
    }
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 10),
    child: Wrap(
      spacing: 8,
      runSpacing: 6,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        OutlinedButton.icon(
          onPressed: () => open(context),
          icon: const Icon(Icons.filter_list),
          label: Text(
            values.isEmpty
                ? tx('Фильтры')
                : '${tx("Фильтры")} (${values.length})',
          ),
        ),
        if (values.isNotEmpty)
          TextButton(
            onPressed: () => apply({}),
            child: const AppText('Сбросить'),
          ),
        for (final entry in values.entries)
          InputChip(
            label: Text(switch (entry.key) {
              'q' => entry.value,
              'start' || 'end' =>
                '${tx(entry.key == "start" ? "Дата от" : "Дата до")} ${displayDate(entry.value)}',
              _ => tx(
                choices[entry.key]?[entry.value] ??
                    api.filterNames[entry.key]?[entry.value] ??
                    filterLabels[entry.key] ??
                    entry.key,
              ),
            }, overflow: TextOverflow.ellipsis),
            onDeleted: () => apply({...values}..remove(entry.key)),
          ),
      ],
    ),
  );
}

class _FilterDialog extends StatefulWidget {
  final Filters initial;
  final Choices choices;
  final bool dates;
  final String? search;
  const _FilterDialog({
    required this.initial,
    required this.choices,
    required this.dates,
    required this.search,
  });
  @override
  State<_FilterDialog> createState() => _FilterDialogState();
}

class _FilterDialogState extends State<_FilterDialog> {
  late final values = {...widget.initial};
  late final start = TextEditingController(text: values['start']);
  late final end = TextEditingController(text: values['end']);
  @override
  void dispose() {
    start.dispose();
    end.dispose();
    super.dispose();
  }

  void submit() {
    if (widget.dates) {
      values['start'] = start.text;
      values['end'] = end.text;
    }
    values.removeWhere((_, v) => v.isEmpty);
    Navigator.pop(context, values);
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    insetPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 20),
    title: const AppText('Фильтры'),
    content: SizedBox(
      width: 440,
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (widget.search != null)
              TextFormField(
                initialValue: values['q'],
                decoration: InputDecoration(
                  labelText: tx(widget.search!),
                  prefixIcon: const Icon(Icons.search),
                ),
                onChanged: (v) => values['q'] = v.trim(),
                onFieldSubmitted: (_) => submit(),
              ),
            for (final entry in widget.choices.entries)
              Padding(
                padding: const EdgeInsets.only(top: 14),
                child: DropdownButtonFormField<String>(
                  initialValue: entry.value.containsKey(values[entry.key])
                      ? values[entry.key]
                      : '',
                  isExpanded: true,
                  decoration: InputDecoration(
                    labelText: tx(filterLabels[entry.key] ?? entry.key),
                  ),
                  items: [
                    const DropdownMenuItem(value: '', child: AppText('Все')),
                    for (final o in entry.value.entries)
                      DropdownMenuItem(
                        value: o.key,
                        child: Text(
                          tx(o.value),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                  ],
                  onChanged: (v) => values[entry.key] = v ?? '',
                ),
              ),
            if (widget.dates) ...[
              const SizedBox(height: 14),
              CalendarDateField(
                controller: start,
                maximum: end,
                label: 'Дата от',
              ),
              const SizedBox(height: 14),
              CalendarDateField(
                controller: end,
                minimum: start,
                label: 'Дата до',
              ),
            ],
          ],
        ),
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context, <String, String>{}),
        child: const AppText('Сбросить'),
      ),
      FilledButton(onPressed: submit, child: const AppText('Применить')),
    ],
  );
}

// Keep pagination and filters together so changing any criterion returns to page one.
class FilterView extends StatefulWidget {
  final Api api;
  final String? path;
  final Future<dynamic> Function(Filters)? load;
  final Choices choices;
  final Choices Function(List<Json>)? extraChoices;
  final bool Function(Json, Filters)? matches;
  final bool dates, paginated;
  final String? search;
  final Widget Function(List<Json>, Future<void> Function(), Widget, Widget)
  builder;
  const FilterView({
    super.key,
    required this.api,
    this.path,
    this.load,
    required this.choices,
    this.extraChoices,
    this.matches,
    this.search = 'Поиск',
    this.dates = false,
    this.paginated = false,
    required this.builder,
  });
  @override
  State<FilterView> createState() => _FilterViewState();
}

class _FilterViewState extends State<FilterView> {
  Filters filters = {};
  int offset = 0;
  int generation = 0;
  void change(Filters next, int page) => setState(() {
    filters = next;
    offset = page;
    generation++;
  });
  @override
  Widget build(BuildContext context) => LoadView(
    key: ValueKey(generation),
    load: () =>
        widget.load?.call(filters) ??
        widget.api.get(
          Uri(
            path: widget.path,
            queryParameters: {
              ...filters,
              if (widget.paginated) ...{'offset': '$offset', 'limit': '51'},
            },
          ).toString(),
        ),
    builder: (data, refresh) {
      final all = rows(data);
      final list = widget.matches == null
          ? all
          : all.where((r) => widget.matches!(r, filters)).toList();
      final page = widget.paginated ? list.take(50).toList() : list;
      final bar = FilterBar(
        api: widget.api,
        values: filters,
        choices: {...widget.choices, ...?widget.extraChoices?.call(all)},
        dates: widget.dates,
        search: widget.search,
        apply: (v) => change(v, 0),
      );
      final footer = Wrap(
        alignment: WrapAlignment.center,
        children: [
          if (page.isEmpty)
            AppText(filters.isEmpty ? 'Нет данных' : 'Ничего не найдено'),
          if (offset > 0)
            TextButton(
              onPressed: () => change(filters, offset - 50),
              child: const AppText('← Назад'),
            ),
          if (widget.paginated && list.length > 50)
            TextButton(
              onPressed: () => change(filters, offset + 50),
              child: const AppText('Далее →'),
            ),
        ],
      );
      return widget.builder(page, refresh, bar, footer);
    },
  );
}

bool containsQuery(Filters filters, Iterable<dynamic> fields) {
  final query = (filters['q'] ?? '').toLowerCase();
  return query.isEmpty || fields.any((v) => s(v).toLowerCase().contains(query));
}

bool fits(Filters f, String field, String value) =>
    !f.containsKey(field) || f[field] == value;
