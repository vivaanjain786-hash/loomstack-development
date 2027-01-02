import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';

import 'api_client.dart';
import 'auth_screens.dart';
import 'design/dynamic_color_engine.dart';
import 'design/loom_components.dart';
import 'design/loom_tokens.dart';
import 'fabric_detail_page.dart';
import 'portal_onboarding_screens.dart';

/// Luxury B2B textile showroom shell for authenticated customers.
/// Bottom navigation: Home / Explore / Saved / Orders / Account.
/// Driven strictly by live LoomStack APIs — zero fabricated products or prices.
class CustomerShellPage extends StatefulWidget {
  const CustomerShellPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<CustomerShellPage> createState() => _CustomerShellPageState();
}

class _CustomerShellPageState extends State<CustomerShellPage> {
  int _tab = 0;
  bool _loading = true;
  String? _error;

  List<Map<String, dynamic>> _catalogue = [];
  List<Map<String, dynamic>> _enquiries = [];
  List<Map<String, dynamic>> _invoices = [];
  List<Map<String, dynamic>> _payments = [];
  final Set<String> _savedIds = <String>{};
  final List<Map<String, dynamic>> _recentlyViewed = [];
  final List<Map<String, dynamic>> _compareItems = [];
  final List<({Map<String, dynamic> fabric, double qty, String unit})> _quoteBag = [];

  Map<String, dynamic>? _verification;
  String _search = '';
  String? _filterMill;
  String? _filterGrade;
  bool _inStockOnly = false;
  bool _emailNotifs = true;
  bool _dispatchNotifs = true;

  @override
  void initState() {
    super.initState();
    if (widget.api.customerAccountId == null && widget.api.workspaces.isNotEmpty) {
      widget.api.selectWorkspace(widget.api.workspaces.first);
    }
    _loadAll();
  }

  Future<void> _loadAll() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final verFuture = widget.api.getVerificationStatus().catchError((_) => <String, dynamic>{});
      final hasAcct = (widget.api.customerAccountId ?? '').isNotEmpty;
      final catFuture = hasAcct
          ? widget.api.getList('portal/catalogue').catchError((_) => <dynamic>[])
          : widget.api.getSelfServiceCatalogue().catchError((_) => <dynamic>[]);
      final enqFuture = hasAcct
          ? widget.api.getList('sales/enquiries').catchError((_) => <dynamic>[])
          : widget.api.getSelfServiceEnquiries().catchError((_) => <dynamic>[]);
      final invFuture = hasAcct
          ? widget.api.getList('sales/invoices').catchError((_) => <dynamic>[])
          : Future<List<dynamic>>.value(<dynamic>[]);
      final payFuture = hasAcct
          ? widget.api.getList('payments').catchError((_) => <dynamic>[])
          : Future<List<dynamic>>.value(<dynamic>[]);

      final results = await Future.wait<dynamic>([
        verFuture,
        catFuture,
        enqFuture,
        invFuture,
        payFuture,
      ]);
      if (!mounted) return;
      setState(() {
        _verification = results[0] as Map<String, dynamic>;
        _catalogue = (results[1] as List)
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _enquiries = (results[2] as List)
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _invoices = (results[3] as List)
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
        _payments = (results[4] as List)
            .whereType<Map>()
            .map((e) => Map<String, dynamic>.from(e))
            .toList();
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  String _fabricId(Map<String, dynamic> f) =>
      (f['design_id'] ?? f['catalogue_product_id'] ?? f['design_number'] ?? '').toString();

  Future<void> _toggleSave(Map<String, dynamic> fabric) async {
    final id = _fabricId(fabric);
    if (id.isEmpty) return;
    LoomHaptics.tap();
    setState(() {
      if (_savedIds.contains(id)) {
        _savedIds.remove(id);
      } else {
        _savedIds.add(id);
      }
    });
  }

  void _openDetail(Map<String, dynamic> fabric) {
    final id = _fabricId(fabric);
    _recentlyViewed.removeWhere((e) => _fabricId(e) == id);
    _recentlyViewed.insert(0, fabric);
    if (_recentlyViewed.length > 10) _recentlyViewed.removeLast();

    final related = _catalogue
        .where((f) => _fabricId(f) != id)
        .take(5)
        .toList();

    Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => FabricDetailPage(
          api: widget.api,
          fabric: fabric,
          isSaved: _savedIds.contains(id),
          onToggleSave: () => _toggleSave(fabric),
          related: related,
          onAddToQuote: (item, qty, unit) {
            setState(() => _quoteBag.add((fabric: item, qty: qty, unit: unit)));
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: Text('Added to quotation bag')),
            );
          },
        ),
      ),
    );
  }

  void _toggleCompare(Map<String, dynamic> fabric) {
    final id = _fabricId(fabric);
    LoomHaptics.select();
    setState(() {
      if (_compareItems.any((e) => _fabricId(e) == id)) {
        _compareItems.removeWhere((e) => _fabricId(e) == id);
      } else if (_compareItems.length < 3) {
        _compareItems.add(fabric);
      }
    });
  }

  Future<void> _submitQuoteBag() async {
    if (_quoteBag.isEmpty) return;
    LoomHaptics.confirm();
    var sent = 0;
    try {
      final hasAcct = (widget.api.customerAccountId ?? '').isNotEmpty;
      for (final item in List.of(_quoteBag)) {
        final did = _fabricId(item.fabric);
        if (did.isEmpty) continue;
        if (hasAcct) {
          await widget.api.post(
            'sales/enquiries',
            {'design_id': did, 'quantity': item.qty, 'unit': item.unit},
            idempotencyKey: const Uuid().v4(),
          );
        } else {
          await widget.api.submitSelfServiceEnquiry({
            'design_id': did,
            'design_number': item.fabric['design_number']?.toString(),
            'mill_name': item.fabric['mill_name']?.toString(),
            'company_slug': item.fabric['company_slug']?.toString(),
            'quantity': item.qty,
            'unit': item.unit,
          });
        }
        sent++;
      }
      if (!mounted) return;
      setState(() => _quoteBag.clear());
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('$sent quotation request(s) submitted')),
      );
      await _loadAll();
    } on ApiException catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }
  }

  List<Map<String, dynamic>> get _filteredCatalogue {
    return _catalogue.where((row) {
      if (_filterMill != null &&
          (row['mill_name']?.toString().toLowerCase() ?? '') != _filterMill!.toLowerCase()) {
        return false;
      }
      if (_filterGrade != null &&
          (row['grade']?.toString().toLowerCase() ?? '') != _filterGrade!.toLowerCase()) {
        return false;
      }
      if (_inStockOnly) {
        final units = num.tryParse(row['available_units']?.toString() ?? '0') ?? 0;
        if (units <= 0) return false;
      }
      if (_search.trim().isNotEmpty) {
        final q = _search.trim().toLowerCase();
        return row.toString().toLowerCase().contains(q);
      }
      return true;
    }).toList();
  }

  bool get _onboardingIncomplete {
    final emailOk = _verification?['email_verified'] == true;
    final phoneOk = _verification?['phone_verified'] == true;
    return !(emailOk && phoneOk);
  }

  @override
  Widget build(BuildContext context) {
    final body = switch (_tab) {
      0 => _buildHome(),
      1 => _buildExplore(),
      2 => _buildSaved(),
      3 => _buildOrders(),
      _ => _buildAccount(),
    };

    return Scaffold(
      backgroundColor: LoomTokens.bg,
      body: SafeArea(
        child: RefreshIndicator(
          color: LoomTokens.accent,
          onRefresh: _loadAll,
          child: body,
        ),
      ),
      bottomNavigationBar: Container(
        decoration: const BoxDecoration(
          border: Border(top: BorderSide(color: LoomTokens.border)),
        ),
        child: NavigationBar(
          selectedIndex: _tab,
          onDestinationSelected: (idx) {
            LoomHaptics.select();
            setState(() => _tab = idx);
          },
          destinations: const [
            NavigationDestination(icon: Icon(Icons.home_outlined), selectedIcon: Icon(Icons.home), label: 'Home'),
            NavigationDestination(icon: Icon(Icons.auto_awesome_mosaic_outlined), selectedIcon: Icon(Icons.auto_awesome_mosaic), label: 'Explore'),
            NavigationDestination(icon: Icon(Icons.bookmark_border), selectedIcon: Icon(Icons.bookmark), label: 'Saved'),
            NavigationDestination(icon: Icon(Icons.receipt_long_outlined), selectedIcon: Icon(Icons.receipt_long), label: 'Orders'),
            NavigationDestination(icon: Icon(Icons.person_outline), selectedIcon: Icon(Icons.person), label: 'Account'),
          ],
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // 1. HOME — Luxury Textile Showroom
  // ---------------------------------------------------------------------------

  Widget _buildHome() {
    final company = widget.api.companyName ?? 'LoomStack Atelier';
    final mills = _catalogue
        .map((e) => e['mill_name']?.toString() ?? '')
        .where((s) => s.isNotEmpty)
        .toSet()
        .toList();

    return ListView(
      padding: const EdgeInsets.fromLTRB(20, 16, 20, 28),
      children: [
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Text(
                    'LOOMSTACK SHOWROOM',
                    style: TextStyle(
                      fontSize: 10,
                      letterSpacing: 2.2,
                      fontWeight: FontWeight.w700,
                      color: LoomTokens.accent,
                    ),
                  ),
                  Text(company, style: LoomTokens.editorial(context, size: 24)),
                ],
              ),
            ),
            IconButton(
              tooltip: 'Refresh',
              onPressed: _loadAll,
              icon: const Icon(Icons.refresh, color: LoomTokens.ink),
            ),
          ],
        ),
        const SizedBox(height: 16),
        if (_onboardingIncomplete) ...[
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: LoomTokens.warnBg,
              borderRadius: BorderRadius.circular(LoomTokens.rLg),
              border: Border.all(color: LoomTokens.warnFg.withValues(alpha: 0.25)),
            ),
            child: Row(
              children: [
                const Icon(Icons.verified_user_outlined, color: LoomTokens.warnFg),
                const SizedBox(width: 10),
                const Expanded(
                  child: Text(
                    'Complete email, mobile & MFA verification to unlock full portal access.',
                    style: TextStyle(color: LoomTokens.warnFg, fontSize: 12),
                  ),
                ),
                TextButton(
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => CustomerPortalOnboardingPage(api: widget.api),
                    ),
                  ),
                  child: const Text('Finish', style: TextStyle(color: LoomTokens.warnFg)),
                ),
              ],
            ),
          ),
          const SizedBox(height: 16),
        ],
        if (_error != null) ...[
          StatusBanner(message: _error!, onRetry: _loadAll),
          const SizedBox(height: 14),
        ],
        LoomFadeIn(
          child: Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: LoomTokens.ink,
              borderRadius: BorderRadius.circular(LoomTokens.rXl),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'CURATED B2B TEXTILES',
                  style: TextStyle(
                    fontSize: 10,
                    letterSpacing: 2.0,
                    color: Color(0xFFD4D4D8),
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 10),
                Text(
                  'Explore woven collections crafted for trade.',
                  style: LoomTokens.editorial(context, size: 26, color: Colors.white),
                ),
                const SizedBox(height: 16),
                Wrap(
                  spacing: 10,
                  runSpacing: 8,
                  children: [
                    FilledButton(
                      style: FilledButton.styleFrom(
                        backgroundColor: LoomTokens.accent,
                        foregroundColor: Colors.white,
                      ),
                      onPressed: () => setState(() => _tab = 1),
                      child: const Text('Browse lookbook'),
                    ),
                    OutlinedButton(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: Colors.white,
                        side: const BorderSide(color: Colors.white24),
                      ),
                      onPressed: () => setState(() => _tab = 3),
                      child: const Text('Quick order'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 22),
        Row(
          children: [
            Expanded(
              child: LoomMetricTile(
                label: 'Quotations',
                value: '${_enquiries.length}',
                caption: 'Active enquiries',
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: LoomMetricTile(
                label: 'Invoices',
                value: '${_invoices.length}',
                caption: 'Issued bills',
              ),
            ),
          ],
        ),
        if (mills.isNotEmpty) ...[
          const SizedBox(height: 24),
          LoomSectionHeader(
            eyebrow: 'Collections',
            title: 'Browse by mill',
            actionLabel: 'See all',
            onAction: () => setState(() => _tab = 1),
          ),
          const SizedBox(height: 10),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                for (final m in mills)
                  Padding(
                    padding: const EdgeInsets.only(right: 8),
                    child: ActionChip(
                      label: Text(m),
                      onPressed: () => setState(() {
                        _filterMill = m;
                        _tab = 1;
                      }),
                    ),
                  ),
              ],
            ),
          ),
        ],
        const SizedBox(height: 24),
        LoomSectionHeader(
          eyebrow: 'Arrivals',
          title: 'Recently added fabrics',
          actionLabel: 'Explore',
          onAction: () => setState(() => _tab = 1),
        ),
        const SizedBox(height: 12),
        if (_loading)
          const Row(
            children: [
              Expanded(child: LoomSkeletonBlock(height: 190, radius: 16)),
              SizedBox(width: 12),
              Expanded(child: LoomSkeletonBlock(height: 190, radius: 16)),
            ],
          )
        else if (_catalogue.isEmpty)
          LoomEmptyState(
            icon: Icons.style_outlined,
            title: 'Catalogue awaiting publication',
            subtitle: 'Published fabrics from your linked company will appear here automatically.',
            actionLabel: 'Check verification',
            onAction: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => CustomerPortalOnboardingPage(api: widget.api),
              ),
            ),
          )
        else
          SizedBox(
            height: 215,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              itemCount: _catalogue.take(8).length,
              separatorBuilder: (_, __) => const SizedBox(width: 12),
              itemBuilder: (_, i) => SizedBox(
                width: 170,
                child: _fabricCard(_catalogue[i]),
              ),
            ),
          ),
        if (_recentlyViewed.isNotEmpty) ...[
          const SizedBox(height: 24),
          const LoomSectionHeader(eyebrow: 'History', title: 'Recently viewed'),
          const SizedBox(height: 12),
          SizedBox(
            height: 215,
            child: ListView.separated(
              scrollDirection: Axis.horizontal,
              itemCount: _recentlyViewed.length,
              separatorBuilder: (_, __) => const SizedBox(width: 12),
              itemBuilder: (_, i) => SizedBox(
                width: 170,
                child: _fabricCard(_recentlyViewed[i]),
              ),
            ),
          ),
        ],
      ],
    );
  }

  // ---------------------------------------------------------------------------
  // 2. EXPLORE — Digital Fabric Lookbook & Comparison
  // ---------------------------------------------------------------------------

  Widget _buildExplore() {
    final items = _filteredCatalogue;
    final mills = _catalogue
        .map((e) => e['mill_name']?.toString() ?? '')
        .where((s) => s.isNotEmpty)
        .toSet()
        .toList();

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Lookbook', style: LoomTokens.editorial(context, size: 26)),
              const SizedBox(height: 12),
              TextField(
                onChanged: (v) => setState(() => _search = v),
                decoration: InputDecoration(
                  hintText: 'Search design, mill, colour, weave',
                  prefixIcon: const Icon(Icons.search),
                  suffixIcon: IconButton(
                    icon: const Icon(Icons.tune),
                    onPressed: () => _openFilterSheet(mills),
                  ),
                ),
              ),
              if (_filterMill != null || _filterGrade != null || _inStockOnly) ...[
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  children: [
                    if (_filterMill != null)
                      InputChip(
                        label: Text(_filterMill!),
                        onDeleted: () => setState(() => _filterMill = null),
                      ),
                    if (_filterGrade != null)
                      InputChip(
                        label: Text(_filterGrade!),
                        onDeleted: () => setState(() => _filterGrade = null),
                      ),
                    if (_inStockOnly)
                      InputChip(
                        label: const Text('In stock'),
                        onDeleted: () => setState(() => _inStockOnly = false),
                      ),
                  ],
                ),
              ],
            ],
          ),
        ),
        if (_compareItems.isNotEmpty)
          Container(
            margin: const EdgeInsets.symmetric(horizontal: 20, vertical: 6),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(
              color: LoomTokens.ink,
              borderRadius: BorderRadius.circular(LoomTokens.rMd),
            ),
            child: Row(
              children: [
                Text(
                  '${_compareItems.length}/3 selected',
                  style: const TextStyle(color: Colors.white, fontSize: 13),
                ),
                const Spacer(),
                TextButton(
                  onPressed: () => setState(() => _compareItems.clear()),
                  child: const Text('Clear', style: TextStyle(color: Color(0xFFD4D4D8))),
                ),
                FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: LoomTokens.accent,
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  ),
                  onPressed: _openCompareSheet,
                  child: const Text('Compare'),
                ),
              ],
            ),
          ),
        Expanded(
          child: items.isEmpty
              ? Padding(
                  padding: const EdgeInsets.all(20),
                  child: Center(
                    child: LoomEmptyState(
                      icon: Icons.filter_list_off,
                      title: 'No matching fabrics',
                      subtitle: 'Try clearing filters or wait for new mill releases.',
                      actionLabel: 'Reset filters',
                      onAction: () => setState(() {
                        _search = '';
                        _filterMill = null;
                        _filterGrade = null;
                        _inStockOnly = false;
                      }),
                    ),
                  ),
                )
              : GridView.builder(
                  padding: const EdgeInsets.fromLTRB(20, 8, 20, 24),
                  gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
                    crossAxisCount: 2,
                    mainAxisSpacing: 14,
                    crossAxisSpacing: 14,
                    childAspectRatio: 0.72,
                  ),
                  itemCount: items.length,
                  itemBuilder: (_, i) => _fabricCard(items[i], showCompare: true),
                ),
        ),
      ],
    );
  }

  Widget _fabricCard(Map<String, dynamic> f, {bool showCompare = false}) {
    final id = _fabricId(f);
    final saved = _savedIds.contains(id);
    final compared = _compareItems.any((e) => _fabricId(e) == id);
    final title = (f['design_number'] ?? f['quality_name'] ?? 'Fabric').toString();
    final mill = f['mill_name']?.toString();
    final sub = [f['quality_name'], f['grade']].where((v) => v != null).join(' · ');
    final palette = DynamicColorEngine.instance.fromTextileLabel(
      (f['shade'] ?? f['colour'] ?? '').toString(),
      seedKey: title,
    );
    final units = f['available_units'];

    return GestureDetector(
      onTap: () => _openDetail(f),
      child: Container(
        decoration: BoxDecoration(
          color: LoomTokens.surface,
          borderRadius: BorderRadius.circular(LoomTokens.rLg),
          border: Border.all(color: LoomTokens.border),
          boxShadow: LoomTokens.cardShadow,
        ),
        clipBehavior: Clip.antiAlias,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Stack(
                fit: StackFit.expand,
                children: [
                  Hero(
                    tag: 'fabric-$id',
                    child: EditorialFabricPlaceholder(
                      title: title,
                      subtitle: mill,
                      palette: palette,
                      borderRadius: BorderRadius.zero,
                    ),
                  ),
                  Positioned(
                    top: 6,
                    right: 6,
                    child: Row(
                      children: [
                        if (showCompare)
                          _miniIconBtn(
                            compared ? Icons.check_box : Icons.compare_arrows,
                            () => _toggleCompare(f),
                            active: compared,
                          ),
                        _miniIconBtn(
                          saved ? Icons.bookmark : Icons.bookmark_border,
                          () => _toggleSave(f),
                          active: saved,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.all(10),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    sub.isEmpty ? (mill ?? 'Textile') : sub,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                  ),
                  if (units != null) ...[
                    const SizedBox(height: 2),
                    Text(
                      '$units available',
                      style: TextStyle(fontSize: 11, color: palette.accent, fontWeight: FontWeight.w600),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _miniIconBtn(IconData icon, VoidCallback onTap, {bool active = false}) {
    return Padding(
      padding: const EdgeInsets.only(left: 4),
      child: Material(
        color: active ? LoomTokens.ink : Colors.white.withValues(alpha: 0.88),
        shape: const CircleBorder(),
        child: InkWell(
          customBorder: const CircleBorder(),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.all(6),
            child: Icon(icon, size: 15, color: active ? Colors.white : LoomTokens.ink),
          ),
        ),
      ),
    );
  }

  void _openFilterSheet(List<String> mills) {
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      backgroundColor: LoomTokens.surface,
      builder: (ctx) => StatefulBuilder(
        builder: (c, setSheet) => Padding(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 28),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Filter lookbook', style: LoomTokens.editorial(c, size: 22)),
              const SizedBox(height: 14),
              SwitchListTile(
                contentPadding: EdgeInsets.zero,
                title: const Text('Available stock only'),
                value: _inStockOnly,
                onChanged: (v) => setSheet(() => _inStockOnly = v),
              ),
              if (mills.isNotEmpty) ...[
                const SizedBox(height: 8),
                const Text('Mill', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  children: [
                    for (final m in mills)
                      ChoiceChip(
                        label: Text(m),
                        selected: _filterMill == m,
                        onSelected: (sel) => setSheet(() => _filterMill = sel ? m : null),
                      ),
                  ],
                ),
              ],
              const SizedBox(height: 18),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: () {
                    setState(() {});
                    Navigator.of(ctx).pop();
                  },
                  child: const Text('Apply filters'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openCompareSheet() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      showDragHandle: true,
      backgroundColor: LoomTokens.surface,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Compare fabrics', style: LoomTokens.editorial(ctx, size: 22)),
            const SizedBox(height: 14),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: DataTable(
                columns: [
                  const DataColumn(label: Text('Attribute')),
                  for (final f in _compareItems)
                    DataColumn(label: Text((f['design_number'] ?? 'Item').toString())),
                ],
                rows: [
                  for (final field in const [
                    ('Mill', 'mill_name'),
                    ('Quality', 'quality_name'),
                    ('Grade', 'grade'),
                    ('Stock', 'available_units'),
                  ])
                    DataRow(
                      cells: [
                        DataCell(Text(field.$1, style: const TextStyle(fontWeight: FontWeight.w600))),
                        for (final f in _compareItems)
                          DataCell(Text(f[field.$2]?.toString() ?? '—')),
                      ],
                    ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // 3. SAVED — Collections & Recently Viewed
  // ---------------------------------------------------------------------------

  Widget _buildSaved() {
    final savedItems = _catalogue.where((f) => _savedIds.contains(_fabricId(f))).toList();
    return ListView(
      padding: const EdgeInsets.all(20),
      children: [
        Text('Saved fabrics', style: LoomTokens.editorial(context, size: 26)),
        const SizedBox(height: 14),
        if (savedItems.isEmpty)
          LoomEmptyState(
            icon: Icons.bookmark_border,
            title: 'No saved fabrics yet',
            subtitle: 'Bookmark designs from the lookbook for quick repeat ordering.',
            actionLabel: 'Browse lookbook',
            onAction: () => setState(() => _tab = 1),
          )
        else
          GridView.builder(
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 2,
              mainAxisSpacing: 14,
              crossAxisSpacing: 14,
              childAspectRatio: 0.72,
            ),
            itemCount: savedItems.length,
            itemBuilder: (_, i) => _fabricCard(savedItems[i]),
          ),
      ],
    );
  }

  // ---------------------------------------------------------------------------
  // 4. ORDERS — Multi-Fabric Quotations, Tracking & Invoices
  // ---------------------------------------------------------------------------

  Widget _buildOrders() {
    return ListView(
      padding: const EdgeInsets.all(20),
      children: [
        Text('Orders & quotations', style: LoomTokens.editorial(context, size: 26)),
        const SizedBox(height: 14),
        if (_quoteBag.isNotEmpty) ...[
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    'Quotation bag (${_quoteBag.length})',
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 8),
                  for (final item in _quoteBag)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 4),
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              '${item.fabric['design_number'] ?? 'Fabric'} · ${item.qty} ${item.unit}',
                            ),
                          ),
                          IconButton(
                            icon: const Icon(Icons.close, size: 18),
                            onPressed: () => setState(() => _quoteBag.remove(item)),
                          ),
                        ],
                      ),
                    ),
                  const SizedBox(height: 10),
                  FilledButton(
                    style: FilledButton.styleFrom(backgroundColor: LoomTokens.accent),
                    onPressed: _submitQuoteBag,
                    child: const Text('Submit quotation request'),
                  ),
                ],
              ),
            ),
          ),
          const SizedBox(height: 16),
        ],
        const LoomSectionHeader(eyebrow: 'Pipeline', title: 'Tracking timeline'),
        const SizedBox(height: 10),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: LoomOrderTimeline(
              steps: [
                (
                  label: 'Quotation requested',
                  subtitle: '${_enquiries.length} enquiry record(s)',
                  done: _enquiries.isNotEmpty,
                  active: _enquiries.isEmpty,
                ),
                (
                  label: 'Sales order & dispatch',
                  subtitle: 'Tracked from approved orders',
                  done: _invoices.isNotEmpty,
                  active: _enquiries.isNotEmpty && _invoices.isEmpty,
                ),
                (
                  label: 'Invoice issued',
                  subtitle: '${_invoices.length} invoice(s)',
                  done: _invoices.isNotEmpty,
                  active: false,
                ),
                (
                  label: 'Payment settled',
                  subtitle: '${_payments.length} receipt(s) recorded',
                  done: _payments.isNotEmpty,
                  active: false,
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 18),
        const LoomSectionHeader(eyebrow: 'History', title: 'Enquiries & quotations'),
        const SizedBox(height: 10),
        if (_enquiries.isEmpty)
          const LoomEmptyState(
            icon: Icons.inventory_outlined,
            title: 'No enquiries yet',
            subtitle: 'Request a quotation from any fabric in the lookbook.',
          )
        else
          for (final enq in _enquiries)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Card(
                child: ListTile(
                  title: Text(enq['source_reference']?.toString() ?? 'Enquiry'),
                  subtitle: Text(enq['created_at']?.toString() ?? ''),
                  trailing: LoomStatusPill(label: enq['status']?.toString() ?? 'OPEN'),
                ),
              ),
            ),
      ],
    );
  }

  // ---------------------------------------------------------------------------
  // 5. ACCOUNT — Financial Overview, Verification & Security
  // ---------------------------------------------------------------------------

  Widget _buildAccount() {
    final user = widget.api.currentUser;
    final emailOk = _verification?['email_verified'] == true;
    final phoneOk = _verification?['phone_verified'] == true;
    final mfaOk = _verification?['mfa_enabled'] == true;

    return ListView(
      padding: const EdgeInsets.all(20),
      children: [
        Text('Account', style: LoomTokens.editorial(context, size: 26)),
        const SizedBox(height: 4),
        Text(
          user?['email']?.toString() ?? '',
          style: const TextStyle(color: LoomTokens.textSecondary),
        ),
        const SizedBox(height: 18),
        Row(
          children: [
            Expanded(child: LoomMetricTile(label: 'Invoices', value: '${_invoices.length}')),
            const SizedBox(width: 12),
            Expanded(child: LoomMetricTile(label: 'Payments', value: '${_payments.length}')),
          ],
        ),
        const SizedBox(height: 18),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Verification status',
                  style: TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
                ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    LoomStatusPill(
                      label: emailOk ? 'Email verified' : 'Email pending',
                      tone: emailOk ? LoomStatusTone.success : LoomStatusTone.warning,
                    ),
                    LoomStatusPill(
                      label: phoneOk ? 'Mobile verified' : 'Mobile pending',
                      tone: phoneOk ? LoomStatusTone.success : LoomStatusTone.warning,
                    ),
                    LoomStatusPill(
                      label: mfaOk ? 'MFA enabled' : 'MFA required',
                      tone: mfaOk ? LoomStatusTone.success : LoomStatusTone.warning,
                    ),
                  ],
                ),
                const SizedBox(height: 14),
                OutlinedButton(
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => CustomerPortalOnboardingPage(api: widget.api),
                    ),
                  ),
                  child: const Text('Manage verification & MFA'),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 14),
        Card(
          child: Column(
            children: [
              SwitchListTile(
                title: const Text('Email notifications'),
                subtitle: const Text('Invoices, receipts & statements'),
                value: _emailNotifs,
                onChanged: (v) => setState(() => _emailNotifs = v),
              ),
              const Divider(height: 1),
              SwitchListTile(
                title: const Text('Dispatch updates'),
                subtitle: const Text('Order shipment & LR notifications'),
                value: _dispatchNotifs,
                onChanged: (v) => setState(() => _dispatchNotifs = v),
              ),
            ],
          ),
        ),
        const SizedBox(height: 18),
        OutlinedButton.icon(
          icon: const Icon(Icons.logout),
          label: const Text('Sign out'),
          onPressed: () async {
            await widget.api.logout();
            if (!mounted) return;
            Navigator.of(context).pushAndRemoveUntil(
              MaterialPageRoute(builder: (_) => const LoginPage()),
              (_) => false,
            );
          },
        ),
      ],
    );
  }
}
