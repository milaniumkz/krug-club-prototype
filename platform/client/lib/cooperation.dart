import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'api.dart';
import 'i18n.dart';
import 'ui.dart';

const cooperationTitle = 'Соглашение о сотрудничестве';
const consentLabel =
    'Я уполномочен действовать от имени партнёра и согласен с соглашением о сотрудничестве и условиями использования приложения.';

String _state(Json doc) {
  if (doc['approved_at'] != null) {
    return 'Подписано обеими сторонами в приложении';
  }
  if (doc['status'] == 'rejected') return 'Отклонено · соглашение не заключено';
  return 'Партнёр подтвердил · на модерации';
}

String _details(Json doc) {
  final d = Json.from(doc['data']);
  return [
    '${tx("Партнёр")}: ${doc["company"]}',
    '${tx("Представитель")}: ${doc["representative"]}',
    if (s(doc['venue']).isNotEmpty) '${tx("Заведение")}: ${doc["venue"]}',
    for (final field in [
      'name',
      'address',
      'description',
      'percent',
      'terms',
      'starts_on',
      'ends_on',
      'phone',
      'hours',
      'category',
      'name_kk',
      'address_kk',
      'description_kk',
      'terms_kk',
      'hours_kk',
      'category_kk',
    ])
      if (s(d[field]).isNotEmpty)
        '${tx(human(field))}: ${d[field]}${field == "percent" ? "%" : ""}',
    if (doc['accepted_at'] != null)
      '${tx("Согласие партнёра")}: ${displayMoment(doc["accepted_at"])} (UTC+5)',
    if (doc['approved_at'] != null)
      '${tx("От профсоюза")}: ${doc["admin_name"]} · ${displayMoment(doc["approved_at"])} (UTC+5)',
    if (s(doc['reason']).isNotEmpty) s(doc['reason']),
  ].join('\n');
}

class AgreementPanel extends StatelessWidget {
  final Api api;
  final Json doc;
  const AgreementPanel({super.key, required this.api, required this.doc});
  @override
  Widget build(BuildContext context) {
    final accepted = doc['accepted_at'] != null;
    final details = _details(doc);
    return Panel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                accepted && doc['approved_at'] != null
                    ? Icons.verified_outlined
                    : Icons.description_outlined,
                color: purple,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: AppText(
                  accepted ? _state(doc) : 'Проверьте данные заявки',
                  style: titleStyle(19),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          SelectableText(details, style: const TextStyle(height: 1.5)),
          if (s(doc['data']['image']).isNotEmpty)
            RemotePhoto(api: api, path: s(doc['data']['image'])),
          const Divider(height: 28),
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const AppText(cooperationTitle),
            subtitle: Text('${tx("Редакция")} ${doc["edition"]} · RU'),
            children: [
              SelectableText(doc['text'], style: const TextStyle(height: 1.55)),
            ],
          ),
          ExpansionTile(
            tilePadding: EdgeInsets.zero,
            title: const AppText('Условия использования'),
            children: [
              SelectableText(
                doc[appLanguage.code == 'kk' ? 'terms_kk' : 'terms'],
                style: const TextStyle(height: 1.55),
              ),
            ],
          ),
          if (accepted)
            TextButton.icon(
              onPressed: () async {
                await Clipboard.setData(
                  ClipboardData(
                    text: [
                      tx(_state(doc)),
                      details,
                      doc['text'],
                      tx('Условия использования'),
                      doc['terms'],
                      doc['terms_kk'],
                      'ID: ${doc["revision_id"]}',
                      '${tx("Редакция")} ${doc["edition"]} · ${doc["version"]}',
                    ].join('\n\n'),
                  ),
                );
                if (context.mounted) toast(context, 'Соглашение скопировано');
              },
              icon: const Icon(Icons.copy_outlined),
              label: const AppText('Скопировать соглашение'),
            ),
        ],
      ),
    );
  }
}

class AgreementConsent extends StatefulWidget {
  final Api api;
  final Json doc;
  final bool delegated;
  const AgreementConsent({
    super.key,
    required this.api,
    required this.doc,
    this.delegated = false,
  });
  @override
  State<AgreementConsent> createState() => _AgreementConsentState();
}

class _AgreementConsentState extends State<AgreementConsent> {
  bool checked = false;
  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const AppText('Согласование')),
    body: SafeArea(
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 800),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                AgreementPanel(api: widget.api, doc: widget.doc),
                const SizedBox(height: 16),
                const AppText(
                  'После одобрения администратором профсоюза соглашение будет считаться подписанным обеими сторонами в приложении. Это не ЭЦП.',
                  style: TextStyle(color: muted),
                ),
                CheckboxListTile(
                  contentPadding: EdgeInsets.zero,
                  controlAffinity: ListTileControlAffinity.leading,
                  title: const AppText(consentLabel),
                  value: checked,
                  onChanged: (v) => setState(() => checked = v == true),
                ),
                const SizedBox(height: 12),
                ActionButton(
                  'Отправить на модерацию',
                  onPressed: checked
                      ? () => Navigator.pop(context, true)
                      : null,
                ),
                if (widget.delegated)
                  TextButton(
                    onPressed: () async {
                      if (await confirm(
                            context,
                            'Отклонить заявку?',
                            'Заявка не будет отправлена на модерацию',
                          ) &&
                          context.mounted) {
                        Navigator.pop(context, false);
                      }
                    },
                    child: const AppText('Отклонить заявку'),
                  ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}

Future<Json?> requestConsent(
  BuildContext context,
  Api api,
  Json doc, {
  bool delegated = false,
}) async {
  final decision = await Navigator.push<bool>(
    context,
    MaterialPageRoute(
      builder: (_) =>
          AgreementConsent(api: api, doc: doc, delegated: delegated),
    ),
  );
  if (decision == null) return null;
  return {'accepted': decision, 'version': doc['version']};
}

class AgreementHistoryButton extends StatelessWidget {
  final Api api;
  final String resourceId;
  final String? revisionId;
  const AgreementHistoryButton({
    super.key,
    required this.api,
    required this.resourceId,
    this.revisionId,
  });
  @override
  Widget build(BuildContext context) => TextButton.icon(
    icon: const Icon(Icons.description_outlined),
    label: const AppText(cooperationTitle),
    onPressed: () => route(
      context,
      Scaffold(
        appBar: AppBar(title: const AppText('Соглашения')),
        body: LoadView(
          load: () => api.get('/workspace/resources/$resourceId/agreements'),
          builder: (data, refresh) {
            final docs = rows(data)
                .where(
                  (d) => revisionId == null || d['revision_id'] == revisionId,
                )
                .toList();
            if (docs.isEmpty) return const Empty('Соглашений пока нет');
            return Center(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 800),
                child: ListView.separated(
                  padding: const EdgeInsets.all(16),
                  itemCount: docs.length,
                  separatorBuilder: (_, _) => const SizedBox(height: 16),
                  itemBuilder: (_, i) => AgreementPanel(api: api, doc: docs[i]),
                ),
              ),
            );
          },
        ),
      ),
    ),
  );
}

class DelegatedConsentButton extends StatelessWidget {
  final Api api;
  final String revisionId;
  final Future<void> Function() refresh;
  const DelegatedConsentButton({
    super.key,
    required this.api,
    required this.revisionId,
    required this.refresh,
  });
  @override
  Widget build(BuildContext context) => FilledButton.icon(
    icon: const Icon(Icons.fact_check_outlined),
    label: const AppText('Проверить и согласовать'),
    onPressed: () async {
      final path = '/workspace/revisions/$revisionId/consent';
      try {
        final doc = await api.get(path);
        if (!context.mounted) return;
        final consent = await requestConsent(
          context,
          api,
          Json.from(doc),
          delegated: true,
        );
        if (consent == null) return;
        await api.post(path, consent);
        await refresh();
      } catch (e) {
        if (context.mounted) toast(context, e);
      }
    },
  );
}
