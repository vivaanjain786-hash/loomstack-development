import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'dynamic_color_engine.dart';
import 'loom_tokens.dart';

/// Subtle tactile feedback helper for premium interactions.
class LoomHaptics {
  const LoomHaptics._();

  static void tap() => HapticFeedback.lightImpact();
  static void select() => HapticFeedback.selectionClick();
  static void confirm() => HapticFeedback.mediumImpact();
}

/// Editorial woven-thread animated splash screen (respects reduced-motion).
class WovenSplashScreen extends StatefulWidget {
  const WovenSplashScreen({required this.next, super.key});

  final Widget next;

  @override
  State<WovenSplashScreen> createState() => _WovenSplashScreenState();
}

class _WovenSplashScreenState extends State<WovenSplashScreen>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;
  bool _navigated = false;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1100),
    );
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (LoomMotion.reduced(context)) {
        _ctrl.value = 1.0;
        _goNext();
      } else {
        _ctrl.forward().whenComplete(() {
          if (mounted) _goNext();
        });
      }
    });
  }

  void _goNext() {
    if (_navigated || !mounted) return;
    _navigated = true;
    Navigator.of(context).pushReplacement(
      PageRouteBuilder<void>(
        transitionDuration: LoomMotion.duration(context, LoomMotion.medium),
        pageBuilder: (_, __, ___) => widget.next,
        transitionsBuilder: (_, anim, __, child) =>
            FadeTransition(opacity: anim, child: child),
      ),
    );
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: LoomTokens.ink,
      body: Center(
        child: AnimatedBuilder(
          animation: _ctrl,
          builder: (context, _) {
            final t = Curves.easeOutCubic.transform(_ctrl.value);
            return Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                SizedBox(
                  width: 92,
                  height: 92,
                  child: CustomPaint(painter: _WovenMarkPainter(progress: t)),
                ),
                const SizedBox(height: 22),
                Opacity(
                  opacity: ((t - 0.25) / 0.75).clamp(0.0, 1.0),
                  child: Text(
                    'LOOMSTACK',
                    style: Theme.of(context).textTheme.titleLarge?.copyWith(
                          color: Colors.white,
                          fontFamily: 'Georgia',
                          letterSpacing: 6.0,
                          fontWeight: FontWeight.w500,
                        ),
                  ),
                ),
                const SizedBox(height: 6),
                Opacity(
                  opacity: ((t - 0.45) / 0.55).clamp(0.0, 1.0),
                  child: const Text(
                    'TEXTILE COMMERCE & ERP',
                    style: TextStyle(
                      color: Color(0xFFA1A1AA),
                      fontSize: 11,
                      letterSpacing: 2.6,
                    ),
                  ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _WovenMarkPainter extends CustomPainter {
  _WovenMarkPainter({required this.progress});
  final double progress;

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width;
    final h = size.height;
    final warp = Paint()
      ..color = Colors.white.withValues(alpha: 0.92)
      ..strokeWidth = 3.2
      ..strokeCap = StrokeCap.round;
    final weft = Paint()
      ..color = LoomTokens.accent.withValues(alpha: 0.95)
      ..strokeWidth = 3.2
      ..strokeCap = StrokeCap.round;

    const lines = 4;
    for (var i = 0; i < lines; i++) {
      final frac = (i + 1) / (lines + 1);
      final x = w * frac;
      final endY = h * (0.16 + 0.68 * progress);
      canvas.drawLine(Offset(x, h * 0.16), Offset(x, endY), warp);
    }
    for (var i = 0; i < lines; i++) {
      final frac = (i + 1) / (lines + 1);
      final y = h * frac;
      final p = ((progress - 0.12 - i * 0.06) / 0.6).clamp(0.0, 1.0);
      final endX = w * (0.16 + 0.68 * p);
      canvas.drawLine(Offset(w * 0.16, y), Offset(endX, y), weft);
    }
  }

  @override
  bool shouldRepaint(_WovenMarkPainter oldDelegate) => oldDelegate.progress != progress;
}

/// Luxury woven-texture placeholder used honestly whenever real photography
/// is not yet configured in object storage.
class EditorialFabricPlaceholder extends StatelessWidget {
  const EditorialFabricPlaceholder({
    required this.title,
    this.subtitle,
    this.palette = FabricPalette.fallback,
    this.height = 180,
    this.borderRadius,
    super.key,
  });

  final String title;
  final String? subtitle;
  final FabricPalette palette;
  final double height;
  final BorderRadius? borderRadius;

  @override
  Widget build(BuildContext context) {
    final br = borderRadius ?? BorderRadius.circular(LoomTokens.rLg);
    return ClipRRect(
      borderRadius: br,
      child: AnimatedContainer(
        duration: LoomMotion.duration(context, LoomMotion.medium),
        height: height,
        width: double.infinity,
        color: palette.heroTint,
        child: Stack(
          fit: StackFit.expand,
          children: [
            CustomPaint(painter: _WeavePatternPainter(accent: palette.accent)),
            Positioned(
              left: 14,
              right: 14,
              bottom: 14,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (subtitle != null && subtitle!.isNotEmpty)
                    Text(
                      subtitle!.toUpperCase(),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 10,
                        letterSpacing: 1.8,
                        fontWeight: FontWeight.w700,
                        color: palette.accent,
                      ),
                    ),
                  const SizedBox(height: 2),
                  Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: LoomTokens.editorial(
                      context,
                      size: 18,
                      color: LoomTokens.ink,
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _WeavePatternPainter extends CustomPainter {
  _WeavePatternPainter({required this.accent});
  final Color accent;

  @override
  void paint(Canvas canvas, Size size) {
    final fine = Paint()
      ..color = accent.withValues(alpha: 0.08)
      ..strokeWidth = 1;
    final step = 10.0;
    for (var x = 0.0; x < size.width; x += step) {
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), fine);
    }
    for (var y = 0.0; y < size.height; y += step) {
      canvas.drawLine(Offset(0, y), Offset(size.width, y), fine);
    }
    final diagonal = Paint()
      ..color = accent.withValues(alpha: 0.14)
      ..strokeWidth = 1.2;
    for (var d = -size.height; d < size.width; d += 26) {
      canvas.drawLine(Offset(d, 0), Offset(d + size.height * 0.55, size.height), diagonal);
    }
    // Subtle corner circle suggesting a woven swatch stamp
    final stamp = Paint()
      ..color = accent.withValues(alpha: 0.10)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.4;
    canvas.drawCircle(
      Offset(size.width - 28, 28),
      math.min(18, size.shortestSide * 0.14),
      stamp,
    );
  }

  @override
  bool shouldRepaint(_WeavePatternPainter oldDelegate) => oldDelegate.accent != accent;
}

class LoomSectionHeader extends StatelessWidget {
  const LoomSectionHeader({
    required this.title,
    this.eyebrow,
    this.actionLabel,
    this.onAction,
    super.key,
  });

  final String title;
  final String? eyebrow;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (eyebrow != null) ...[
                Text(
                  eyebrow!.toUpperCase(),
                  style: const TextStyle(
                    fontSize: 10,
                    letterSpacing: 1.8,
                    fontWeight: FontWeight.w700,
                    color: LoomTokens.textSecondary,
                  ),
                ),
                const SizedBox(height: 3),
              ],
              Text(
                title,
                style: LoomTokens.editorial(context, size: 22),
              ),
            ],
          ),
        ),
        if (actionLabel != null && onAction != null)
          TextButton(
            onPressed: () {
              LoomHaptics.tap();
              onAction!();
            },
            style: TextButton.styleFrom(foregroundColor: LoomTokens.accent),
            child: Text(actionLabel!),
          ),
      ],
    );
  }
}

/// Fixed semantic pill — intentionally ignores dynamic fabric colours.
class LoomStatusPill extends StatelessWidget {
  const LoomStatusPill({
    required this.label,
    this.tone = LoomStatusTone.neutral,
    super.key,
  });

  final String label;
  final LoomStatusTone tone;

  @override
  Widget build(BuildContext context) {
    final (bg, fg) = switch (tone) {
      LoomStatusTone.success => (LoomTokens.successBg, LoomTokens.successFg),
      LoomStatusTone.warning => (LoomTokens.warnBg, LoomTokens.warnFg),
      LoomStatusTone.error => (LoomTokens.errorBg, LoomTokens.errorFg),
      LoomStatusTone.neutral => (LoomTokens.infoBg, LoomTokens.infoFg),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: TextStyle(color: fg, fontSize: 11, fontWeight: FontWeight.w700),
      ),
    );
  }
}

enum LoomStatusTone { neutral, success, warning, error }

class LoomMetricTile extends StatelessWidget {
  const LoomMetricTile({
    required this.label,
    required this.value,
    this.width,
    this.caption,
    super.key,
  });

  final String label;
  final String value;
  final double? width;
  final String? caption;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: width,
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: LoomTokens.surface,
        borderRadius: BorderRadius.circular(LoomTokens.rLg),
        border: Border.all(color: LoomTokens.border),
        boxShadow: LoomTokens.cardShadow,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label.toUpperCase(),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(
              fontSize: 10,
              letterSpacing: 1.2,
              fontWeight: FontWeight.w700,
              color: LoomTokens.textSecondary,
            ),
          ),
          const SizedBox(height: 8),
          FittedBox(
            fit: BoxFit.scaleDown,
            alignment: Alignment.centerLeft,
            child: Text(
              value,
              style: LoomTokens.tabular(
                Theme.of(context).textTheme.headlineSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                      color: LoomTokens.textPrimary,
                    ),
              ),
            ),
          ),
          if (caption != null) ...[
            const SizedBox(height: 4),
            Text(
              caption!,
              style: const TextStyle(fontSize: 11, color: LoomTokens.textSecondary),
            ),
          ],
        ],
      ),
    );
  }
}

class LoomSkeletonBlock extends StatefulWidget {
  const LoomSkeletonBlock({
    this.height = 18,
    this.width,
    this.radius = LoomTokens.rMd,
    this.highlight,
    super.key,
  });

  final double height;
  final double? width;
  final double radius;
  final Color? highlight;

  @override
  State<LoomSkeletonBlock> createState() => _LoomSkeletonBlockState();
}

class _LoomSkeletonBlockState extends State<LoomSkeletonBlock>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    )..repeat(reverse: true);
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final base = widget.highlight ?? FabricThemeScope.of(context).skeletonHighlight;
    if (LoomMotion.reduced(context)) {
      return Container(
        height: widget.height,
        width: widget.width,
        decoration: BoxDecoration(
          color: base,
          borderRadius: BorderRadius.circular(widget.radius),
        ),
      );
    }
    return FadeTransition(
      opacity: Tween<double>(begin: 0.45, end: 0.95).animate(_ctrl),
      child: Container(
        height: widget.height,
        width: widget.width,
        decoration: BoxDecoration(
          color: base,
          borderRadius: BorderRadius.circular(widget.radius),
        ),
      ),
    );
  }
}

class LoomFadeIn extends StatefulWidget {
  const LoomFadeIn({
    required this.child,
    this.delay = Duration.zero,
    super.key,
  });

  final Widget child;
  final Duration delay;

  @override
  State<LoomFadeIn> createState() => _LoomFadeInState();
}

class _LoomFadeInState extends State<LoomFadeIn>
    with SingleTickerProviderStateMixin {
  late final AnimationController _ctrl;

  @override
  void initState() {
    super.initState();
    _ctrl = AnimationController(vsync: this, duration: LoomMotion.medium);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      if (LoomMotion.reduced(context)) {
        _ctrl.value = 1.0;
      } else if (widget.delay == Duration.zero) {
        _ctrl.forward();
      } else {
        Future<void>.delayed(widget.delay, () {
          if (mounted) _ctrl.forward();
        });
      }
    });
  }

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final curved = CurvedAnimation(parent: _ctrl, curve: LoomMotion.ease);
    return FadeTransition(
      opacity: curved,
      child: SlideTransition(
        position: Tween<Offset>(
          begin: const Offset(0, 0.04),
          end: Offset.zero,
        ).animate(curved),
        child: widget.child,
      ),
    );
  }
}

/// Visual order / dispatch / onboarding tracking timeline.
class LoomOrderTimeline extends StatelessWidget {
  const LoomOrderTimeline({required this.steps, super.key});

  final List<({String label, String? subtitle, bool done, bool active})> steps;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        for (var i = 0; i < steps.length; i++)
          IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                SizedBox(
                  width: 24,
                  child: Column(
                    children: [
                      Container(
                        width: 12,
                        height: 12,
                        margin: const EdgeInsets.only(top: 4),
                        decoration: BoxDecoration(
                          shape: BoxShape.circle,
                          color: steps[i].done
                              ? LoomTokens.ink
                              : steps[i].active
                                  ? LoomTokens.accent
                                  : LoomTokens.surface,
                          border: Border.all(
                            color: steps[i].done
                                ? LoomTokens.ink
                                : steps[i].active
                                    ? LoomTokens.accent
                                    : LoomTokens.borderStrong,
                            width: 2,
                          ),
                        ),
                      ),
                      if (i < steps.length - 1)
                        Expanded(
                          child: Container(
                            width: 1.5,
                            color: steps[i].done ? LoomTokens.ink : LoomTokens.border,
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Padding(
                    padding: const EdgeInsets.only(bottom: 16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          steps[i].label,
                          style: TextStyle(
                            fontWeight: steps[i].active || steps[i].done
                                ? FontWeight.w700
                                : FontWeight.w500,
                            color: steps[i].done || steps[i].active
                                ? LoomTokens.textPrimary
                                : LoomTokens.textSecondary,
                          ),
                        ),
                        if (steps[i].subtitle != null)
                          Text(
                            steps[i].subtitle!,
                            style: const TextStyle(
                              fontSize: 12,
                              color: LoomTokens.textSecondary,
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

class LoomEmptyState extends StatelessWidget {
  const LoomEmptyState({
    required this.icon,
    required this.title,
    required this.subtitle,
    this.actionLabel,
    this.onAction,
    super.key,
  });

  final IconData icon;
  final String title;
  final String subtitle;
  final String? actionLabel;
  final VoidCallback? onAction;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(28),
      decoration: BoxDecoration(
        color: LoomTokens.surface,
        borderRadius: BorderRadius.circular(LoomTokens.rLg),
        border: Border.all(color: LoomTokens.border),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 32, color: LoomTokens.textSecondary),
          const SizedBox(height: 12),
          Text(
            title,
            textAlign: TextAlign.center,
            style: LoomTokens.editorial(context, size: 19),
          ),
          const SizedBox(height: 6),
          Text(
            subtitle,
            textAlign: TextAlign.center,
            style: const TextStyle(color: LoomTokens.textSecondary, fontSize: 13),
          ),
          if (actionLabel != null && onAction != null) ...[
            const SizedBox(height: 16),
            OutlinedButton(onPressed: onAction, child: Text(actionLabel!)),
          ],
        ],
      ),
    );
  }
}
