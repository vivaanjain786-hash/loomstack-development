// Separate entry point. No production session or network calls.
import 'package:flutter/material.dart';
import 'experience.dart';
import 'api_client.dart';
import 'portal.dart';

void main() => runApp(const Preview());

class Preview extends StatefulWidget {
  const Preview({super.key});
  @override
  State<Preview> createState() => _PreviewState();
}

class _PreviewState extends State<Preview> {
  bool heritage = false, buyer = false;
  final api = SampleApi();
  @override
  Widget build(BuildContext context) {
    final name = heritage ? 'Meghaji & Co.' : 'Solo Fashion';
    return MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: loomTheme(heritage),
        home: Builder(builder: (context) {
          void open(String label) {
            if (label == 'Sign out') {
              open('No session');
              return;
            }
            showModalBottomSheet<void>(
                context: context,
                showDragHandle: true,
                builder: (_) => SafeArea(
                    child: Padding(
                        padding: const EdgeInsets.all(24),
                        child: Text(
                            '$label · Preview only. Sign in to the connected app to use this tool.'))));
          }

          return Scaffold(
              body: SafeArea(
                  child: Column(children: [
            Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
              TextButton(
                  onPressed: () => setState(() => buyer = !buyer),
                  child: Text(buyer ? 'Show staff' : 'Show customer')),
              TextButton(
                  onPressed: () => setState(() => heritage = !heritage),
                  child: const Text('Switch brand'))
            ]),
            Expanded(
                child: buyer
                    ? BuyerPortal(
                        key: ValueKey(name),
                        api: api,
                        name: name,
                        preview: true,
                        signOut: () => setState(() => buyer = false))
                    : StaffHome(
                        name: name,
                        counts: const {
                          'Purchase orders': 12,
                          'Stock lines': 86,
                          'Customers': 31
                        },
                        open: open,
                        refresh: () async {},
                        preview: true))
          ])));
        }));
  }
}

class SampleApi extends LoomStackApi {
  SampleApi() : super(baseUrl: '');
  @override
  Future<List<dynamic>> getList(String path) async => switch (path) {
        'portal/catalogue' => [
            for (final name in ['Cedar check', 'Pearl stripe', 'Rose linen'])
              {
                'design_id': name,
                'design_name': name,
                'design_number': 'D–${name.length * 37}',
                'quality_name': 'Sample weave'
              }
          ],
        'sales/enquiries' => [
            {'enquiry_id': 'DEMO-1', 'status': 'Sample · Under review'}
          ],
        _ => []
      };
}
