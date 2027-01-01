import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'loom_tokens.dart';

/// Contrast-safe dynamic palette derived from a selected fabric image or swatch.
/// Strictly NEVER applied to financial warning, approval, error, or success states.
@immutable
class FabricPalette {
  const FabricPalette({
    required this.accent,
    required this.onAccent,
    required this.heroTint,
    required this.surfaceTint,
    required this.skeletonHighlight,
  });

  final Color accent;
  final Color onAccent;
  final Color heroTint;
  final Color surfaceTint;
  final Color skeletonHighlight;

  static const FabricPalette fallback = FabricPalette(
    accent: LoomTokens.accent,
    onAccent: Colors.white,
    heroTint: Color(0xFFF5F3F0),
    surfaceTint: Color(0xFFFAFAFA),
    skeletonHighlight: Color(0xFFECEAE6),
  );

  /// Build a contrast-safe palette from any representative raw colour.
  factory FabricPalette.fromSeed(Color raw) {
    final hsl = HSLColor.fromColor(raw);
    // Keep luxury textile restraint: dampen neon saturation and clamp lightness
    // so CTAs & selected indicators remain WCAG-friendly.
    final accentLightness = hsl.lightness.clamp(0.24, 0.44);
    final accentSat = hsl.saturation.clamp(0.18, 0.62);
    final accent = HSLColor.fromAHSL(1.0, hsl.hue, accentSat, accentLightness).toColor();
    final onAccent = accent.computeLuminance() > 0.36 ? LoomTokens.ink : Colors.white;
    final heroTint = HSLColor.fromAHSL(1.0, hsl.hue, (accentSat * 0.32).clamp(0.05, 0.22), 0.94).toColor();
    final surfaceTint = HSLColor.fromAHSL(1.0, hsl.hue, (accentSat * 0.16).clamp(0.02, 0.10), 0.98).toColor();
    final skeletonHighlight =
        HSLColor.fromAHSL(1.0, hsl.hue, (accentSat * 0.22).clamp(0.04, 0.14), 0.91).toColor();
    return FabricPalette(
      accent: accent,
      onAccent: onAccent,
      heroTint: heroTint,
      surfaceTint: surfaceTint,
      skeletonHighlight: skeletonHighlight,
    );
  }
}

/// Extracts and caches representative colours from fabric images or textile colour names.
class DynamicColorEngine {
  DynamicColorEngine._();
  static final DynamicColorEngine instance = DynamicColorEngine._();

  final Map<String, FabricPalette> _cache = <String, FabricPalette>{};

  static const Map<String, Color> _namedTextileColors = <String, Color>{
    'navy': Color(0xFF1E293B),
    'indigo': Color(0xFF312E81),
    'midnight': Color(0xFF111827),
    'charcoal': Color(0xFF27272A),
    'black': Color(0xFF18181B),
    'ivory': Color(0xFF78716C),
    'cream': Color(0xFF8C7A6B),
    'beige': Color(0xFF927B63),
    'taupe': Color(0xFF7A6D63),
    'khaki': Color(0xFF6B654B),
    'camel': Color(0xFF9A6A3A),
    'rust': Color(0xFFC2410C),
    'terracotta': Color(0xFFB45309),
    'burgundy': Color(0xFF7F1D1D),
    'maroon': Color(0xFF6B1D2A),
    'wine': Color(0xFF5B1B30),
    'olive': Color(0xFF4D5D3B),
    'sage': Color(0xFF5F7568),
    'forest': Color(0xFF1E4032),
    'emerald': Color(0xFF165345),
    'teal': Color(0xFF0E6B6B),
    'slate': Color(0xFF475569),
    'steel': Color(0xFF4A5A6A),
    'blue': Color(0xFF1E3A5F),
    'sky': Color(0xFF36607E),
    'brown': Color(0xFF5C4033),
    'walnut': Color(0xFF4E382E),
    'grey': Color(0xFF52525B),
    'gray': Color(0xFF52525B),
    'white': Color(0xFF52525B),
    'mustard': Color(0xFF9A6B15),
    'ochre': Color(0xFF9A5B13),
    'plum': Color(0xFF5B2C52),
  };

  FabricPalette fromTextileLabel(String? label, {String? seedKey}) {
    final cacheKey = 'lbl:${label ?? ''}:${seedKey ?? ''}';
    final cached = _cache[cacheKey];
    if (cached != null) return cached;

    final lower = (label ?? '').toLowerCase();
    for (final entry in _namedTextileColors.entries) {
      if (lower.contains(entry.key)) {
        final palette = FabricPalette.fromSeed(entry.value);
        _cache[cacheKey] = palette;
        return palette;
      }
    }
    if (seedKey != null && seedKey.isNotEmpty) {
      final hash = seedKey.codeUnits.fold<int>(0, (acc, c) => (acc * 31 + c) & 0x7FFFFFFF);
      // Curated warm textile hue arc (terracotta, indigo, olive, slate, burgundy).
      const hues = <double>[18, 212, 148, 25, 345, 224, 96, 195];
      final hue = hues[hash % hues.length];
      final palette = FabricPalette.fromSeed(
        HSLColor.fromAHSL(1.0, hue, 0.36, 0.36).toColor(),
      );
      _cache[cacheKey] = palette;
      return palette;
    }
    return FabricPalette.fallback;
  }

  Color swatchColorFromLabel(String? label, {String? seedKey}) {
    final p = fromTextileLabel(label, seedKey: seedKey);
    return p.accent;
  }

  /// Extract a representative colour from a remote fabric photograph with caching.
  Future<FabricPalette> fromImageUrl(
    String url, {
    String? fallbackLabel,
    String? seedKey,
  }) async {
    final key = 'img:$url';
    final cached = _cache[key];
    if (cached != null) return cached;
    try {
      final resp = await http.get(Uri.parse(url)).timeout(const Duration(seconds: 6));
      if (resp.statusCode != 200 || resp.bodyBytes.isEmpty) {
        return fromTextileLabel(fallbackLabel, seedKey: seedKey);
      }
      final codec = await ui.instantiateImageCodec(
        resp.bodyBytes,
        targetWidth: 24,
        targetHeight: 24,
      );
      final frame = await codec.getNextFrame();
      final bytes = await frame.image.toByteData(format: ui.ImageByteFormat.rawRgba);
      frame.image.dispose();
      if (bytes == null) return fromTextileLabel(fallbackLabel, seedKey: seedKey);

      double rSum = 0, gSum = 0, bSum = 0, weightSum = 0;
      for (var i = 0; i < bytes.lengthInBytes; i += 4) {
        final r = bytes.getUint8(i);
        final g = bytes.getUint8(i + 1);
        final b = bytes.getUint8(i + 2);
        final a = bytes.getUint8(i + 3);
        if (a < 128) continue;
        final c = Color.fromARGB(255, r, g, b);
        final hsl = HSLColor.fromColor(c);
        // Prefer richer fabric fibres over washed-out white backgrounds.
        final w = 0.2 + math.max(0.0, hsl.saturation) * 1.6;
        rSum += r * w;
        gSum += g * w;
        bSum += b * w;
        weightSum += w;
      }
      if (weightSum == 0) return fromTextileLabel(fallbackLabel, seedKey: seedKey);
      final raw = Color.fromARGB(
        255,
        (rSum / weightSum).round().clamp(0, 255),
        (gSum / weightSum).round().clamp(0, 255),
        (bSum / weightSum).round().clamp(0, 255),
      );
      final palette = FabricPalette.fromSeed(raw);
      _cache[key] = palette;
      return palette;
    } catch (_) {
      return fromTextileLabel(fallbackLabel, seedKey: seedKey);
    }
  }

  void clear() => _cache.clear();
}

/// Optional InheritedWidget exposing the active dynamic fabric palette to a subtree.
class FabricThemeScope extends InheritedWidget {
  const FabricThemeScope({
    required this.palette,
    required super.child,
    super.key,
  });

  final FabricPalette palette;

  static FabricPalette of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<FabricThemeScope>()?.palette ??
      FabricPalette.fallback;

  @override
  bool updateShouldNotify(FabricThemeScope oldWidget) =>
      oldWidget.palette.accent != palette.accent ||
      oldWidget.palette.heroTint != palette.heroTint;
}
