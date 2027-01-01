import 'dart:math' as math;
import 'package:flutter/material.dart';

const forest = Color(0xff095646);
const wine = Color(0xff7c263e);
const gold = Color(0xffffda8c);

ThemeData loomTheme([bool heritage = false]) {
  final primary = heritage ? wine : forest;
  final palette = ColorScheme.fromSeed(seedColor: primary)
      .copyWith(primary: primary, surface: Colors.white);
  final shape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(17));
  return ThemeData(
      useMaterial3: true,
      splashFactory: InkRipple.splashFactory,
      colorScheme: palette,
      scaffoldBackgroundColor:
          heritage ? const Color(0xfffcf5ef) : const Color(0xfff2f6f3),
      appBarTheme: const AppBarTheme(
          backgroundColor: Colors.transparent,
          surfaceTintColor: Colors.transparent,
          elevation: 0),
      filledButtonTheme: FilledButtonThemeData(
          style: FilledButton.styleFrom(
              minimumSize: const Size(48, 54),
              shape: shape,
              textStyle:
                  const TextStyle(fontSize: 16, fontWeight: FontWeight.w700))),
      inputDecorationTheme: InputDecorationTheme(
          filled: true,
          fillColor: Colors.white,
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(16))),
      navigationBarTheme: NavigationBarThemeData(
          backgroundColor: Colors.white,
          indicatorColor: palette.primaryContainer,
          height: 72));
}

// A finite animation lets the dashboard settle and costs nothing while idle.
class WeaveHero extends StatelessWidget {
  const WeaveHero(
      {super.key,
      required this.kicker,
      required this.title,
      required this.caption,
      this.action,
      this.onTap});
  final String kicker, title, caption;
  final String? action;
  final VoidCallback? onTap;
  @override
  Widget build(BuildContext context) {
    final primary = Theme.of(context).colorScheme.primary;
    return DecoratedBox(
        decoration:
            BoxDecoration(borderRadius: BorderRadius.circular(28), boxShadow: [
          BoxShadow(
              color: primary.withValues(alpha: .18),
              blurRadius: 22,
              offset: const Offset(0, 9))
        ]),
        child: ClipRRect(
            borderRadius: BorderRadius.circular(28),
            child: Container(
                decoration: BoxDecoration(
                    gradient: LinearGradient(
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                        colors: primary == wine
                            ? const [Color(0xff370f2e), wine, Color(0xffc65345)]
                            : const [
                                Color(0xff052d32),
                                forest,
                                Color(0xff10957c)
                              ])),
                child: TweenAnimationBuilder<double>(
                    duration: MediaQuery.disableAnimationsOf(context)
                        ? Duration.zero
                        : const Duration(milliseconds: 1650),
                    tween: Tween(begin: 0, end: 1),
                    curve: Curves.easeOutCubic,
                    builder: (context, t, child) =>
                        CustomPaint(painter: _Weave(t), child: child),
                    child: Padding(
                        padding: const EdgeInsets.fromLTRB(22, 22, 20, 24),
                        child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Row(children: [
                                const Icon(Icons.layers_rounded,
                                    color: gold, size: 21),
                                const SizedBox(width: 8),
                                Expanded(
                                    child: Text(kicker.toUpperCase(),
                                        style: const TextStyle(
                                            fontWeight: FontWeight.w700,
                                            color: gold,
                                            fontSize: 11,
                                            letterSpacing: 1.6)))
                              ]),
                              const SizedBox(height: 18),
                              Text(title,
                                  style: const TextStyle(
                                      fontSize: 34,
                                      height: 1.04,
                                      fontWeight: FontWeight.w700,
                                      letterSpacing: -1.3,
                                      color: Colors.white)),
                              const SizedBox(height: 9),
                              FractionallySizedBox(
                                  widthFactor: .68,
                                  child: Text(caption,
                                      style: const TextStyle(
                                          color: Colors.white, height: 1.4))),
                              if (onTap != null) ...[
                                const SizedBox(height: 20),
                                FilledButton.icon(
                                    style: FilledButton.styleFrom(
                                        backgroundColor: gold,
                                        foregroundColor:
                                            const Color(0xff202924),
                                        minimumSize: const Size(44, 48)),
                                    onPressed: onTap,
                                    icon:
                                        const Icon(Icons.arrow_forward_rounded),
                                    label: Text(action!))
                              ]
                            ]))))));
  }
}

class _Weave extends CustomPainter {
  _Weave(this.t);
  final double t;
  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width, h = size.height;
    final pen = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = .85;
    for (int band = 0; band < 2; band++) {
      for (int i = 0; i < 46; i++) {
        final u = i / 46, shift = .16 * math.sin(t * math.pi + u);
        pen.color =
            (band == 0 ? gold : Colors.white).withValues(alpha: .16 + u * .48);
        final path = Path()
          ..moveTo(w * (.41 + u * .32), h * 1.2)
          ..cubicTo(
              w * (1.02 + shift),
              h * (1.05 - u * .56),
              w * (.65 + band * .21),
              h * (.24 + shift + u * .55),
              w * 1.12,
              h * (-.32 + u * .68 + band * .4));
        canvas.drawPath(path, pen);
      }
    }
  }

  @override
  bool shouldRepaint(_Weave old) => old.t != t;
}

Route<void> loomRoute(Widget page) => PageRouteBuilder<void>(
    pageBuilder: (_, animation, secondary) => page,
    transitionDuration: const Duration(milliseconds: 340),
    transitionsBuilder: (context, a, secondary, child) {
      if (MediaQuery.disableAnimationsOf(context)) return child;
      final ease = CurvedAnimation(parent: a, curve: Curves.easeOutCubic);
      return FadeTransition(
          opacity: ease,
          child: SlideTransition(
              position: Tween(begin: const Offset(.09, 0), end: Offset.zero)
                  .animate(ease),
              child: child));
    });

class StaffHome extends StatelessWidget {
  const StaffHome(
      {super.key,
      required this.name,
      required this.counts,
      required this.open,
      required this.refresh,
      this.error,
      this.preview = false});
  final String name;
  final Map<String, int> counts;
  final String? error;
  final void Function(String) open;
  final Future<void> Function() refresh;
  final bool preview;
  static const modules = <String, IconData>{
    'Procurement': Icons.shopping_bag_outlined,
    'Receiving': Icons.move_to_inbox_outlined,
    'Dispatch': Icons.local_shipping_outlined,
    'Invoices': Icons.receipt_long_outlined,
    'Catalogue': Icons.grid_view_rounded,
    'Inventory ledger': Icons.swap_vert_rounded,
    'Customers': Icons.people_outline,
    'Suppliers': Icons.storefront,
    'Mills': Icons.factory_outlined,
    'Storage': Icons.cloud_done_outlined
  };
  @override
  Widget build(BuildContext context) {
    final ink = Theme.of(context).colorScheme.primary;
    final stats = counts.entries.toList();
    return Scaffold(
        appBar: AppBar(
            title: Text(name,
                style:
                    const TextStyle(fontSize: 19, fontWeight: FontWeight.bold)),
            actions: [
              IconButton(
                  tooltip: 'Refresh',
                  onPressed: refresh,
                  icon: const Icon(Icons.refresh_rounded)),
              IconButton(
                  tooltip: 'Sign out',
                  onPressed: () => open('Sign out'),
                  icon: const Icon(Icons.logout))
            ]),
        bottomNavigationBar: NavigationBar(
            onDestinationSelected: (i) {
              if (i != 0)
                open(['Home', 'Enquiries', 'Sales orders', 'Stock', 'More'][i]);
            },
            destinations: const [
              NavigationDestination(
                  icon: Icon(Icons.home_rounded), label: 'Home'),
              NavigationDestination(
                  icon: Icon(Icons.forum_outlined), label: 'Enquiries'),
              NavigationDestination(
                  icon: Icon(Icons.shopping_bag_outlined), label: 'Orders'),
              NavigationDestination(
                  icon: Icon(Icons.inventory_2_outlined), label: 'Stock'),
              NavigationDestination(icon: Icon(Icons.more_horiz), label: 'More')
            ]),
        body: SafeArea(
            child: RefreshIndicator(
                onRefresh: refresh,
                child: ListView(
                    physics: const AlwaysScrollableScrollPhysics(),
                    padding: const EdgeInsets.fromLTRB(18, 8, 18, 24),
                    children: [
                      WeaveHero(
                          kicker: preview
                              ? 'Preview  /  Sample data'
                              : 'LoomStack  /  Operations',
                          title: 'Your workday',
                          caption:
                              'Capture a mill document or review incoming fabric.',
                          action: 'Scan document',
                          onTap: () => open('OCR')),
                      const SizedBox(height: 24),
                      if (error != null)
                        ListTile(
                            title: Text(error!),
                            trailing: TextButton(
                                onPressed: refresh,
                                child: const Text('Retry'))),
                      if (stats.isEmpty && error == null)
                        const LinearProgressIndicator(),
                      if (stats.isNotEmpty)
                        SingleChildScrollView(
                            scrollDirection: Axis.horizontal,
                            child: Row(children: [
                              for (final entry in stats)
                                Padding(
                                    padding: const EdgeInsets.only(right: 10),
                                    child: Material(
                                        color: entry.key == 'Purchase orders'
                                            ? const Color(0xfffee7c6)
                                            : Colors.white,
                                        borderRadius: BorderRadius.circular(20),
                                        child: InkWell(
                                            borderRadius:
                                                BorderRadius.circular(20),
                                            onTap: () =>
                                                open(switch (entry.key) {
                                                  'Purchase orders' =>
                                                    'Procurement',
                                                  'Stock lines' =>
                                                    'Stock',
                                                  _ => entry.key
                                                }),
                                            child: Padding(
                                                padding:
                                                    const EdgeInsets.all(16),
                                                child: Column(
                                                    crossAxisAlignment:
                                                        CrossAxisAlignment
                                                            .start,
                                                    children: [
                                                      Text(entry.key,
                                                          style: const TextStyle(
                                                              fontWeight:
                                                                  FontWeight
                                                                      .w500)),
                                                      const SizedBox(height: 8),
                                                      Text('${entry.value}  ↗',
                                                          style: TextStyle(
                                                              color: ink,
                                                              fontSize: 25,
                                                              fontWeight:
                                                                  FontWeight
                                                                      .w800))
                                                    ])))))
                            ])),
                      const SizedBox(height: 22),
                      const Text('Quick actions',
                          style: TextStyle(
                              fontSize: 21, fontWeight: FontWeight.bold)),
                      const SizedBox(height: 12),
                      for (final e in modules.entries.take(4))
                        Padding(
                            padding: const EdgeInsets.only(bottom: 9),
                            child: Material(
                                color: Colors.white,
                                borderRadius: BorderRadius.circular(18),
                                child: ListTile(
                                    shape: RoundedRectangleBorder(
                                        borderRadius:
                                            BorderRadius.circular(18)),
                                    contentPadding: const EdgeInsets.symmetric(
                                        horizontal: 14, vertical: 5),
                                    leading: CircleAvatar(
                                        backgroundColor:
                                            ink.withValues(alpha: .09),
                                        foregroundColor: ink,
                                        child: Icon(e.value)),
                                    title: Text(e.key,
                                        style: const TextStyle(
                                            fontWeight: FontWeight.w600)),
                                    trailing: const Icon(
                                        Icons.arrow_forward_ios_rounded,
                                        size: 15),
                                    onTap: () => open(e.key)))),
                      OutlinedButton(
                          onPressed: () => open('More'),
                          child: const Text('All tools'))
                    ]))));
  }
}
