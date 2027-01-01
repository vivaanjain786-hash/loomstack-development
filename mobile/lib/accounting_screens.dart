import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';

import 'api_client.dart';
import 'design/loom_tokens.dart';

/// Distinct touch-first, role-based accounting workspace for LoomStack mobile.
/// Driven strictly by live Flask canonical APIs (/api/v1/accounting/v2/*).
class MobileAccountingHubPage extends StatefulWidget {
  const MobileAccountingHubPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<MobileAccountingHubPage> createState() =>
      _MobileAccountingHubPageState();
}

class _MobileAccountingHubPageState extends State<MobileAccountingHubPage> {
  Set<String> _capabilities = {};
  Map<String, dynamic>? _arAgeing;
  Map<String, dynamic>? _apAgeing;
  Map<String, dynamic>? _pnl;
  Map<String, dynamic>? _cashFlow;
  Map<String, dynamic>? _gst;
  List<dynamic> _pendingSources = [];
  List<dynamic> _journals = [];
  List<dynamic> _customerBalances = [];
  List<dynamic> _periods = [];
  List<dynamic> _receipts = [];
  List<dynamic> _notes = [];
  List<dynamic> _supplierInvoices = [];
  List<dynamic> _salesInvoices = [];
  bool _loading = true;
  bool _busy = false;
  String? _error;
  String? _notice;
  int _tabIndex = 0;

  bool _can(String cap) => _capabilities.contains(cap);

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final capData = await widget.api.getMap('accounting/v2/capabilities');
      final caps = (capData['capabilities'] as List? ?? [])
          .map((e) => e.toString())
          .toSet();
      if (!mounted) return;
      if (!caps.contains('READ')) {
        setState(() {
          _capabilities = caps;
          _loading = false;
          _error = 'Accounting READ capability is required for this workspace.';
        });
        return;
      }

      final results = await Future.wait<dynamic>([
        widget.api.getMap('accounting/v2/ageing/receivables'),
        widget.api.getMap('accounting/v2/ageing/payables'),
        widget.api.getMap('accounting/v2/profit-and-loss'),
        widget.api.getMap('accounting/v2/cash-flow'),
        widget.api.getMap('accounting/v2/gst-summary'),
        widget.api.getList('accounting/v2/sources?status=pending'),
        widget.api.getList('accounting/v2/journals'),
        widget.api.getList('accounting/v2/customer-balances'),
        widget.api.getList('accounting/v2/periods'),
        widget.api.getList('payments'),
        widget.api.getList('credit-debit-notes'),
        widget.api.getList('procurement/invoices'),
        widget.api.getList('sales/invoices'),
      ]);
      if (!mounted) return;
      setState(() {
        _capabilities = caps;
        _arAgeing = results[0] as Map<String, dynamic>;
        _apAgeing = results[1] as Map<String, dynamic>;
        _pnl = results[2] as Map<String, dynamic>;
        _cashFlow = results[3] as Map<String, dynamic>;
        _gst = results[4] as Map<String, dynamic>;
        _pendingSources = results[5] as List<dynamic>;
        _journals = results[6] as List<dynamic>;
        _customerBalances = results[7] as List<dynamic>;
        _periods = results[8] as List<dynamic>;
        _receipts = results[9] as List<dynamic>;
        _notes = results[10] as List<dynamic>;
        _supplierInvoices = results[11] as List<dynamic>;
        _salesInvoices = results[12] as List<dynamic>;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _run(String successMsg, Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      await action();
      if (mounted) setState(() => _notice = successMsg);
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final destinations = const <NavigationDestination>[
      NavigationDestination(icon: Icon(Icons.analytics_outlined), label: 'Summary'),
      NavigationDestination(icon: Icon(Icons.receipt_long_outlined), label: 'Invoices'),
      NavigationDestination(icon: Icon(Icons.payments_outlined), label: 'Receipts'),
      NavigationDestination(icon: Icon(Icons.verified_outlined), label: 'Approvals'),
      NavigationDestination(icon: Icon(Icons.notifications_outlined), label: 'Queue'),
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('Accounting'),
        actions: [
          IconButton(onPressed: _loading ? null : _load, icon: const Icon(Icons.refresh)),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : RefreshIndicator(
              onRefresh: _load,
              child: ListView(
                padding: const EdgeInsets.all(16),
                children: [
                  if (_error != null)
                    Card(
                      color: const Color(0xFFFEE2E2),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(_error!, style: const TextStyle(color: Color(0xFF991B1B))),
                            ),
                            TextButton(
                              onPressed: _load,
                              child: const Text('Retry'),
                            ),
                          ],
                        ),
                      ),
                    ),
                  if (_notice != null)
                    Card(
                      color: const Color(0xFFDCFCE7),
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Text(_notice!, style: const TextStyle(color: Color(0xFF166534))),
                      ),
                    ),
                  if (_busy) const LinearProgressIndicator(),
                  const SizedBox(height: 8),
                  switch (_tabIndex) {
                    0 => _buildSummary(),
                    1 => _buildInvoices(),
                    2 => _buildReceipts(),
                    3 => _buildApprovals(),
                    _ => _buildQueue(),
                  },
                ],
              ),
            ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tabIndex,
        onDestinationSelected: (idx) => setState(() => _tabIndex = idx),
        destinations: destinations,
      ),
    );
  }

  Widget _kpiCard(String label, String value, {double? width}) => SizedBox(
        width: width ?? 156,
        child: Card(
          elevation: 0,
          color: LoomTokens.surface,
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(LoomTokens.rLg),
            side: const BorderSide(color: LoomTokens.border),
          ),
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  label.toUpperCase(),
                  style: const TextStyle(
                    fontSize: 10,
                    letterSpacing: 1.1,
                    fontWeight: FontWeight.w700,
                    color: LoomTokens.textSecondary,
                  ),
                ),
                const SizedBox(height: 6),
                FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.centerLeft,
                  child: Text(
                    value,
                    style: LoomTokens.tabular(
                      Theme.of(context).textTheme.titleLarge?.copyWith(
                            fontWeight: FontWeight.w700,
                            color: LoomTokens.textPrimary,
                          ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      );

  Widget _buildSummary() {
    final gstConfigured = _gst?['configured'] == true;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Roles: ${_capabilities.isEmpty ? "None" : _capabilities.join(", ")}',
          style: Theme.of(context).textTheme.bodySmall,
        ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 10,
          runSpacing: 10,
          children: [
            _kpiCard('Receivables', '₹${_arAgeing?['total_outstanding'] ?? "0.00"}'),
            _kpiCard('Payables', '₹${_apAgeing?['total_outstanding'] ?? "0.00"}'),
            _kpiCard('Net profit', '₹${_pnl?['net_profit'] ?? "0.00"}'),
            _kpiCard('Cash net', '₹${_cashFlow?['net'] ?? "0.00"}'),
            _kpiCard('Net GST', '₹${_gst?['net_gst_payable'] ?? "0.00"}'),
            _kpiCard('Pending docs', '${_pendingSources.length}'),
          ],
        ),
        const SizedBox(height: 16),
        Text('GST & ITC review', style: Theme.of(context).textTheme.titleMedium),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: gstConfigured
                ? Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Output GST: ₹${(_gst?['output_gst'] as Map?)?['total'] ?? "0.00"}'),
                      Text('Eligible ITC: ₹${(_gst?['input_gst_eligible_itc'] as Map?)?['total'] ?? "0.00"}'),
                      Text('Ineligible ITC: ₹${_gst?['input_gst_ineligible_itc'] ?? "0.00"}'),
                      Text('Pending review: ₹${_gst?['input_gst_pending_review'] ?? "0.00"}'),
                    ],
                  )
                : const Text('GST mappings not configured yet.'),
          ),
        ),
        const SizedBox(height: 16),
        Text('Customer balances', style: Theme.of(context).textTheme.titleMedium),
        if (_customerBalances.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Text('No open customer balances.'),
          )
        else
          for (final row in _customerBalances)
            Card(
              child: ListTile(
                title: Text(row['customer_name']?.toString() ?? 'Customer'),
                subtitle: Text('Open invoices: ${row['open_invoices'] ?? 0} · Advance: ₹${row['unapplied_advance'] ?? "0.00"}'),
                trailing: Text('₹${row['outstanding_amount'] ?? "0.00"}'),
              ),
            ),
      ],
    );
  }

  Widget _buildInvoices() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Sales invoices (${_salesInvoices.length})', style: Theme.of(context).textTheme.titleMedium),
        for (final inv in _salesInvoices.take(25))
          Card(
            child: ListTile(
              title: Text('${inv['invoice_number']} · ${inv['status']}'),
              subtitle: Text('Date: ${inv['issue_date']} · Total: ₹${inv['grand_total']}'),
            ),
          ),
        const SizedBox(height: 16),
        Text('Supplier invoices (${_supplierInvoices.length})', style: Theme.of(context).textTheme.titleMedium),
        for (final inv in _supplierInvoices.take(25))
          Card(
            child: ListTile(
              title: Text('${inv['invoice_number']} · ${inv['review_status']}'),
              subtitle: Text('ITC: ${inv['itc_status'] ?? "PENDING_REVIEW"} · ₹${inv['grand_total']}'),
              trailing: _can('APPROVE') && inv['review_status'] == 'PENDING_REVIEW'
                  ? TextButton(
                      onPressed: _busy
                          ? null
                          : () => _run(
                                'Supplier invoice approved.',
                                () => widget.api.post(
                                  'procurement/invoices/${inv['supplier_invoice_id']}/review',
                                  {'decision': 'APPROVE'},
                                  idempotencyKey: const Uuid().v4(),
                                ),
                              ),
                      child: const Text('Approve'),
                    )
                  : null,
            ),
          ),
      ],
    );
  }

  Widget _buildReceipts() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Payment receipts (${_receipts.length})', style: Theme.of(context).textTheme.titleMedium),
        for (final r in _receipts)
          Card(
            child: ListTile(
              title: Text('₹${r['amount']} · ${r['status']}'),
              subtitle: Text('${r['receipt_date']} · ${r['payment_mode']} · Allocated ₹${r['allocated_amount'] ?? "0.00"}'),
              trailing: _can('REVERSE') && r['status'] == 'POSTED'
                  ? TextButton(
                      onPressed: _busy
                          ? null
                          : () => _requestReceiptReversal(r['payment_receipt_id'].toString()),
                      child: const Text('Reverse'),
                    )
                  : null,
            ),
          ),
      ],
    );
  }

  Future<void> _requestReceiptReversal(String receiptId) async {
    final openPeriod = _periods.cast<Map>().where((p) => p['status'] == 'OPEN').firstOrNull;
    if (openPeriod == null) {
      setState(() => _error = 'No open accounting period available for reversal.');
      return;
    }
    final reasonCtrl = TextEditingController();
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Request payment reversal'),
        content: TextField(
          controller: reasonCtrl,
          decoration: const InputDecoration(labelText: 'Reversal reason'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Submit')),
        ],
      ),
    );
    final reason = reasonCtrl.text.trim();
    reasonCtrl.dispose();
    if (confirmed != true || reason.isEmpty) return;
    await _run(
      'Payment reversal draft requested.',
      () => widget.api.post(
        'payments/$receiptId/request-reversal',
        {
          'period_id': openPeriod['period_id'].toString(),
          'accounting_date': DateTime.now().toIso8601String().substring(0, 10),
          'reason': reason,
        },
        idempotencyKey: const Uuid().v4(),
      ),
    );
  }

  Widget _buildApprovals() {
    final pendingJournals = _journals
        .where((j) => j['status'] == 'SUBMITTED' || j['status'] == 'APPROVED' || j['status'] == 'DRAFT')
        .toList();
    final pendingNotes = _notes.where((n) => n['status'] == 'PENDING_APPROVAL' || n['status'] == 'DRAFT').toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Journal lifecycle (${pendingJournals.length})', style: Theme.of(context).textTheme.titleMedium),
        for (final j in pendingJournals)
          Card(
            child: ListTile(
              title: Text('${j['voucher_type']} · ${j['status']}'),
              subtitle: Text('${j['accounting_date']} · ${j['source_key']}'),
              trailing: _journalAction(j),
            ),
          ),
        const SizedBox(height: 16),
        Text('Pending credit/debit notes (${pendingNotes.length})', style: Theme.of(context).textTheme.titleMedium),
        for (final n in pendingNotes)
          Card(
            child: ListTile(
              title: Text('${n['note_type']} ${n['note_number']} · ₹${n['amount']}'),
              subtitle: Text(n['reason']?.toString() ?? ''),
              trailing: _can('APPROVE')
                  ? TextButton(
                      onPressed: _busy
                          ? null
                          : () => _run(
                                'Note approved.',
                                () => widget.api.post(
                                  'credit-debit-notes/${n['note_id']}/approve',
                                  {},
                                  idempotencyKey: const Uuid().v4(),
                                ),
                              ),
                      child: const Text('Approve'),
                    )
                  : null,
            ),
          ),
      ],
    );
  }

  Widget? _journalAction(dynamic j) {
    final id = j['journal_id'].toString();
    final status = j['status']?.toString();
    if (status == 'DRAFT' && (_can('DRAFT') || _can('REVERSE'))) {
      return TextButton(
        onPressed: _busy
            ? null
            : () => _run('Journal submitted.', () => widget.api.post('accounting/v2/journals/$id/submit', {})),
        child: const Text('Submit'),
      );
    }
    if (status == 'SUBMITTED' && _can('APPROVE')) {
      return TextButton(
        onPressed: _busy
            ? null
            : () => _run('Journal approved.', () => widget.api.post('accounting/v2/journals/$id/approve', {})),
        child: const Text('Approve'),
      );
    }
    if (status == 'APPROVED' && _can('POST')) {
      return TextButton(
        onPressed: _busy
            ? null
            : () => _run('Journal posted.', () => widget.api.post('accounting/v2/journals/$id/post', {})),
        child: const Text('Post'),
      );
    }
    return null;
  }

  Widget _buildQueue() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text('Pending notifications (${_pendingSources.length})', style: Theme.of(context).textTheme.titleMedium),
            if (_can('DRAFT') && _pendingSources.isNotEmpty)
              FilledButton.tonal(
                onPressed: _busy
                    ? null
                    : () => _run(
                          'Pending queue retry completed.',
                          () => widget.api.post('accounting/v2/sources/retry', {}),
                        ),
                child: const Text('Retry all'),
              ),
          ],
        ),
        const SizedBox(height: 8),
        if (_pendingSources.isEmpty)
          const Text('All accounting documents have generated journals.')
        else
          for (final s in _pendingSources)
            Card(
              child: ListTile(
                title: Text(s['source_type']?.toString() ?? ''),
                subtitle: Text('${s['source_id']} · ${s['queued_at']}'),
                trailing: _can('DRAFT')
                    ? TextButton(
                        onPressed: _busy
                            ? null
                            : () => _run(
                                  'Draft journal generated.',
                                  () => widget.api.post(
                                    'accounting/v2/sources/${s['source_type']}/${s['source_id']}/generate',
                                    {},
                                  ),
                                ),
                        child: const Text('Generate'),
                      )
                    : null,
              ),
            ),
      ],
    );
  }
}
