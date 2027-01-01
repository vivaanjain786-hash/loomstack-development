import 'package:flutter/material.dart';

import 'api_client.dart';

/// Mandatory customer portal onboarding and staff-authorized invitation claim flow.
/// Enforces valid email + primary mobile number and verification/MFA before portal access.
class CustomerPortalOnboardingPage extends StatefulWidget {
  const CustomerPortalOnboardingPage({
    required this.api,
    this.initialClaimToken,
    super.key,
  });

  final LoomStackApi api;
  final String? initialClaimToken;

  @override
  State<CustomerPortalOnboardingPage> createState() =>
      _CustomerPortalOnboardingPageState();
}

class _CustomerPortalOnboardingPageState
    extends State<CustomerPortalOnboardingPage> {
  final _token = TextEditingController();
  final _email = TextEditingController();
  final _phone = TextEditingController();
  final _contactName = TextEditingController();
  Map<String, dynamic>? _status;
  bool _loading = true;
  bool _busy = false;
  String? _error;
  String? _message;

  static const _dummyEmails = {
    'none',
    'na',
    'n/a',
    'null',
    '-',
    'test@test.com',
    'dummy@example.com',
    'unknown@example.com',
    'placeholder@example.com',
    'noreply@example.com',
  };

  @override
  void initState() {
    super.initState();
    if (widget.initialClaimToken != null) {
      _token.text = widget.initialClaimToken!;
    }
    _loadStatus();
  }

  @override
  void dispose() {
    _token.dispose();
    _email.dispose();
    _phone.dispose();
    _contactName.dispose();
    super.dispose();
  }

  Future<void> _loadStatus() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final status = await widget.api.getMap('auth/portal/onboarding/status');
      if (!mounted) return;
      setState(() {
        _status = status;
        if (status['email'] != null && _email.text.isEmpty) {
          _email.text = status['email'].toString();
        }
        if (status['phone'] != null && _phone.text.isEmpty) {
          _phone.text = status['phone'].toString();
        }
      });
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  String? _validateContacts() {
    final email = _email.text.trim().toLowerCase();
    final phone = _phone.text.trim();
    final digits = phone.replaceAll(RegExp(r'[^0-9]'), '');
    if (email.isEmpty || _dummyEmails.contains(email) || !email.contains('@')) {
      return 'Enter a real, valid email address (placeholders are not allowed).';
    }
    if (digits.length < 10 || digits.length > 15) {
      return 'Enter a valid primary mobile number (10 to 15 digits).';
    }
    if (RegExp(r'^(\d)\1+$').hasMatch(digits)) {
      return 'Enter a real mobile number (dummy repeated digits are not allowed).';
    }
    return null;
  }

  Future<void> _submitClaimOrContact() async {
    final validationError = _validateContacts();
    if (validationError != null) {
      setState(() => _error = validationError);
      return;
    }
    final claimToken = _token.text.trim();
    setState(() {
      _busy = true;
      _error = null;
      _message = null;
    });
    try {
      final result = claimToken.isNotEmpty
          ? await widget.api.post('auth/portal/claim-invitation', {
              'claim_token': claimToken,
              'email': _email.text.trim().toLowerCase(),
              'phone': _phone.text.trim(),
            })
          : await widget.api.post('auth/portal/onboarding/complete-contact', {
              'email': _email.text.trim().toLowerCase(),
              'phone': _phone.text.trim(),
              if (_contactName.text.trim().isNotEmpty)
                'contact_name': _contactName.text.trim(),
            });
      if (!mounted) return;
      setState(() {
        _status = result;
        _message = result['onboarding_complete'] == true
            ? 'Onboarding complete. Portal access enabled.'
            : 'Contact details saved. Complete email, mobile verification, and MFA to unlock portal access.';
      });
      await _loadStatus();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final complete = _status?['onboarding_complete'] == true;
    return Scaffold(
      appBar: AppBar(title: const Text('Customer Portal Onboarding')),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(20),
              children: [
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Complete account setup',
                          style: Theme.of(context).textTheme.titleLarge,
                        ),
                        const SizedBox(height: 8),
                        const Text(
                          'Both a valid email address and a primary mobile number are required before portal access is enabled. Existing customer accounts can only be claimed using a staff-issued invitation token — never by business name, PAN, or GSTIN alone.',
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 16),
                if (_status != null)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Status: ${_status!['onboarding_status'] ?? 'PENDING'}',
                            style: const TextStyle(fontWeight: FontWeight.bold),
                          ),
                          const SizedBox(height: 6),
                          Text(
                            'Email verified: ${_status!['requires_email_verification'] == false ? "Yes" : "Pending"}',
                          ),
                          Text(
                            'Mobile verified: ${_status!['requires_phone_verification'] == false ? "Yes" : "Pending"}',
                          ),
                          Text(
                            'MFA verified: ${_status!['requires_mfa'] == false ? "Yes" : "Pending"}',
                          ),
                        ],
                      ),
                    ),
                  ),
                const SizedBox(height: 16),
                TextField(
                  controller: _token,
                  decoration: const InputDecoration(
                    labelText: 'Staff-issued invitation claim token (optional if already linked)',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _contactName,
                  decoration: const InputDecoration(
                    labelText: 'Primary contact name',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _email,
                  keyboardType: TextInputType.emailAddress,
                  decoration: const InputDecoration(
                    labelText: 'Valid email address *',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  controller: _phone,
                  keyboardType: TextInputType.phone,
                  decoration: const InputDecoration(
                    labelText: 'Primary mobile number *',
                    border: OutlineInputBorder(),
                  ),
                ),
                const SizedBox(height: 16),
                FilledButton(
                  onPressed: _busy ? null : _submitClaimOrContact,
                  child: Text(_busy ? 'Submitting…' : 'Save & verify onboarding'),
                ),
                if (complete) ...[
                  const SizedBox(height: 12),
                  FilledButton.tonal(
                    onPressed: () => Navigator.of(context).pop(true),
                    child: const Text('Continue to portal'),
                  ),
                ],
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  Text(_error!, style: const TextStyle(color: Colors.red)),
                ],
                if (_message != null) ...[
                  const SizedBox(height: 12),
                  Text(_message!, style: const TextStyle(color: Color(0xFF166534))),
                ],
              ],
            ),
    );
  }
}
