import 'package:flutter/material.dart';

/// LoomStack Astryx-inspired design tokens.
/// Original luxury B2B textile identity: calm stone paper, crisp white surfaces,
/// obsidian ink, and warm terracotta dye accent.
class LoomTokens {
  const LoomTokens._();

  // Core palette
  static const Color bg = Color(0xFFFAFAFA);
  static const Color surface = Color(0xFFFFFFFF);
  static const Color surfaceMuted = Color(0xFFF4F4F5);
  static const Color ink = Color(0xFF111827);
  static const Color accent = Color(0xFFC2410C);
  static const Color accentSoft = Color(0xFFFFF7ED);
  static const Color textPrimary = Color(0xFF18181B);
  static const Color textSecondary = Color(0xFF71717A);
  static const Color border = Color(0xFFE4E4E7);
  static const Color borderStrong = Color(0xFFD4D4D8);

  // Fixed semantic colors — NEVER overridden by dynamic fabric colour engine.
  static const Color successBg = Color(0xFFECFDF5);
  static const Color successFg = Color(0xFF15803D);
  static const Color warnBg = Color(0xFFFFFBEB);
  static const Color warnFg = Color(0xFFB45309);
  static const Color errorBg = Color(0xFFFEF2F2);
  static const Color errorFg = Color(0xFFB91C1C);
  static const Color infoBg = Color(0xFFF4F4F5);
  static const Color infoFg = Color(0xFF3F3F46);

  // Radii
  static const double rSm = 8;
  static const double rMd = 12;
  static const double rLg = 16;
  static const double rXl = 22;

  // Spacing
  static const double s1 = 4;
  static const double s2 = 8;
  static const double s3 = 12;
  static const double s4 = 16;
  static const double s5 = 20;
  static const double s6 = 24;
  static const double s8 = 32;

  // Shadows (subtle editorial depth)
  static const List<BoxShadow> cardShadow = [
    BoxShadow(
      color: Color(0x08000000),
      blurRadius: 12,
      offset: Offset(0, 2),
    ),
  ];

  // Tabular numerals for accounting & stock figures
  static TextStyle tabular(TextStyle? base) => (base ?? const TextStyle()).copyWith(
        fontFeatures: const [FontFeature.tabularFigures()],
      );

  // Editorial serif headline style
  static TextStyle editorial(
    BuildContext context, {
    double size = 28,
    FontWeight weight = FontWeight.w600,
    Color? color,
    double height = 1.15,
    double letterSpacing = -0.4,
  }) {
    final base = Theme.of(context).textTheme.headlineMedium ?? const TextStyle();
    return base.copyWith(
      fontFamily: 'Georgia',
      fontSize: size,
      fontWeight: weight,
      color: color ?? textPrimary,
      height: height,
      letterSpacing: letterSpacing,
    );
  }
}

class LoomMotion {
  const LoomMotion._();

  static bool reduced(BuildContext context) {
    final mq = MediaQuery.maybeOf(context);
    return mq?.disableAnimations ?? false;
  }

  static Duration duration(BuildContext context, Duration normal) =>
      reduced(context) ? Duration.zero : normal;

  static const Curve ease = Curves.easeOutCubic;
  static const Duration fast = Duration(milliseconds: 180);
  static const Duration medium = Duration(milliseconds: 320);
  static const Duration slow = Duration(milliseconds: 520);
}

ThemeData buildLoomTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: LoomTokens.ink,
    brightness: Brightness.light,
  ).copyWith(
    primary: LoomTokens.ink,
    onPrimary: Colors.white,
    secondary: LoomTokens.accent,
    onSecondary: Colors.white,
    surface: LoomTokens.surface,
    onSurface: LoomTokens.textPrimary,
    outline: LoomTokens.border,
    error: LoomTokens.errorFg,
  );

  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: LoomTokens.bg,
    dividerColor: LoomTokens.border,
    appBarTheme: const AppBarTheme(
      backgroundColor: LoomTokens.surface,
      foregroundColor: LoomTokens.textPrimary,
      elevation: 0,
      scrolledUnderElevation: 0,
      surfaceTintColor: Colors.transparent,
      centerTitle: false,
      shape: Border(bottom: BorderSide(color: LoomTokens.border)),
    ),
    cardTheme: CardThemeData(
      color: LoomTokens.surface,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(LoomTokens.rLg),
        side: const BorderSide(color: LoomTokens.border),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: LoomTokens.ink,
        foregroundColor: Colors.white,
        elevation: 0,
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(LoomTokens.rMd),
        ),
        textStyle: const TextStyle(fontWeight: FontWeight.w600, letterSpacing: 0.1),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: LoomTokens.textPrimary,
        side: const BorderSide(color: LoomTokens.borderStrong),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 13),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(LoomTokens.rMd),
        ),
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: LoomTokens.surface,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      labelStyle: const TextStyle(color: LoomTokens.textSecondary),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LoomTokens.rMd),
        borderSide: const BorderSide(color: LoomTokens.border),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LoomTokens.rMd),
        borderSide: const BorderSide(color: LoomTokens.border),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LoomTokens.rMd),
        borderSide: const BorderSide(color: LoomTokens.ink, width: 1.5),
      ),
      errorBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(LoomTokens.rMd),
        borderSide: const BorderSide(color: LoomTokens.errorFg),
      ),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: LoomTokens.surfaceMuted,
      selectedColor: LoomTokens.ink,
      side: const BorderSide(color: LoomTokens.border),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(999)),
      labelStyle: const TextStyle(color: LoomTokens.textPrimary, fontSize: 12),
    ),
    navigationBarTheme: NavigationBarThemeData(
      backgroundColor: LoomTokens.surface,
      surfaceTintColor: Colors.transparent,
      indicatorColor: LoomTokens.ink.withValues(alpha: 0.08),
      elevation: 0,
      labelTextStyle: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return TextStyle(
          fontSize: 12,
          fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
          color: selected ? LoomTokens.ink : LoomTokens.textSecondary,
        );
      }),
      iconTheme: WidgetStateProperty.resolveWith((states) {
        final selected = states.contains(WidgetState.selected);
        return IconThemeData(
          size: 22,
          color: selected ? LoomTokens.ink : LoomTokens.textSecondary,
        );
      }),
    ),
    snackBarTheme: SnackBarThemeData(
      backgroundColor: LoomTokens.ink,
      contentTextStyle: const TextStyle(color: Colors.white),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(LoomTokens.rMd)),
      behavior: SnackBarBehavior.floating,
    ),
  );
}
