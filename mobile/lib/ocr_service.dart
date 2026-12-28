import 'dart:io';
import 'package:crypto/crypto.dart';
import 'package:google_mlkit_barcode_scanning/google_mlkit_barcode_scanning.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';

class OcrCapturePayload {
  final String companyId;
  final String mill;
  final String? brand;
  final String documentType;
  final String localFilePath;
  final String fileSha256;
  final String rawText;
  final String? primaryBarcodeRaw;
  final String? barcodeSymbology;
  final List<String> allBarcodes;
  final int processingLatencyMs;

  const OcrCapturePayload({
    required this.companyId,
    required this.mill,
    required this.documentType,
    required this.localFilePath,
    required this.fileSha256,
    required this.rawText,
    required this.allBarcodes,
    required this.processingLatencyMs,
    this.brand,
    this.primaryBarcodeRaw,
    this.barcodeSymbology,
  });

  Map<String, dynamic> toApiJson({required String uploadedPhotoReference}) => {
        'company_id': companyId,
        'mill': mill,
        'brand': brand,
        'document_type': documentType,
        'file_sha256': fileSha256,
        'source_photo_reference': uploadedPhotoReference,
        'raw_text': rawText,
        'barcode_raw': primaryBarcodeRaw,
        'barcode_symbology': barcodeSymbology,
        'all_barcodes': allBarcodes,
        'processing_latency_ms': processingLatencyMs,
      };
}

class LoomStackOnDeviceOcrService {
  final TextRecognizer _textRecognizer =
      TextRecognizer(script: TextRecognitionScript.latin);
  final BarcodeScanner _barcodeScanner = BarcodeScanner();

  /// Run barcode + OCR asynchronously on a captured image file (never on live preview frames).
  Future<OcrCapturePayload> processCapturedImage({
    required File imageFile,
    required String companyId,
    required String mill,
    required String documentType,
    String? brand,
  }) async {
    final sw = Stopwatch()..start();

    final bytes = await imageFile.readAsBytes();
    final fileHash = sha256.convert(bytes).toString();
    final inputImage = InputImage.fromFilePath(imageFile.path);

    // Run barcode decoding and text recognition concurrently on-device
    final results = await Future.wait([
      _barcodeScanner.processImage(inputImage),
      _textRecognizer.processImage(inputImage),
    ]);

    final barcodes = results[0] as List<Barcode>;
    final recognizedText = results[1] as RecognizedText;
    sw.stop();

    final decodedValues = barcodes
        .map((b) => b.rawValue)
        .whereType<String>()
        .where((v) => v.isNotEmpty)
        .toList();

    final primaryBarcode = barcodes.isNotEmpty ? barcodes.first : null;

    return OcrCapturePayload(
      companyId: companyId,
      mill: mill,
      brand: brand,
      documentType: documentType,
      localFilePath: imageFile.path,
      fileSha256: fileHash,
      rawText: recognizedText.text,
      primaryBarcodeRaw: primaryBarcode?.rawValue,
      barcodeSymbology: primaryBarcode?.format.name,
      allBarcodes: decodedValues,
      processingLatencyMs: sw.elapsedMilliseconds,
    );
  }

  Future<void> dispose() async {
    await _textRecognizer.close();
    await _barcodeScanner.close();
  }
}