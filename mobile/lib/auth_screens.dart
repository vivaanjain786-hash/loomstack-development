import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'main.dart';
import 'portal_onboarding_screens.dart';

class LoomStackBrand {
  const LoomStackBrand._();
  static const Color navy = Color(0xFF1B365D);
  static const Color teal = Color(0xFF0E7C7B);
  static const Color slate = Color(0xFF475569);
  static const Color surface = Color(0xFFF4F6FA);
  static const Color errorBg = Color(0xFFFEE2E2);
  static const Color errorFg = Color(0xFF991B1B);
  static const Color successBg = Color(0xFFDCFCE7);
  static const Color successFg = Color(0xFF166534);
  static const Color warnBg = Color(0xFFFEF3C7);
  static const Color warnFg = Color(0xFF92400E);
}

class StatusBanner extends StatelessWidget {
  const StatusBanner({
    required this.message,
    this.isError = true,
    this.onRetry,
    super.key,
  });

  final String message;
  final bool isError;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    final bg = isError ? LoomStackBrand.errorBg : LoomStackBrand.successBg;
    final fg = isError ? LoomStackBrand.errorFg : LoomStackBrand.successFg;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: fg.withValues(alpha: 0.25)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            isError ? Icons.error_outline : Icons.check_circle_outline,
            color: fg,
            size: 20,
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              message,
              style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: fg),
            ),
          ),
          if (onRetry != null)
            TextButton(
              onPressed: onRetry,
              child: Text('Retry', style: TextStyle(color: fg)),
            ),
        ],
      ),
    );
  }
}

class LoginPage extends StatefulWidget {
  const LoginPage({
    this.initialNotice,
    this.apiOverride,
    super.key,
  });

  final String? initialNotice;
  final LoomStackApi? apiOverride;

  @override
  State<LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<LoginPage> {
  final _formKey = GlobalKey<FormState>();
  final _email = TextEditingController();
  final _password = TextEditingController();
  late final LoomStackApi _api;
  late final bool _ownsApi;

  bool _isCustomer = false;
  bool _obscurePassword = true;
  bool _loading = false;
  bool? _serverOnline;
  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _notice = widget.initialNotice;
    if (widget.apiOverride != null) {
      _api = widget.apiOverride!;
      _ownsApi = false;
    } else {
      _ownsApi = true;
      _api = LoomStackApi(
        baseUrl: ApiConfig.resolveBaseUrl(),
      );
    }
    _probeServer();
  }

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    if (_ownsApi) _api.dispose();
    super.dispose();
  }

  Future<void> _probeServer() async {
    final online = await _api.checkHealth();
    if (mounted) setState(() => _serverOnline = online);
  }

  Future<void> _submit() async {
    FocusScope.of(context).unfocus();
    if (!(_formKey.currentState?.validate() ?? false)) return;

    setState(() {
      _loading = true;
      _error = null;
      _notice = null;
    });
    try {
      final data = await _api.login(
        email: _email.text.trim().toLowerCase(),
        password: _password.text,
        principalType: _isCustomer ? 'customer' : 'internal',
      );
      if (!mounted) return;
      _password.clear();

      if (data['must_change_password'] == true) {
        await Navigator.of(context).push(
          MaterialPageRoute(
            builder: (_) => ChangePasswordPage(
              api: _api,
              forced: true,
              nextBuilder: (_) => _postAuthScreen(data),
            ),
          ),
        );
        return;
      }

      Navigator.of(context).pushReplacement(
        MaterialPageRoute(builder: (_) => _postAuthScreen(data)),
      );
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.message;
          if (e.isNetworkError) _serverOnline = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() => _error = 'Unable to sign in right now. Please try again.');
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Widget _postAuthScreen(Map<String, dynamic> data) {
    if (_isCustomer) {
      final needsOnboarding = data['onboarding_required'] == true || _api.workspaces.isEmpty;
      if (needsOnboarding) {
        return CustomerPortalOnboardingPage(api: _api);
      }
      return CustomerPortalHomePage(api: _api);
    }
    if (_api.workspaces.length == 1) {
      _api.selectWorkspace(_api.workspaces.first);
      return DashboardPage(api: _api);
    }
    return WorkspaceSelectorPage(api: _api);
  }

  @override
  Widget build(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(
                    padding: const EdgeInsets.all(20),
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        colors: [LoomStackBrand.navy, LoomStackBrand.teal],
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                      ),
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Container(
                              padding: const EdgeInsets.all(10),
                              decoration: BoxDecoration(
                                color: Colors.white.withValues(alpha: 0.16),
                                borderRadius: BorderRadius.circular(12),
                              ),
                              child: const Icon(
                                Icons.layers_outlined,
                                color: Colors.white,
                                size: 26,
                              ),
                            ),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Text(
                                'LoomStack ERP',
                                style: textTheme.headlineSmall?.copyWith(
                                  color: Colors.white,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ),
                            _ServerDot(online: _serverOnline, onTap: _probeServer),
                          ],
                        ),
                        const SizedBox(height: 10),
                        Text(
                          'Textile operations, inventory & accounting',
                          style: textTheme.bodyMedium?.copyWith(
                            color: Colors.white.withValues(alpha: 0.9),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 18),
                  Card(
                    elevation: 0,
                    color: Colors.white,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(18),
                      side: const BorderSide(color: Color(0xFFE2E8F0)),
                    ),
                    child: Padding(
                      padding: const EdgeInsets.all(20),
                      child: Form(
                        key: _formKey,
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            SegmentedButton<bool>(
                              segments: const [
                                ButtonSegment<bool>(
                                  value: false,
                                  icon: Icon(Icons.badge_outlined, size: 18),
                                  label: Text('Staff'),
                                ),
                                ButtonSegment<bool>(
                                  value: true,
                                  icon: Icon(Icons.storefront_outlined, size: 18),
                                  label: Text('Customer'),
                                ),
                              ],
                              selected: {_isCustomer},
                              onSelectionChanged: _loading
                                  ? null
                                  : (selection) {
                                      setState(() {
                                        _isCustomer = selection.first;
                                        _error = null;
                                      });
                                    },
                            ),
                            const SizedBox(height: 18),
                            Text(
                              _isCustomer ? 'Customer sign in' : 'Staff sign in',
                              style: textTheme.titleLarge?.copyWith(
                                fontWeight: FontWeight.w700,
                                color: LoomStackBrand.navy,
                              ),
                            ),
                            const SizedBox(height: 14),
                            if (_notice != null) ...[
                              StatusBanner(message: _notice!, isError: false),
                              const SizedBox(height: 12),
                            ],
                            if (_error != null) ...[
                              StatusBanner(
                                message: _error!,
                                onRetry: _loading ? null : _submit,
                              ),
                              const SizedBox(height: 12),
                            ],
                            if (_serverOnline == false) ...[
                              Container(
                                padding: const EdgeInsets.all(10),
                                margin: const EdgeInsets.only(bottom: 12),
                                decoration: BoxDecoration(
                                  color: LoomStackBrand.warnBg,
                                  borderRadius: BorderRadius.circular(10),
                                ),
                                child: Row(
                                  children: [
                                    const Icon(
                                      Icons.wifi_off,
                                      size: 18,
                                      color: LoomStackBrand.warnFg,
                                    ),
                                    const SizedBox(width: 8),
                                    Expanded(
                                      child: Text(
                                        'Server unreachable. Check Wi-Fi or hotspot.',
                                        style: textTheme.bodySmall?.copyWith(
                                          color: LoomStackBrand.warnFg,
                                        ),
                                      ),
                                    ),
                                    TextButton(
                                      onPressed: _probeServer,
                                      child: const Text('Check'),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                            TextFormField(
                              controller: _email,
                              enabled: !_loading,
                              keyboardType: TextInputType.emailAddress,
                              textInputAction: TextInputAction.next,
                              autofillHints: const [AutofillHints.email],
                              decoration: const InputDecoration(
                                labelText: 'Email',
                                prefixIcon: Icon(Icons.email_outlined),
                              ),
                              validator: (value) {
                                final v = (value ?? '').trim();
                                if (v.isEmpty || !v.contains('@')) {
                                  return 'Enter a valid email address';
                                }
                                return null;
                              },
                            ),
                            const SizedBox(height: 12),
                            TextFormField(
                              controller: _password,
                              enabled: !_loading,
                              obscureText: _obscurePassword,
                              textInputAction: TextInputAction.done,
                              autofillHints: const [AutofillHints.password],
                              onFieldSubmitted: (_) => _loading ? null : _submit(),
                              decoration: InputDecoration(
                                labelText: 'Password',
                                prefixIcon: const Icon(Icons.lock_outline),
                                suffixIcon: IconButton(
                                  tooltip: _obscurePassword ? 'Show password' : 'Hide password',
                                  icon: Icon(
                                    _obscurePassword
                                        ? Icons.visibility_outlined
                                        : Icons.visibility_off_outlined,
                                  ),
                                  onPressed: () =>
                                      setState(() => _obscurePassword = !_obscurePassword),
                                ),
                              ),
                              validator: (value) {
                                if ((value ?? '').isEmpty) {
                                  return 'Enter your password';
                                }
                                return null;
                              },
                            ),
                            const SizedBox(height: 18),
                            FilledButton(
                              onPressed: _loading ? null : _submit,
                              style: FilledButton.styleFrom(
                                backgroundColor: LoomStackBrand.navy,
                                padding: const EdgeInsets.symmetric(vertical: 14),
                              ),
                              child: _loading
                                  ? const SizedBox(
                                      height: 20,
                                      width: 20,
                                      child: CircularProgressIndicator(
                                        strokeWidth: 2,
                                        color: Colors.white,
                                      ),
                                    )
                                  : const Text('Sign in'),
                            ),
                            const SizedBox(height: 10),
                            Wrap(
                              alignment: WrapAlignment.spaceBetween,
                              spacing: 8,
                              children: [
                                TextButton(
                                  onPressed: _loading
                                      ? null
                                      : () => Navigator.of(context).push(
                                            MaterialPageRoute(
                                              builder: (_) => ForgotPasswordPage(api: _api),
                                            ),
                                          ),
                                  child: const Text('Forgot password?'),
                                ),
                                if (!_isCustomer)
                                  TextButton(
                                    onPressed: _loading
                                        ? null
                                        : () => Navigator.of(context).push(
                                              MaterialPageRoute(
                                                builder: (_) =>
                                                    StaffActivationPage(api: _api),
                                              ),
                                            ),
                                    child: const Text('Activate account'),
                                  )
                                else
                                  TextButton(
                                    onPressed: _loading
                                        ? null
                                        : () => Navigator.of(context).push(
                                              MaterialPageRoute(
                                                builder: (_) =>
                                                    CustomerRegisterPage(api: _api),
                                              ),
                                            ),
                                    child: const Text('Create customer account'),
                                  ),
                              ],
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ServerDot extends StatelessWidget {
  const _ServerDot({required this.online, required this.onTap});

  final bool? online;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final color = online == null
        ? Colors.amber
        : online!
            ? const Color(0xFF4ADE80)
            : const Color(0xFFF87171);
    final label = online == null
        ? 'Checking server'
        : online!
            ? 'Server online'
            : 'Server offline';
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(16),
      child: Tooltip(
        message: '$label — tap to recheck',
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
          decoration: BoxDecoration(
            color: Colors.black.withValues(alpha: 0.2),
            borderRadius: BorderRadius.circular(16),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(color: color, shape: BoxShape.circle),
              ),
              const SizedBox(width: 5),
              Text(
                online == true ? 'Online' : online == false ? 'Offline' : '...',
                style: const TextStyle(color: Colors.white, fontSize: 12),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class WorkspaceSelectorPage extends StatelessWidget {
  const WorkspaceSelectorPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  Widget build(BuildContext context) {
    final name = api.currentUser?['full_name']?.toString() ??
        api.currentUser?['email']?.toString() ??
        'Staff member';
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(
        title: const Text('Choose workspace'),
        actions: [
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
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 520),
            child: ListView(
              padding: const EdgeInsets.all(20),
              children: [
                Text(
                  'Welcome, $name',
                  style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                        fontWeight: FontWeight.w700,
                        color: LoomStackBrand.navy,
                      ),
                ),
                const SizedBox(height: 6),
                Text(
                  'Select a company workspace to continue.',
                  style: Theme.of(context)
                      .textTheme
                      .bodyMedium
                      ?.copyWith(color: LoomStackBrand.slate),
                ),
                const SizedBox(height: 18),
                for (final ws in api.workspaces)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 12),
                    child: Card(
                      elevation: 0,
                      color: Colors.white,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(16),
                        side: const BorderSide(color: Color(0xFFE2E8F0)),
                      ),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(16),
                        onTap: () {
                          api.selectWorkspace(ws);
                          Navigator.of(context).pushReplacement(
                            MaterialPageRoute(builder: (_) => DashboardPage(api: api)),
                          );
                        },
                        child: Padding(
                          padding: const EdgeInsets.all(18),
                          child: Row(
                            children: [
                              CircleAvatar(
                                radius: 24,
                                backgroundColor:
                                    LoomStackBrand.navy.withValues(alpha: 0.1),
                                child: Text(
                                  (ws['company_code']?.toString() ?? 'C')
                                      .substring(0, 1)
                                      .toUpperCase(),
                                  style: const TextStyle(
                                    color: LoomStackBrand.navy,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      ws['display_name']?.toString() ??
                                          ws['company_code']?.toString() ??
                                          'Workspace',
                                      style: Theme.of(context)
                                          .textTheme
                                          .titleMedium
                                          ?.copyWith(fontWeight: FontWeight.w700),
                                    ),
                                    const SizedBox(height: 4),
                                    Wrap(
                                      spacing: 6,
                                      runSpacing: 4,
                                      children: [
                                        if (ws['company_code'] != null)
                                          Chip(
                                            label: Text(ws['company_code'].toString()),
                                            visualDensity: VisualDensity.compact,
                                          ),
                                        for (final role
                                            in (ws['role_codes'] as List? ?? []))
                                          Chip(
                                            label: Text(role.toString()),
                                            visualDensity: VisualDensity.compact,
                                            backgroundColor: LoomStackBrand.teal
                                                .withValues(alpha: 0.12),
                                          ),
                                      ],
                                    ),
                                  ],
                                ),
                              ),
                              const Icon(Icons.chevron_right),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class StaffActivationPage extends StatefulWidget {
  const StaffActivationPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<StaffActivationPage> createState() => _StaffActivationPageState();
}

class _StaffActivationPageState extends State<StaffActivationPage> {
  final _formKey = GlobalKey<FormState>();
  final _token = TextEditingController();
  final _password = TextEditingController();
  final _confirm = TextEditingController();
  bool _obscure = true;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _token.dispose();
    _password.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _activate() async {
    if (!(_formKey.currentState?.validate() ?? false)) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.activateAccount(
        token: _token.text.trim(),
        password: _password.text,
      );
      if (!mounted) return;
      Navigator.of(context).pushAndRemoveUntil(
        MaterialPageRoute(
          builder: (_) => const LoginPage(
            initialNotice: 'Account activated. Sign in with your new password.',
          ),
        ),
        (_) => false,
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
      appBar: AppBar(title: const Text('Activate staff account')),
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
                      'Enter the one-time activation code provided by your administrator and set a strong password.',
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
                      controller: _token,
                      decoration: const InputDecoration(
                        labelText: 'Activation code',
                        prefixIcon: Icon(Icons.key_outlined),
                      ),
                      validator: (v) => (v ?? '').trim().length < 20
                          ? 'Enter the full activation code'
                          : null,
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _password,
                      obscureText: _obscure,
                      decoration: InputDecoration(
                        labelText: 'New password (10+ chars)',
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
                    const SizedBox(height: 12),
                    TextFormField(
                      controller: _confirm,
                      obscureText: _obscure,
                      decoration: const InputDecoration(
                        labelText: 'Confirm password',
                        prefixIcon: Icon(Icons.lock_reset_outlined),
                      ),
                      validator: (v) => v != _password.text ? 'Passwords do not match' : null,
                    ),
                    const SizedBox(height: 18),
                    FilledButton(
                      onPressed: _busy ? null : _activate,
                      child: Text(_busy ? 'Activating…' : 'Activate account'),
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

class ForgotPasswordPage extends StatefulWidget {
  const ForgotPasswordPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<ForgotPasswordPage> createState() => _ForgotPasswordPageState();
}

class _ForgotPasswordPageState extends State<ForgotPasswordPage> {
  final _email = TextEditingController();
  final _otp = TextEditingController();
  final _token = TextEditingController();
  final _password = TextEditingController();
  bool _hasCode = false;
  bool _useAdminToken = false;
  bool _busy = false;
  bool _obscure = true;
  int _cooldownSec = 0;
  Timer? _cooldownTimer;
  String? _error;
  String? _notice;

  @override
  void dispose() {
    _cooldownTimer?.cancel();
    _email.dispose();
    _otp.dispose();
    _token.dispose();
    _password.dispose();
    super.dispose();
  }

  void _startCooldown(int seconds) {
    _cooldownTimer?.cancel();
    setState(() => _cooldownSec = seconds);
    _cooldownTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_cooldownSec <= 1) {
        timer.cancel();
        setState(() => _cooldownSec = 0);
      } else {
        setState(() => _cooldownSec -= 1);
      }
    });
  }

  Future<void> _requestReset() async {
    final email = _email.text.trim().toLowerCase();
    if (email.isEmpty || !email.contains('@')) {
      setState(() => _error = 'Enter a valid email address.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.forgotPassword(email);
      if (!mounted) return;
      final emailConfigured = res['email_configured'] == true;
      final cooldown = (res['resend_cooldown_seconds'] as num?)?.toInt() ?? 60;
      if (emailConfigured) _startCooldown(cooldown);
      setState(() {
        _notice = emailConfigured
            ? res['message']?.toString() ?? 'A 6-digit reset code has been sent.'
            : 'Email sending is not configured yet. Ask your business owner for a one-time reset code.';
        _hasCode = true;
        _useAdminToken = !emailConfigured;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _completeReset() async {
    if (_password.text.length < 10) {
      setState(() => _error = 'Use at least 10 characters with mixed types.');
      return;
    }
    if (_useAdminToken && _token.text.trim().length < 20) {
      setState(() => _error = 'Enter the full admin-issued reset code.');
      return;
    }
    if (!_useAdminToken && _otp.text.trim().length != 6) {
      setState(() => _error = 'Enter the 6-digit code sent to your email.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.resetPassword(
        token: _useAdminToken ? _token.text.trim() : null,
        email: _useAdminToken ? null : _email.text.trim().toLowerCase(),
        otp: _useAdminToken ? null : _otp.text.trim(),
        password: _password.text,
      );
      if (!mounted) return;
      Navigator.of(context).pushAndRemoveUntil(
        MaterialPageRoute(
          builder: (_) => const LoginPage(
            initialNotice: 'Password reset. All old sessions were signed out.',
          ),
        ),
        (_) => false,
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
      appBar: AppBar(title: const Text('Reset password')),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (_notice != null) ...[
                    StatusBanner(message: _notice!, isError: false),
                    const SizedBox(height: 12),
                  ],
                  if (_error != null) ...[
                    StatusBanner(message: _error!),
                    const SizedBox(height: 12),
                  ],
                  if (!_hasCode) ...[
                    TextField(
                      controller: _email,
                      keyboardType: TextInputType.emailAddress,
                      decoration: const InputDecoration(
                        labelText: 'Account email',
                        prefixIcon: Icon(Icons.email_outlined),
                      ),
                    ),
                    const SizedBox(height: 14),
                    FilledButton(
                      onPressed: _busy ? null : _requestReset,
                      child: Text(_busy ? 'Sending…' : 'Send 6-digit reset code'),
                    ),
                    TextButton(
                      onPressed: () => setState(() {
                        _hasCode = true;
                        _useAdminToken = true;
                      }),
                      child: const Text('I have an admin-issued reset code'),
                    ),
                  ] else ...[
                    if (!_useAdminToken) ...[
                      TextField(
                        controller: _email,
                        keyboardType: TextInputType.emailAddress,
                        decoration: const InputDecoration(
                          labelText: 'Account email',
                          prefixIcon: Icon(Icons.email_outlined),
                        ),
                      ),
                      const SizedBox(height: 12),
                      TextField(
                        controller: _otp,
                        keyboardType: TextInputType.number,
                        maxLength: 6,
                        inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                        decoration: const InputDecoration(
                          labelText: '6-digit email reset code',
                          prefixIcon: Icon(Icons.pin_outlined),
                          counterText: '',
                        ),
                      ),
                      Align(
                        alignment: Alignment.centerRight,
                        child: TextButton(
                          onPressed: (_busy || _cooldownSec > 0) ? null : _requestReset,
                          child: Text(
                            _cooldownSec > 0 ? 'Resend in ${_cooldownSec}s' : 'Resend code',
                          ),
                        ),
                      ),
                    ] else
                      TextField(
                        controller: _token,
                        decoration: const InputDecoration(
                          labelText: 'Admin reset code',
                          prefixIcon: Icon(Icons.key_outlined),
                        ),
                      ),
                    const SizedBox(height: 8),
                    TextField(
                      controller: _password,
                      obscureText: _obscure,
                      decoration: InputDecoration(
                        labelText: 'New password (10+ chars)',
                        prefixIcon: const Icon(Icons.lock_outline),
                        suffixIcon: IconButton(
                          icon: Icon(_obscure ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                          onPressed: () => setState(() => _obscure = !_obscure),
                        ),
                      ),
                    ),
                    const SizedBox(height: 16),
                    FilledButton(
                      onPressed: _busy ? null : _completeReset,
                      child: Text(_busy ? 'Updating…' : 'Set new password'),
                    ),
                    TextButton(
                      onPressed: () => setState(() => _useAdminToken = !_useAdminToken),
                      child: Text(
                        _useAdminToken
                            ? 'Use 6-digit email code instead'
                            : 'Use admin-issued reset code instead',
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class ChangePasswordPage extends StatefulWidget {
  const ChangePasswordPage({
    required this.api,
    this.forced = false,
    this.nextBuilder,
    super.key,
  });

  final LoomStackApi api;
  final bool forced;
  final WidgetBuilder? nextBuilder;

  @override
  State<ChangePasswordPage> createState() => _ChangePasswordPageState();
}

class _ChangePasswordPageState extends State<ChangePasswordPage> {
  final _current = TextEditingController();
  final _next = TextEditingController();
  final _confirm = TextEditingController();
  bool _obscure = true;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _current.dispose();
    _next.dispose();
    _confirm.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_next.text != _confirm.text) {
      setState(() => _error = 'New passwords do not match.');
      return;
    }
    if (_next.text.length < 10) {
      setState(() => _error = 'Use at least 10 characters with mixed types.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.api.changePassword(
        currentPassword: _current.text,
        newPassword: _next.text,
      );
      if (!mounted) return;
      if (widget.nextBuilder != null) {
        Navigator.of(context).pushReplacement(
          MaterialPageRoute(builder: widget.nextBuilder!),
        );
      } else {
        Navigator.of(context).pop(true);
      }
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
      appBar: AppBar(
        title: Text(widget.forced ? 'Update required password' : 'Change password'),
        automaticallyImplyLeading: !widget.forced,
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 460),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  if (widget.forced)
                    const Padding(
                      padding: EdgeInsets.only(bottom: 12),
                      child: StatusBanner(
                        message: 'You must set a new password before continuing.',
                        isError: false,
                      ),
                    ),
                  if (_error != null) ...[
                    StatusBanner(message: _error!),
                    const SizedBox(height: 12),
                  ],
                  TextField(
                    controller: _current,
                    obscureText: _obscure,
                    decoration: const InputDecoration(labelText: 'Current password'),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _next,
                    obscureText: _obscure,
                    decoration: InputDecoration(
                      labelText: 'New password (10+ chars)',
                      suffixIcon: IconButton(
                        icon: Icon(_obscure ? Icons.visibility_outlined : Icons.visibility_off_outlined),
                        onPressed: () => setState(() => _obscure = !_obscure),
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _confirm,
                    obscureText: _obscure,
                    decoration: const InputDecoration(labelText: 'Confirm new password'),
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: _busy ? null : _save,
                    child: Text(_busy ? 'Saving…' : 'Save password'),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
