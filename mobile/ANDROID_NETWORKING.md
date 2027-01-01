# Android device networking

The generated Android platform project is not tracked in this repository. Apply these changes to your existing local Android project; do not overwrite its manifest, application ID, signing settings, Gradle files or other permissions. For a fresh checkout without an Android project, generate the Android scaffold using your existing application's organization/package settings and Flutter SDK before building. Review generated changes before committing them.

## Internet access

In `android/app/src/main/AndroidManifest.xml`, add this direct child of the existing `<manifest>` if missing:

```xml
<uses-permission android:name="android.permission.INTERNET" />
```

## Debug-only local HTTP

For a development APK on a trusted Wi-Fi network, merge the following into `android/app/src/debug/AndroidManifest.xml` (preserve existing elements):

```xml
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:tools="http://schemas.android.com/tools">
    <application android:usesCleartextTraffic="true"
        tools:replace="android:usesCleartextTraffic" />
</manifest>
```

Keep cleartext disabled in the main/release manifest (`android:usesCleartextTraffic="false"` on the existing application element). If the project already uses `android:networkSecurityConfig`, review that resource instead: Android's network security configuration takes precedence on supported versions. Create a debug-only override of that resource if local HTTP is necessary, retaining the release configuration and trust anchors. Never disable certificate validation or permit cleartext in a release APK.

Use test credentials only on a trusted local development network. Prefer HTTPS whenever practical.

## Diagnose before changing accounts or the database

1. From the laptop, check `http://localhost:5000/api/v1/health/live`.
2. Start Flask with `flask --app wsgi run --host=0.0.0.0 --port=5000` without debug mode on the LAN. Confirm its current LAN IPv4 address (e.g. Windows `ipconfig`).
3. From the phone's browser, use the same IP and port for `/api/v1/health/live`, then `/api/v1/health/ready`. If only readiness fails, check backend configuration and restricted database connectivity. Do not change database security or run migrations.
4. Rebuild the debug APK with `--dart-define=API_BASE_URL=http://<laptop-ip>:5000`. Use `10.0.2.2` only for the standard Android emulator.
5. Try sign-in. HTTP 401 indicates invalid credentials; 403 indicates missing active company access. Transport errors and timeouts now show safe user-facing messages. The login request has a 15-second timeout; standard API requests use 30 seconds and OCR extraction allows two minutes. A timed-out mutation may still have been processed on the server; do not automatically repeat it with a new idempotency key.
6. Confirm a release build uses an explicit public HTTPS backend URL, with cleartext disabled.

The backend already exposes both health endpoints. If running the Docker image, the Gunicorn process listens on port 8000 internally; publish a matching host port before configuring the mobile URL. Production requires a deployed HTTPS API, not direct access to PostgreSQL/Neon.
