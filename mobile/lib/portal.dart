import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';
import 'api_client.dart';
import 'experience.dart';

class BuyerPortal extends StatefulWidget {
  const BuyerPortal(
      {super.key,
      required this.api,
      required this.name,
      required this.signOut,
      this.preview = false});
  final LoomStackApi api;
  final String name;
  final VoidCallback signOut;
  final bool preview;
  @override
  State<BuyerPortal> createState() => _BuyerPortalState();
}

class _BuyerPortalState extends State<BuyerPortal> {
  int tab = 0, revision = 0;
  bool loading = true;
  String? error;
  String query = '';
  List<Map<String, dynamic>> rows = [];
  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    final ticket = ++revision;
    setState(() {
      loading = true;
      error = null;
      rows = [];
    });
    if (tab == 4) {
      setState(() => loading = false);
      return;
    }
    try {
      final data = await widget.api
          .getList([
            'portal/catalogue',
            'portal/catalogue',
            'catalogue/favourites',
            'sales/enquiries'
          ][tab])
          .timeout(const Duration(seconds: 16));
      if (mounted && ticket == revision)
        setState(() {
          rows = data.map((x) => Map<String, dynamic>.from(x as Map)).toList();
          loading = false;
        });
    } catch (_) {
      if (mounted && ticket == revision)
        setState(() {
          loading = false;
          error =
              'Unable to load this workspace. Check your connection and access.';
        });
    }
  }

  void select(int index) {
    setState(() {
      tab = index;
      query = '';
    });
    load();
  }

  Future<void> ask(Map<String, dynamic> item) async {
    final sent = await showModalBottomSheet<bool>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) =>
            RequestSheet(api: widget.api, item: item, preview: widget.preview));
    if (mounted && sent == true) select(3);
  }

  bool saving = false;
  Future<void> favourite(String id, bool remove) async {
    if (saving) return;
    setState(() => saving = true);
    try {
      final data = remove
          ? await widget.api.removeFavourite(id)
          : await widget.api
              .post('catalogue/favourites', {'catalogue_product_id': id});
      if (data['status'] != (remove ? 'REMOVED' : 'FAVOURITE'))
        throw const FormatException();
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(remove
              ? 'Removed from saved designs'
              : 'Saved to your shortlist')));
      if (tab == 2) load();
    } catch (_) {
      if (mounted)
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text('Could not confirm the change. Refresh and retry.')));
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = rows
        .where((x) => [
              'design_name',
              'design_number',
              'quality_name',
              'mill_name'
            ].any((k) => x[k].toString().toLowerCase().contains(query)))
        .toList();
    return Scaffold(
        appBar: AppBar(title: Text(widget.name), actions: [
          IconButton(
              tooltip: 'Refresh',
              onPressed: load,
              icon: const Icon(Icons.refresh))
        ]),
        bottomNavigationBar: NavigationBar(
            selectedIndex: tab,
            onDestinationSelected: select,
            destinations: const [
              NavigationDestination(
                  icon: Icon(Icons.home_outlined), label: 'Home'),
              NavigationDestination(
                  icon: Icon(Icons.grid_view), label: 'Fabrics'),
              NavigationDestination(
                  icon: Icon(Icons.favorite_border), label: 'Saved'),
              NavigationDestination(
                  icon: Icon(Icons.chat_bubble_outline), label: 'Enquiries'),
              NavigationDestination(
                  icon: Icon(Icons.person_outline), label: 'Account')
            ]),
        body: SafeArea(
            child: AnimatedSwitcher(
                duration: MediaQuery.disableAnimationsOf(context)
                    ? Duration.zero
                    : const Duration(milliseconds: 280),
                child: RefreshIndicator(
                    key: ValueKey(tab),
                    onRefresh: load,
                    child: ListView(
                        physics: const AlwaysScrollableScrollPhysics(),
                        padding: const EdgeInsets.all(18),
                        children: [
                          if (tab == 0)
                            WeaveHero(
                                kicker: widget.preview
                                    ? 'Preview / Sample data'
                                    : 'Customer showroom',
                                title: 'Fabric edit',
                                caption:
                                    'Find a design and ask the team about supply.',
                                action: 'Browse fabrics',
                                onTap: () => select(1)),
                          const SizedBox(height: 16),
                          Text(
                              [
                                'Featured designs',
                                'Fabric catalogue',
                                'Saved designs',
                                'My enquiries',
                                'My account'
                              ][tab],
                              style: const TextStyle(
                                  fontSize: 23, fontWeight: FontWeight.bold)),
                          const SizedBox(height: 12),
                          if (tab == 1)
                            TextField(
                                decoration: const InputDecoration(
                                    prefixIcon: Icon(Icons.search),
                                    hintText: 'Design, mill or quality'),
                                onChanged: (s) => setState(
                                    () => query = s.trim().toLowerCase())),
                          if (tab < 3)
                            const Padding(
                                padding: EdgeInsets.symmetric(vertical: 12),
                                child: Text(
                                    'Availability needs confirmation. Saving or requesting a design does not reserve it.')),
                          if (tab == 4) ...[
                            ListTile(
                                leading: const Icon(Icons.business),
                                title: Text(widget.name),
                                subtitle: const Text('Customer workspace')),
                            FilledButton(
                                onPressed: widget.signOut,
                                child: const Text('Sign out'))
                          ] else if (loading)
                            const LinearProgressIndicator()
                          else if (error != null) ...[
                            Text(error!),
                            TextButton(
                                onPressed: load, child: const Text('Try again'))
                          ] else if (items.isEmpty)
                            const Text('No matching records.')
                          else
                            for (final item
                                in items.take(tab == 0 ? 4 : items.length)) ...[
                              if (tab == 3)
                                Card(
                                    child: ListTile(
                                        leading:
                                            const Icon(Icons.forum_outlined),
                                        title: Text(
                                            'Enquiry ${item['enquiry_id'].toString().split('-').first}'),
                                        subtitle: Text('${item['status']}')))
                              else if (tab == 2)
                                Card(
                                    child: ListTile(
                                        title: Text((item['description'] ??
                                                'Saved fabric')
                                            .toString()),
                                        trailing: IconButton(
                                            tooltip: 'Remove favourite',
                                            onPressed: saving
                                                ? null
                                                : () => favourite(
                                                    item['catalogue_product_id']
                                                        .toString(),
                                                    true),
                                            icon: const Icon(Icons.favorite))))
                              else
                                Card(
                                    clipBehavior: Clip.antiAlias,
                                    child: Column(children: [
                                      Container(
                                          height: 92,
                                          decoration: BoxDecoration(
                                              gradient: LinearGradient(
                                                  colors: widget.preview
                                                      ? const [
                                                          [
                                                            Color(0xff123437),
                                                            Color(0xff308d79)
                                                          ],
                                                          [
                                                            Color(0xff373052),
                                                            Color(0xff807bad)
                                                          ],
                                                          [
                                                            Color(0xff632239),
                                                            Color(0xffd57c66)
                                                          ]
                                                        ][items.indexOf(item) %
                                                          3]
                                                      : [
                                                          Theme.of(context)
                                                              .colorScheme
                                                              .primary,
                                                          Theme.of(context)
                                                              .colorScheme
                                                              .tertiary
                                                        ])),
                                          foregroundDecoration: widget.preview
                                              ? const _SampleWeave()
                                              : null,
                                          alignment: Alignment.centerLeft,
                                          padding: const EdgeInsets.all(16),
                                          child: Text(
                                              '${item['design_number']}',
                                              style: const TextStyle(
                                                  color: Colors.white,
                                                  fontSize: 22,
                                                  fontWeight:
                                                      FontWeight.bold))),
                                      ListTile(
                                          title: Text((item['design_name'] ??
                                                  item['design_number'])
                                              .toString()),
                                          subtitle: Text([
                                            item['mill_name'],
                                            item['quality_name']
                                          ].whereType<String>().join(' · ')),
                                          trailing: item['catalogue_product_id'] == null
                                              ? null
                                              : IconButton(
                                                  tooltip: 'Save design',
                                                  onPressed: saving
                                                      ? null
                                                      : () => favourite(
                                                          item['catalogue_product_id']
                                                              .toString(),
                                                          false),
                                                  icon: const Icon(
                                                      Icons.favorite_border))),
                                      Padding(
                                          padding: const EdgeInsets.fromLTRB(
                                              12, 0, 12, 12),
                                          child: FilledButton.tonal(
                                              onPressed: () => ask(item),
                                              child: const Text(
                                                  'Request availability')))
                                    ])),
                              const SizedBox(height: 8)
                            ]
                        ])))));
  }
}

class RequestSheet extends StatefulWidget {
  const RequestSheet(
      {super.key,
      required this.api,
      required this.item,
      required this.preview});
  final LoomStackApi api;
  final Map<String, dynamic> item;
  final bool preview;
  @override
  State<RequestSheet> createState() => _RequestSheetState();
}

class _RequestSheetState extends State<RequestSheet> {
  final amount = TextEditingController();
  String unit = 'METRE', key = const Uuid().v4();
  String? error;
  bool busy = false, review = false;
  @override
  void dispose() {
    amount.dispose();
    super.dispose();
  }

  Future<void> submit() async {
    final raw = amount.text.trim();
    final value = double.tryParse(raw);
    if (!RegExp(r'^\d+(\.\d+)?$').hasMatch(raw) ||
        value == null ||
        !value.isFinite ||
        value <= 0 ||
        (unit != 'METRE' && value % 1 != 0)) {
      setState(() =>
          error = 'Enter a positive amount. Rolls and takas must be whole.');
      return;
    }
    if (!review) {
      setState(() {
        review = true;
        error = null;
      });
      return;
    }
    if (widget.preview) return;
    setState(() => busy = true);
    try {
      final result = await widget.api.post(
          'sales/enquiries',
          {
            'design_id': widget.item['design_id'],
            'quantity': raw,
            'unit': unit
          },
          idempotencyKey: key);
      if (result['enquiry_id'] == null) throw const FormatException();
      if (mounted) Navigator.pop(context, true);
    } catch (_) {
      if (mounted)
        setState(() {
          busy = false;
          error = 'No confirmation received. Check enquiries before retrying.';
        });
    }
  }

  @override
  Widget build(BuildContext context) => PopScope(
      canPop: !busy,
      child: SafeArea(
          child: SingleChildScrollView(
              padding: EdgeInsets.fromLTRB(
                  20, 0, 20, MediaQuery.viewInsetsOf(context).bottom + 20),
              child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text('Design ${widget.item["design_number"]}',
                        style: Theme.of(context).textTheme.titleLarge),
                    const SizedBox(height: 14),
                    if (!review) ...[
                      TextField(
                          controller: amount,
                          onChanged: (_) => key = const Uuid().v4(),
                          keyboardType: const TextInputType.numberWithOptions(
                              decimal: true),
                          decoration:
                              const InputDecoration(labelText: 'Quantity')),
                      const SizedBox(height: 12),
                      SegmentedButton<String>(
                          segments: const [
                            ButtonSegment(
                                value: 'METRE', label: Text('Metres')),
                            ButtonSegment(value: 'ROLL', label: Text('Rolls')),
                            ButtonSegment(value: 'TAKA', label: Text('Takas'))
                          ],
                          selected: {
                            unit
                          },
                          onSelectionChanged: (s) => setState(() {
                                unit = s.first;
                                key = const Uuid().v4();
                              }))
                    ] else ...[
                      Text('${amount.text} $unit · Availability request only'),
                      TextButton(
                          onPressed: busy
                              ? null
                              : () => setState(() => review = false),
                          child: const Text('Edit quantity'))
                    ],
                    if (error != null)
                      Text(error!,
                          style: TextStyle(
                              color: Theme.of(context).colorScheme.error)),
                    const SizedBox(height: 12),
                    FilledButton(
                        onPressed:
                            busy || review && widget.preview ? null : submit,
                        child: Text(!review
                            ? 'Review enquiry'
                            : widget.preview
                                ? 'Preview only · Not sent'
                                : busy
                                    ? 'Sending…'
                                    : 'Send enquiry'))
                  ]))));
}

// Decorative checks on the preview fixtures only, never on real inventory.
class _SampleWeave extends Decoration {
  const _SampleWeave();
  @override
  BoxPainter createBoxPainter([VoidCallback? onChanged]) => _CheckPainter();
}

class _CheckPainter extends BoxPainter {
  @override
  void paint(Canvas canvas, Offset offset, ImageConfiguration config) {
    final size = config.size!;
    canvas.save();
    canvas.translate(offset.dx, offset.dy);
    canvas.clipRect(
        Rect.fromLTWH(size.width * .52, 0, size.width * .48, size.height));
    for (int i = -5; i < 27; i++) {
      final pen = Paint()
        ..strokeWidth = (i % 3 == 0 ? 6 : 1)
        ..color = const Color(0x50fff1bd);
      final d = i * 12.0;
      canvas.drawLine(Offset(size.width - d, 0),
          Offset(size.width - d - 42, size.height), pen);
      canvas.drawLine(
          Offset(size.width, d), Offset(size.width * .5, d - 38), pen);
    }
    canvas.restore();
  }
}
