import 'dart:convert';

/// Session storage contract for LoomStack mobile.
/// Production releases should bind this to Android Keystore / iOS Keychain
/// (e.g., `flutter_secure_storage`). Plaintext disk storage is intentionally avoided.
abstract class SessionStorage {
  Future<void> writeSession(String key, String value);
  Future<String?> readSession(String key);
  Future<void> clearAll();

  Future<void> saveAuthSnapshot(Map<String, dynamic> snapshot) async {
    await writeSession('auth_snapshot', jsonEncode(snapshot));
  }

  Future<Map<String, dynamic>?> loadAuthSnapshot() async {
    final raw = await readSession('auth_snapshot');
    if (raw == null || raw.isEmpty) return null;
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return null;
      final map = Map<String, dynamic>.from(decoded);
      final exp = map['expires_at']?.toString();
      if (exp != null && exp.isNotEmpty) {
        final parsed = DateTime.tryParse(exp);
        if (parsed != null && DateTime.now().isAfter(parsed)) {
          await clearAll();
          return null;
        }
      }
      return map;
    } catch (_) {
      await clearAll();
      return null;
    }
  }
}

class MemorySessionStorage extends SessionStorage {
  final Map<String, String> _store = <String, String>{};

  @override
  Future<void> writeSession(String key, String value) async {
    _store[key] = value;
  }

  @override
  Future<String?> readSession(String key) async => _store[key];

  @override
  Future<void> clearAll() async {
    _store.clear();
  }
}
