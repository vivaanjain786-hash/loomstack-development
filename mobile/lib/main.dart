// ignore: deprecated_member_use -- keep compatibility with Flutter stable material widgets.
import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';

import 'api_client.dart';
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
      setState(() {
        _companies = data['companies'] is List
            ? List<dynamic>.from(data['companies'] as List)
            : <dynamic>[];
      });
    } catch (error) {
      setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _selectCompany(Map<String, dynamic> company) {
    _api.companyId = company['company_id']?.toString();
    _api.tenantId = const String.fromEnvironment(
      'LOOMSTACK_TENANT_ID',
      defaultValue: '',
    );
    if (_api.tenantId?.isEmpty ?? true) {
      _api.tenantId = _api.companyId;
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
        'label': 'Invoices',
        'endpoint': 'sales/invoices',
        'title': 'Sales invoices',
      },
      {
        'label': 'Catalogue',
        'endpoint': 'catalogue/designs',
        'title': 'Fabric catalogue',
      },
    ];
    return Scaffold(
      appBar: AppBar(
        title: const Text('LoomStack dashboard'),
        actions: [
          IconButton(onPressed: _load, icon: const Icon(Icons.refresh)),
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
                      builder: (_) => ApiListPage(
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
                        value: 'TAKA', child: Text('Taka (1.6 metres)')),
                    DropdownMenuItem(
                        value: 'ROLL', child: Text('Roll (2.5 metres)'))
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
      if (mounted) {
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text('$error')));
      }
    }
  }
}
