import 'package:flutter/material.dart';
import 'api.dart';
import 'i18n.dart';
import 'ui.dart';

class PartnerCard extends StatelessWidget {
  final Api api;
  final Json item;
  final Future<void> Function() refresh;
  final bool details;
  const PartnerCard({
    super.key,
    required this.api,
    required this.item,
    required this.refresh,
    this.details = false,
  });

  Future<void> change(BuildContext context) async {
    final blocked = item['blocked'] == true;
    String? reason;
    if (blocked) {
      if (!await confirm(
        context,
        '${tx("Разблокировать")} «${item["name"]}»?',
        'Сотрудники снова увидят опубликованные предложения.',
      )) {
        return;
      }
    } else {
      final key = GlobalKey<FormState>();
      reason = await showDialog<String>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text('${tx("Блокировать")} «${item["name"]}»?'),
          content: SingleChildScrollView(
            child: Form(
              key: key,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const AppText(
                    'Все заведения партнёра и QR-коды станут недоступны только сотрудникам вашей организации.',
                  ),
                  const SizedBox(height: 12),
                  const AppText('Партнёр получит уведомление с причиной.'),
                  const SizedBox(height: 12),
                  TextFormField(
                    maxLength: 400,
                    minLines: 2,
                    maxLines: 5,
                    decoration: InputDecoration(
                      labelText: tx('Причина блокировки'),
                    ),
                    validator: (v) => (v ?? '').trim().length < 3
                        ? tx('Укажите причину (минимум 3 символа)')
                        : null,
                    onSaved: (v) => reason = v!.trim(),
                  ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const AppText('Отмена'),
            ),
            FilledButton(
              onPressed: () {
                if (!key.currentState!.validate()) return;
                key.currentState!.save();
                Navigator.pop(ctx, reason);
              },
              child: const AppText('Продолжить'),
            ),
          ],
        ),
      );
      if (reason == null) return;
    }
    try {
      await api.request('PUT', '/organization/partners/${item["id"]}/block', {
        'blocked': !blocked,
        if (!blocked) 'reason': reason,
      });
      if (context.mounted) await refresh();
    } catch (e) {
      if (context.mounted) toast(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final blocked = item['blocked'] == true;
    return Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: Panel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(s(item['name']), style: titleStyle(20)),
            for (final field in [
              'city',
              if (details) ...['description', 'contacts'],
            ])
              if (s(item[field]).isNotEmpty) SelectableText(s(item[field])),
            const SizedBox(height: 8),
            AppText(
              blocked
                  ? 'Заблокирован для нашей организации'
                  : 'Доступен сотрудникам',
            ),
            if (blocked && s(item['reason']).isNotEmpty)
              Text('${tx("Причина блокировки")}: ${item["reason"]}'),
            Wrap(
              children: [
                if (!details)
                  TextButton.icon(
                    icon: const Icon(Icons.info_outline),
                    label: const AppText('Подробнее'),
                    onPressed: () async {
                      await route(
                        context,
                        OrganizationPartnerPage(api: api, id: s(item['id'])),
                      );
                      if (context.mounted) await refresh();
                    },
                  ),
                TextButton.icon(
                  icon: Icon(blocked ? Icons.lock_open : Icons.block),
                  label: AppText(blocked ? 'Разблокировать' : 'Блокировать'),
                  onPressed: () => change(context),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class OrganizationPartnerPage extends StatelessWidget {
  final Api api;
  final String id;
  const OrganizationPartnerPage({
    super.key,
    required this.api,
    required this.id,
  });
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const AppText('Партнёр')),
    body: LoadView(
      load: () => api.get('/organization/partners/$id'),
      builder: (item, refresh) => ListView(
        padding: const EdgeInsets.all(16),
        children: [
          PartnerCard(api: api, item: item, refresh: refresh, details: true),
          if (item['venues'].isEmpty)
            const AppText('Опубликованных заведений пока нет'),
          for (final v in rows(item['venues']))
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: Panel(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (s(v['image']).isNotEmpty)
                      RemotePhoto(api: api, path: s(v['image'])),
                    for (final field in [
                      'name',
                      'category',
                      'description',
                      'address',
                      'phone',
                      'hours',
                    ])
                      if (s(v[field]).isNotEmpty)
                        SelectableText(
                          appLanguage.code == 'kk' &&
                                  s(v['${field}_kk']).isNotEmpty
                              ? s(v['${field}_kk'])
                              : s(v[field]),
                          style: field == 'name' ? titleStyle(20) : null,
                        ),
                    if (v['latitude'] != null)
                      SelectableText('${v["latitude"]}, ${v["longitude"]}'),
                    for (final offer in rows(v['offers'])) ...[
                      const Divider(),
                      Text(
                        [
                          s(offer['name']),
                          '${offer["percent"]}%',
                          s(offer['terms']),
                        ].where((t) => t.isNotEmpty).join(' · '),
                      ),
                      Text(
                        [
                          s(offer['starts_on']),
                          s(offer['ends_on']),
                        ].where((t) => t.isNotEmpty).join(' — '),
                      ),
                    ],
                  ],
                ),
              ),
            ),
        ],
      ),
    ),
  );
}
