import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'auth_screens.dart';

/// Separate customer self-registration screen.
/// Issues a pre-membership customer session so the customer can verify
/// email & mobile ownership before claiming a staff-issued invitation.
class CustomerRegisterPage extends StatefulWidget {
  const CustomerRegisterPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<CustomerRegisterPage> createState() => _CustomerRegisterPageState();
}

class _CustomerRegisterPageState extends State<CustomerRegisterPage> {
  final _formKey = GlobalKey<FormState>();
  final _name = TextEditingController();
  final _email = TextEditingController();
  final _phone = TextEditingController();
  final _password = TextEditingController();
  bool _obscure = true;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _email.dispose();
    _phone.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _register() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.registerCustomer(
        fullName: _name.text.trim(),
        email: _email.text.trim().toLowerCase(),
        phone: _phone.text.trim(),
        password: _password.text,
      );
      if (!mounted) return;
      _password.clear();
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => CustomerPortalOnboardingPage(api: widget.api),
        ),
      );
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(title: const Text('Customer registration')),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Form(
                key: _formKey,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      'Create your customer login, verify your email & mobile, then enter your staff invitation code.',
                      style: Theme.of(context)
                          .textTheme
                          .bodyMedium
                          ?.copyWith(color: LoomStackBrand.slate),
                    ),
                    const SizedBox(height: 16),
                    if (_error != null) ...[
                      StatusBanner(message: _error!),
                      const SizedBox(height: 12),
                    ],
                    TextFormField(
                      controller: _name,
                      textInputAction: TextInputAction.next,
                      decoration: const InputDecoration(
                        labelText: 'Full name *',
                        prefixIcon: Icon(Icons.person_outline),
                      ),
                      validator: (v) => (v ?? '').trim().length < 2
                          ? 'Enter your full name'
                          : null,
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _email,
                      keyboardType: TextInputType.emailAddress,
                      textInputAction: TextInputAction.next,
                      decoration: const InputDecoration(
                        labelText: 'Business email *',
                        prefixIcon: Icon(Icons.email_outlined),
                      ),
                      validator: (v) => !(v ?? '').contains('@')
                          ? 'Enter a valid email address'
                          : null,
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _phone,
                      keyboardType: TextInputType.phone,
                      textInputAction: TextInputAction.next,
                      decoration: const InputDecoration(
                        labelText: 'Primary mobile number *',
                        prefixIcon: Icon(Icons.phone_outlined),
                      ),
                      validator: (v) {
                        final digits = (v ?? '').replaceAll(RegExp(r'[^0-9]'), '');
                        return digits.length < 10 || digits.length > 15
                            ? 'Enter a valid 10–15 digit mobile number'
                            : null;
                      },
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _password,
                      obscureText: _obscure,
                      decoration: InputDecoration(
                        labelText: 'Password (10+ chars) *',
                        prefixIcon: const Icon(Icons.lock_outline),
                        suffixIcon: IconButton(
                          icon: Icon(_obscure ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                          onPressed: () => setState(() => _obscure = !_obscure),
                        ),
                      ),
                      validator: (v) => (v ?? '').length < 10
                          ? 'Use at least 10 characters with mixed types'
                          : null,
                    ),
                    const SizedBox(height: 18),
                    FilledButton(
                      onPressed: _busy ? null : _register,
                      style: FilledButton.styleFrom(
                        backgroundColor: LoomStackBrand.teal,
                        padding: const EdgeInsets.symmetric(vertical: 14),
                      ),
                      child: Text(_busy ? 'Creating account…' : 'Create account'),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// Authenticated pre-membership & post-claim customer onboarding screen.
/// Guides customer through: 1) Email verification, 2) Mobile verification,
/// 3) Staff invitation claim, 4) TOTP MFA setup & confirmation.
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
  final _emailOtp = TextEditingController();
  final _phoneOtp = TextEditingController();
  final _mfaCode = TextEditingController();

  bool _loading = true;
  bool _busy = false;
  bool _emailVerified = false;
  bool _phoneVerified = false;
  bool _mfaEnabled = false;
  bool _emailLive = false;
  bool _smsLive = false;

  String? _emailChallengeId;
  String? _phoneChallengeId;
  String? _mfaSecret;
  String? _claimedAccountId;
  List<String> _recoveryCodes = <String>[];

  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    if (widget.initialClaimToken != null) {
      _token.text = widget.initialClaimToken!;
    }
    if (widget.api.session == null || widget.api.session!.isEmpty) {
      _loading = false;
    } else {
      _loadStatus();
    }
  }

  @override
  void dispose() {
    _token.dispose();
    _email.dispose();
    _phone.dispose();
    _emailOtp.dispose();
    _phoneOtp.dispose();
    _mfaCode.dispose();
    super.dispose();
  }

  Future<void> _loadStatus() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final status = await widget.api.getVerificationStatus();
      if (!mounted) return;
      final providers = status['providers'] as Map? ?? {};
      setState(() {
        _email.text = status['email']?.toString() ?? _email.text;
        _phone.text = status['phone']?.toString() ?? _phone.text;
        _emailVerified = status['email_verified'] == true;
        _phoneVerified = status['phone_verified'] == true;
        _mfaEnabled = status['mfa_enabled'] == true;
        _emailLive = (providers['email'] as Map?)?['configured'] == true;
        _smsLive = (providers['whatsapp'] as Map?)?['configured'] == true ||
            (providers['sms'] as Map?)?['configured'] == true;
        if (widget.api.workspaces.isNotEmpty) {
          _claimedAccountId =
              widget.api.workspaces.first['customer_account_id']?.toString();
        }
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _requestOtp(String channel) async {
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.requestVerificationCode(
        channel: channel,
        phone: channel == 'PHONE' ? _phone.text.trim() : null,
      );
      if (!mounted) return;
      setState(() {
        if (channel == 'EMAIL') {
          _emailChallengeId = res['challenge_id']?.toString();
        } else {
          _phoneChallengeId = res['challenge_id']?.toString();
        }
        _notice = res['message']?.toString() ??
            'Verification challenge created (${res['provider_mode']}).';
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _confirmOtp(String channel) async {
    final challengeId = channel == 'EMAIL' ? _emailChallengeId : _phoneChallengeId;
    final code = (channel == 'EMAIL' ? _emailOtp.text : _phoneOtp.text).trim();
    final dest = (channel == 'EMAIL' ? _email.text : _phone.text).trim();
    if (challengeId == null || code.isEmpty) {
      setState(() => _error = 'Request a verification code and enter the 6-digit code.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.confirmVerificationCode(
        challengeId: challengeId,
        channel: channel,
        destination: dest,
        code: code,
      );
      if (!mounted) return;
      setState(() => _notice = '${channel == 'EMAIL' ? 'Email' : 'Mobile'} verified.');
      await _loadStatus();
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _claimInvitation() async {
    if (_token.text.trim().length < 20) {
      setState(() => _error = 'Enter your full staff-issued invitation code.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.claimInvitation(
        claimToken: _token.text.trim(),
        email: _email.text.trim().toLowerCase(),
        phone: _phone.text.trim(),
      );
      await widget.api.fetchWorkspaces();
      if (!mounted) return;
      setState(() {
        _claimedAccountId = res['customer_account_id']?.toString();
        _notice = res['onboarding_complete'] == true
            ? 'Invitation claimed. Portal access enabled!'
            : 'Invitation claimed! Complete authenticator MFA setup below to unlock your portal.';
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _startMfa() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final res = await widget.api.enrollMfa();
      if (!mounted) return;
      setState(() {
        _mfaSecret = res['secret']?.toString();
        _notice = 'Add the setup key below to your authenticator app, then enter the 6-digit code.';
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _confirmMfa() async {
    if (_mfaCode.text.trim().length != 6) {
      setState(() => _error = 'Enter the 6-digit authenticator code.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final res = await widget.api.confirmMfa(
        code: _mfaCode.text.trim(),
        customerAccountId: _claimedAccountId,
      );
      await widget.api.fetchWorkspaces();
      if (!mounted) return;
      setState(() {
        _mfaEnabled = true;
        _recoveryCodes = (res['recovery_codes'] as List? ?? [])
            .map((e) => e.toString())
            .toList();
        _notice = 'MFA enabled! Save your recovery codes before entering the portal.';
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (widget.api.session == null || widget.api.session!.isEmpty) {
      return Scaffold(
        backgroundColor: LoomStackBrand.surface,
        appBar: AppBar(title: const Text('Customer portal')),
        body: SafeArea(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const Icon(Icons.lock_person_outlined, size: 48, color: LoomStackBrand.navy),
                  const SizedBox(height: 12),
                  Text(
                    'Sign in required',
                    style: Theme.of(context).textTheme.titleLarge,
                  ),
                  const SizedBox(height: 8),
                  const Text(
                    'Sign in or create a customer account before claiming an invitation.',
                    textAlign: TextAlign.center,
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: () => Navigator.of(context).pushReplacement(
                      MaterialPageRoute(builder: (_) => const LoginPage()),
                    ),
                    child: const Text('Go to sign in'),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    final portalReady = _emailVerified && _phoneVerified && _mfaEnabled && _claimedAccountId != null;

    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(
        title: const Text('Customer onboarding'),
        actions: [
          IconButton(onPressed: _loadStatus, icon: const Icon(Icons.refresh)),
          IconButton(
            tooltip: 'Sign out',
            icon: const Icon(Icons.logout),
            onPressed: () async {
              await widget.api.logout();
              if (!context.mounted) return;
              Navigator.of(context).pushAndRemoveUntil(
                MaterialPageRoute(builder: (_) => const LoginPage()),
                (_) => false,
              );
            },
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : SafeArea(
              child: ListView(
                padding: const EdgeInsets.all(16),
                children: [
                  if (_notice != null) ...[
                    StatusBanner(message: _notice!, isError: false),
                    const SizedBox(height: 12),
                  ],
                  if (_error != null) ...[
                    StatusBanner(message: _error!, onRetry: _loadStatus),
                    const SizedBox(height: 12),
                  ],
                  _stepCard(
                    title: '1. Verify email',
                    done: _emailVerified,
                    child: _emailVerified
                        ? Text(_email.text)
                        : Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Text(_email.text),
                              if (!_emailLive)
                                const Padding(
                                  padding: EdgeInsets.only(top: 6),
                                  child: Text(
                                    'Live email delivery is not configured yet (sandbox mode).',
                                    style: TextStyle(color: LoomStackBrand.warnFg, fontSize: 12),
                                  ),
                                ),
                              const SizedBox(height: 8),
                              OutlinedButton(
                                onPressed: _busy ? null : () => _requestOtp('EMAIL'),
                                child: const Text('Send email code'),
                              ),
                              if (_emailChallengeId != null) ...[
                                const SizedBox(height: 8),
                                TextField(
                                  controller: _emailOtp,
                                  keyboardType: TextInputType.number,
                                  decoration: const InputDecoration(labelText: '6-digit email code'),
                                ),
                                const SizedBox(height: 8),
                                FilledButton(
                                  onPressed: _busy ? null : () => _confirmOtp('EMAIL'),
                                  child: const Text('Confirm email'),
                                ),
                              ],
                            ],
                          ),
                  ),
                  const SizedBox(height: 12),
                  _stepCard(
                    title: '2. Verify mobile',
                    done: _phoneVerified,
                    child: _phoneVerified
                        ? Text(_phone.text)
                        : Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              TextField(
                                controller: _phone,
                                keyboardType: TextInputType.phone,
                                decoration: const InputDecoration(labelText: 'Mobile number'),
                              ),
                              if (!_smsLive)
                                const Padding(
                                  padding: EdgeInsets.only(top: 6),
                                  child: Text(
                                    'Live SMS/WhatsApp delivery is not configured yet (sandbox mode).',
                                    style: TextStyle(color: LoomStackBrand.warnFg, fontSize: 12),
                                  ),
                                ),
                              const SizedBox(height: 8),
                              OutlinedButton(
                                onPressed: _busy ? null : () => _requestOtp('PHONE'),
                                child: const Text('Send mobile code'),
                              ),
                              if (_phoneChallengeId != null) ...[
                                const SizedBox(height: 8),
                                TextField(
                                  controller: _phoneOtp,
                                  keyboardType: TextInputType.number,
                                  decoration: const InputDecoration(labelText: '6-digit mobile code'),
                                ),
                                const SizedBox(height: 8),
                                FilledButton(
                                  onPressed: _busy ? null : () => _confirmOtp('PHONE'),
                                  child: const Text('Confirm mobile'),
                                ),
                              ],
                            ],
                          ),
                  ),
                  const SizedBox(height: 12),
                  _stepCard(
                    title: '3. Claim invitation',
                    done: _claimedAccountId != null,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        TextField(
                          controller: _token,
                          decoration: const InputDecoration(
                            labelText: 'Staff-issued invitation code',
                          ),
                        ),
                        const SizedBox(height: 8),
                        FilledButton(
                          onPressed: _busy ? null : _claimInvitation,
                          child: const Text('Claim customer account'),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 12),
                  _stepCard(
                    title: '4. Authenticator MFA',
                    done: _mfaEnabled,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (_mfaSecret == null && !_mfaEnabled)
                          OutlinedButton(
                            onPressed: _busy ? null : _startMfa,
                            child: const Text('Set up authenticator app'),
                          ),
                        if (_mfaSecret != null && !_mfaEnabled) ...[
                          SelectableText(
                            'Setup key: $_mfaSecret',
                            style: const TextStyle(fontWeight: FontWeight.bold),
                          ),
                          TextButton.icon(
                            icon: const Icon(Icons.copy, size: 16),
                            label: const Text('Copy key'),
                            onPressed: () => Clipboard.setData(
                              ClipboardData(text: _mfaSecret!),
                            ),
                          ),
                          TextField(
                            controller: _mfaCode,
                            keyboardType: TextInputType.number,
                            decoration: const InputDecoration(labelText: '6-digit authenticator code'),
                          ),
                          const SizedBox(height: 8),
                          FilledButton(
                            onPressed: _busy ? null : _confirmMfa,
                            child: const Text('Verify & enable MFA'),
                          ),
                        ],
                        if (_recoveryCodes.isNotEmpty) ...[
                          const SizedBox(height: 8),
                          const Text(
                            'Save these single-use recovery codes:',
                            style: TextStyle(fontWeight: FontWeight.bold),
                          ),
                          const SizedBox(height: 4),
                          Wrap(
                            spacing: 8,
                            runSpacing: 4,
                            children: [
                              for (final code in _recoveryCodes)
                                Chip(label: Text(code)),
                            ],
                          ),
                        ],
                      ],
                    ),
                  ),
                  if (portalReady) ...[
                    const SizedBox(height: 16),
                    FilledButton.icon(
                      icon: const Icon(Icons.arrow_forward),
                      label: const Text('Enter customer portal'),
                      onPressed: () {
                        Navigator.of(context).pushReplacement(
                          MaterialPageRoute(
                            builder: (_) => CustomerPortalHomePage(api: widget.api),
                          ),
                        );
                      },
                    ),
                  ],
                ],
              ),
            ),
    );
  }

  Widget _stepCard({
    required String title,
    required bool done,
    required Widget child,
  }) {
    return Card(
      elevation: 0,
      color: Colors.white,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: BorderSide(
          color: done ? LoomStackBrand.successFg.withValues(alpha: 0.4) : const Color(0xFFE2E8F0),
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(
                  done ? Icons.check_circle : Icons.radio_button_unchecked,
                  color: done ? LoomStackBrand.successFg : LoomStackBrand.slate,
                  size: 20,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    title,
                    style: Theme.of(context)
                        .textTheme
                        .titleMedium
                        ?.copyWith(fontWeight: FontWeight.w700),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            child,
          ],
        ),
      ),
    );
  }
}

class CustomerPortalHomePage extends StatelessWidget {
  const CustomerPortalHomePage({required this.api, super.key});

  final LoomStackApi api;

  @override
  Widget build(BuildContext context) {
    final accounts = api.workspaces;
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(
        title: const Text('Customer portal'),
        actions: [
          IconButton(
            tooltip: 'Onboarding & MFA',
            icon: const Icon(Icons.security),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => CustomerPortalOnboardingPage(api: api),
              ),
            ),
          ),
          IconButton(
            tooltip: 'Sign out',
            icon: const Icon(Icons.logout),
            onPressed: () async {
              await api.logout();
              if (!context.mounted) return;
              Navigator.of(context).pushAndRemoveUntil(
                MaterialPageRoute(builder: (_) => const LoginPage()),
                (_) => false,
              );
            },
          ),
        ],
      ),
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            for (final acct in accounts)
              Card(
                elevation: 0,
                color: Colors.white,
                child: ListTile(
                  leading: const Icon(Icons.storefront_outlined, color: LoomStackBrand.teal),
                  title: Text(acct['display_name']?.toString() ?? 'Company portal'),
                  subtitle: Text('Status: ${acct['onboarding_status'] ?? 'ACTIVE'}'),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () {
                    api.selectWorkspace(acct);
                    Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => CustomerPortalOnboardingPage(api: api),
                      ),
                    );
                  },
                ),
              ),
          ],
        ),
      ),
    );
  }
}
