import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:uuid/uuid.dart';

import 'api_client.dart';
import 'design/dynamic_color_engine.dart';
import 'design/loom_components.dart';
import 'design/loom_tokens.dart';

/// Luxury textile Fabric Detail Page powered by the Dynamic Colour Engine.
/// Uses strictly real API fields — never fabricates prices, photos, or taka lengths.
class FabricDetailPage extends StatefulWidget {
  const FabricDetailPage({
    required this.api,
    required this.fabric,
    required this.isSaved,
    required this.onToggleSave,
    this.related = const [],
    this.onAddToQuote,
    super.key,
  });

  final LoomStackApi api;
  final Map<String, dynamic> fabric;
  final bool isSaved;
  final Future<void> Function() onToggleSave;
  final List<Map<String, dynamic>> related;
  final void Function(Map<String, dynamic> fabric, double qty, String unit)? onAddToQuote;

  @override
  State<FabricDetailPage> createState() => _FabricDetailPageState();
}

class _FabricDetailPageState extends State<FabricDetailPage> {
  late FabricPalette _palette;
  late bool _saved;
  int _selectedSwatch = 0;
  int _activeImage = 0;
  int _detailTab = 0;
  final PageController _pageController = PageController();

  List<String> get _imageUrls {
    final out = <String>[];
    final images = widget.fabric['images'];
    if (images is List) {
      for (final item in images) {
        if (item is String && item.isNotEmpty) out.add(item);
        if (item is Map && item['url'] != null) out.add(item['url'].toString());
      }
    }
    final primary = widget.fabric['image_url']?.toString();
    if (primary != null && primary.isNotEmpty && !out.contains(primary)) {
      out.insert(0, primary);
    }
    return out;
  }

  List<String> get _swatches {
    final out = <String>[];
    final raw = widget.fabric['swatches'] ?? widget.fabric['colours'];
    if (raw is List) {
      for (final item in raw) {
        final s = item.toString().trim();
        if (s.isNotEmpty) out.add(s);
      }
    }
    final shade = _str(['shade', 'colour', 'color']);
    if (shade != null && !out.contains(shade)) out.insert(0, shade);
    return out;
  }

  String? _str(List<String> keys) {
    final snap = widget.fabric['snapshot'] is Map
        ? widget.fabric['snapshot'] as Map
        : const <String, dynamic>{};
    final specs = widget.fabric['specifications'] is Map
        ? widget.fabric['specifications'] as Map
        : const <String, dynamic>{};
    for (final k in keys) {
      for (final src in [widget.fabric, snap, specs]) {
        final v = src[k];
        if (v != null && v.toString().trim().isNotEmpty) return v.toString().trim();
      }
    }
    return null;
  }

  @override
  void initState() {
    super.initState();
    _saved = widget.isSaved;
    final title = _str(['design_number', 'article_number', 'quality_name']) ?? 'fabric';
    final colourLabel = _swatches.isNotEmpty ? _swatches.first : _str(['shade', 'colour', 'color']);
    _palette = DynamicColorEngine.instance.fromTextileLabel(colourLabel, seedKey: title);
    _extractImagePalette();
  }

  Future<void> _extractImagePalette() async {
    final urls = _imageUrls;
    if (urls.isEmpty) return;
    final palette = await DynamicColorEngine.instance.fromImageUrl(
      urls[_activeImage.clamp(0, urls.length - 1)],
      fallbackLabel: _swatches.isNotEmpty ? _swatches[_selectedSwatch] : null,
      seedKey: _str(['design_id', 'catalogue_product_id']),
    );
    if (mounted) setState(() => _palette = palette);
  }

  @override
  void dispose() {
    _pageController.dispose();
    super.dispose();
  }

  void _selectSwatch(int idx) {
    LoomHaptics.select();
    setState(() {
      _selectedSwatch = idx;
      _palette = DynamicColorEngine.instance.fromTextileLabel(
        _swatches[idx],
        seedKey: _str(['design_number', 'design_id']),
      );
    });
  }

  void _share() {
    LoomHaptics.tap();
    final name = _str(['quality_name', 'design_name', 'design_number']) ?? 'Fabric';
    final art = _str(['design_number', 'article_number']) ?? '—';
    final mill = _str(['mill_name']) ?? 'LoomStack';
    final comp = _str(['composition']);
    final gsm = _str(['gsm']);
    final lines = <String>[
      '$mill — $name ($art)',
      if (comp != null) 'Composition: $comp',
      if (gsm != null) 'GSM: $gsm',
    ];
    Clipboard.setData(ClipboardData(text: lines.join('\n')));
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Fabric details copied to share')),
    );
  }

  void _openZoomViewer(String? url) {
    LoomHaptics.tap();
    showDialog<void>(
      context: context,
      builder: (ctx) => Dialog.fullscreen(
        backgroundColor: LoomTokens.ink,
        child: Stack(
          children: [
            Center(
              child: InteractiveViewer(
                minScale: 1,
                maxScale: 4,
                child: url != null
                    ? Image.network(
                        url,
                        fit: BoxFit.contain,
                        errorBuilder: (_, __, ___) => EditorialFabricPlaceholder(
                          title: _str(['design_number', 'quality_name']) ?? 'Fabric',
                          subtitle: _str(['mill_name']),
                          palette: _palette,
                          height: 360,
                        ),
                      )
                    : Padding(
                        padding: const EdgeInsets.all(24),
                        child: EditorialFabricPlaceholder(
                          title: _str(['design_number', 'quality_name']) ?? 'Fabric',
                          subtitle: _str(['mill_name']),
                          palette: _palette,
                          height: 360,
                        ),
                      ),
              ),
            ),
            Positioned(
              top: 16,
              right: 16,
              child: SafeArea(
                child: IconButton.filled(
                  style: IconButton.styleFrom(backgroundColor: Colors.white24),
                  icon: const Icon(Icons.close, color: Colors.white),
                  onPressed: () => Navigator.of(ctx).pop(),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _openQuoteSheet() async {
    LoomHaptics.tap();
    final qtyCtrl = TextEditingController();
    String unit = 'METRE';
    bool busy = false;
    String? err;

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: LoomTokens.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (sheetCtx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Padding(
          padding: EdgeInsets.fromLTRB(
            20,
            4,
            20,
            MediaQuery.of(ctx).viewInsets.bottom + 24,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Request quotation', style: LoomTokens.editorial(ctx, size: 22)),
              const SizedBox(height: 6),
              Text(
                '${_str(['mill_name']) ?? 'LoomStack'} · ${_str(['design_number', 'article_number']) ?? ''}',
                style: const TextStyle(color: LoomTokens.textSecondary, fontSize: 13),
              ),
              const SizedBox(height: 16),
              if (err != null) ...[
                Container(
                  padding: const EdgeInsets.all(10),
                  margin: const EdgeInsets.only(bottom: 12),
                  decoration: BoxDecoration(
                    color: LoomTokens.errorBg,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Text(err!, style: const TextStyle(color: LoomTokens.errorFg, fontSize: 13)),
                ),
              ],
              TextField(
                controller: qtyCtrl,
                keyboardType: const TextInputType.numberWithOptions(decimal: true),
                decoration: const InputDecoration(labelText: 'Quantity'),
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<String>(
                initialValue: unit,
                decoration: const InputDecoration(labelText: 'Unit'),
                items: const [
                  DropdownMenuItem(value: 'METRE', child: Text('Metre')),
                  DropdownMenuItem(value: 'TAKA', child: Text('Taka (whole count)')),
                  DropdownMenuItem(value: 'ROLL', child: Text('Roll (whole count)')),
                ],
                onChanged: (v) => setSheetState(() => unit = v ?? 'METRE'),
              ),
              const SizedBox(height: 6),
              const Text(
                'Individual taka/roll lengths are recorded on physical stock, never estimated.',
                style: TextStyle(fontSize: 11, color: LoomTokens.textSecondary),
              ),
              const SizedBox(height: 16),
              Row(
                children: [
                  if (widget.onAddToQuote != null) ...[
                    Expanded(
                      child: OutlinedButton(
                        onPressed: busy
                            ? null
                            : () {
                                final q = double.tryParse(qtyCtrl.text.trim());
                                if (q == null || q <= 0) {
                                  setSheetState(() => err = 'Enter a positive quantity.');
                                  return;
                                }
                                if ((unit == 'TAKA' || unit == 'ROLL') && q != q.roundToDouble()) {
                                  setSheetState(() => err = 'Taka/roll must be whole numbers.');
                                  return;
                                }
                                widget.onAddToQuote!(widget.fabric, q, unit);
                                Navigator.of(sheetCtx).pop();
                                LoomHaptics.confirm();
                              },
                        child: const Text('Add to bag'),
                      ),
                    ),
                    const SizedBox(width: 10),
                  ],
                  Expanded(
                    child: FilledButton(
                      style: FilledButton.styleFrom(
                        backgroundColor: _palette.accent,
                        foregroundColor: _palette.onAccent,
                      ),
                      onPressed: busy
                          ? null
                          : () async {
                              final q = double.tryParse(qtyCtrl.text.trim());
                              if (q == null || q <= 0) {
                                setSheetState(() => err = 'Enter a positive quantity.');
                                return;
                              }
                              if ((unit == 'TAKA' || unit == 'ROLL') && q != q.roundToDouble()) {
                                setSheetState(() => err = 'Taka/roll must be whole numbers.');
                                return;
                              }
                              final designId = _str(['design_id']);
                              if (designId == null) {
                                setSheetState(() => err = 'Design identifier unavailable.');
                                return;
                              }
                              setSheetState(() {
                                busy = true;
                                err = null;
                              });
                              try {
                                await widget.api.post(
                                  'sales/enquiries',
                                  {
                                    'design_id': designId,
                                    'quantity': q,
                                    'unit': unit,
                                  },
                                  idempotencyKey: const Uuid().v4(),
                                );
                                if (!sheetCtx.mounted) return;
                                Navigator.of(sheetCtx).pop();
                                LoomHaptics.confirm();
                                if (mounted) {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    const SnackBar(content: Text('Quotation enquiry submitted')),
                                  );
                                }
                              } on ApiException catch (e) {
                                setSheetState(() {
                                  err = e.message;
                                  busy = false;
                                });
                              }
                            },
                      child: Text(busy ? 'Sending…' : 'Submit now'),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
    qtyCtrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final title = _str(['quality_name', 'design_name', 'design_number']) ?? 'Fabric';
    final article = _str(['design_number', 'article_number']);
    final mill = _str(['mill_name']) ?? 'LoomStack';
    final price = _str(['price', 'wholesale_price']);
    final moq = _str(['moq', 'min_order_qty']);
    final availUnits = widget.fabric['available_units'];
    final availabilityMap = widget.fabric['availability'] is Map
        ? widget.fabric['availability'] as Map
        : null;
    final heroTag = 'fabric-${_str(['design_id', 'catalogue_product_id']) ?? title}';
    final urls = _imageUrls;

    final specs = <(String, String)>[
      if (article != null) ('Article / Design', article),
      ('Mill', mill),
      if (_str(['grade']) != null) ('Grade', _str(['grade'])!),
      if (_str(['composition', 'quality']) != null)
        ('Composition', _str(['composition', 'quality'])!),
      if (_str(['gsm']) != null) ('GSM', _str(['gsm'])!),
      if (_str(['width']) != null) ('Width', _str(['width'])!),
      if (_str(['weave', 'pattern']) != null) ('Weave', _str(['weave', 'pattern'])!),
      if (moq != null) ('Minimum order', moq),
    ];

    final stockRows = <(String, String)>[
      if (availUnits != null) ('Available units', '$availUnits'),
      if (availabilityMap?['metres'] != null)
        ('Recorded metres', '${availabilityMap!['metres']} m'),
      if (availabilityMap?['takas'] != null)
        ('Available takas', '${availabilityMap!['takas']}'),
      if (availabilityMap?['rolls'] != null)
        ('Available rolls', '${availabilityMap!['rolls']}'),
    ];

    return FabricThemeScope(
      palette: _palette,
      child: Scaffold(
        backgroundColor: LoomTokens.bg,
        body: CustomScrollView(
          slivers: [
            SliverAppBar(
              expandedHeight: 310,
              pinned: true,
              backgroundColor: _palette.heroTint,
              foregroundColor: LoomTokens.ink,
              actions: [
                IconButton(
                  tooltip: _saved ? 'Remove from saved' : 'Save fabric',
                  icon: Icon(_saved ? Icons.bookmark : Icons.bookmark_border),
                  color: _saved ? _palette.accent : LoomTokens.ink,
                  onPressed: () async {
                    LoomHaptics.tap();
                    await widget.onToggleSave();
                    if (mounted) setState(() => _saved = !_saved);
                  },
                ),
                IconButton(
                  tooltip: 'Share fabric details',
                  icon: const Icon(Icons.share_outlined),
                  onPressed: _share,
                ),
              ],
              flexibleSpace: FlexibleSpaceBar(
                background: AnimatedContainer(
                  duration: LoomMotion.duration(context, LoomMotion.medium),
                  color: _palette.heroTint,
                  child: GestureDetector(
                    onTap: () => _openZoomViewer(urls.isNotEmpty ? urls[_activeImage] : null),
                    child: Hero(
                      tag: heroTag,
                      child: urls.isEmpty
                          ? EditorialFabricPlaceholder(
                              title: title,
                              subtitle: mill,
                              palette: _palette,
                              height: 310,
                              borderRadius: BorderRadius.zero,
                            )
                          : Stack(
                              fit: StackFit.expand,
                              children: [
                                PageView.builder(
                                  controller: _pageController,
                                  itemCount: urls.length,
                                  onPageChanged: (i) {
                                    setState(() => _activeImage = i);
                                    _extractImagePalette();
                                  },
                                  itemBuilder: (_, i) => Image.network(
                                    urls[i],
                                    fit: BoxFit.cover,
                                    errorBuilder: (_, __, ___) => EditorialFabricPlaceholder(
                                      title: title,
                                      subtitle: mill,
                                      palette: _palette,
                                      height: 310,
                                      borderRadius: BorderRadius.zero,
                                    ),
                                  ),
                                ),
                                Positioned(
                                  right: 14,
                                  bottom: 14,
                                  child: Container(
                                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                                    decoration: BoxDecoration(
                                      color: Colors.black54,
                                      borderRadius: BorderRadius.circular(999),
                                    ),
                                    child: const Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Icon(Icons.zoom_in, color: Colors.white, size: 15),
                                        SizedBox(width: 4),
                                        Text(
                                          'Zoom',
                                          style: TextStyle(color: Colors.white, fontSize: 11),
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ],
                            ),
                    ),
                  ),
                ),
              ),
            ),
            SliverToBoxAdapter(
              child: AnimatedContainer(
                duration: LoomMotion.duration(context, LoomMotion.medium),
                color: _palette.surfaceTint,
                padding: const EdgeInsets.fromLTRB(20, 20, 20, 120),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      mill.toUpperCase(),
                      style: TextStyle(
                        fontSize: 11,
                        letterSpacing: 2.0,
                        fontWeight: FontWeight.w700,
                        color: _palette.accent,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(title, style: LoomTokens.editorial(context, size: 28)),
                    if (article != null && article != title) ...[
                      const SizedBox(height: 4),
                      Text(
                        'Article $article',
                        style: const TextStyle(color: LoomTokens.textSecondary, fontSize: 13),
                      ),
                    ],
                    if (price != null) ...[
                      const SizedBox(height: 12),
                      Text(
                        '₹$price',
                        style: LoomTokens.tabular(
                          Theme.of(context).textTheme.headlineSmall?.copyWith(
                                fontWeight: FontWeight.w700,
                                color: LoomTokens.ink,
                              ),
                        ),
                      ),
                    ],
                    if (_swatches.isNotEmpty) ...[
                      const SizedBox(height: 20),
                      const Text(
                        'SHADES',
                        style: TextStyle(
                          fontSize: 10,
                          letterSpacing: 1.6,
                          fontWeight: FontWeight.w700,
                          color: LoomTokens.textSecondary,
                        ),
                      ),
                      const SizedBox(height: 10),
                      Wrap(
                        spacing: 10,
                        runSpacing: 8,
                        children: [
                          for (var i = 0; i < _swatches.length; i++)
                            GestureDetector(
                              onTap: () => _selectSwatch(i),
                              child: AnimatedContainer(
                                duration: LoomMotion.duration(context, LoomMotion.fast),
                                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                                decoration: BoxDecoration(
                                  color: LoomTokens.surface,
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(
                                    color: i == _selectedSwatch
                                        ? _palette.accent
                                        : LoomTokens.border,
                                    width: i == _selectedSwatch ? 2 : 1,
                                  ),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Container(
                                      width: 14,
                                      height: 14,
                                      decoration: BoxDecoration(
                                        shape: BoxShape.circle,
                                        color: DynamicColorEngine.instance.swatchColorFromLabel(
                                          _swatches[i],
                                          seedKey: _swatches[i],
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 7),
                                    Text(
                                      _swatches[i],
                                      style: const TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 22),
                    Row(
                      children: [
                        _tabButton('Specifications', 0),
                        const SizedBox(width: 8),
                        _tabButton('Availability', 1),
                      ],
                    ),
                    const SizedBox(height: 14),
                    Container(
                      width: double.infinity,
                      decoration: BoxDecoration(
                        color: LoomTokens.surface,
                        borderRadius: BorderRadius.circular(LoomTokens.rLg),
                        border: Border.all(color: LoomTokens.border),
                      ),
                      child: _detailTab == 0
                          ? _kvList(specs, 'Specifications will appear once published.')
                          : _kvList(stockRows, 'Live stock availability not published yet.'),
                    ),
                    if (_str(['description']) != null) ...[
                      const SizedBox(height: 18),
                      Text(
                        _str(['description'])!,
                        style: const TextStyle(color: LoomTokens.textSecondary, height: 1.5),
                      ),
                    ],
                    if (widget.related.isNotEmpty) ...[
                      const SizedBox(height: 28),
                      const LoomSectionHeader(
                        eyebrow: 'Curated pair',
                        title: 'Related fabrics',
                      ),
                      const SizedBox(height: 12),
                      SizedBox(
                        height: 185,
                        child: ListView.separated(
                          scrollDirection: Axis.horizontal,
                          itemCount: widget.related.length,
                          separatorBuilder: (_, __) => const SizedBox(width: 12),
                          itemBuilder: (_, i) {
                            final r = widget.related[i];
                            final rTitle = r['design_number']?.toString() ??
                                r['quality_name']?.toString() ??
                                'Fabric';
                            final rMill = r['mill_name']?.toString();
                            final rp = DynamicColorEngine.instance.fromTextileLabel(
                              r['shade']?.toString(),
                              seedKey: rTitle,
                            );
                            return SizedBox(
                              width: 155,
                              child: GestureDetector(
                                onTap: () => Navigator.of(context).pushReplacement(
                                  MaterialPageRoute(
                                    builder: (_) => FabricDetailPage(
                                      api: widget.api,
                                      fabric: r,
                                      isSaved: false,
                                      onToggleSave: () async {},
                                      onAddToQuote: widget.onAddToQuote,
                                    ),
                                  ),
                                ),
                                child: EditorialFabricPlaceholder(
                                  title: rTitle,
                                  subtitle: rMill,
                                  palette: rp,
                                  height: 185,
                                ),
                              ),
                            );
                          },
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
        bottomNavigationBar: SafeArea(
          child: Container(
            padding: const EdgeInsets.fromLTRB(20, 12, 20, 14),
            decoration: const BoxDecoration(
              color: LoomTokens.surface,
              border: Border(top: BorderSide(color: LoomTokens.border)),
            ),
            child: AnimatedContainer(
              duration: LoomMotion.duration(context, LoomMotion.fast),
              child: FilledButton(
                style: FilledButton.styleFrom(
                  backgroundColor: _palette.accent,
                  foregroundColor: _palette.onAccent,
                  padding: const EdgeInsets.symmetric(vertical: 15),
                ),
                onPressed: _openQuoteSheet,
                child: const Text('Request quotation'),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _tabButton(String label, int idx) {
    final active = _detailTab == idx;
    return Expanded(
      child: GestureDetector(
        onTap: () {
          LoomHaptics.select();
          setState(() => _detailTab = idx);
        },
        child: AnimatedContainer(
          duration: LoomMotion.duration(context, LoomMotion.fast),
          padding: const EdgeInsets.symmetric(vertical: 11),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: active ? _palette.accent : LoomTokens.surface,
            borderRadius: BorderRadius.circular(LoomTokens.rMd),
            border: Border.all(color: active ? _palette.accent : LoomTokens.border),
          ),
          child: Text(
            label,
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: active ? _palette.onAccent : LoomTokens.textSecondary,
            ),
          ),
        ),
      ),
    );
  }

  Widget _kvList(List<(String, String)> rows, String emptyText) {
    if (rows.isEmpty) {
      return Padding(
        padding: const EdgeInsets.all(16),
        child: Text(emptyText, style: const TextStyle(color: LoomTokens.textSecondary)),
      );
    }
    return Column(
      children: [
        for (var i = 0; i < rows.length; i++) ...[
          if (i > 0) const Divider(height: 1),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    rows[i].$1,
                    style: const TextStyle(color: LoomTokens.textSecondary, fontSize: 13),
                  ),
                ),
                Text(
                  rows[i].$2,
                  style: LoomTokens.tabular(
                    const TextStyle(
                      color: LoomTokens.textPrimary,
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ],
    );
  }
}
