import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:crypto/crypto.dart';
import 'package:flutter_image_compress/flutter_image_compress.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sqflite/sqflite.dart';
import 'package:uuid/uuid.dart';

import 'api_client.dart';

/// Per-install, company-partitioned offline data and bounded image cache.
class LoomStorage {
  LoomStorage._(this._db, this._root);
  final Database _db;
  final Directory _root;
  static const cacheLimitBytes = int.fromEnvironment(
        'LOOM_IMAGE_CACHE_LIMIT_MB',
        defaultValue: 96,
      ) *
      1024 *
      1024;
  static const tempRetention = Duration(
    days: int.fromEnvironment('LOOM_TEMP_RETENTION_DAYS', defaultValue: 3),
  );
  static Future<LoomStorage>? _opening;
  static final Map<String, Future<File>> _downloads = {};
  static Future<LoomStorage> open() => _opening ??= _create();

  static Future<LoomStorage> _create() async {
    final root = await getApplicationSupportDirectory();
    final safe = Directory(p.join(root.path, 'loomstack-private'));
    final cache = Directory(p.join(safe.path, 'image-cache'));
    final temp = Directory(p.join(safe.path, 'temporary-documents'));
    await Future.wait([
      safe.create(recursive: true),
      cache.create(recursive: true),
      temp.create(recursive: true),
    ]);
    final db = await openDatabase(
      p.join(safe.path, 'offline.sqlite'),
      version: 2,
      onCreate: (db, _) async {
        await db.execute(
          '''CREATE TABLE drafts(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
          kind TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
          created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)''',
        );
        await db.execute(
            '''CREATE TABLE sync_queue(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
          endpoint TEXT NOT NULL, payload TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
          next_attempt INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
          last_error TEXT, created_at INTEGER NOT NULL)''');
        await db.execute(
          'CREATE INDEX sync_due ON sync_queue(company_id,status,next_attempt)',
        );
        await db.execute(
          '''CREATE TABLE image_cache(cache_key TEXT PRIMARY KEY, path TEXT NOT NULL,
          source_url TEXT NOT NULL, size INTEGER NOT NULL, accessed_at INTEGER NOT NULL, etag TEXT)''',
        );
        await db.execute(
            '''CREATE TABLE ocr_results(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
          document_ref TEXT, extracted_text TEXT NOT NULL, structured_result TEXT,
          created_at INTEGER NOT NULL)''');
        await db.execute(
            '''CREATE TABLE pending_documents(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
          path TEXT NOT NULL, mime_type TEXT NOT NULL, original_filename TEXT NOT NULL,
          attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL,
          last_error TEXT, status TEXT NOT NULL DEFAULT 'pending')''');
      },
      onUpgrade: (db, oldVersion, _) async {
        if (oldVersion < 2) {
          await db.execute(
              '''CREATE TABLE ocr_results(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
            document_ref TEXT, extracted_text TEXT NOT NULL, structured_result TEXT, created_at INTEGER NOT NULL)''');
          await db.execute(
              '''CREATE TABLE pending_documents(id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
            path TEXT NOT NULL, mime_type TEXT NOT NULL, original_filename TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, next_attempt INTEGER NOT NULL,
            last_error TEXT, status TEXT NOT NULL DEFAULT 'pending')''');
        }
      },
    );
    final result = LoomStorage._(db, safe);
    await result.cleanupExpiredTemporaryFiles();
    return result;
  }

  Future<void> saveDraft(
    String companyId,
    String kind,
    Map<String, dynamic> payload,
  ) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    final id = payload['idempotency_key']?.toString() ?? const Uuid().v4();
    final copy = {...payload, 'idempotency_key': id};
    await _db.insert(
        'drafts',
        {
          'id': id,
          'company_id': companyId,
          'kind': kind,
          'payload': jsonEncode(copy),
          'created_at': now,
          'updated_at': now,
        },
        conflictAlgorithm: ConflictAlgorithm.ignore);
    await _db.insert(
        'sync_queue',
        {
          'id': id,
          'company_id': companyId,
          'endpoint': _endpointFor(kind),
          'payload': jsonEncode(copy),
          'next_attempt': now,
          'created_at': now,
        },
        conflictAlgorithm: ConflictAlgorithm.ignore);
  }

  String _endpointFor(String kind) => switch (kind) {
        'enquiry' => 'internal/sales/enquiries',
        'sales_order' => 'sales/orders',
        'goods_receiving' => 'receipts',
        'inventory_adjustment' => 'inventory/adjustments',
        'document_scan' => 'documents',
        _ => throw ArgumentError.value(
            kind,
            'kind',
            'Unsupported offline draft type',
          ),
      };

  Future<void> sync(LoomStackApi api) async {
    final company = api.companyId;
    if (company == null) return;
    final due = await _db.query(
      'sync_queue',
      where: "company_id=? AND status='pending' AND next_attempt<=?",
      whereArgs: [company, DateTime.now().millisecondsSinceEpoch],
      orderBy: 'created_at',
    );
    for (final row in due) {
      try {
        await api.post(
          row['endpoint']! as String,
          Map<String, dynamic>.from(
            jsonDecode(row['payload']! as String) as Map,
          ),
          idempotencyKey: row['id']! as String,
        );
        await _db.update(
          'sync_queue',
          {'status': 'synced'},
          where: 'id=?',
          whereArgs: [row['id']],
        );
        await _db.update(
          'drafts',
          {'state': 'synced'},
          where: 'id=?',
          whereArgs: [row['id']],
        );
      } on ApiException catch (error) {
        // Validation/conflict responses are retained for explicit user resolution.
        final conflict = error.statusCode == 409 || error.statusCode == 422;
        final attempts = (row['attempts']! as int) + 1;
        final delay = min(24 * 60 * 60, 1 << min(attempts, 16));
        await _db.update(
          'sync_queue',
          {
            'status': conflict ? 'failed' : 'pending',
            'attempts': attempts,
            'next_attempt': DateTime.now()
                .add(Duration(seconds: delay))
                .millisecondsSinceEpoch,
            'last_error': error.message,
          },
          where: 'id=?',
          whereArgs: [row['id']],
        );
        if (conflict) {
          await _db.update(
            'drafts',
            {'state': 'failed'},
            where: 'id=?',
            whereArgs: [row['id']],
          );
        }
      } catch (error) {
        final attempts = (row['attempts']! as int) + 1;
        await _db.update(
          'sync_queue',
          {
            'attempts': attempts,
            'next_attempt': DateTime.now()
                .add(Duration(seconds: min(86400, 1 << min(attempts, 16))))
                .millisecondsSinceEpoch,
            'last_error': error.toString(),
          },
          where: 'id=?',
          whereArgs: [row['id']],
        );
      }
    }
    final documents = await _db.query('pending_documents',
        where: "company_id=? AND status='pending' AND next_attempt<=?",
        whereArgs: [company, DateTime.now().millisecondsSinceEpoch]);
    for (final row in documents) {
      final file = File(row['path']! as String);
      try {
        await api.uploadDocument(file,
            mimeType: row['mime_type']! as String,
            idempotencyKey: row['id']! as String);
        if (await file.exists()) await file.delete();
        await _db
            .delete('pending_documents', where: 'id=?', whereArgs: [row['id']]);
      } on ApiException catch (error) {
        final attempts = (row['attempts']! as int) + 1;
        final conflict = error.statusCode == 409 || error.statusCode == 422;
        await _db.update(
            'pending_documents',
            {
              'status': conflict ? 'failed' : 'pending',
              'attempts': attempts,
              'next_attempt': DateTime.now()
                  .add(Duration(seconds: min(86400, 1 << min(attempts, 16))))
                  .millisecondsSinceEpoch,
              'last_error': error.message
            },
            where: 'id=?',
            whereArgs: [row['id']]);
      } catch (error) {
        final attempts = (row['attempts']! as int) + 1;
        await _db.update(
            'pending_documents',
            {
              'attempts': attempts,
              'next_attempt': DateTime.now()
                  .add(Duration(seconds: min(86400, 1 << min(attempts, 16))))
                  .millisecondsSinceEpoch,
              'last_error': error.toString()
            },
            where: 'id=?',
            whereArgs: [row['id']]);
      }
    }
  }

  Future<File> compressFabricImage(String sourcePath) async {
    final temp = Directory(p.join(_root.path, 'temporary-documents'));
    final output = p.join(temp.path, '${const Uuid().v4()}.jpg');
    final file = await FlutterImageCompress.compressAndGetFile(
      sourcePath,
      output,
      minWidth: 1800,
      minHeight: 1800,
      quality: 78,
      format: CompressFormat.jpeg,
    );
    if (file == null) throw StateError('Image compression failed');
    return File(file.path);
  }

  Future<File> cachedImage(
    String url, {
    Map<String, String> headers = const {},
    String? version,
  }) async {
    final key = sha256.convert(utf8.encode('$url|${version ?? ''}')).toString();
    final active = _downloads[key];
    if (active != null) return active;
    final pending = _downloadImage(key, url, headers);
    _downloads[key] = pending;
    try {
      return await pending;
    } finally {
      _downloads.remove(key);
    }
  }

  Future<File> _downloadImage(
    String key,
    String url,
    Map<String, String> headers,
  ) async {
    final cached = await _db.query(
      'image_cache',
      where: 'cache_key=?',
      whereArgs: [key],
      limit: 1,
    );
    if (cached.isNotEmpty) {
      final file = File(cached.first['path']! as String);
      if (await file.exists()) {
        await _db.update(
          'image_cache',
          {'accessed_at': DateTime.now().millisecondsSinceEpoch},
          where: 'cache_key=?',
          whereArgs: [key],
        );
        return file;
      }
      await _db.delete('image_cache', where: 'cache_key=?', whereArgs: [key]);
    }
    final response = await http.get(Uri.parse(url), headers: headers);
    if (response.statusCode != 200) {
      throw HttpException('Image download failed (${response.statusCode})');
    }
    final dir = Directory(p.join(_root.path, 'image-cache'));
    final file = File(p.join(dir.path, key));
    await file.writeAsBytes(response.bodyBytes, flush: true);
    await _db.insert('image_cache', {
      'cache_key': key,
      'path': file.path,
      'source_url': url,
      'size': response.bodyBytes.length,
      'accessed_at': DateTime.now().millisecondsSinceEpoch,
      'etag': response.headers['etag'],
    });
    await _trimImageCache();
    return file;
  }

  Future<File> compressCatalogueThumbnail(String sourcePath) async {
    final dir = Directory(p.join(_root.path, 'temporary-documents'));
    final output = p.join(dir.path, '${const Uuid().v4()}-thumb.jpg');
    final image = await FlutterImageCompress.compressAndGetFile(
      sourcePath,
      output,
      minWidth: 360,
      minHeight: 360,
      quality: 65,
      format: CompressFormat.jpeg,
    );
    if (image == null) throw StateError('Thumbnail compression failed');
    return File(image.path);
  }

  Future<void> invalidateImage(String url) async {
    final rows = await _db.query(
      'image_cache',
      where: 'source_url=?',
      whereArgs: [url],
    );
    for (final row in rows) {
      final key = row['cache_key']! as String;
      final file = File(row['path']! as String);
      if (await file.exists()) await file.delete();
      await _db.delete('image_cache', where: 'cache_key=?', whereArgs: [key]);
    }
  }

  Future<void> _trimImageCache() async {
    final rows = await _db.query('image_cache', orderBy: 'accessed_at ASC');
    var total = rows.fold<int>(0, (sum, row) => sum + (row['size']! as int));
    for (final row in rows) {
      if (total <= cacheLimitBytes) break;
      final file = File(row['path']! as String);
      if (await file.exists()) await file.delete();
      total -= row['size']! as int;
      await _db.delete(
        'image_cache',
        where: 'cache_key=?',
        whereArgs: [row['cache_key']],
      );
    }
  }

  Future<String> recognizeText(String imagePath) async {
    final recognizer = TextRecognizer(script: TextRecognitionScript.latin);
    try {
      return (await recognizer.processImage(InputImage.fromFilePath(imagePath)))
          .text;
    } finally {
      await recognizer.close();
    }

    Future<String> sha256File(File file) async {
      final digest = sha256.convert(await file.readAsBytes());
      return digest.toString();
    }
  }

  Future<void> saveOcrResult(
    String companyId,
    String documentRef,
    String extractedText, {
    Map<String, dynamic>? structuredResult,
  }) async {
    await _db.insert('ocr_results', {
      'id': const Uuid().v4(),
      'company_id': companyId,
      'document_ref': documentRef,
      'extracted_text': extractedText,
      'structured_result':
          structuredResult == null ? null : jsonEncode(structuredResult),
      'created_at': DateTime.now().millisecondsSinceEpoch,
    });
  }

  Future<File> createTemporaryDocument(String sourcePath) async {
    final dir = Directory(p.join(_root.path, 'temporary-documents'));
    final target = File(
      p.join(dir.path, '${const Uuid().v4()}${p.extension(sourcePath)}'),
    );
    return File(sourcePath).copy(target.path);
  }

  Future<String> queueDocumentUpload(String companyId, String sourcePath,
      {required String mimeType}) async {
    final id = const Uuid().v4();
    final source = File(sourcePath);
    final name = p.basename(sourcePath);
    final directory = Directory(p.join(_root.path, 'pending-uploads'));
    await directory.create(recursive: true);
    final retained =
        await source.copy(p.join(directory.path, '$id-${p.basename(name)}'));
    await _db.insert('pending_documents', {
      'id': id,
      'company_id': companyId,
      'path': retained.path,
      'mime_type': mimeType,
      'original_filename': name,
      'next_attempt': DateTime.now().millisecondsSinceEpoch
    });
    return id;
  }

  Future<void> cleanupExpiredTemporaryFiles() async {
    final dir = Directory(p.join(_root.path, 'temporary-documents'));
    if (!await dir.exists()) return;
    final cutoff = DateTime.now().subtract(tempRetention);
    // Only the dedicated scratch directory is swept; queued uploads live elsewhere.
    await for (final entity in dir.list()) {
      if (entity is File && (await entity.stat()).modified.isBefore(cutoff)) {
        await entity.delete();
      }
    }
  }

  Future<StorageUsage> usage({required String companyId}) async {
    final images =
        (await _db.rawQuery('SELECT COALESCE(SUM(size),0) n FROM image_cache'))
            .first['n'] as int;
    final pendingRecords = Sqflite.firstIntValue(
          await _db.rawQuery(
              "SELECT COUNT(*) FROM sync_queue WHERE company_id=? AND status='pending'",
              [companyId]),
        ) ??
        0;
    final pendingFiles = Sqflite.firstIntValue(await _db.rawQuery(
            "SELECT COUNT(*) FROM pending_documents WHERE company_id=? AND status='pending'",
            [companyId])) ??
        0;
    final failedRecords = Sqflite.firstIntValue(await _db.rawQuery(
            "SELECT (SELECT COUNT(*) FROM sync_queue WHERE company_id=? AND status='failed') + "
            "(SELECT COUNT(*) FROM pending_documents WHERE company_id=? AND status='failed')",
            [companyId, companyId])) ??
        0;
    final cacheBytes = images;
    final tempBytes = await _directoryBytes(
      Directory(p.join(_root.path, 'temporary-documents')),
    );
    final dbBytes = await File(p.join(_root.path, 'offline.sqlite')).length();
    final ocrBytes = await _db.rawQuery(
      'SELECT COALESCE(SUM(LENGTH(extracted_text)+COALESCE(LENGTH(structured_result),0)),0) n FROM ocr_results WHERE company_id=?',
      [companyId],
    );
    return StorageUsage(
      cacheBytes,
      pendingRecords + pendingFiles,
      failedRecords,
      ocrBytes.first['n'] as int,
      tempBytes,
      dbBytes,
      await _directoryBytes(_root),
    );
  }

  Future<int> _directoryBytes(Directory dir) async {
    var bytes = 0;
    if (await dir.exists()) {
      await for (final entity in dir.list(recursive: true)) {
        if (entity is File) {
          bytes += await entity.length();
        }
      }
    }
    return bytes;
  }

  Future<void> clearSafeCaches() async {
    final rows = await _db.query('image_cache');
    for (final row in rows) {
      final file = File(row['path']! as String);
      if (await file.exists()) await file.delete();
    }
    await _db.delete('image_cache');
    await cleanupExpiredTemporaryFiles();
  }
}

class StorageUsage {
  const StorageUsage(this.cachedImages, this.pendingUploads, this.failedRecords,
      this.ocrResources, this.temporaryFiles, this.offlineDatabase, this.total);
  final int cachedImages,
      pendingUploads,
      failedRecords,
      ocrResources,
      temporaryFiles,
      offlineDatabase,
      total;
}
