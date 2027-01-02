import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'api_client.dart';
import 'auth_screens.dart';
import 'session_storage.dart';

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
      final data = await widget.api.registerCustomer(
        fullName: _name.text.trim(),
        email: _email.text.trim().toLowerCase(),
        phone: _phone.text.trim(),
        password: _password.text,
      );
      if (!mounted) return;
      _password.clear();
      final regToken = data['registration_token']?.toString() ?? '';
      if (data['account_created'] != true && regToken.isNotEmpty) {
        HapticFeedback.lightImpact();
        Navigator.of(context).pushReplacement(
          MaterialPageRoute(
            builder: (_) => CustomerDualVerificationPage(
              api: widget.api,
              registrationToken: regToken,
              initialEmail: data['email']?.toString() ?? _email.text.trim().toLowerCase(),
              initialPhone: data['phone']?.toString() ?? _phone.text.trim(),
              initialEmailChallengeId: data['email_challenge_id']?.toString(),
              initialEmailResendAfter: data['email_resend_after']?.toString(),
              initialEmailMode: data['email_provider_mode']?.toString() ?? 'SANDBOX',
              initialEmailStatus: data['email_delivery_status']?.toString() ?? 'PENDING',
              initialPhoneChallengeId: data['phone_challenge_id']?.toString(),
              initialPhoneResendAfter: data['phone_resend_after']?.toString(),
              initialPhoneMode: data['phone_provider_mode']?.toString() ?? 'SANDBOX',
              initialPhoneStatus: data['phone_delivery_status']?.toString() ?? 'PENDING',
              expiresAtIso: data['expires_at']?.toString(),
              initialNotice: data['message']?.toString(),
            ),
          ),
        );
      } else {
        Navigator.of(context).pushReplacement(
          MaterialPageRoute(
            builder: (_) => CustomerPortalOnboardingPage(
              api: widget.api,
              initialEmailChallengeId: data['verification_challenge_id']?.toString(),
              initialEmailResendAfter: data['resend_after']?.toString(),
              initialNotice: data['message']?.toString(),
            ),
          ),
        );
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

/// Mandatory pre-account dual-verification screen.
/// Neither a permanent app_user nor a session exists until BOTH the Email OTP
/// (Gmail API) AND the WhatsApp OTP (Meta Cloud API v25.0) are verified.
class CustomerDualVerificationPage extends StatefulWidget {
  const CustomerDualVerificationPage({
    required this.api,
    required this.registrationToken,
    required this.initialEmail,
    required this.initialPhone,
    this.initialEmailChallengeId,
    this.initialEmailResendAfter,
    this.initialEmailMode = 'SANDBOX',
    this.initialEmailStatus = 'PENDING',
    this.initialPhoneChallengeId,
    this.initialPhoneResendAfter,
    this.initialPhoneMode = 'SANDBOX',
    this.initialPhoneStatus = 'PENDING',
    this.expiresAtIso,
    this.initialNotice,
    super.key,
  });

  final LoomStackApi api;
  final String registrationToken;
  final String initialEmail;
  final String initialPhone;
  final String? initialEmailChallengeId;
  final String? initialEmailResendAfter;
  final String initialEmailMode;
  final String initialEmailStatus;
  final String? initialPhoneChallengeId;
  final String? initialPhoneResendAfter;
  final String initialPhoneMode;
  final String initialPhoneStatus;
  final String? expiresAtIso;
  final String? initialNotice;

  @override
  State<CustomerDualVerificationPage> createState() =>
      _CustomerDualVerificationPageState();
}

class _CustomerDualVerificationPageState
    extends State<CustomerDualVerificationPage> {
  final _emailOtp = TextEditingController();
  final _phoneOtp = TextEditingController();

  late String _email;
  late String _phone;
  String? _emailChallengeId;
  String? _phoneChallengeId;
  late String _emailMode;
  late String _emailStatus;
  late String _phoneMode;
  late String _phoneStatus;
  bool _emailVerified = false;
  bool _phoneVerified = false;
  bool _busy = false;
  String? _error;
  String? _notice;

  int _emailCooldown = 0;
  int _phoneCooldown = 0;
  Timer? _emailTimer;
  Timer? _phoneTimer;

  @override
  void initState() {
    super.initState();
    _email = widget.initialEmail;
    _phone = widget.initialPhone;
    _emailChallengeId = widget.initialEmailChallengeId;
    _phoneChallengeId = widget.initialPhoneChallengeId;
    _emailMode = widget.initialEmailMode;
    _emailStatus = widget.initialEmailStatus;
    _phoneMode = widget.initialPhoneMode;
    _phoneStatus = widget.initialPhoneStatus;
    _notice = widget.initialNotice;
    if (widget.initialEmailStatus != 'FAILED') {
      _startCooldown('EMAIL', widget.initialEmailResendAfter);
    }
    if (widget.initialPhoneStatus != 'FAILED') {
      _startCooldown('PHONE', widget.initialPhoneResendAfter);
    }
  }

  @override
  void dispose() {
    _emailTimer?.cancel();
    _phoneTimer?.cancel();
    _emailOtp.dispose();
    _phoneOtp.dispose();
    super.dispose();
  }

  void _startCooldown(String channel, String? iso) {
    if (iso == null || iso.isEmpty) return;
    final target = DateTime.tryParse(iso);
    if (target == null) return;
    final secs = target.difference(DateTime.now()).inSeconds;
    if (secs <= 0) return;
    if (channel == 'EMAIL') {
      _emailTimer?.cancel();
      setState(() => _emailCooldown = secs);
      _emailTimer = Timer.periodic(const Duration(seconds: 1), (t) {
        if (!mounted || _emailCooldown <= 1) {
          t.cancel();
          if (mounted) setState(() => _emailCooldown = 0);
        } else {
          setState(() => _emailCooldown -= 1);
        }
      });
    } else {
      _phoneTimer?.cancel();
      setState(() => _phoneCooldown = secs);
      _phoneTimer = Timer.periodic(const Duration(seconds: 1), (t) {
        if (!mounted || _phoneCooldown <= 1) {
          t.cancel();
          if (mounted) setState(() => _phoneCooldown = 0);
        } else {
          setState(() => _phoneCooldown -= 1);
        }
      });
    }
  }

  Future<void> _pasteInto(TextEditingController ctrl) async {
    final data = await Clipboard.getData('text/plain');
    final digits = (data?.text ?? '').replaceAll(RegExp(r'[^0-9]'), '');
    if (digits.isEmpty) return;
    HapticFeedback.selectionClick();
    ctrl.text = digits.length > 6 ? digits.substring(0, 6) : digits;
    ctrl.selection = TextSelection.collapsed(offset: ctrl.text.length);
  }

  Future<void> _resend(String channel) async {
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.resendPendingRegistrationOtp(
        registrationToken: widget.registrationToken,
        channel: channel,
      );
      if (!mounted) return;
      HapticFeedback.lightImpact();
      setState(() {
        if (channel == 'EMAIL') {
          _emailChallengeId = res['challenge_id']?.toString();
          _emailMode = res['provider_mode']?.toString() ?? _emailMode;
          _emailStatus = res['delivery_status']?.toString() ?? _emailStatus;
        } else {
          _phoneChallengeId = res['challenge_id']?.toString();
          _phoneMode = res['provider_mode']?.toString() ?? _phoneMode;
          _phoneStatus = res['delivery_status']?.toString() ?? _phoneStatus;
        }
        _notice = res['message']?.toString();
      });
      _startCooldown(channel, res['resend_after']?.toString());
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _verify(String channel) async {
    final challengeId = channel == 'EMAIL' ? _emailChallengeId : _phoneChallengeId;
    final code = (channel == 'EMAIL' ? _emailOtp.text : _phoneOtp.text).trim();
    if (challengeId == null || challengeId.isEmpty) {
      setState(() => _error = 'Request a verification code first.');
      return;
    }
    if (code.length != 6) {
      setState(() => _error = 'Enter the complete 6-digit verification code.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.verifyPendingRegistrationOtp(
        registrationToken: widget.registrationToken,
        channel: channel,
        challengeId: challengeId,
        code: code,
      );
      if (!mounted) return;
      HapticFeedback.mediumImpact();
      setState(() {
        _emailVerified = res['email_verified'] == true;
        _phoneVerified = res['phone_verified'] == true;
        _notice = res['message']?.toString();
        if (channel == 'EMAIL') {
          _emailOtp.clear();
          _emailTimer?.cancel();
          _emailCooldown = 0;
        } else {
          _phoneOtp.clear();
          _phoneTimer?.cancel();
          _phoneCooldown = 0;
        }
      });
      if (res['account_created'] == true) {
        Navigator.of(context).pushReplacement(
          MaterialPageRoute(
            builder: (_) => CustomerPortalOnboardingPage(
              api: widget.api,
              initialNotice: res['message']?.toString(),
            ),
          ),
        );
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _promptChangeContact(String channel) async {
    final ctrl = TextEditingController(text: channel == 'EMAIL' ? _email : _phone);
    final isEmail = channel == 'EMAIL';
    final confirmed = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(isEmail ? 'Change email address' : 'Change WhatsApp number'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Changing this contact clears its verification status and sends a new 6-digit code.',
              style: TextStyle(fontSize: 13),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: ctrl,
              keyboardType: isEmail ? TextInputType.emailAddress : TextInputType.phone,
              decoration: InputDecoration(
                labelText: isEmail ? 'New email address' : 'New WhatsApp number (+91...)',
              ),
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, ctrl.text.trim()),
            child: const Text('Update & resend'),
          ),
        ],
      ),
    );
    ctrl.dispose();
    if (confirmed == null || confirmed.isEmpty) return;
    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final res = await widget.api.changePendingRegistrationContact(
        registrationToken: widget.registrationToken,
        channel: channel,
        email: isEmail ? confirmed.toLowerCase() : null,
        phone: isEmail ? null : confirmed,
      );
      if (!mounted) return;
      setState(() {
        _email = res['email']?.toString() ?? _email;
        _phone = res['phone']?.toString() ?? _phone;
        _emailVerified = res['email_verified'] == true;
        _phoneVerified = res['phone_verified'] == true;
        if (isEmail) {
          _emailChallengeId = res['challenge_id']?.toString();
          _emailMode = res['provider_mode']?.toString() ?? _emailMode;
          _emailStatus = res['delivery_status']?.toString() ?? _emailStatus;
          _emailOtp.clear();
        } else {
          _phoneChallengeId = res['challenge_id']?.toString();
          _phoneMode = res['provider_mode']?.toString() ?? _phoneMode;
          _phoneStatus = res['delivery_status']?.toString() ?? _phoneStatus;
          _phoneOtp.clear();
        }
        _notice = res['message']?.toString();
      });
      _startCooldown(channel, res['resend_after']?.toString());
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final completed = (_emailVerified ? 1 : 0) + (_phoneVerified ? 1 : 0);
    return Scaffold(
      backgroundColor: LoomStackBrand.surface,
      appBar: AppBar(title: const Text('Verify email & WhatsApp')),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 480),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    'Step $completed of 2 complete',
                    style: Theme.of(context).textTheme.labelLarge,
                  ),
                  const SizedBox(height: 6),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(8),
                    child: LinearProgressIndicator(
                      value: completed / 2,
                      minHeight: 8,
                      color: const Color(0xFFC2410C),
                      backgroundColor: const Color(0xFFE4E4E7),
                    ),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    'Your permanent LoomStack account is created ONLY after both your email and WhatsApp number are verified. Temporary registrations expire after 24 hours.',
                    style: TextStyle(fontSize: 13, color: LoomStackBrand.slate),
                  ),
                  const SizedBox(height: 14),
                  if (_error != null) ...[
                    StatusBanner(message: _error!),
                    const SizedBox(height: 10),
                  ],
                  if (_notice != null) ...[
                    StatusBanner(message: _notice!, isError: false),
                    const SizedBox(height: 10),
                  ],
                  _buildChannelCard(
                    channel: 'EMAIL',
                    title: '1. Email verification',
                    destination: _email,
                    verified: _emailVerified,
                    mode: _emailMode,
                    status: _emailStatus,
                    cooldown: _emailCooldown,
                    controller: _emailOtp,
                    hint: '6-digit email code',
                  ),
                  const SizedBox(height: 14),
                  _buildChannelCard(
                    channel: 'PHONE',
                    title: '2. WhatsApp verification',
                    destination: _phone,
                    verified: _phoneVerified,
                    mode: _phoneMode,
                    status: _phoneStatus,
                    cooldown: _phoneCooldown,
                    controller: _phoneOtp,
                    hint: '6-digit WhatsApp code',
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildChannelCard({
    required String channel,
    required String title,
    required String destination,
    required bool verified,
    required String mode,
    required String status,
    required int cooldown,
    required TextEditingController controller,
    required String hint,
  }) {
    final isLive = mode.toUpperCase() == 'LIVE';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(
                  verified ? Icons.verified_rounded : Icons.schedule_rounded,
                  color: verified ? LoomStackBrand.teal : const Color(0xFFC2410C),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    title,
                    style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
                  ),
                ),
                if (!verified)
                  TextButton(
                    onPressed: _busy ? null : () => _promptChangeContact(channel),
                    child: const Text('Change'),
                  ),
              ],
            ),
            Text(destination, style: const TextStyle(fontSize: 13)),
            const SizedBox(height: 4),
            Text(
              verified
                  ? 'Verified'
                  : (isLive
                      ? (status == 'SENT'
                          ? 'Code sent ($mode) • Expires in 5 minutes'
                          : 'Provider status: $status ($mode)')
                      : 'Delivery mode: $mode ($status)'),
              style: TextStyle(
                fontSize: 12,
                color: verified ? LoomStackBrand.teal : LoomStackBrand.slate,
              ),
            ),
            if (!verified) ...[
              const SizedBox(height: 10),
              TextField(
                controller: controller,
                keyboardType: TextInputType.number,
                maxLength: 6,
                inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                decoration: InputDecoration(
                  labelText: hint,
                  counterText: '',
                  suffixIcon: IconButton(
                    tooltip: 'Paste code',
                    icon: const Icon(Icons.paste, size: 18),
                    onPressed: () => _pasteInto(controller),
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: (_busy || cooldown > 0) ? null : () => _resend(channel),
                      child: Text(cooldown > 0 ? 'Resend in ${cooldown}s' : 'Resend code'),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: FilledButton(
                      onPressed: _busy ? null : () => _verify(channel),
                      child: Text(_busy ? 'Checking…' : 'Verify'),
                    ),
                  ),
                ],
              ),
            ],
          ],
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
    this.initialEmailChallengeId,
    this.initialEmailResendAfter,
    this.initialNotice,
    this.storage,
    super.key,
  });

  final LoomStackApi api;
  final String? initialClaimToken;
  final String? initialEmailChallengeId;
  final String? initialEmailResendAfter;
  final String? initialNotice;
  final SessionStorage? storage;

  @override
  State<CustomerPortalOnboardingPage> createState() =>
      _CustomerPortalOnboardingPageState();
}

class _CustomerPortalOnboardingPageState
    extends State<CustomerPortalOnboardingPage> {
  static final SessionStorage _sharedOnboardingState = MemorySessionStorage();

  SessionStorage get _storage => widget.storage ?? _sharedOnboardingState;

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
  String? _emailSender;
  int _emailCooldownSec = 0;
  int _phoneCooldownSec = 0;
  Timer? _cooldownTimer;
  Timer? _phoneCooldownTimer;
  List<String> _recoveryCodes = <String>[];

  String? _error;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _notice = widget.initialNotice;
    if (widget.initialClaimToken != null) {
      _token.text = widget.initialClaimToken!;
    }
    if (widget.initialEmailChallengeId != null &&
        widget.initialEmailChallengeId!.isNotEmpty) {
      _emailChallengeId = widget.initialEmailChallengeId;
      _startCooldownFromIso(widget.initialEmailResendAfter);
      _persistChallengeState();
    }
    if (widget.api.session == null || widget.api.session!.isEmpty) {
      _loading = false;
    } else {
      _restoreChallengeState().then((_) => _loadStatus());
    }
  }

  @override
  void dispose() {
    _cooldownTimer?.cancel();
    _phoneCooldownTimer?.cancel();
    _token.dispose();
    _email.dispose();
    _phone.dispose();
    _emailOtp.dispose();
    _phoneOtp.dispose();
    _mfaCode.dispose();
    super.dispose();
  }

  Future<void> _persistChallengeState() async {
    if (_emailChallengeId != null) {
      await _storage.writeSession('email_challenge_id', _emailChallengeId!);
    }
    if (_phoneChallengeId != null) {
      await _storage.writeSession('phone_challenge_id', _phoneChallengeId!);
    }
    if (widget.initialEmailResendAfter != null) {
      await _storage.writeSession('email_resend_after', widget.initialEmailResendAfter!);
    }
  }

  Future<void> _restoreChallengeState() async {
    if (_emailChallengeId == null) {
      final savedId = await _storage.readSession('email_challenge_id');
      final savedResend = await _storage.readSession('email_resend_after');
      if (savedId != null && savedId.isNotEmpty) {
        _emailChallengeId = savedId;
        _startCooldownFromIso(savedResend);
      }
    }
    if (_phoneChallengeId == null) {
      final savedPhoneId = await _storage.readSession('phone_challenge_id');
      final savedPhoneResend = await _storage.readSession('phone_resend_after');
      if (savedPhoneId != null && savedPhoneId.isNotEmpty) {
        _phoneChallengeId = savedPhoneId;
        _startPhoneCooldownFromIso(savedPhoneResend);
      }
    }
  }

  void _startPhoneCooldownFromIso(String? iso) {
    if (iso == null || iso.isEmpty) return;
    final target = DateTime.tryParse(iso);
    if (target == null) return;
    final diff = target.difference(DateTime.now()).inSeconds;
    if (diff > 0) _startPhoneCooldown(diff);
  }

  void _startPhoneCooldown(int seconds) {
    _phoneCooldownTimer?.cancel();
    setState(() => _phoneCooldownSec = seconds);
    _phoneCooldownTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_phoneCooldownSec <= 1) {
        timer.cancel();
        setState(() => _phoneCooldownSec = 0);
      } else {
        setState(() => _phoneCooldownSec -= 1);
      }
    });
  }

  Future<void> _pasteOtpInto(TextEditingController ctrl) async {
    final data = await Clipboard.getData('text/plain');
    final digits = (data?.text ?? '').replaceAll(RegExp(r'[^0-9]'), '');
    if (digits.isEmpty) return;
    ctrl.text = digits.length > 6 ? digits.substring(0, 6) : digits;
    ctrl.selection = TextSelection.collapsed(offset: ctrl.text.length);
  }

  void _startCooldownFromIso(String? iso) {
    if (iso == null || iso.isEmpty) return;
    final target = DateTime.tryParse(iso);
    if (target == null) return;
    final diff = target.difference(DateTime.now()).inSeconds;
    if (diff > 0) {
      _startCooldown(diff);
    }
  }

  void _startCooldown(int seconds) {
    _cooldownTimer?.cancel();
    setState(() => _emailCooldownSec = seconds);
    _cooldownTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_emailCooldownSec <= 1) {
        timer.cancel();
        setState(() => _emailCooldownSec = 0);
      } else {
        setState(() => _emailCooldownSec -= 1);
      }
    });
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
        _emailSender = (providers['email'] as Map?)?['sender_email']?.toString();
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
          _startCooldownFromIso(res['resend_after']?.toString());
        } else {
          _phoneChallengeId = res['challenge_id']?.toString();
          _startPhoneCooldownFromIso(res['resend_after']?.toString());
        }
        _notice = res['message']?.toString() ??
            'Verification challenge created (${res['provider_mode']}).';
      });
      if (channel == 'EMAIL') {
        await _persistChallengeState();
        if (res['resend_after'] != null) {
          await _storage.writeSession(
            'email_resend_after',
            res['resend_after'].toString(),
          );
        }
      } else {
        await _persistChallengeState();
        if (res['resend_after'] != null) {
          await _storage.writeSession(
            'phone_resend_after',
            res['resend_after'].toString(),
          );
        }
      }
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
      if (channel == 'EMAIL') {
        await _storage.writeSession('email_challenge_id', '');
        await _storage.writeSession('email_resend_after', '');
        _cooldownTimer?.cancel();
        _emailChallengeId = null;
      } else {
        await _storage.writeSession('phone_challenge_id', '');
        await _storage.writeSession('phone_resend_after', '');
        _phoneCooldownTimer?.cancel();
        _phoneChallengeId = null;
      }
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
                              if (_emailLive && _emailSender != null)
                                Padding(
                                  padding: const EdgeInsets.only(top: 4),
                                  child: Text(
                                    'Codes sent from $_emailSender (expires in 5 min)',
                                    style: const TextStyle(color: LoomStackBrand.teal, fontSize: 12),
                                  ),
                                )
                              else if (!_emailLive)
                                const Padding(
                                  padding: EdgeInsets.only(top: 6),
                                  child: Text(
                                    'Live email delivery is not configured yet (sandbox mode).',
                                    style: TextStyle(color: LoomStackBrand.warnFg, fontSize: 12),
                                  ),
                                ),
                              const SizedBox(height: 8),
                              OutlinedButton(
                                onPressed: (_busy || _emailCooldownSec > 0)
                                    ? null
                                    : () => _requestOtp('EMAIL'),
                                child: Text(
                                  _emailCooldownSec > 0
                                      ? 'Resend code in ${_emailCooldownSec}s'
                                      : (_emailChallengeId != null
                                          ? 'Resend email code'
                                          : 'Send email code'),
                                ),
                              ),
                              if (_emailChallengeId != null) ...[
                                const SizedBox(height: 8),
                                TextField(
                                  controller: _emailOtp,
                                  keyboardType: TextInputType.number,
                                  maxLength: 6,
                                  inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                                  decoration: InputDecoration(
                                    labelText: '6-digit email code',
                                    counterText: '',
                                    suffixIcon: IconButton(
                                      tooltip: 'Paste code',
                                      icon: const Icon(Icons.paste, size: 18),
                                      onPressed: () => _pasteOtpInto(_emailOtp),
                                    ),
                                  ),
                                ),
                                const SizedBox(height: 8),
                                FilledButton(
                                  onPressed: _busy ? null : () => _confirmOtp('EMAIL'),
                                  child: Text(_busy ? 'Verifying…' : 'Confirm email'),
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
                                decoration: const InputDecoration(
                                  labelText: 'Mobile number (E.164, e.g. +919820123456)',
                                ),
                              ),
                              if (_smsLive)
                                const Padding(
                                  padding: EdgeInsets.only(top: 6),
                                  child: Text(
                                    'Codes sent via official WhatsApp Cloud API (expires in 5 min)',
                                    style: TextStyle(color: LoomStackBrand.teal, fontSize: 12),
                                  ),
                                )
                              else
                                const Padding(
                                  padding: EdgeInsets.only(top: 6),
                                  child: Text(
                                    'Live WhatsApp delivery is not configured yet (sandbox mode).',
                                    style: TextStyle(color: LoomStackBrand.warnFg, fontSize: 12),
                                  ),
                                ),
                              const SizedBox(height: 8),
                              OutlinedButton(
                                onPressed: (_busy || _phoneCooldownSec > 0)
                                    ? null
                                    : () => _requestOtp('PHONE'),
                                child: Text(
                                  _phoneCooldownSec > 0
                                      ? 'Resend code in ${_phoneCooldownSec}s'
                                      : (_phoneChallengeId != null
                                          ? 'Resend WhatsApp code'
                                          : 'Send WhatsApp code'),
                                ),
                              ),
                              if (_phoneChallengeId != null) ...[
                                const SizedBox(height: 8),
                                TextField(
                                  controller: _phoneOtp,
                                  keyboardType: TextInputType.number,
                                  maxLength: 6,
                                  inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                                  decoration: InputDecoration(
                                    labelText: '6-digit WhatsApp code',
                                    counterText: '',
                                    suffixIcon: IconButton(
                                      tooltip: 'Paste code',
                                      icon: const Icon(Icons.paste, size: 18),
                                      onPressed: () => _pasteOtpInto(_phoneOtp),
                                    ),
                                  ),
                                ),
                                const SizedBox(height: 8),
                                FilledButton(
                                  onPressed: _busy ? null : () => _confirmOtp('PHONE'),
                                  child: Text(_busy ? 'Verifying…' : 'Confirm WhatsApp code'),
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
