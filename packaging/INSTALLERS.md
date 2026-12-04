# GamesPlanet PS2 USB builds

GitHub Actions builds the Windows x64 EXE and the unsigned Android APK. The owner signs the Android APK with the same private key for each update. Keep the signing key outside GitHub when signing locally.

The Android launcher checks for future updates in its own window. For Google sign-in, registration, access keys and USB file selection it opens the HTTPS customer app in Chrome. Windows bundles the preview, server, owner tools and USB helper. See the main README for hosting, the `/admin` approval queue, and publishing signed app updates.
