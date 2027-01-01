// ignore: deprecated_member_use -- keep compatibility with Flutter stable material widgets.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';
import 'package:image_picker/image_picker.dart';

import 'accounting_screens.dart';
import 'api_client.dart';
import 'portal_onboarding_screens.dart';
import 'storage_service.dart';

void main() {
  runApp(const LoomStackApp());
}

class LoomStackApp extends StatelessWidget {
  const LoomStackApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'LoomStack',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF243B53)),
        useMaterial3: true,
        scaffoldBackgroundColor: const Color(0xFFF5F7FA),
        inputDecorationTheme: const InputDecorationTheme(filled: true, border: OutlineInputBorder()),
      ),
      home: const LoginPage(),
    );
  }
}

class LoginPage extends StatefulWidget {
  const LoginPage({super.key});

  @override
  State<LoginPage> createState() => _LoginPageState();
}

class _LoginPageState extends State<LoginPage> {
  final _email = TextEditingController();
  final _password = TextEditingController();
  late final LoomStackApi _api;
  List<dynamic> _companies = [];
  bool _loading = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    const baseUrl = String.fromEnvironment(
      'API_BASE_URL',
      defaultValue: 'http://10.0.2.2:5000',
    );
    _api = LoomStackApi(baseUrl: baseUrl);
  }

  @override
  void dispose() {
    _email.dispose();
    _password.dispose();
    super.dispose();
  }

  Future<void> _login() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final data = await _api.login(
        email: _email.text.trim(),
        password: _password.text,
      );
      if (!mounted) return;
      _password.clear();
      setState(() {
        _companies = data['companies'] is List
            ? List<dynamic>.from(data['companies'] as List)
            : <dynamic>[];
      });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _selectCompany(Map<String, dynamic> company) {
    _api.companyId = company['company_id']?.toString();
    _api.tenantId = company['tenant_id']?.toString() ?? const String.fromEnvironment(
      'LOOMSTACK_TENANT_ID',
      defaultValue: '',
    );
    if (_api.tenantId?.isEmpty ?? true) {
      _api.tenantId = null;
    }
    Navigator.of(context).pushReplacement(
      MaterialPageRoute(builder: (_) => DashboardPage(api: _api)),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('LoomStack')),
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 480),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Text(
                  _companies.isEmpty ? 'Sign in' : 'Choose workspace',
                  style: Theme.of(context).textTheme.headlineMedium,
                ),
                const SizedBox(height: 16),
                if (_companies.isEmpty) ...[
                  TextField(
                    controller: _email,
                    keyboardType: TextInputType.emailAddress,
                    decoration: const InputDecoration(
                      labelText: 'Email',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 12),
                  TextField(
                    controller: _password,
                    obscureText: true,
                    decoration: const InputDecoration(
                      labelText: 'Password',
                      border: OutlineInputBorder(),
                    ),
                  ),
                  const SizedBox(height: 16),
                  FilledButton(
                    onPressed: _loading ? null : _login,
                    child: Text(_loading ? 'Signing in…' : 'Sign in'),
                  ),
                  const SizedBox(height: 8),
                  TextButton(
                    onPressed: () {
                      Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => CustomerPortalOnboardingPage(api: _api),
                        ),
                      );
                    },
                    child: const Text('Customer portal onboarding / claim'),
                  ),
                ] else
                  for (final value in _companies)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 12),
                      child: FilledButton(
                        onPressed: () => _selectCompany(
                          Map<String, dynamic>.from(value as Map),
                        ),
                        child: Text(
                          value['display_name']?.toString() ??
                              value['company_code']?.toString() ??
                              'Company',
                        ),
                      ),
                    ),
                if (_error != null) ...[
                  const SizedBox(height: 12),
                  Text(_error!, style: const TextStyle(color: Colors.red)),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class DashboardPage extends StatefulWidget {
  const DashboardPage({required this.api, super.key});

  final LoomStackApi api;

  @override
  State<DashboardPage> createState() => _DashboardPageState();
}

class _DashboardPageState extends State<DashboardPage> {
  Map<String, int> _counts = {};
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _error = null);
    try {
      final mills = await widget.api.getList('mills');
      final suppliers = await widget.api.getList('suppliers');
      final customers = await widget.api.getList('customers');
      final orders = await widget.api.getList('procurement/orders');
      final inventory = await widget.api.getList('inventory/availability');
      if (!mounted) return;
      setState(() {
        _counts = {
          'Mills': mills.length,
          'Suppliers': suppliers.length,
          'Customers': customers.length,
          'Purchase orders': orders.length,
          'Inventory designs': inventory.length,
        };
      });
    } catch (error) {
      setState(() => _error = error.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    final modules = <Map<String, dynamic>>[
      {'label': 'Accounting hub', 'endpoint': 'accounting/v2/capabilities', 'title': 'Accounting'},
      {'label': 'Chart of accounts', 'endpoint': 'accounting/v2/accounts', 'title': 'Chart of accounts'},
      {'label': 'Accounting journals', 'endpoint': 'accounting/v2/journals', 'title': 'Accounting journals'},
      {'label': 'Customers', 'endpoint': 'customers', 'title': 'Customers'},
      {'label': 'Suppliers', 'endpoint': 'suppliers', 'title': 'Suppliers'},
      {'label': 'Mills', 'endpoint': 'mills', 'title': 'Mills'},
      {
        'label': 'Procurement',
        'endpoint': 'procurement/orders',
        'title': 'Purchase orders',
      },
      {
        'label': 'Receiving',
        'endpoint': 'inventory/availability',
        'title': 'Inventory availability',
      },
      {
        'label': 'Inventory ledger',
        'endpoint': 'inventory/movements',
        'title': 'Stock movement ledger',
      },
      {
        'label': 'Sales orders',
        'endpoint': 'sales/orders',
        'title': 'Sales orders',
      },
      {
        'label': 'Dispatch',
        'endpoint': 'dispatches',
        'title': 'Dispatch tracking',
      },
      {
        'label': 'Invoices',
        'endpoint': 'sales/invoices',
        'title': 'Sales invoices',
      },
      {
        'label': 'Catalogue',
        'endpoint': 'catalogue/designs',
        'title': 'Fabric catalogue',
      },
      {
        'label': 'OCR',
        'endpoint': 'ocr/jobs',
        'title': 'OCR and document review',
      },
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('LoomStack dashboard'),
        actions: [
          IconButton(onPressed: _load, icon: const Icon(Icons.refresh)),
          IconButton(
            tooltip: 'Sign out',
            icon: const Icon(Icons.logout),
            onPressed: () {
              widget.api.clearSession();
              Navigator.of(context).pushAndRemoveUntil(
                MaterialPageRoute(builder: (_) => const LoginPage()),
                (_) => false,
              );
            },
          ),
          IconButton(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => StorageManagementPage(api: widget.api),
              ),
            ),
            icon: const Icon(Icons.storage),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            if (_error != null)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(16),
                  child: Text(
                    _error!,
                    style: const TextStyle(color: Colors.red),
                  ),
                ),
              ),
            Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                gradient: const LinearGradient(colors: [Color(0xFF243B53), Color(0xFF147D92)]),
                borderRadius: BorderRadius.circular(24),
              ),
              child: const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(Icons.dashboard_outlined, color: Colors.white, size: 32),
                  SizedBox(height: 12),
                  Text('Your textile workspace', style: TextStyle(color: Colors.white, fontSize: 25, fontWeight: FontWeight.bold)),
                  SizedBox(height: 8),
                  Text('Manage operations, inventory and accounts', style: TextStyle(color: Colors.white70)),
                ],
              ),
            ),
            const SizedBox(height: 16),
            Wrap(
              spacing: 12,
              runSpacing: 12,
              children: [
                for (final entry in _counts.entries)
                  SizedBox(
                    width: 160,
                    child: Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '${entry.value}',
                              style: Theme.of(context).textTheme.headlineSmall,
                            ),
                            const SizedBox(height: 6),
                            Text(entry.key),
                          ],
                        ),
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 16),
            for (final module in modules)
              ListTile(
                leading: const Icon(Icons.folder_outlined),
                title: Text(module['label'] as String),
                trailing: const Icon(Icons.chevron_right),
                onTap: () {
                  Navigator.of(context).push(
                    MaterialPageRoute(
                      builder: (_) => module['label'] == 'Accounting hub'
                          ? MobileAccountingHubPage(api: widget.api)
                          : module['label'] == 'Sales orders'
                          ? SalesWorkflowPage(api: widget.api)
                          : module['label'] == 'Procurement'
                              ? MobileProcurementPage(api: widget.api)
                          : module['label'] == 'Receiving'
                              ? ReceivingWorkflowPage(api: widget.api)
                              : module['label'] == 'Dispatch'
                                  ? MobileDispatchPage(api: widget.api)
                                  : module['label'] == 'OCR'
                                      ? OcrWorkflowPage(api: widget.api)
                              : ApiListPage(
                              api: widget.api,
                              title: module['title'] as String,
                              endpoint: module['endpoint'] as String,
                            ),
                    ),
                  );
                },
              ),
          ],
        ),
      ),
    );
  }
}

class MobileProcurementPage extends StatefulWidget {
  const MobileProcurementPage({required this.api, super.key});
  final LoomStackApi api;
  @override
  State<MobileProcurementPage> createState() => _MobileProcurementPageState();
}

class _MobileProcurementPageState extends State<MobileProcurementPage> {
  List<dynamic> _mills = [];
  List<dynamic> _suppliers = [];
  List<dynamic> _designs = [];
  List<dynamic> _orders = [];
  String? _millId;
  String? _supplierId;
  String? _designId;
  String _unit = 'TAKA';
  final _poNumber = TextEditingController();
  final _quantity = TextEditingController(text: '1');
  final _description = TextEditingController();
  final _rate = TextEditingController(text: '0');
  String? _error;
  String? _message;
  bool _busy = false;

  @override
  void initState() { super.initState(); _load(); }
  @override
  void dispose() { _poNumber.dispose(); _quantity.dispose(); _description.dispose(); _rate.dispose(); super.dispose(); }

  Future<void> _load() async {
    try {
      final result = await Future.wait([
        widget.api.getList('mills'), widget.api.getList('suppliers'),
        widget.api.getList('catalogue/designs'), widget.api.getList('procurement/orders'),
      ]);
      if (mounted) setState(() { _mills = result[0]; _suppliers = result[1]; _designs = result[2]; _orders = result[3]; });
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
  }

  Future<void> _create() async {
    final mill = _mills.cast<Map>().where((row) => row['mill_id']?.toString() == _millId).firstOrNull;
    final design = _designs.cast<Map>().where((row) => row['design_id']?.toString() == _designId).firstOrNull;
    final qty = double.tryParse(_quantity.text);
    final rate = double.tryParse(_rate.text) ?? 0;
    if (mill == null || design == null || _supplierId == null || _poNumber.text.trim().isEmpty || qty == null || qty <= 0 || _description.text.trim().isEmpty) {
      setState(() => _error = 'Mill, supplier, canonical design, PO number, description and positive quantity are required.'); return;
    }
    if ((_unit == 'TAKA' || _unit == 'ROLL') && qty != qty.roundToDouble()) {
      setState(() => _error = 'Taka and roll quantities must be whole counts.'); return;
    }
    final line = <String, dynamic>{'design_id': _designId, 'raw_description': _description.text.trim(), 'unit_code': _unit, 'rate': rate};
    if (_unit == 'TAKA') line['requested_taka_count'] = qty.toInt();
    if (_unit == 'ROLL') line['requested_roll_count'] = qty.toInt();
    if (_unit == 'METRE') line['requested_metres'] = qty;
    setState(() { _busy = true; _error = null; _message = null; });
    try {
      final result = await widget.api.post('procurement/orders', {
        'mill_id': _millId, 'supplier_id': _supplierId,
        'po_number': _poNumber.text.trim(), 'lines': [line],
      }, idempotencyKey: const Uuid().v4());
      setState(() => _message = 'Purchase order ${result['po_number']} saved as ${result['status']}.');
      await _load();
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  Future<void> _approve(String id) async {
    setState(() => _busy = true);
    try { await widget.api.post('procurement/orders/$id/approve', {}, idempotencyKey: const Uuid().v4()); await _load(); }
    catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  @override
  Widget build(BuildContext context) {
    final selectedMill = _mills.where((row) => row['mill_id']?.toString() == _millId).firstOrNull;
    final millName = selectedMill?['mill_name']?.toString() ?? '';
    final canPurchase = !{'Cadini', 'Jtex'}.contains(millName);
    final availableSuppliers = millName == 'Raymond'
        ? _suppliers.where((row) => row['supplier_name'] == 'Modern Creation').toList()
        : _suppliers;
    final availableDesigns = _designs.where((row) => row['mill_name'] == millName).toList();
    return Scaffold(appBar: AppBar(title: const Text('Mill purchase orders')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        DropdownButtonFormField<String>(initialValue: _millId, decoration: const InputDecoration(labelText: 'Mill'), items: _mills.map((row) => DropdownMenuItem<String>(value: row['mill_id']?.toString(), enabled: !{'Cadini', 'Jtex'}.contains(row['mill_name']), child: Text('${row['mill_name']}${{'Cadini', 'Jtex'}.contains(row['mill_name']) ? ' · existing stock only' : ''}'))).toList(), onChanged: (value) => setState(() { _millId = value; _supplierId = null; _designId = null; })),
        DropdownButtonFormField<String>(initialValue: _supplierId, decoration: const InputDecoration(labelText: 'Supplier'), items: availableSuppliers.map((row) => DropdownMenuItem<String>(value: row['supplier_id']?.toString(), child: Text(row['supplier_name'].toString()))).toList(), onChanged: (value) => setState(() => _supplierId = value)),
        DropdownButtonFormField<String>(initialValue: _designId, decoration: const InputDecoration(labelText: 'Canonical mill design'), items: availableDesigns.map((row) => DropdownMenuItem<String>(value: row['design_id']?.toString(), child: Text('${row['design_number'] ?? row['design_name']} · ${row['quality_name']}'))).toList(), onChanged: (value) => setState(() => _designId = value)),
        TextField(controller: _poNumber, decoration: const InputDecoration(labelText: 'PO number')),
        TextField(controller: _description, decoration: const InputDecoration(labelText: 'Fabric quality and shade description')),
        DropdownButtonFormField<String>(initialValue: _unit, decoration: const InputDecoration(labelText: 'Quantity basis'), items: const [DropdownMenuItem(value: 'TAKA', child: Text('Taka')), DropdownMenuItem(value: 'ROLL', child: Text('Roll')), DropdownMenuItem(value: 'METRE', child: Text('Metres'))], onChanged: (value) => setState(() => _unit = value ?? 'TAKA')),
        TextField(controller: _quantity, keyboardType: const TextInputType.numberWithOptions(decimal: true), decoration: const InputDecoration(labelText: 'Quantity')),
        TextField(controller: _rate, keyboardType: const TextInputType.numberWithOptions(decimal: true), decoration: const InputDecoration(labelText: 'Rate')),
        const SizedBox(height: 12), FilledButton(onPressed: _busy || !canPurchase ? null : _create, child: const Text('Create mill purchase order')),
        if (!canPurchase) const Text('New purchases are disabled for this mill; existing stock remains available.'),
        if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
        if (_message != null) Text(_message!),
        const Divider(height: 32), const Text('Purchase orders'),
        for (final row in _orders) ListTile(title: Text('${row['po_number']} · ${row['status']}'), subtitle: Text(row['po_id'].toString()), trailing: row['status'] == 'DRAFT' ? IconButton(onPressed: _busy ? null : () => _approve(row['po_id'].toString()), icon: const Icon(Icons.check_circle_outline)) : null),
      ]),
    );
  }
}

class ReceivingWorkflowPage extends StatefulWidget {
  const ReceivingWorkflowPage({required this.api, super.key});
  final LoomStackApi api;
  @override
  State<ReceivingWorkflowPage> createState() => _ReceivingWorkflowPageState();
}

class _ReceivingWorkflowPageState extends State<ReceivingWorkflowPage> {
  List<dynamic> _orders = [];
  Map<String, dynamic>? _detail;
  String? _orderId;
  String? _poLineId;
  final _acceptedTakas = TextEditingController(text: '0');
  final _acceptedRolls = TextEditingController(text: '0');
  final _damagedTakas = TextEditingController(text: '0');
  final _damagedRolls = TextEditingController(text: '0');
  final _notes = TextEditingController();
  String? _receiptId;
  bool _busy = false;
  String? _message;
  String? _error;

  @override
  void initState() { super.initState(); _load(); }

  @override
  void dispose() {
    _acceptedTakas.dispose(); _acceptedRolls.dispose(); _damagedTakas.dispose();
    _damagedRolls.dispose(); _notes.dispose(); super.dispose();
  }

  Future<void> _load() async {
    try {
      final rows = await widget.api.getList('procurement/orders');
      if (mounted) setState(() => _orders = rows.where((row) => row['status'] == 'APPROVED' || row['status'] == 'PARTIALLY_RECEIVED').toList());
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _selectOrder(String? value) async {
    if (value == null) return;
    setState(() { _orderId = value; _detail = null; _poLineId = null; });
    try {
      final result = await widget.api.getMap('procurement/orders/$value');
      if (mounted) setState(() { _detail = result; final lines = result['lines'] as List? ?? []; if (lines.isNotEmpty) _poLineId = lines.first['po_line_id']?.toString(); });
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
  }

  Future<void> _receive() async {
    final detail = _detail; final orderId = _orderId; final lineId = _poLineId;
    if (detail == null || orderId == null || lineId == null) return;
    final lines = detail['lines'] as List? ?? [];
    final line = lines.cast<Map>().firstWhere((value) => value['po_line_id'].toString() == lineId);
    final acceptedTakas = int.tryParse(_acceptedTakas.text) ?? 0;
    final acceptedRolls = int.tryParse(_acceptedRolls.text) ?? 0;
    final rejectedTakas = int.tryParse(_damagedTakas.text) ?? 0;
    final rejectedRolls = int.tryParse(_damagedRolls.text) ?? 0;
    if ([acceptedTakas, acceptedRolls, rejectedTakas, rejectedRolls].any((value) => value < 0)) {
      setState(() => _error = 'Counts cannot be negative.'); return;
    }
    final body = {
      'po_id': orderId,
      'notes': _notes.text.trim(),
      'lines': [{
        'po_line_id': lineId,
        'design_id': line['design_id'],
        'physical_taka_count': acceptedTakas + rejectedTakas,
        'physical_roll_count': acceptedRolls + rejectedRolls,
        'accepted_taka_count': acceptedTakas,
        'accepted_roll_count': acceptedRolls,
        'rejected_taka_count': rejectedTakas,
        'rejected_roll_count': rejectedRolls,
        'accepted_metres': acceptedTakas * 1.6 + acceptedRolls * 2.5,
        'discrepancy_reason': _notes.text.trim(),
      }],
    };
    setState(() { _busy = true; _error = null; });
    try {
      final result = await widget.api.post('receipts', body, idempotencyKey: const Uuid().v4());
      setState(() { _receiptId = result['receipt_id']?.toString(); _message = 'Receipt queued for human verification. Accepted goods remain quarantined.'; });
    } catch (error) {
      if (error is ApiException) { setState(() => _error = error.message); }
      else {
        try {
          await (await LoomStorage.open()).saveDraft(widget.api.companyId!, 'goods_receiving', body);
          setState(() => _message = 'Receiving draft is safely queued offline for this company.');
        } catch (saveError) { setState(() => _error = 'Could not retain receiving draft: $saveError'); }
      }
    } finally { if (mounted) setState(() => _busy = false); }
  }

  Future<void> _verify() async {
    final receiptId = _receiptId; if (receiptId == null) return;
    setState(() => _busy = true);
    try {
      await widget.api.post('receipts/$receiptId/verify', {'reason': _notes.text.trim().isEmpty ? 'Human goods receiving verification' : _notes.text.trim()}, idempotencyKey: const Uuid().v4());
      if (mounted) setState(() { _message = 'Receipt verified; accepted units are available in inventory.'; _receiptId = null; });
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Goods receiving')),
    body: ListView(padding: const EdgeInsets.all(16), children: [
      DropdownButtonFormField<String>(initialValue: _orderId, decoration: const InputDecoration(labelText: 'Approved purchase order'), items: _orders.map((value) => DropdownMenuItem<String>(value: value['po_id']?.toString(), child: Text('${value['po_number']} · ${value['status']}'))).toList(), onChanged: _busy ? null : _selectOrder),
      if (_detail != null) ...[
        const SizedBox(height: 12),
        DropdownButtonFormField<String>(initialValue: _poLineId, decoration: const InputDecoration(labelText: 'Purchase order line'), items: ((_detail!['lines'] as List?) ?? []).map((value) => DropdownMenuItem<String>(value: value['po_line_id']?.toString(), child: Text('${value['design_number'] ?? value['design_name'] ?? value['raw_description']}'))).toList(), onChanged: (value) => setState(() => _poLineId = value)),
        TextField(controller: _acceptedTakas, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Accepted takas')),
        TextField(controller: _acceptedRolls, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Accepted rolls')),
        TextField(controller: _damagedTakas, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Damaged/rejected takas')),
        TextField(controller: _damagedRolls, keyboardType: TextInputType.number, decoration: const InputDecoration(labelText: 'Damaged/rejected rolls')),
        TextField(controller: _notes, decoration: const InputDecoration(labelText: 'Challan and discrepancy notes')),
        const SizedBox(height: 12),
        FilledButton(onPressed: _busy ? null : _receive, child: const Text('Save receipt for verification')),
      ],
      if (_receiptId != null) FilledButton.tonal(onPressed: _busy ? null : _verify, child: const Text('Verify receipt and post stock')),
      if (_busy) const LinearProgressIndicator(),
      if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
      if (_message != null) Text(_message!),
    ]),
  );
}

class SalesWorkflowPage extends StatefulWidget {
  const SalesWorkflowPage({required this.api, super.key});
  final LoomStackApi api;
  @override
  State<SalesWorkflowPage> createState() => _SalesWorkflowPageState();
}

class _SalesWorkflowPageState extends State<SalesWorkflowPage> {
  final _quantity = TextEditingController();
  final _rate = TextEditingController(text: '0');
  List<dynamic> _customers = [];
  List<dynamic> _designs = [];
  List<dynamic> _orders = [];
  String? _customerId;
  String? _designId;
  String _unit = 'METRE';
  bool _busy = false;
  String? _message;
  String? _error;

  @override
  void initState() { super.initState(); _load(); }

  @override
  void dispose() { _quantity.dispose(); _rate.dispose(); super.dispose(); }

  Future<void> _load() async {
    try {
      final values = await Future.wait([
        widget.api.getList('customers'),
        widget.api.getList('catalogue/designs'),
        widget.api.getList('sales/orders'),
      ]);
      if (!mounted) return;
      setState(() { _customers = values[0]; _designs = values[1]; _orders = values[2]; });
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _save(String kind) async {
    final customer = _customerId;
    final design = _designId;
    final quantity = double.tryParse(_quantity.text);
    final rate = double.tryParse(_rate.text) ?? 0;
    if (customer == null || design == null || quantity == null || quantity <= 0) {
      setState(() => _error = 'Choose a customer and fabric, then enter a positive quantity.');
      return;
    }
    if ((_unit == 'TAKA' || _unit == 'ROLL') && quantity != quantity.roundToDouble()) {
      setState(() => _error = 'Taka and roll quantities must be whole numbers.');
      return;
    }
    setState(() { _busy = true; _error = null; _message = null; });
    final payload = kind == 'sales_order'
        ? {
            'customer_account_id': customer,
            'lines': [
              {
                'design_id': design,
                'ordered_metres': _unit == 'METRE' ? quantity : null,
                'ordered_taka_count': _unit == 'TAKA' ? quantity.toInt() : null,
                'ordered_roll_count': _unit == 'ROLL' ? quantity.toInt() : null,
                'rate': rate,
                'rate_unit': 'PER_METRE',
              }
            ],
          }
        : {
            'customer_account_id': customer,
            'design_id': design,
            'quantity': quantity,
            'unit': _unit,
          };
    try {
      await widget.api.post(
        kind == 'sales_order' ? 'sales/orders' : 'internal/sales/enquiries',
        payload,
        idempotencyKey: const Uuid().v4(),
      );
      setState(() => _message = kind == 'sales_order' ? 'Draft sales order saved.' : 'Customer enquiry saved.');
      await _load();
    } catch (error) {
      if (error is ApiException) {
        setState(() => _error = error.message);
      } else {
        try {
          await (await LoomStorage.open()).saveDraft(widget.api.companyId!, kind == 'sales_order' ? 'sales_order' : 'enquiry', payload);
          setState(() => _message = 'Saved offline. This business draft is queued for company ${widget.api.companyId} sync.');
        } catch (saveError) {
          setState(() => _error = 'Network and offline save failed: $saveError');
        }
      }
    } finally { if (mounted) setState(() => _busy = false); }
  }

  Future<void> _sync() async {
    setState(() => _busy = true);
    try {
      await (await LoomStorage.open()).sync(widget.api);
      await _load();
      if (mounted) setState(() => _message = 'Queued work synchronisation finished.');
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  Future<void> _approve(String id) async {
    setState(() => _busy = true);
    try {
      final result = await widget.api.post(
        'sales/orders/$id/approve',
        {},
        idempotencyKey: const Uuid().v4(),
      );
      if (mounted) {
        setState(() => _message =
          '${result['status']} · ${result['backordered_takas'] ?? 0} takas and ${result['backordered_rolls'] ?? 0} rolls backordered.');
      }
      await _load();
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Customer enquiries and sales orders'), actions: [
          IconButton(onPressed: _busy ? null : _sync, icon: const Icon(Icons.sync)),
        ]),
        body: ListView(padding: const EdgeInsets.all(16), children: [
          DropdownButtonFormField<String>(
            initialValue: _customerId,
            decoration: const InputDecoration(labelText: 'Customer'),
            items: _customers.map((value) { final row = Map<String, dynamic>.from(value as Map); return DropdownMenuItem<String>(value: row['customer_account_id']?.toString(), child: Text(row['display_name']?.toString() ?? 'Customer')); }).toList(),
            onChanged: (value) => setState(() => _customerId = value),
          ),
          const SizedBox(height: 12),
          DropdownButtonFormField<String>(
            initialValue: _designId,
            decoration: const InputDecoration(labelText: 'Canonical fabric'),
            items: _designs.map((value) { final row = Map<String, dynamic>.from(value as Map); return DropdownMenuItem<String>(value: row['design_id']?.toString(), child: Text('${row['design_number'] ?? row['design_name'] ?? 'Fabric'}')); }).toList(),
            onChanged: (value) => setState(() => _designId = value),
          ),
          const SizedBox(height: 12),
          DropdownButtonFormField<String>(
            initialValue: _unit,
            decoration: const InputDecoration(labelText: 'Quantity basis'),
            items: const [DropdownMenuItem(value: 'METRE', child: Text('Metres')), DropdownMenuItem(value: 'TAKA', child: Text('Takas')), DropdownMenuItem(value: 'ROLL', child: Text('Rolls'))],
            onChanged: (value) => setState(() => _unit = value ?? 'METRE'),
          ),
          const SizedBox(height: 12),
          TextField(controller: _quantity, keyboardType: const TextInputType.numberWithOptions(decimal: true), decoration: const InputDecoration(labelText: 'Quantity')),
          const SizedBox(height: 12),
          TextField(controller: _rate, keyboardType: const TextInputType.numberWithOptions(decimal: true), decoration: const InputDecoration(labelText: 'Rate per metre')),
          const SizedBox(height: 16),
          FilledButton(onPressed: _busy ? null : () => _save('enquiry'), child: const Text('Save enquiry')),
          const SizedBox(height: 8),
          FilledButton.tonal(onPressed: _busy ? null : () => _save('sales_order'), child: const Text('Save draft sales order')),
          const SizedBox(height: 16),
          if (_busy) const LinearProgressIndicator(),
          if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
          if (_message != null) Text(_message!),
          const Divider(height: 32),
          Text('Orders', style: Theme.of(context).textTheme.titleLarge),
          for (final value in _orders) ListTile(
            title: Text('${value['status']} · ${value['customer_account_id']}'),
            subtitle: Text(value['sales_order_id'].toString()),
            trailing: value['status'] == 'DRAFT'
                ? IconButton(
                    tooltip: 'Approve and reserve available stock',
                    onPressed: _busy ? null : () => _approve(value['sales_order_id'].toString()),
                    icon: const Icon(Icons.check_circle_outline),
                  )
                : null,
          ),
        ]),
      );
}

class MobileDispatchPage extends StatefulWidget {
  const MobileDispatchPage({required this.api, super.key});
  final LoomStackApi api;
  @override
  State<MobileDispatchPage> createState() => _MobileDispatchPageState();
}

class _MobileDispatchPageState extends State<MobileDispatchPage> {
  List<dynamic> _dispatches = [];
  List<dynamic> _transporters = [];
  String? _error;
  bool _busy = false;

  @override
  void initState() { super.initState(); _load(); }

  Future<void> _load() async {
    try {
      final values = await Future.wait([
        widget.api.getList('dispatches'),
        widget.api.getList('transporters'),
      ]);
      if (mounted) setState(() { _dispatches = values[0]; _transporters = values[1]; });
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
  }

  Future<void> _finalize(String id) async {
    setState(() => _busy = true);
    try {
      await widget.api.post('dispatches/$id/finalize', {}, idempotencyKey: const Uuid().v4());
      await _load();
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { if (mounted) setState(() => _busy = false); }
  }

  Future<void> _recordTracking(String dispatchId) async {
    if (_transporters.isEmpty) return;
    String? transporterId = _transporters.first['transporter_id']?.toString();
    final lr = TextEditingController();
    final form = GlobalKey<FormState>();
    final save = await showDialog<bool>(context: context, builder: (dialogContext) => AlertDialog(
      title: const Text('Record transport LR'),
      content: Form(key: form, child: Column(mainAxisSize: MainAxisSize.min, children: [
        DropdownButtonFormField<String>(initialValue: transporterId, decoration: const InputDecoration(labelText: 'Transporter'), items: _transporters.map((value) => DropdownMenuItem<String>(value: value['transporter_id']?.toString(), child: Text(value['name'].toString()))).toList(), onChanged: (value) => transporterId = value),
        TextFormField(controller: lr, decoration: const InputDecoration(labelText: 'LR number'), validator: (value) => (value ?? '').trim().isEmpty ? 'LR number is required' : null),
      ])),
      actions: [TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')), FilledButton(onPressed: () { if (form.currentState?.validate() ?? false) Navigator.pop(dialogContext, true); }, child: const Text('Save'))],
    ));
    if (save != true || transporterId == null) { lr.dispose(); return; }
    setState(() => _busy = true);
    try {
      await widget.api.post('dispatches/$dispatchId/tracking', {'transporter_id': transporterId, 'lr_number': lr.text.trim()}, idempotencyKey: const Uuid().v4());
      await _load();
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { lr.dispose(); if (mounted) setState(() => _busy = false); }
  }

  Future<void> _acknowledge(String dispatchId) async {
    final proofId = TextEditingController();
    final save = await showDialog<bool>(context: context, builder: (dialogContext) => AlertDialog(
      title: const Text('Confirm delivery'),
      content: TextField(controller: proofId, decoration: const InputDecoration(labelText: 'Cloud proof document ID')),
      actions: [TextButton(onPressed: () => Navigator.pop(dialogContext, false), child: const Text('Cancel')), FilledButton(onPressed: () => Navigator.pop(dialogContext, true), child: const Text('Confirm'))],
    ));
    if (save != true) { proofId.dispose(); return; }
    setState(() => _busy = true);
    try {
      await widget.api.post('dispatches/$dispatchId/delivery-status', {'status': 'DELIVERED', 'proof_document_id': proofId.text.trim()}, idempotencyKey: const Uuid().v4());
      await _load();
    } catch (error) { if (mounted) setState(() => _error = error.toString()); }
    finally { proofId.dispose(); if (mounted) setState(() => _busy = false); }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Dispatch and delivery tracking'), actions: [IconButton(onPressed: _busy ? null : _load, icon: const Icon(Icons.refresh))]),
    body: ListView(padding: const EdgeInsets.all(12), children: [
      if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
      for (final item in _dispatches) ...[
        Card(child: ListTile(
          title: Text('${item['status']} · ${item['delivery_status']}'),
          subtitle: Text('${item['challan_number'] ?? 'No challan'} · LR ${item['lr_number'] ?? 'not recorded'} · ${item['dispatch_id']}'),
          trailing: item['status'] == 'DRAFT'
              ? IconButton(onPressed: _busy ? null : () => _finalize(item['dispatch_id'].toString()), icon: const Icon(Icons.local_shipping_outlined))
              : item['delivery_status'] == 'DELIVERED' ? const Icon(Icons.check_circle, color: Colors.green) : null,
        )),
        if (item['status'] == 'FINAL' && item['delivery_status'] != 'DELIVERED') Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Wrap(spacing: 8, children: [
            OutlinedButton(onPressed: _busy ? null : () => _recordTracking(item['dispatch_id'].toString()), child: const Text('Record LR')),
            OutlinedButton(onPressed: _busy ? null : () => _acknowledge(item['dispatch_id'].toString()), child: const Text('Delivery acknowledgement')),
          ]),
        ),
      ],
      if (_busy) const LinearProgressIndicator(),
      if (_dispatches.isEmpty && _error == null) const Text('No dispatches yet. Create a partial dispatch from the web sales workspace.'),
    ]),
  );
}

class OcrWorkflowPage extends StatefulWidget {
  const OcrWorkflowPage({required this.api, super.key});
  final LoomStackApi api;

  @override
  State<OcrWorkflowPage> createState() => _OcrWorkflowPageState();
}

class _OcrWorkflowPageState extends State<OcrWorkflowPage> {
  final _rawText = TextEditingController();
  String _mill = 'Valiant';
  bool _busy = false;
  String? _message;
  String? _error;
  List<dynamic> _jobs = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _rawText.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final jobs = await widget.api.getList('ocr/jobs');
      if (mounted) setState(() => _jobs = jobs);
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _captureAndExtract() async {
    setState(() {
      _busy = true;
      _error = null;
      _message = null;
    });
    try {
      final picked = await ImagePicker().pickImage(
        source: ImageSource.camera,
        imageQuality: 88,
        maxWidth: 2400,
      );
      if (picked == null) return;
      final file = File(picked.path);
      final storage = await LoomStorage.open();
      final text = await storage.recognizeText(picked.path);
      final uploaded = await widget.api.uploadDocument(
        file,
        mimeType: 'image/jpeg',
      );
      await storage.saveOcrResult(
        widget.api.companyId!,
        uploaded['document_id']?.toString() ?? uploaded['storage_key']?.toString() ?? '',
        text,
      );
      final job = await widget.api.post('ocr/jobs', {
        'mill_name': _mill,
        'storage_key': uploaded['storage_key'],
        'checksum_sha256': await storage.sha256File(file),
        'mime_type': 'image/jpeg',
      });
      await widget.api.post(
        "ocr/jobs/${job['ocr_job_id']}/extract",
        {'mill_name': _mill, 'raw_text': text},
      );
      if (mounted) {
        setState(() {
          _rawText.text = text;
          _message =
              'Captured and extracted. Human review is required; no transaction was posted.';
        });
      }
      await _load();
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _reviewJob(Map<String, dynamic> job) async {
    if (job['status'] != 'PENDING_HUMAN_REVIEW') return;
    final jobId = job['ocr_job_id'].toString();
    try {
      final detail = await widget.api.getMap('ocr/jobs/$jobId');
      final extraction = detail['extraction'];
      final payload = extraction is Map && extraction['raw_payload'] is Map
          ? Map<String, dynamic>.from(extraction['raw_payload'] as Map)
          : <String, dynamic>{};
      if (!mounted) return;
      final decision = await showDialog<String>(
        context: context,
        builder: (_) => AlertDialog(
          title: const Text('Review OCR extraction'),
          content: SingleChildScrollView(
            child: Text(
              payload.isEmpty
                  ? 'No extracted fields.'
                  : const JsonEncoder.withIndent('  ').convert(payload),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, 'REJECT'),
              child: const Text('Reject'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, 'APPROVE'),
              child: const Text('Approve'),
            ),
          ],
        ),
      );
      if (decision == null) return;
      setState(() {
        _busy = true;
        _error = null;
      });
      await widget.api.reviewOcrJob(
        jobId: jobId,
        decision: decision,
        reason: 'Verified in mobile OCR review',
      );
      if (mounted) {
        setState(
          () => _message = decision == 'APPROVE'
              ? 'OCR extraction approved.'
              : 'OCR extraction rejected.',
        );
      }
      await _load();
    } catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('OCR and document review'),
      actions: [
        IconButton(onPressed: _busy ? null : _load, icon: const Icon(Icons.refresh)),
      ],
    ),
    body: ListView(
      padding: const EdgeInsets.all(16),
      children: [
        DropdownButtonFormField<String>(
          initialValue: _mill,
          decoration: const InputDecoration(
            labelText: 'Mill',
            border: OutlineInputBorder(),
          ),
          items: const [
            DropdownMenuItem(value: 'Valiant', child: Text('Valiant')),
            DropdownMenuItem(value: 'Cadini', child: Text('Cadini')),
            DropdownMenuItem(value: 'Jtex', child: Text('Jtex')),
            DropdownMenuItem(value: 'Raymond', child: Text('Raymond')),
            DropdownMenuItem(value: 'Grado', child: Text('Grado')),
          ],
          onChanged: (value) => setState(() => _mill = value ?? 'Valiant'),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _rawText,
          minLines: 4,
          maxLines: 8,
          decoration: const InputDecoration(
            labelText: 'On-device OCR text',
            border: OutlineInputBorder(),
          ),
        ),
        const SizedBox(height: 12),
        FilledButton.icon(
          onPressed: _busy ? null : _captureAndExtract,
          icon: const Icon(Icons.document_scanner),
          label: const Text('Capture and extract'),
        ),
        if (_busy) const LinearProgressIndicator(),
        if (_error != null) Text(_error!, style: const TextStyle(color: Colors.red)),
        if (_message != null) Text(_message!, style: const TextStyle(color: Colors.green)),
        const SizedBox(height: 16),
        for (final job in _jobs)
          Card(
            child: ListTile(
              title: Text(job['status']?.toString() ?? 'UNKNOWN'),
              subtitle: Text(job['original_filename']?.toString() ?? 'Document'),
              onTap: () => _reviewJob(Map<String, dynamic>.from(job as Map)),
            ),
          ),
      ],
    ),
  );
}

class StorageManagementPage extends StatefulWidget {
  const StorageManagementPage({required this.api, super.key});
  final LoomStackApi api;
  @override
  State<StorageManagementPage> createState() => _StorageManagementPageState();
}

class _StorageManagementPageState extends State<StorageManagementPage> {
  StorageUsage? _usage;
  bool _busy = false;
  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() => _busy = true);
    try {
      final storage = await LoomStorage.open();
      await storage.sync(widget.api);
      final usage = await storage.usage(companyId: widget.api.companyId!);
      if (mounted) setState(() => _usage = usage);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _size(int bytes) => '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  @override
  Widget build(BuildContext context) {
    final value = _usage;
    final lines = value == null
        ? <(String, String)>[]
        : <(String, String)>[
            ('Cached images', _size(value.cachedImages)),
            ('Pending uploads and sync', '${value.pendingUploads}'),
            ('Needs review', '${value.failedRecords}'),
            ('OCR resources', _size(value.ocrResources)),
            ('Temporary files', _size(value.temporaryFiles)),
            ('Offline database', _size(value.offlineDatabase)),
            ('Total app managed storage', _size(value.total)),
          ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('Storage management'),
        actions: [
          IconButton(
            onPressed: _busy ? null : _refresh,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
      body: _busy && value == null
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                for (final (label, amount) in lines)
                  ListTile(title: Text(label), trailing: Text(amount)),
                const SizedBox(height: 16),
                OutlinedButton.icon(
                  icon: const Icon(Icons.delete_sweep_outlined),
                  label: const Text('Clear safe caches'),
                  onPressed: () async {
                    await (await LoomStorage.open()).clearSafeCaches();
                    await _refresh();
                  },
                ),
                const Text(
                  'Offline drafts, queued uploads and business documents are kept.',
                ),
              ],
            ),
    );
  }
}

class ApiListPage extends StatefulWidget {
  const ApiListPage({
    required this.api,
    required this.title,
    required this.endpoint,
    super.key,
  });

  final LoomStackApi api;
  final String title;
  final String endpoint;

  @override
  State<ApiListPage> createState() => _ApiListPageState();
}

class _ApiListPageState extends State<ApiListPage> {
  List<dynamic> _rows = [];
  List<dynamic> _filtered = [];
  bool _loading = true;
  String? _error;
  final _query = TextEditingController();

  @override
  void initState() {
    super.initState();
    _query.addListener(_filter);
    _load();
  }

  @override
  void dispose() {
    _query.dispose();
    super.dispose();
  }

  void _filter() {
    final query = _query.text.trim().toLowerCase();
    setState(() {
      _filtered = query.isEmpty
          ? _rows
          : _rows.where((row) {
              return row.toString().toLowerCase().contains(query);
            }).toList();
    });
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final rows = await widget.api.getList(widget.endpoint);
      if (!mounted) return;
      setState(() {
        _rows = rows;
        _filtered = rows;
      });
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        actions: [
          IconButton(onPressed: _load, icon: const Icon(Icons.refresh)),
        ],
      ),
      body: Column(
        children: [
          Padding(
            padding: const EdgeInsets.all(16),
            child: TextField(
              controller: _query,
              decoration: const InputDecoration(
                labelText: 'Search',
                prefixIcon: Icon(Icons.search),
                border: OutlineInputBorder(),
              ),
            ),
          ),
          if (_loading) const LinearProgressIndicator(),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(16),
              child: Text(_error!, style: const TextStyle(color: Colors.red)),
            ),
          Expanded(
            child: _filtered.isEmpty && !_loading
                ? const Center(child: Text('No records found.'))
                : ListView.separated(
                    itemCount: _filtered.length,
                    separatorBuilder: (_, __) => const Divider(height: 1),
                    itemBuilder: (_, index) {
                      final row = Map<String, dynamic>.from(
                        _filtered[index] as Map,
                      );
                      final title = row.values
                          .where((value) => value != null)
                          .take(2)
                          .map((value) => value.toString())
                          .join(' · ');
                      final subtitle = row.entries
                          .skip(2)
                          .take(4)
                          .where((entry) => entry.value != null)
                          .map((entry) => '${entry.key}: ${entry.value}')
                          .join(' · ');
                      return ListTile(
                        title: Text(title),
                        subtitle: Text(subtitle),
                      );
                    },
                  ),
          ),
        ],
      ),
      floatingActionButton: widget.endpoint == 'inventory/availability'
          ? FloatingActionButton.extended(
              onPressed: _adjustStock,
              icon: const Icon(Icons.tune),
              label: const Text('Adjust stock'),
            )
          : null,
    );
  }

  Future<void> _adjustStock() async {
    List<dynamic> designs;
    try {
      designs = await widget.api.getList('catalogue/designs');
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$error')));
      }
      return;
    }
    if (!mounted || designs.isEmpty) return;
    final formKey = GlobalKey<FormState>();
    String? designId;
    String unitType = 'TAKA';
    String direction = 'ADD';
    String quantity = '1';
    String reason = '';
    final saved = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => AlertDialog(
        title: const Text('Post inventory adjustment'),
        content: SizedBox(
          width: 420,
          child: Form(
            key: formKey,
            child: SingleChildScrollView(
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                DropdownButtonFormField<String>(
                  initialValue: designId,
                  decoration: const InputDecoration(labelText: 'Fabric design'),
                  items: [
                    for (final item in designs)
                      DropdownMenuItem<String>(
                        value: item['design_id']?.toString(),
                        child: Text(
                            '${item['mill_name']} · ${item['design_number'] ?? item['design_name']}'),
                      )
                  ],
                  onChanged: (value) => designId = value,
                  validator: (value) =>
                      value == null ? 'Select a design' : null,
                ),
                DropdownButtonFormField<String>(
                  initialValue: unitType,
                  decoration: const InputDecoration(labelText: 'Unit type'),
                  items: const [
                    DropdownMenuItem(
                        value: 'TAKA', child: Text('Taka')),
                    DropdownMenuItem(
                        value: 'ROLL', child: Text('Roll'))
                  ],
                  onChanged: (value) => unitType = value ?? 'TAKA',
                ),
                DropdownButtonFormField<String>(
                  initialValue: direction,
                  decoration: const InputDecoration(labelText: 'Action'),
                  items: const [
                    DropdownMenuItem(
                        value: 'ADD', child: Text('Add verified stock')),
                    DropdownMenuItem(
                        value: 'REMOVE',
                        child: Text('Write off available stock'))
                  ],
                  onChanged: (value) => direction = value ?? 'ADD',
                ),
                TextFormField(
                  initialValue: quantity,
                  decoration: const InputDecoration(labelText: 'Units'),
                  keyboardType: TextInputType.number,
                  validator: (value) =>
                      int.tryParse(value ?? '') == null || int.parse(value!) < 1
                          ? 'Enter a positive whole count'
                          : null,
                  onChanged: (value) => quantity = value,
                ),
                TextFormField(
                  decoration: const InputDecoration(labelText: 'Reason'),
                  validator: (value) => (value ?? '').trim().isEmpty
                      ? 'Reason is required'
                      : null,
                  onChanged: (value) => reason = value,
                ),
              ]),
            ),
          ),
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(dialogContext, false),
              child: const Text('Cancel')),
          FilledButton(
              onPressed: () {
                if (formKey.currentState?.validate() ?? false) {
                  Navigator.pop(dialogContext, true);
                }
              },
              child: const Text('Post adjustment')),
        ],
      ),
    );
    if (saved != true || !mounted || designId == null) return;
    try {
      await widget.api.post(
          'inventory/adjustments',
          {
            'design_id': designId,
            'unit_type': unitType,
            'direction': direction,
            'quantity_units': int.parse(quantity),
            'reason': reason.trim(),
          },
          idempotencyKey: const Uuid().v4());
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
              content: Text('Inventory adjustment posted to the ledger.')),
        );
      }
    } catch (error) {
      if (error is ApiException) {
        if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(error.message)));
        }
      } else {
        try {
          await (await LoomStorage.open()).saveDraft(
            widget.api.companyId!,
            'inventory_adjustment',
            {
              'design_id': designId,
              'unit_type': unitType,
              'direction': direction,
              'quantity_units': int.parse(quantity),
              'reason': reason.trim(),
            },
          );
          if (mounted) {
            ScaffoldMessenger.of(context).showSnackBar(
              const SnackBar(content: Text('Inventory adjustment retained offline and queued for sync.')),
            );
          }
        } catch (saveError) {
          if (mounted) {
            ScaffoldMessenger.of(context)
                .showSnackBar(SnackBar(content: Text('Could not retain draft: $saveError')));
          }
        }
      }
    }
  }
}
