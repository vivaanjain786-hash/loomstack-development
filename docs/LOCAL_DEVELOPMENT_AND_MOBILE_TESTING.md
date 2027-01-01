# Local Development & Physical Android Device Testing (Windows)

## Verified Local Toolchain (`D:\DevTools\`)
- **JDK:** Microsoft OpenJDK `17.0.21.1+2-LTS` (`D:\DevTools\jdk\jdk-17.0.21.1+2`)
- **Flutter:** `3.50.4` stable (`D:\DevTools\flutter`)
- **Dart:** `3.14.4` (bundled with Flutter)
- **Android SDK:** `D:\DevTools\android-sdk` (`android-35`, `android-36`, build-tools `35.0.0` & `36.0.0`)
- **ADB:** `1.0.41` (`37.0.3-16887417`)
- **Environment helper:** dot-source `. .\scripts\use-dev-env.ps1` (keeps Gradle, pub, temp, and Android prefs on `D:\DevTools\`, protecting low-space `C:`).

## Architecture Rules
- Mobile and Web NEVER connect directly to PostgreSQL.
- All database access goes through the Flask API (`/api/v1/*`) using signed transaction context as `loomstack_app`.
- Configure `backend/.env` and `web/.env.local` locally (never commit secrets).

## 1. Start Flask Backend (LAN-accessible)
```cmd
cd /d D:\LoomStack\loomstack-sha256\backend
.venv\Scripts\python.exe -m flask --app wsgi:app run --host 0.0.0.0 --port 5000
```
Or in PowerShell:
```powershell
.\scripts\start-dev-backend.ps1
```
Health check:
```powershell
curl http://192.168.137.1:5000/api/v1/health/live
```

## 1b. Activate an Explicitly Selected Validation Staff Account
Passwords are never defaulted or echoed (prompted via hidden input):
```cmd
cd /d D:\LoomStack\loomstack-sha256
backend\.venv\Scripts\python.exe backend\scripts\activate_staff_user.py --list
backend\.venv\Scripts\python.exe backend\scripts\activate_staff_user.py --user-id <USER_UUID>
```
To issue a single-use expiring activation token instead of typing a password now:
```cmd
backend\.venv\Scripts\python.exe backend\scripts\activate_staff_user.py --user-id <USER_UUID> --issue-token
```

## 2. Start Next.js Management Dashboard
```powershell
.\scripts\start-dev-web.ps1
```
Open: `http://localhost:3000`

## 3. Connect Physical Android Phone Over Wi-Fi
1. Find your PC's Wi-Fi IPv4 address:
   ```powershell
   ipconfig
   ```
   Example: `192.168.1.42`.
2. Allow inbound TCP port `5000` on Private network in Windows Firewall (if prompted or via admin PowerShell):
   ```powershell
   New-NetFirewallRule -DisplayName "LoomStack Flask Dev 5000" -Direction Inbound -Protocol TCP -LocalPort 5000 -Profile Private -Action Allow
   ```
3. Verify from your phone browser: `http://192.168.1.42:5000/api/v1/health/live`.
4. Build debug APK (via GitHub Actions `.github/workflows/mobile-android.yml` or on a machine with Flutter SDK):
   ```powershell
   cd mobile
   flutter pub get
   flutter analyze
   flutter test
   flutter build apk --debug --dart-define=API_BASE_URL=http://192.168.1.42:5000
   ```
   Output APK: `mobile/build/app/outputs/flutter-apk/app-debug.apk`.
5. Install on physical Android phone:
   ```powershell
   adb install -r mobile/build/app/outputs/flutter-apk/app-debug.apk
   ```
   *(Android debug manifest allows cleartext HTTP solely in debug builds via `src/debug/res/xml/network_security_config.xml`; release builds strictly enforce HTTPS.)*

## Troubleshooting
- **Connection refused from phone:** Ensure phone and PC are on the same Wi-Fi (not guest isolation) and Flask is bound to `0.0.0.0:5000`.
- **401 / 403 errors:** Confirm valid login token, `X-Company-Id`, and `X-Tenant-Id` (returned authoritatively by `/api/v1/auth/login`).
- **Missing Flutter SDK:** Flutter is not installed in the current Windows runner; trigger the **Mobile Android** workflow in GitHub Actions to generate the installable `loomstack-android-debug` APK artifact.
