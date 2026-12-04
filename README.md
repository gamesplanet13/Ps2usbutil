# GamesPlanet PS2 USB

A GamesPlanet customer app for USB and OPL on Windows and Android Chrome. It includes a Windows companion for drive tools and an optional bridge that reads your store PC library directly. This package includes the app and catalog, with no commercial ISO files.

## Open the Windows preview

1. Install Python 3.11 or newer and open **Start_Preview.cmd**. Chrome or Edge can open `http://127.0.0.1:8740`.
2. Connect a spare USB and choose its root folder via **Select USB**. The preview adds a generated, non-playable fixture under **Tekken 5**. Use a blank spare USB and remove the fixture when done.
3. To see capacity or check fragmentation, open **Start_Windows_USB_Tools.cmd**, select and pair the same drive, then rescan in the main app. For a FAT32 format, launch the helper as administrator and type the shown confirmation. Formatting erases the selected volume. Avoid formatting during an active copy.

On Android, open the deployed HTTPS URL with up-to-date Chrome and optionally install it via Chrome’s menu. Connect your USB with OTG and select its root in the folder picker. The phone and its file provider must give Chrome writable access to that folder. Stay in the app during a copy. Android’s storage settings handle drive formatting. The browser can show the amount occupied by detected games, while the Windows companion can show total, used, and free volume capacity. There is no Android APK in this package.

## USB and OPL

- The app reads pre-existing ISO files in the root, CD and DVD folders and reads USBExtreme games registered in `ul.cfg`. Check the installed list to remove selected games.
- Every new installation uses USBUtil-compatible 1 GiB parts and a final shorter part if needed. Small games use the same format and have one or more parts according to size. The app writes the `ul.cfg` record after the parts and the full transfer checksum pass. Stop rolls back files for the current game when the USB remains writable.
- Source ISO and ZIP are built in. Install [7-Zip](https://www.7-zip.org/) on the source machine for RAR and 7z, and set `GP_7ZIP` to its executable if it is outside the default location. Each archive needs exactly one usable ISO. Raw BIN/CUE, password-protected archives, multipart RAR sets, and proprietary image formats require preparation before import. CD images stored in the library’s CD folder or marked `CD` in the reference file receive CD metadata. Other images default to DVD.
- ISO structure and PS2 boot serial are checked. File sizes shown in the catalog are estimates. Transfer uses the exact prepared ISO byte count. A trusted SHA-256 distinguishes an exact match from an altered or damaged file. Without a trusted reference, the app reports structural validation and transport integrity. A differing reference hash needs explicit approval to copy. Invalid disc structure blocks copy.
- Missing game covers are downloaded by serial into `ART/ID_COV.png` or `ART/ID_COV.jpg`. Existing covers are skipped. The app includes the OPL layout and cover features directly.
- Windows checks fragmentation of paired drives after copy via Windows file extents. It reports the result without relocating the data. Windows FAT32 formatting is available for eligible single-partition USB volumes. On systems where native FAT32 formatting rejects drives over 32 GiB, set `GP_FAT32FORMAT` to the trusted, absolute path of [Ridgecrop fat32format.exe](https://ridgecrop.co.uk/fat32format.htm). For older OPL builds use a single FAT32 partition on an MBR USB.
- Use **Enable notifications** to permit browser notifications and play the completion bell. Keep transfer and fragmentation checks in the foreground when the phone is likely to suspend tabs.

## Make the customer version live

The app’s default catalogue is a snapshot of all 776 entries from [the GamesPlanet PS2 Game Selector](https://gamesplanet13.github.io/gameselector/PS2GAMESELECTOR.html). The server refreshes from that source and keeps the last successful snapshot if the link is temporarily offline.

Run `python server.py` behind an HTTPS reverse proxy. Configure these values as **private server environment variables**. The Python process does not load an environment file by itself.

| Variable | What it controls |
| --- | --- |
| `GP_APP_ORIGIN` | Exact public HTTPS app origin, without trailing slash |
| `GP_DATA` | Private persistent directory for SQLite, catalog cache, source files described below and archive staging |
| `GP_PRIMARY` | Store ISO folder. The Windows default is `D:\PS2 ISO` |
| `GP_GOOGLE_CLIENT` and `GP_GOOGLE_SECRET` | Google web OAuth credentials. Register the exact redirect URI `https://your-app-domain/auth/return` |
| `GP_ACCOUNT_KEY` | Stable, private random signing key of at least 32 characters. Back up this value with SQLite to preserve account access |
| `GP_RAZORPAY_KEY` and `GP_RAZORPAY_SECRET` | Merchant test or live API credentials, matching the target environment |
| `GP_RAZORPAY_WEBHOOK` | Merchant webhook signing secret. Configure `payment_link.paid` at `https://your-app-domain/webhooks/razorpay`. Customers can also select **Check payment** |
| `GP_PRIMARY_BRIDGE` and `GP_BRIDGE_KEY` | Optional authenticated HTTPS endpoint on the owner PC and a shared random key of at least 32 characters. Put the same key on both servers |
| `GP_THIRD_CHANNEL` | Optional third YouTube URL |
| `GP_COVER_TEMPLATE` | Optional override for the art source. It must provide `{id}` and `{ext}` placeholders |

**Single PC setup.** Run the HTTPS app and the primary library on the store computer. That computer must be online for customers to use the app.

**Always-on app with a store PC source.** Run the customer app on an HTTPS host and `py -3 server.py --source-only --port 8742` on the owner PC. Route an authenticated HTTPS endpoint to the owner process and set it as `GP_PRIMARY_BRIDGE` on the customer server. The app uses the PC library first and can fall back to the archive. When the PC is off, the customer app, payment and configured archive remain available through the always-on host.

**Windows USB tools for customers.** Run the helper with the public origin, for example `py -3 windows_usb.py --app-origin https://your-app-domain`. It listens only on the customer’s own PC and only accepts that app origin for pairing-related metrics. Chrome may ask the customer to allow local network access. Pairing does not send filesystem paths to the remote app.

### Source files in the private data directory

- `aliases.json` maps a catalog title to the file’s title when the names in the primary PC folder differ. Example shape `{"Example Catalog Title": "Example PC Filename.iso"}`.
- `archive.json` maps catalog titles to HTTPS URLs that return authorized ISO, ZIP, RAR or 7z files. Each entry can be a URL or an object with `url` and optional reference fields. Add the archive URLs you control or have permission to distribute. Downloads are staged on the server and remain available while its disk and archive source are reachable. The app package does not preconfigure an archive of commercial titles.
- `references.json` maps catalog titles to objects with `sha256` and optional `serial` and `media` fields. Use hashes from known good copies. Use uppercase CD or DVD for media. Example shape `{"Example Catalog Title":{"sha256":"<64 hexadecimal digits>","serial":"SLUS_123.45","media":"DVD"}}`. This is a format example, not a real reference.
- Back up billing SQLite and the account signing key. Keep space for staged ISO files, their compressed source and concurrent copies. The staging directory can be cleared when the server is stopped.

### Owner-issued access keys

Run **Manage_Access_Keys.cmd** on the Windows machine that hosts the customer app. On other hosts, run `python manage_access_keys.py`. If the customer server uses a custom `GP_DATA` path, set the same value for the key manager or use `--data-dir`. For a separate store PC library bridge, manage keys on the customer server.

- **Generate a new key** creates a random, single-use key for any of the eight access durations. Give the complete key to the customer privately. The key inventory shows only its reference, duration and status.
- **Activate the starter key** registers the fingerprint for the separately supplied one-hour key. Give the starter code to one customer. Repeating activation leaves its original redemption or revocation status intact.
- The customer signs in with Google, fills in the registration form and submits their key for owner approval. A key starts when approved. If the customer already has an active pass, the key adds time after the current expiry. A key can be used without Razorpay being configured.
- **Revoke an unused key** takes the key reference from **List keys**. To issue another key after a key is used, generate a fresh one.

Non-interactive commands include `python manage_access_keys.py issue week`, `python manage_access_keys.py activate-starter`, `python manage_access_keys.py list` and `python manage_access_keys.py revoke KEY_REFERENCE`. Payment Links remain available for self-service purchases.

### Access plans

| Access | Price |
| --- | ---: |
| First trial, 1 hour | ₹25 |
| 1 week | ₹299 |
| 1 month | ₹999 |
| 3 months | ₹2,299 |
| 6 months | ₹3,999 |
| 9 months | ₹5,499 |
| 1 year | ₹6,599 |
| 2 years | ₹10,499 |

Plans are one-time payments for timed access. The first trial is limited to one per signed-in Google account. The server verifies payment and plan expiry before serving ISO bytes. Google sign-in is used for the customer’s account. The YouTube channel links are optional because [YouTube’s API developer policy](https://developers.google.com/youtube/terms/developer-policies) prohibits incentives for subscriptions.

## Verification

`python -m unittest discover -s tests -v`, `python tests/http_check.py` and `node tests/test_formats.mjs` exercise the server, ISO/ZIP validation, access math, mock payment handling, byte checksums and USBExtreme format. The optional `python tests/browser_check.py` requires Playwright Chromium or an executable path in `GP_CHROMIUM`. Live checkout, Google sign-in, Windows FAT32 formatting, real Android OTG storage access and booting the output on a PS2 require the corresponding account or hardware.

Technical references include [Open PS2 Loader](https://github.com/ps2homebrew/Open-PS2-Loader), [Chrome File System Access](https://developer.chrome.com/docs/capabilities/web-apis/file-system-access), [Razorpay Payment Links](https://razorpay.com/docs/api/payments/payment-links/) and [Windows retrieval pointers](https://learn.microsoft.com/en-us/windows/win32/api/winioctl/ni-winioctl-fsctl_get_retrieval_pointers).

### Registration approval and Android updates

- On the HTTPS customer server, set a random `GP_ADMIN_PASSWORD` with at least 20 characters, plus the existing `GP_ACCOUNT_KEY`. Open `/admin` to generate manual keys and approve or reject requests. The panel shows customer name, Google-verified email, mobile, access duration and payment source. Keep access to this panel private.
- A confirmed Razorpay payment creates an account-bound key. The customer submits it with name, email and mobile. The server starts or extends access when the owner approves. The WhatsApp button opens a conversation for a manual key. Set `GP_WHATSAPP` to international digits to change the destination.
- APK 1.1.0 and later automatically query the configured HTTPS origin on open or resume, and every 15 minutes while its window is open. The app validates the download checksum, Android package and signing certificate before handing the update to Android for confirmation.
- After publishing a higher version signed with the same owner certificate, copy the signed APK to the customer server and run `python publish_android.py APK VERSION_CODE VERSION_NAME`, or `GamesPlanet_PS2_USB.exe --publish-apk APK VERSION_CODE VERSION_NAME`. Use the same `GP_DATA` as the server. This publishes the APK and `/updates/android/latest.json`.
- Keep the owner Android signing key private and backed up. The earlier 1.0.0 APK used a different test certificate. Remove that test installation before installing the new owner-signed APK.
