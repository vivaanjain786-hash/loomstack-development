// Run with dart run tool/contract_smoke.dart after flutter pub get.
import 'dart:convert';
import 'dart:io';
import '../lib/api_client.dart';

void check(bool ok, String detail) {
  if (!ok) throw StateError(detail);
}

Future<void> main() async {
  final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
  final calls = <String>[];
  server.listen((req) async {
    final path = req.uri.path;
    calls.add('${req.method} $path');
    final body = await utf8.decoder.bind(req).join();
    final data = body.isEmpty ? {} : jsonDecode(body);
    Object result = [];
    if (path == '/api/v1/auth/login') {
      check(data['principal_type'] == 'customer', 'Wrong role');
      result = {
        'session': 'sample',
        'companies': [
          {'company_id': 'a', 'customer_account_id': 'b'}
        ]
      };
    } else {
      check(
          req.headers.value('Authorization') == 'Bearer sample' &&
              req.headers.value('X-Company-Id') == 'a' &&
              req.headers.value('X-Customer-Account-Id') == 'b' &&
              req.headers.value('X-Tenant-Id') == 't',
          'Missing company context');
      if (path.endsWith('/sales/enquiries') && req.method == 'POST') {
        check(
            req.headers.value('Idempotency-Key') == 'request-1' &&
                data['unit'] == 'METRE' &&
                data['design_id'] == 'design',
            'Invalid enquiry');
        result = {'enquiry_id': 'example', 'status': 'OPEN'};
      } else if (req.method == 'DELETE') {
        result = {'status': 'REMOVED'};
      } else if (req.method == 'POST') {
        result = {'status': 'FAVOURITE'};
      }
    }
    req.response.headers.contentType = ContentType.json;
    req.response.write(jsonEncode(result));
    await req.response.close();
  });
  try {
    final api = LoomStackApi(baseUrl: 'http://127.0.0.1:${server.port}');
    final login = await api.login(
        email: 'test@example.invalid',
        password: 'fixture',
        principalType: 'customer');
    final company = login['companies'][0];
    api.companyId = company['company_id'];
    api.customerAccountId = company['customer_account_id'];
    api.tenantId = 't';
    await api.getList('portal/catalogue');
    await api.getList('catalogue/favourites');
    await api.post('catalogue/favourites', {'catalogue_product_id': 'p'});
    await api.removeFavourite('p');
    await api.post('sales/enquiries',
        {'design_id': 'design', 'unit': 'METRE', 'quantity': '1.5'},
        idempotencyKey: 'request-1');
    await api.getList('sales/enquiries');
    check(
        calls.length == 7 &&
            calls.contains('DELETE /api/v1/catalogue/favourites/p'),
        'Wrong requests');
    stdout.writeln('Seven mock HTTP requests passed.');
  } finally {
    await server.close(force: true);
  }
}
