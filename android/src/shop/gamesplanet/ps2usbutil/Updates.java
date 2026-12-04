package shop.gamesplanet.ps2usbutil;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.PendingIntent;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.widget.TextView;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.concurrent.Executors;
import java.util.concurrent.ExecutorService;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

final class Updates {
    private static final long MAX_APK = 100L * 1024 * 1024;
    private final Activity activity;
    private final TextView status;
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private boolean busy;
    private long lastCheck;
    private String lastOrigin = "";

    Updates(Activity activity, TextView status) {
        this.activity = activity;
        this.status = status;
    }

    private HttpsURLConnection connection(String origin, String path) throws Exception {
        URL url = new URL(new URL(origin), path);
        HttpsURLConnection result = (HttpsURLConnection) url.openConnection();
        result.setInstanceFollowRedirects(false);
        result.setConnectTimeout(12000);
        result.setReadTimeout(25000);
        result.setUseCaches(false);
        return result;
    }

    private JSONObject latest(String origin) throws Exception {
        HttpsURLConnection source = connection(origin, "/updates/android/latest.json");
        try {
            if (source.getResponseCode() == 404) return null;
            if (source.getResponseCode() != 200) throw new IllegalStateException("Update server unavailable.");
            try (InputStream in = source.getInputStream();
                 ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[4096];
                for (int n; (n = in.read(buffer)) != -1;) {
                    if (out.size() + n > 16384) throw new IllegalStateException("Invalid update manifest.");
                    out.write(buffer, 0, n);
                }
                return new JSONObject(out.toString("UTF-8"));
            }
        } finally { source.disconnect(); }
    }

    void check(String origin, boolean manual) {
        long now = android.os.SystemClock.elapsedRealtime();
        if (busy || (!manual && origin.equals(lastOrigin) && now - lastCheck < 30000)) return;
        busy = true;
        lastOrigin = origin;
        lastCheck = now;
        if (manual) status.setText("Checking for updates…");
        io.execute(() -> {
            try {
                JSONObject release = latest(origin);
                PackageInfo here = activity.getPackageManager().getPackageInfo(activity.getPackageName(), 0);
                long current = version(here);
                if (release == null) {
                    finish(manual ? "No update is published on this server." : "");
                } else if (release.getLong("versionCode") <= current) {
                    finish("Up to date · " + here.versionName);
                } else {
                    String title = release.getString("versionName");
                    activity.runOnUiThread(() -> {
                        if (activity.isFinishing() || activity.isDestroyed()) return;
                        status.setText("Update available · " + title);
                        new AlertDialog.Builder(activity).setTitle("GamesPlanet update " + title)
                            .setMessage("Download the update here and confirm installation in Android.")
                            .setNegativeButton("Later", null)
                            .setPositiveButton("Update", (dialog, which) -> download(origin, release))
                            .setOnDismissListener(dialog -> { if (!status.getText().toString().startsWith("Downloading")) busy = false; })
                            .show();
                    });
                }
            } catch (Exception e) {
                finish(manual ? "Update check failed. Check the server address and try again." : "");
            }
        });
    }

    private static long version(PackageInfo pack) {
        return Build.VERSION.SDK_INT >= 28 ? pack.getLongVersionCode() : pack.versionCode;
    }

    private void finish(String note) {
        activity.runOnUiThread(() -> { busy = false; if (!note.isEmpty()) status.setText(note); });
    }

    private void download(String origin, JSONObject release) {
        if (!activity.getPackageManager().canRequestPackageInstalls()) {
            status.setText("Allow this app to install updates, then check again.");
            try {
                activity.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                    Uri.parse("package:" + activity.getPackageName())));
            } catch (android.content.ActivityNotFoundException e) {
                finish("Allow installs from GamesPlanet in Android settings, then try again.");
            }
            return;
        }
        busy = true;
        status.setText("Downloading update…");
        io.execute(() -> {
            File candidate = null;
            try {
                long wanted = release.getLong("versionCode");
                long length = release.getLong("size");
                String hash = release.getString("sha256");
                String path = release.getString("apk");
                if (!hash.matches("[a-f0-9]{64}") || !path.equals("/updates/android/" + wanted + "-" + hash + ".apk")
                        || length <= 0 || length > MAX_APK) {
                    throw new IllegalStateException("Invalid update manifest.");
                }
                candidate = File.createTempFile("update-", ".apk", activity.getCacheDir());
                fetch(origin, path, candidate, length, hash);
                validate(candidate, wanted);
                install(candidate);
                finish("Follow Android’s update confirmation.");
            } catch (Exception e) {
                String note = e.getMessage();
                finish(note == null || note.length() > 180 ? "Update failed. Try again." : note);
            } finally {
                if (candidate != null) candidate.delete();
            }
        });
    }

    private void fetch(String origin, String path, File candidate, long expected, String hash) throws Exception {
        HttpsURLConnection source = connection(origin, path);
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long total = 0;
        try {
            if (source.getResponseCode() != 200) throw new IllegalStateException("Update download unavailable.");
            try (InputStream in = source.getInputStream(); FileOutputStream out = new FileOutputStream(candidate)) {
                byte[] buffer = new byte[65536];
                long last = 0;
                for (int size; (size = in.read(buffer)) != -1;) {
                    total += size;
                    if (total > expected) throw new IllegalStateException("Update size mismatch.");
                    digest.update(buffer, 0, size);
                    out.write(buffer, 0, size);
                    int percent = (int) (100L * total / expected);
                    if (total - last >= 256 * 1024) {
                        last = total;
                        activity.runOnUiThread(() -> status.setText("Downloading update · " + percent + "%"));
                    }
                }
            }
        } finally { source.disconnect(); }
        StringBuilder obtained = new StringBuilder(64);
        for (byte value : digest.digest()) obtained.append(String.format(java.util.Locale.ROOT, "%02x", value & 255));
        if (total != expected || !obtained.toString().equals(hash))
            throw new IllegalStateException("Downloaded update failed its SHA-256 check.");
    }

    @SuppressWarnings("deprecation")
    private void validate(File candidate, long wanted) throws Exception {
        PackageManager manager = activity.getPackageManager();
        int flags = Build.VERSION.SDK_INT >= 28 ? PackageManager.GET_SIGNING_CERTIFICATES : PackageManager.GET_SIGNATURES;
        PackageInfo current = manager.getPackageInfo(activity.getPackageName(), flags);
        PackageInfo next = manager.getPackageArchiveInfo(candidate.getAbsolutePath(), flags);
        if (next == null || !activity.getPackageName().equals(next.packageName)
                || version(next) != wanted || wanted <= version(current)) {
            throw new IllegalStateException("This APK is not a newer GamesPlanet update.");
        }
        Signature[] oldCert = Build.VERSION.SDK_INT >= 28 ? current.signingInfo.getApkContentsSigners() : current.signatures;
        Signature[] newCert = Build.VERSION.SDK_INT >= 28 ? next.signingInfo.getApkContentsSigners() : next.signatures;
        if (oldCert == null || !Arrays.equals(oldCert, newCert))
            throw new IllegalStateException("The update signing certificate does not match.");
    }

    private void install(File candidate) throws Exception {
        PackageInstaller installer = activity.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(activity.getPackageName());
        params.setSize(candidate.length());
        if (Build.VERSION.SDK_INT >= 31) params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
        int id = installer.createSession(params);
        boolean finished = false;
        try (PackageInstaller.Session session = installer.openSession(id)) {
            try (FileInputStream input = new FileInputStream(candidate);
                 OutputStream output = session.openWrite("base.apk", 0, candidate.length())) {
                byte[] buffer = new byte[65536];
                for (int size; (size = input.read(buffer)) != -1;) output.write(buffer, 0, size);
                session.fsync(output);
            }
            Intent callback = new Intent(activity, UpdateReceiver.class);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
            session.commit(PendingIntent.getBroadcast(activity, id, callback, flags).getIntentSender());
            finished = true;
        } finally { if (!finished) installer.abandonSession(id); }
    }
}
