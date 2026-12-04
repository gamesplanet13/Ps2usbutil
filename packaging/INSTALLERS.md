# GamesPlanet PS2 USB installers

Open the most recent successful [installer build](https://github.com/gamesplanet13/Ps2usbutil/actions/workflows/installers.yml). Its Artifacts section has the Android APK and Windows x64 EXE.

- Android installs an app with a native removable-storage check. Enter the deployed customer app's HTTPS origin and choose **Open PS2 USB installer**. Chrome handles OAuth, access-key redemption and USB folder writes.
- Windows runs the bundled launcher, local preview, owner tools and Windows USB helper without a separate Python installation. The enabled customer workflow opens Chrome or Edge with the configured customer app origin. Run the EXE as administrator when the USB formatter needs elevated access.
- To run the Windows owner key manager from PowerShell, use `./GamesPlanet_PS2_USB.exe --owner-keys`. To run the app backend or library bridge use `./GamesPlanet_PS2_USB.exe --serve` followed by normal server options. Set `GP_DATA` to your existing customer app data directory so existing access keys and plans remain available. To register a starter key through the EXE, put the owner ZIP’s `starter_access_key.json` in that data directory.
- The Android CI build uses a test signing key generated on the runner. A commercial release needs a stable owner-controlled signing key for upgrades. The Windows build needs an owner Authenticode certificate if you require publisher verification.

Live customer access still requires the existing HTTPS backend and Google sign-in configuration. The Windows preview includes only a generated test ISO. See the repository README for hosting and USB details.
