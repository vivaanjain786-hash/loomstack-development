# LoomStack for phones

This branch contains the Flutter client, an offline visual preview, and corresponding Flask route changes. No production database changes are required by the client. Use a development environment with the catalogue tables and appropriate permissions.

## Android over USB

Use Flutter stable with Dart 3.13 or newer, Android Studio and an Android SDK. Enable USB debugging on your own device and accept the prompt for your computer. From this repository's root:

```sh
cd mobile
flutter doctor
flutter devices
flutter create --platforms=android --project-name loomstack_mobile --no-pub .
flutter pub get
flutter run -t lib/preview.dart
```

Run the create command once if the android folder is absent. It generates platform and template files locally. Do not use --overwrite. Choose a device with -d DEVICE_ID if multiple devices appear. The preview lets you switch between staff and buyer screens and themes. Sample data is local. No login, camera operation or transaction is performed. Staff shortcuts explain which tools require a connected session.

## Connected mode

Start the Flask development service from this branch using the root README. Confirm that the test database, permissions, tenant and signed context are configured. For Android over USB with the service listening on the computer's loopback port 5000:

```sh
adb reverse tcp:5000 tcp:5000
flutter run -t lib/main.dart --dart-define=API_BASE_URL=http://127.0.0.1:5000 --dart-define=LOOMSTACK_TENANT_ID=YOUR_TENANT_UUID
```

Replace the tenant placeholder with the development tenant. For a remote environment use a trusted HTTPS endpoint. Use local HTTP only in debug builds with synthetic data. If Android disallows HTTP, use an HTTPS development URL. The Android emulator uses 10.0.2.2 by default. For iOS development use macOS and Xcode, generate the ios runner, configure signing, camera and photo usage descriptions and meet ML Kit's deployment requirements.

## Integration boundaries

- Staff use internal company membership. Dashboard counts come from procurement, availability and master lists. Stock lines count rows, not unique designs or metres. Existing order, receipt, dispatch, document scan and storage workflows remain in main.dart.
- Customer sign-in uses the customer principal. Active memberships include the company name. The portal requests only customer catalogue, favourite and enquiry endpoints. The catalogue exposes a favourite target only for an unambiguous single published product per design and company.
- A request is reviewed before submission. Quantity, unit and design ID are posted with an idempotency key. A confirmed enquiry does not allocate stock or approve an order.
- Customer order history, document downloads, push, delivery verification and authenticator MFA are not implemented by this change. Do not release the customer flow before the required authentication and isolation checks. Preview patterns are decorative. Real product photography requires an approved media contract.

## Checks

Run flutter analyze, flutter test and dart run tool/contract_smoke.dart inside mobile. The smoke test uses a loopback mock, not Flask. Test the development backend separately with authorised accounts from both companies, including restricted roles, duplicate submissions, offline handling, document capture and device permissions before rollout.
