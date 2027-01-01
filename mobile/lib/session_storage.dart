/// Ephemeral in-memory session storage contract for LoomStack mobile.
/// Swap with Keystore/Keychain-backed storage (e.g., flutter_secure_storage)
/// when running on devices with platform plugin dependencies installed.
abstract class SessionStorage {
  Future<void> writeSession(String key, String value);
  Future<String?> readSession(String key);
  Future<void> clearAll();
}

class MemorySessionStorage implements SessionStorage {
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
