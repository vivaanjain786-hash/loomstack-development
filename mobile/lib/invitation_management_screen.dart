import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'auth_screens.dart';

/// Staff-facing customer portal invitation generator & onboarding monitor.
/// Integrates directly with Flask /customers/portal-invitations endpoints.
class InvitationManagementPage extends StatefulWidget {
  const InvitationManagementPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<InvitationManagementPage> createState() =>
      _InvitationManagementPageState();
}

class _InvitationManagementPageState extends State<InvitationManagementPage> {
  List<dynamic> _customers = [];
  List<dynamic> _invitations = [];
  String? _selectedCustomerId;
  int _expiresHours = 72;
  final _notes = TextEditingController();
  Map<String, dynamic>? _latestGenerated;
  bool _loading = true;
  bool _busy = false;
  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _notes.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait([
        widget.api.getList('customers'),
        widget.api.listPortalInvitations(),
      ]);
      if (!mounted) return;
      setState(() {
        _customers = results[0];
        _invitations = results[1];
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _generate({String? customerAccountId}) async {
    final targetId = customerAccountId ?? _selectedCustomerId;
    if (targetId == null || targetId.isEmpty) {
      setState(() => _error = 'Select a customer account first.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final result = await widget.api.createPortalInvitation(
        customerAccountId: targetId,
        expiresHours: _expiresHours,
        notes: _notes.text.trim(),
      );
      if (!mounted) return;
      setState(() {
        _latestGenerated = result;
        _notice = result['message']?.toString() ??
            'Invitation created for manual delivery.';
      });
      await _load();
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _revoke(String invitationId) async {
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      await widget.api.revokePortalInvitation(invitationId);
      if (!mounted) return;
      setState(() => _notice = 'Invitation revoked.');
      await _load();
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Color _statusColor(String status) {
    return switch (status.toUpperCase()) {
      'PENDING' => LoomStackBrand.teal,
      'CLAIMED' => LoomStackBrand.successFg,
      'REVOKED' => LoomStackBrand.errorFg,
      'EXPIRED' => LoomStackBrand.warnFg,
      _ => LoomStackBrand.slate,
    };
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(
        title: const Text('Customer invitations'),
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
                  if (_notice != null) ...[
                    StatusBanner(message: _notice!, isError: false),
                    const SizedBox(height: 12),
                  ],
                  if (_error != null) ...[
                    StatusBanner(message: _error!, onRetry: _load),
                    const SizedBox(height: 12),
                  ],
                  if (_latestGenerated != null) ...[
                    Card(
                      elevation: 0,
                      color: const Color(0xFFECFDF5),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(14),
                        side: const BorderSide(color: Color(0xFFA7F3D0)),
                      ),
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            Text(
                              'One-time activation code',
                              style: Theme.of(context)
                                  .textTheme
                                  .titleSmall
                                  ?.copyWith(fontWeight: FontWeight.w700),
                            ),
                            const SizedBox(height: 6),
                            SelectableText(
                              _latestGenerated!['claim_token']?.toString() ?? '',
                              style: const TextStyle(
                                fontFamily: 'monospace',
                                fontWeight: FontWeight.bold,
                              ),
                            ),
                            const SizedBox(height: 6),
                            Text(
                              'Expires: ${_latestGenerated!['expires_at'] ?? ''}',
                              style: Theme.of(context).textTheme.bodySmall,
                            ),
                            const SizedBox(height: 4),
                            const Text(
                              'Manual delivery mode — live email/WhatsApp is not configured.',
                              style: TextStyle(fontSize: 12, color: LoomStackBrand.warnFg),
                            ),
                            const SizedBox(height: 8),
                            FilledButton.tonalIcon(
                              icon: const Icon(Icons.copy, size: 18),
                              label: const Text('Copy activation code'),
                              onPressed: () {
                                final token =
                                    _latestGenerated!['claim_token']?.toString() ?? '';
                                Clipboard.setData(ClipboardData(text: token));
                                ScaffoldMessenger.of(context).showSnackBar(
                                  const SnackBar(content: Text('Activation code copied')),
                                );
                              },
                            ),
                          ],
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                  ],
                  Card(
                    elevation: 0,
                    color: Colors.white,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14),
                      side: const BorderSide(color: Color(0xFFE2E8F0)),
                    ),
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(
                            'Generate invitation',
                            style: Theme.of(context)
                                .textTheme
                                .titleMedium
                                ?.copyWith(fontWeight: FontWeight.w700),
                          ),
                          const SizedBox(height: 10),
                          DropdownButtonFormField<String>(
                            initialValue: _selectedCustomerId,
                            isExpanded: true,
                            decoration: const InputDecoration(labelText: 'Customer'),
                            items: [
                              for (final c in _customers)
                                DropdownMenuItem<String>(
                                  value: c['customer_account_id']?.toString(),
                                  child: Text(
                                    c['display_name']?.toString() ?? 'Customer',
                                    overflow: TextOverflow.ellipsis,
                                  ),
                                ),
                            ],
                            onChanged: (v) => setState(() => _selectedCustomerId = v),
                          ),
                          const SizedBox(height: 10),
                          DropdownButtonFormField<int>(
                            initialValue: _expiresHours,
                            decoration: const InputDecoration(labelText: 'Expiry'),
                            items: const [
                              DropdownMenuItem(value: 24, child: Text('24 hours')),
                              DropdownMenuItem(value: 72, child: Text('72 hours (3 days)')),
                              DropdownMenuItem(value: 168, child: Text('7 days')),
                            ],
                            onChanged: (v) => setState(() => _expiresHours = v ?? 72),
                          ),
                          const SizedBox(height: 10),
                          TextField(
                            controller: _notes,
                            decoration: const InputDecoration(labelText: 'Notes (optional)'),
                          ),
                          const SizedBox(height: 12),
                          FilledButton.icon(
                            onPressed: _busy ? null : () => _generate(),
                            icon: const Icon(Icons.send_outlined),
                            label: Text(_busy ? 'Generating…' : 'Create invitation'),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 18),
                  Text(
                    'Active & past invitations (${_invitations.length})',
                    style: Theme.of(context)
                        .textTheme
                        .titleMedium
                        ?.copyWith(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 8),
                  if (_invitations.isEmpty)
                    const Card(
                      elevation: 0,
                      color: Colors.white,
                      child: Padding(
                        padding: EdgeInsets.all(16),
                        child: Text('No portal invitations issued yet.'),
                      ),
                    )
                  else
                    for (final raw in _invitations)
                      _buildInvitationCard(Map<String, dynamic>.from(raw as Map)),
                ],
              ),
            ),
    );
  }

  Widget _buildInvitationCard(Map<String, dynamic> inv) {
    final status = inv['status']?.toString() ?? 'UNKNOWN';
    final onboarding = inv['onboarding_status']?.toString();
    final isPending = status == 'PENDING';
    return Card(
      elevation: 0,
      color: Colors.white,
      margin: const EdgeInsets.only(bottom: 10),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: Color(0xFFE2E8F0)),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    inv['customer_name']?.toString() ?? 'Customer',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
                Chip(
                  label: Text(status),
                  visualDensity: VisualDensity.compact,
                  labelStyle: TextStyle(color: _statusColor(status), fontWeight: FontWeight.w600),
                ),
              ],
            ),
            Text(
              'Expires: ${inv['expires_at'] ?? '—'}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
            if (onboarding != null)
              Text(
                'Onboarding: $onboarding',
                style: Theme.of(context).textTheme.bodySmall?.copyWith(
                      color: onboarding == 'COMPLETE'
                          ? LoomStackBrand.successFg
                          : LoomStackBrand.slate,
                    ),
              ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              children: [
                if (isPending)
                  OutlinedButton(
                    onPressed: _busy ? null : () => _revoke(inv['invitation_id'].toString()),
                    child: const Text('Revoke'),
                  ),
                TextButton(
                  onPressed: _busy
                      ? null
                      : () => _generate(customerAccountId: inv['customer_account_id']?.toString()),
                  child: const Text('Regenerate'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
