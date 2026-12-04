package shop.gamesplanet.ps2usbutil;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.storage.StorageManager;
import android.os.storage.StorageVolume;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.ArrayList;
import java.util.List;

public final class MainActivity extends Activity {
    private static final int BACKGROUND = 0xff0b1014;
    private static final int ACCENT = 0xff9cf56c;
    private static final int SECONDARY = 0xffa4b5c2;
    private TextView storageStatus;
    private EditText address;
    private SharedPreferences preferences;
    private Updates updates;
    private TextView updateStatus;
    private final android.os.Handler timer = new android.os.Handler(android.os.Looper.getMainLooper());
    private final Runnable scheduledUpdate = new Runnable() {
        public void run() {
            checkUpdate(false);
            timer.postDelayed(this, 15 * 60 * 1000);
        }
    };

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("customer_app", Context.MODE_PRIVATE);
        getWindow().setStatusBarColor(BACKGROUND);
        getWindow().setNavigationBarColor(BACKGROUND);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BACKGROUND);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(22), dp(28), dp(22), dp(24));
        scroll.addView(content);

        TextView title = text("GamesPlanet PS2 USB", 26, ACCENT);
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        add(content, title, 0);
        add(content, text("Plug in your USB with OTG, then open the installer.", 16, SECONDARY), 12);

        storageStatus = text("", 15, 0xffeaf2f7);
        add(content, storageStatus, 24);
        add(content, button("Refresh connected storage", this::refreshStorage), 8);
        add(content, button("Android storage settings", this::openStorageSettings), 6);

        add(content, text("GamesPlanet installer address", 16, 0xffeaf2f7), 24);
        address = new EditText(this);
        address.setSingleLine(true);
        address.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        address.setHint("https://your-app-address");
        address.setText(preferences.getString("origin", ""));
        add(content, address, 5);
        Button open = button("Open PS2 USB installer", this::openInstaller);
        open.setBackgroundTintList(android.content.res.ColorStateList.valueOf(ACCENT));
        open.setTextColor(BACKGROUND);
        add(content, open, 12);
        add(content, text("Chrome opens the installer for Google sign-in, access keys and USB file selection.", 14, SECONDARY), 10);
        updateStatus = text("", 14, SECONDARY);
        add(content, updateStatus, 14);
        add(content, button("Check for app update", () -> checkUpdate(true)), 6);
        updates = new Updates(this, updateStatus);
        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (storageStatus != null) refreshStorage();
        timer.removeCallbacks(scheduledUpdate);
        timer.post(scheduledUpdate);
    }

    @Override
    protected void onPause() {
        timer.removeCallbacks(scheduledUpdate);
        super.onPause();
    }

    private void checkUpdate(boolean manual) {
        if (updates == null) return;
        String origin = preferences.getString("origin", "");
        if (origin.isEmpty()) {
            if (manual) updateStatus.setText("Save the GamesPlanet installer HTTPS address first.");
            return;
        }
        updates.check(origin, manual);
    }

    private void refreshStorage() {
        StorageManager manager = getSystemService(StorageManager.class);
        List<String> mounted = new ArrayList<>();
        if (manager != null) {
            for (StorageVolume volume : manager.getStorageVolumes()) {
                String state = volume.getState();
                if (volume.isRemovable() && ("mounted".equals(state) || "mounted_ro".equals(state))) {
                    mounted.add(volume.getDescription(this) + ("mounted_ro".equals(state) ? " (read-only)" : ""));
                }
            }
        }
        storageStatus.setText(mounted.isEmpty() ? "No removable storage mounted." :
            "Removable storage: " + String.join(", ", mounted));
    }

    private void openStorageSettings() {
        try {
            startActivity(new Intent(Settings.ACTION_INTERNAL_STORAGE_SETTINGS));
        } catch (ActivityNotFoundException e) {
            startActivity(new Intent(Settings.ACTION_SETTINGS));
        }
    }

    private void openInstaller() {
        String raw = address.getText().toString().trim();
        URI parsed;
        try {
            parsed = new URI(raw);
            if (!"https".equalsIgnoreCase(parsed.getScheme()) || parsed.getHost() == null
                    || parsed.getRawUserInfo() != null || parsed.getRawQuery() != null
                    || parsed.getRawFragment() != null || (parsed.getPath() != null
                    && !parsed.getPath().isEmpty() && !"/".equals(parsed.getPath()))) {
                throw new URISyntaxException(raw, "A secure app origin is required");
            }
        } catch (URISyntaxException error) {
            address.setError("Enter the HTTPS address of the GamesPlanet customer app.");
            return;
        }
        String origin = "https://" + parsed.getRawAuthority() + "/";
        preferences.edit().putString("origin", origin).apply();
        checkUpdate(false);
        Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(origin));
        intent.addCategory(Intent.CATEGORY_BROWSABLE);
        try {
            startActivity(new Intent(intent).setPackage("com.android.chrome"));
        } catch (ActivityNotFoundException noChrome) {
            try { startActivity(intent); }
            catch (ActivityNotFoundException noBrowser) { address.setError("Install an up-to-date Chrome browser."); }
        }
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private TextView text(String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        return view;
    }

    private Button button(String label, Runnable click) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(view -> click.run());
        return button;
    }

    private void add(LinearLayout parent, View view, int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, -2);
        params.topMargin = dp(top);
        parent.addView(view, params);
    }
}
