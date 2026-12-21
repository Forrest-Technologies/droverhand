package com.forresttechnologies.drover.companion.cellular;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.media.AudioManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.telecom.Call;
import android.telecom.DisconnectCause;
import android.telecom.InCallService;
import android.telecom.PhoneAccountHandle;
import android.telecom.TelecomManager;
import android.telephony.SubscriptionInfo;
import android.telephony.SubscriptionManager;
import android.telephony.TelephonyManager;
import android.view.WindowManager;
import android.widget.Toast;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;
import rikka.shizuku.Shizuku;
import rikka.shizuku.ShizukuProvider;

/**
 * The ordinary dialer keeps its UI. Only one explicitly placed call may enter the media bridge.
 *
 * <p>Lint's NewApi and MissingPermission checks stop at this class boundary: {@link #enable}
 * refuses every build below Android 16 (API 36), so the Telecom and subscription methods added in
 * API 31 are always present, and every telephony call follows {@code permissions()}, which checks
 * CALL_PHONE, READ_PHONE_STATE and POST_NOTIFICATIONS before this class acts.
 */
@SuppressLint({"NewApi", "MissingPermission"})
public final class CellularCalls extends InCallService {
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static final String EXTRA = "com.forresttechnologies.drover.companion.CALL_NONCE";
    private static final String CHANNEL = "cellular-test";
    private static final int NOTICE = 47;
    private static Session current;
    private static boolean accountWritePending;
    private static final String SETTINGS = "cellular-calling";
    private static final String ACCOUNT_COMPONENT = "account-component";
    private static final String LEGACY_ACCOUNT_ID = "account-id";
    private static final String ACCOUNT_TOKEN = "account-token";
    private static final String SUBSCRIPTION = "subscription-id";
    private static final String SESSION = "session";

    private static volatile Setup setup;

    private static void component(Context context, Class<?> type, boolean enabled) {
        int state = enabled ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED : PackageManager.COMPONENT_ENABLED_STATE_DISABLED;
        context.getPackageManager().setComponentEnabledSetting(new ComponentName(context, type), state, PackageManager.DONT_KILL_APP);
    }

    public static void enable(Activity activity) {
        if (Build.VERSION.SDK_INT < 36) {
            show(activity, "SIM calling needs Android 16 or newer to verify all voice outputs.");
            return;
        }
        if (current != null || setup != null) {
            show(activity, "Finish the current setup or call first.");
            return;
        }
        component(activity, CellularCalls.class, false);
        stop();
        setup = new Setup(activity);
        setup.begin();
    }

    public static void disable(Context context) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(() -> disable(context));
            return;
        }
        if (setup != null) setup.close();
        stop();
        component(context, CellularCalls.class, false);
        component(context, ShizukuProvider.class, false);
        show(context, "SIM calling paused. Android access and your SIM choice are saved.");
    }

    public static void reset(Context context) {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(() -> reset(context));
            return;
        }
        if (setup != null) setup.close();
        stop();
        component(context, CellularCalls.class, false);
        component(context, ShizukuProvider.class, false);
        context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE).edit().clear().apply();
    }

    private static final class Setup implements CallbackSetup.Platform, Application.ActivityLifecycleCallbacks {
        final Activity activity;
        final CancellationSignal auth = new CancellationSignal();
        final CallbackSetup.Trace trace = new CallbackSetup.Trace();
        CallbackSetup attempt = new CallbackSetup(trace);
        final Runnable timeout = this::timedOut;
        VoiceSim<PhoneAccountHandle> selected;
        AlertDialog dialog;
        AudioBridge bridge;
        boolean retried;
        boolean checking;

        Setup(Activity activity) {
            this.activity = activity;
        }

        @Override public void onActivityDestroyed(Activity owner) {
            if (owner == activity) close();
        }

        @Override public void onActivityCreated(Activity owner, Bundle state) {}
        @Override public void onActivityStarted(Activity owner) {}
        @Override public void onActivityResumed(Activity owner) {}
        @Override public void onActivityPaused(Activity owner) {}
        @Override public void onActivityStopped(Activity owner) {}
        @Override public void onActivitySaveInstanceState(Activity owner, Bundle state) {}

        void begin() {
            activity.registerActivityLifecycleCallbacks(this);
            dialog = new AlertDialog.Builder(activity).setTitle("Allow cellular call access?")
                .setMessage("Allow bots with the phone-call grant to place outgoing calls through your SIM and return the conversation transcript? If there is only one active voice SIM, Companion will use it. Shizuku will check two-way audio support and allow Companion to manage calls. Android can send details of all calls while enabled. Unrelated calls are ignored. Pausing stops callbacks. Your dialer stays in place.")
                .setNegativeButton("Cancel", (d, i) -> close())
                .setOnCancelListener(d -> close())
                .setPositiveButton("Continue", (d, i) -> prepare()).create();
            dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
            dialog.show();
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setFilterTouchesWhenObscured(true);
        }

        boolean live() {
            if (setup != this) return false;
            if (!activity.isDestroyed() && !activity.isFinishing()) return true;
            close();
            return false;
        }

        void prepare() {
            if (!live()) return;
            component(activity, ShizukuProvider.class, true);
            if (!permissions(activity)) {
                close();
                activity.requestPermissions(new String[] { Manifest.permission.CALL_PHONE,
                    Manifest.permission.READ_PHONE_STATE, Manifest.permission.POST_NOTIFICATIONS }, 47);
                show(activity, "After granting permissions, open cellular setup again.");
            } else if (!Shizuku.pingBinder()) {
                fail("Companion is waiting for Shizuku. Try setup again. If it still fails, start or restart Shizuku and retry.");
            } else if (Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                close();
                Shizuku.requestPermission(47);
                show(activity, "After granting Shizuku access, open cellular setup again.");
            } else {
                chooseSim();
            }
        }

        void chooseSim() {
            List<VoiceSim<PhoneAccountHandle>> accounts;
            try {
                accounts = voiceSims(activity, trace);
            } catch (RuntimeException problem) {
                attempt.failure(problem);
                fail(permissions(activity)
                    ? "Android could not match calling accounts to active SIMs. Copy diagnostics to identify the failed step."
                    : "Allow phone access for Companion in Android settings and try again.");
                return;
            }
            if (accounts.isEmpty()) {
                trace.add(CallbackSetup.Event.NO_VOICE_SIM);
                fail("No enabled calling account matches an active SIM. Check that your SIM can make voice calls.");
            } else if (accounts.size() == 1) {
                authenticate(accounts.get(0));
            } else {
                String[] labels = new String[accounts.size()];
                for (int i = 0; i < labels.length; i++) labels[i] = accounts.get(i).label;
                dialog = new AlertDialog.Builder(activity).setTitle("Choose the SIM for bot calls")
                    .setItems(labels, (d, index) -> authenticate(accounts.get(index)))
                    .setNegativeButton("Cancel", (d, i) -> close())
                    .setOnCancelListener(d -> close()).create();
                dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
                dialog.show();
                dialog.getListView().setFilterTouchesWhenObscured(true);
            }
        }

        void authenticate(VoiceSim<PhoneAccountHandle> account) {
            if (!live()) return;
            selected = account;
            trace.add(CallbackSetup.Event.SIM_SELECTED);
            new BiometricPrompt.Builder(activity).setTitle("Allow bot calls with this SIM?")
                    .setSubtitle(account.label)
                    .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL)
                    .build().authenticate(auth, activity.getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                        @Override public void onAuthenticationError(int code, CharSequence message) {
                            fail("Cellular setup cancelled.");
                        }
                        @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            connect();
                        }
                    });
        }

        void connect() {
            if (!live()) return;
            trace.add(CallbackSetup.Event.AUTHENTICATED);
            dialog = new AlertDialog.Builder(activity).setTitle("Setting up SIM calling")
                .setMessage(attempt.stage().progress + "\nNo more approvals are needed.")
                .setNegativeButton("Cancel", (d, i) -> close())
                .setOnCancelListener(d -> close()).create();
            dialog.setCanceledOnTouchOutside(false);
            dialog.show();
            bind();
        }

        void bind() {
            CallbackSetup binding = attempt;
            main.postDelayed(timeout, 15000);
            try {
                bridge = new AudioBridge(activity, binding);
                trace.add(CallbackSetup.Event.BIND_REQUESTED);
                bridge.bind(() -> main.post(() -> {
                    if (!live() || attempt != binding || checking) return;
                    trace.add(CallbackSetup.Event.BINDER_CONNECTED);
                    checking = true;
                    progress(CallbackSetup.Stage.AUDIO);
                    new Thread(() -> {
                        CallbackSetup.Result result = binding.check(this);
                        main.post(() -> finish(result));
                    }, "cellular-setup").start();
                }), () -> main.post(() -> {
                    if (setup == this && attempt == binding && bridge != null) {
                        trace.add(CallbackSetup.Event.BINDER_LOST);
                        fail("The Shizuku shell service disconnected. Restart Shizuku and try again.");
                    }
                }));
                trace.add(CallbackSetup.Event.BIND_RETURNED);
                main.postDelayed(() -> {
                    if (live() && attempt == binding && !checking && bridge != null) {
                        new Thread(bridge::probe, "cellular-setup-probe").start();
                    }
                }, 5000);
            } catch (RuntimeException refused) {
                trace.add(CallbackSetup.Event.BIND_REFUSED);
                fail("Shizuku could not start cellular setup.");
            }
        }

        void progress(CallbackSetup.Stage stage) {
            if (!live()) return;
            main.removeCallbacks(timeout);
            dialog.setMessage(stage.progress + "\nNo more approvals are needed.");
            main.postDelayed(timeout, 15000);
        }

        void timedOut() {
            if (!live()) return;
            if (!checking && attempt.mayRetry(retried)) {
                retried = true;
                attempt.cancel();
                releaseBridge();
                trace.add(CallbackSetup.Event.RETRY);
                attempt = new CallbackSetup(trace);
                dialog.setMessage("Shizuku has not connected. Trying once more…");
                bind();
                return;
            }
            trace.add(CallbackSetup.Event.TIMEOUT);
            fail(attempt.stage().timeout);
        }

        @Override public void checkAudio() throws Exception {
            bridge.checkSupport();
            main.post(() -> progress(CallbackSetup.Stage.TELECOM));
        }

        @Override public boolean hasAccess() {
            return activity.getSystemService(TelecomManager.class).hasManageOngoingCallsPermission();
        }

        @Override public void allowCallbacks() throws Exception {
            if (activity.isDestroyed() || activity.isFinishing() || !permissions(activity) || !Shizuku.pingBinder()
                    || Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) throw new SecurityException();
            bridge.allowCallbacks();
        }

        boolean authorized() {
            try {
                return permissions(activity) && Shizuku.pingBinder()
                    && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED && hasAccess();
            } catch (RuntimeException revoked) {
                return false;
            }
        }

        void finish(CallbackSetup.Result result) {
            if (!live()) return;
            if (result == CallbackSetup.Result.AUDIO_UNAVAILABLE) {
                fail("This Android build or Shizuku service did not report two-way cellular audio support. No call placed.");
                return;
            }
            if (result != CallbackSetup.Result.READY || !authorized()) {
                fail("Android refused ongoing call access through Shizuku. This phone cannot start AI calls.");
                return;
            }
            try {
                trace.add(CallbackSetup.Event.RECHECK_SIM);
                if (voiceSims(activity, trace).stream().noneMatch(sim -> sim.matches(selected.handle, selected.subscription))) {
                    fail("The selected voice SIM changed. Start setup again.");
                    return;
                }
                NotificationManager notices = activity.getSystemService(NotificationManager.class);
                notices.createNotificationChannel(new NotificationChannel(CHANNEL, "Cellular AI calls", NotificationManager.IMPORTANCE_DEFAULT));
                if (!notices.areNotificationsEnabled()
                        || notices.getNotificationChannel(CHANNEL).getImportance() == NotificationManager.IMPORTANCE_NONE) {
                    fail("Allow cellular call notifications, then repeat setup.");
                    return;
                }
                if (!saveAccount(activity, selected)) {
                    fail("The selected SIM could not be saved.");
                    return;
                }
                component(activity, CellularCalls.class, true);
            } catch (RuntimeException unavailable) {
                attempt.failure(unavailable);
                fail("Android could not enable the selected SIM. Check phone access and try again.");
                return;
            }
            close();
            trace.add(CallbackSetup.Event.READY);
            show(activity, "SIM calling is set up. Keep Companion connected to receive call requests.");
            activity.recreate();
        }

        void fail(String message) {
            if (!live()) return;
            close();
            String report = trace.report(Build.VERSION.SDK_INT) + message;
            new AlertDialog.Builder(activity).setTitle("SIM calling is still paused")
                .setMessage(message + "\n\nCopy diagnostics to share setup steps and timings. No phone numbers or account details are included.")
                .setNeutralButton("Copy diagnostics", (d, i) -> {
                    ClipboardManager clipboard = activity.getSystemService(ClipboardManager.class);
                    clipboard.setPrimaryClip(ClipData.newPlainText("Companion SIM setup", report));
                })
                .setPositiveButton("OK", null).show();
        }

        void close() {
            if (setup != this) return;
            setup = null;
            activity.unregisterActivityLifecycleCallbacks(this);
            if (dialog != null && dialog.isShowing()) dialog.dismiss();
            attempt.cancel();
            main.removeCallbacks(timeout);
            auth.cancel();
            releaseBridge();
        }

        void releaseBridge() {
            if (bridge != null) {
                new Thread(bridge::close, "cellular-setup-release").start();
                bridge = null;
            }
        }
    }

    private static boolean enabled(Context context) {
        return context.getPackageManager().getComponentEnabledSetting(new ComponentName(context, CellularCalls.class))
            == PackageManager.COMPONENT_ENABLED_STATE_ENABLED;
    }

    public static boolean isEnabled(Context context) {
        return session(context) != null;
    }

    public static boolean isConfigured(Context context) {
        SharedPreferences settings = context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE);
        if (!migrateLegacyAccount(settings)) return false;
        return settings.getString(SESSION, null) != null
            && settings.getString(ACCOUNT_COMPONENT, null) != null
            && settings.getString(ACCOUNT_TOKEN, null) != null;
    }

    /** True while the setup dialog, permission prompts, SIM choice or Shizuku check is still running. */
    public static boolean setupRunning() {
        return setup != null;
    }

    public static String session(Context context) {
        try {
            if (Build.VERSION.SDK_INT < 36 || !permissions(context) || !enabled(context)
                    || !Shizuku.pingBinder() || Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                return null;
            }
            TelecomManager telecom = context.getSystemService(TelecomManager.class);
            NotificationManager notices = context.getSystemService(NotificationManager.class);
            NotificationChannel channel = notices.getNotificationChannel(CHANNEL);
            if (!telecom.hasManageOngoingCallsPermission() || selectedAccount(context, telecom) == null
                    || !notices.areNotificationsEnabled() || channel == null
                    || channel.getImportance() == NotificationManager.IMPORTANCE_NONE) {
                return null;
            }
            return context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE).getString(SESSION, null);
        } catch (RuntimeException unavailable) {
            return null;
        }
    }

    // Full PhoneAccount records require phone-number access. Resolve enabled handles with phone state only.
    private static List<VoiceSim<PhoneAccountHandle>> voiceSims(Context context, CallbackSetup.Trace trace) {
        trace.add(CallbackSetup.Event.LIST_ACCOUNTS);
        TelecomManager telecom = context.getSystemService(TelecomManager.class);
        TelephonyManager phones = context.getSystemService(TelephonyManager.class);
        SubscriptionManager subscriptions = context.getSystemService(SubscriptionManager.class);
        return VoiceSim.available(telecom.getCallCapablePhoneAccounts(), handle -> {
            trace.add(CallbackSetup.Event.MATCH_SUBSCRIPTION);
            return phones.getSubscriptionId(handle);
        }, id -> {
            trace.add(CallbackSetup.Event.CHECK_ACTIVE_SIM);
            SubscriptionInfo info = subscriptions.getActiveSubscriptionInfo(id);
            if (info == null || info.getSubscriptionId() != id) return null;
            return VoiceSim.label(info.getSimSlotIndex(), info.getDisplayName());
        });
    }

    private static synchronized boolean saveAccount(Context context, VoiceSim<PhoneAccountHandle> sim) {
        PhoneAccountHandle account = sim.handle;
        accountWritePending = !context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE).edit()
            .putString(ACCOUNT_COMPONENT, account.getComponentName().flattenToString())
            .putString(ACCOUNT_TOKEN, AccountToken.create(account))
            .remove(LEGACY_ACCOUNT_ID)
            .putInt(SUBSCRIPTION, sim.subscription)
            .putString(SESSION, UUID.randomUUID().toString()).commit();
        return !accountWritePending;
    }

    private static PhoneAccountHandle selectedAccount(Context context, TelecomManager telecom) {
        SharedPreferences settings = context.getSharedPreferences(SETTINGS, Context.MODE_PRIVATE);
        if (!migrateLegacyAccount(settings)) return null;
        String component = settings.getString(ACCOUNT_COMPONENT, null);
        String token = settings.getString(ACCOUNT_TOKEN, null);
        if (component == null || token == null) return null;
        ComponentName name = ComponentName.unflattenFromString(component);
        if (name == null) return null;
        PhoneAccountHandle selected = null;
        for (PhoneAccountHandle account : telecom.getCallCapablePhoneAccounts()) {
            if (name.equals(account.getComponentName()) && AccountToken.matches(token, account)) {
                if (selected != null) return null;
                selected = account;
            }
        }
        if (selected == null) return null;
        int idNow = context.getSystemService(TelephonyManager.class).getSubscriptionId(selected);
        if (!SubscriptionManager.isValidSubscriptionId(idNow) || idNow == SubscriptionManager.DEFAULT_SUBSCRIPTION_ID
                || settings.getInt(SUBSCRIPTION, idNow) != idNow) return null;
        if (!context.getSystemService(SubscriptionManager.class).isActiveSubscriptionId(idNow)) return null;
        return selected;
    }

    // Scrub even when the SIM is absent, permissions were revoked or calling is paused.
    private static synchronized boolean migrateLegacyAccount(SharedPreferences settings) {
        String legacy = settings.getString(LEGACY_ACCOUNT_ID, null);
        if (legacy == null) {
            // A failed commit still changes Android's in-memory map. Force a fresh disk write
            // on the next check before allowing any account to be used.
            if (accountWritePending) {
                accountWritePending = !settings.edit()
                    .putBoolean("account-write-retry", !settings.getBoolean("account-write-retry", false)).commit();
            }
            return !accountWritePending;
        }
        SharedPreferences.Editor update = settings.edit().remove(LEGACY_ACCOUNT_ID);
        try {
            String component = settings.getString(ACCOUNT_COMPONENT, null);
            if (component == null || settings.contains(ACCOUNT_TOKEN)) {
                update.remove(SESSION);
            } else {
                update.putString(ACCOUNT_TOKEN, AccountToken.create(component, legacy));
            }
        } catch (RuntimeException unavailable) {
            update.remove(SESSION);
        }
        accountWritePending = !update.commit();
        return !accountWritePending;
    }

    private static boolean permissions(Context context) {
        return context.checkSelfPermission(Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
            && context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED
            && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
    }

    private static void show(Context context, String text) {
        main.post(() -> Toast.makeText(context, text, Toast.LENGTH_LONG).show());
    }

    public static void confirm(Context context, String json, ParcelFileDescriptor fd) throws Exception {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            begin(context, json, fd);
            return;
        }
        CountDownLatch finished = new CountDownLatch(1);
        Exception[] failure = new Exception[1];
        main.post(() -> {
            try {
                begin(context, json, fd);
            } catch (Exception unavailable) {
                failure[0] = unavailable;
            } finally {
                finished.countDown();
            }
        });
        if (!finished.await(5, TimeUnit.SECONDS)) {
            throw new IllegalStateException("Android did not start the cellular session.");
        }
        if (failure[0] != null) {
            throw failure[0];
        }
    }

    private static void begin(Context context, String json, ParcelFileDescriptor fd) throws Exception {
        if (current != null || setup != null) throw new IllegalStateException("A cellular operation is already active.");
        Session started = new Session(context, new JSONObject(json), fd);
        current = started;
        started.start();
    }

    public static void stop() {
        if (Looper.myLooper() != Looper.getMainLooper()) {
            main.post(CellularCalls::stop);
            return;
        }
        if (current != null) current.end("Cellular automation stopped. Check the dialer for any remaining call.");
    }

    @Override public void onCallAdded(Call call) {
        Session session = current;
        if (session == null) return;
        if (!session.dialing || session.call != null || getCalls().size() != 1 || !session.matches(call)) {
            session.end("Call ownership is unclear. Use the phone app.");
            return;
        }

        session.service = this;
        session.call = call;
        call.registerCallback(session.callback, main);
        session.check();
    }

    @Override public void onCallRemoved(Call call) {
        if (current != null && current.call == call) current.telecomEnded();
    }

    @Override public void onDestroy() {
        if (current != null && current.service == this) stop();
        super.onDestroy();
    }

    private static final class Session {
        final Context app;
        final TelecomManager telecom;
        final NotificationManager notices;
        final String number;
        final String nonce = UUID.randomUUID().toString();
        final CellularPipe pipe;
        final AudioBridge bridge;
        PhoneAccountHandle account;
        CellularCalls service;
        Call call;
        boolean dialing;
        boolean starting;
        long answeredAt;
        boolean active;
        boolean audioWritten;
        boolean disconnecting;
        boolean agentEnding;
        final Runnable timeout = () -> end("Call setup timed out. Check the phone app.");
        final Call.Callback callback = new Call.Callback() {
            @Override public void onStateChanged(Call c, int state) { check(); }
            @Override public void onDetailsChanged(Call c, Call.Details details) { check(); }
            @Override public void onParentChanged(Call c, Call parent) { check(); }
            @Override public void onChildrenChanged(Call c, java.util.List<Call> children) { check(); }
        };

        Session(Context context, JSONObject offer, ParcelFileDescriptor fd) throws Exception {
            app = context.getApplicationContext();
            number = offer.getString("destination");
            if (!Build.FINGERPRINT.equals(offer.getString("verifiedBuild"))) throw new SecurityException();
            telecom = app.getSystemService(TelecomManager.class);
            notices = app.getSystemService(NotificationManager.class);
            account = selectedAccount(app, telecom);
            if (account == null) throw new SecurityException();
            bridge = new AudioBridge(app);
            pipe = new CellularPipe(fd, bridge, () -> main.post(this::firstAudio),
                () -> main.postDelayed(this::finishConversation, 350), () -> main.post(this::pipeLost));
        }

        void firstAudio() {
            if (current != this || !active) return;
            audioWritten = true;
            main.removeCallbacks(timeout);
            long elapsed = android.os.SystemClock.elapsedRealtime() - answeredAt;
            android.util.Log.i("DroverHand", "SIM answer to first audio write (ms) " + elapsed);
            notifyOwner("AI speaking • " + bridge.activeRoute());
        }

        void pipeLost() {
            String route = bridge.routeFailure();
            if (route != null || !active || !audioWritten) {
                end(route == null ? "Cellular connection closed. Check the phone app." : route);
                return;
            }
            main.postDelayed(() -> {
                if (current == this) end("Cellular connection closed. Check the phone app.");
            }, 250);
        }

        boolean eligible() {
            return permissions(app) && enabled(app) && telecom.hasManageOngoingCallsPermission()
                && Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
                && notices.areNotificationsEnabled() && notices.getNotificationChannel(CHANNEL).getImportance() != NotificationManager.IMPORTANCE_NONE;
        }

        void start() {
            main.postDelayed(timeout, 60000);
            notices.createNotificationChannel(new NotificationChannel(CHANNEL, "Cellular AI calls", NotificationManager.IMPORTANCE_DEFAULT));
            if (!eligible() || telecom.isInCall() || !number.matches("[+][1-9][0-9]{6,14}")
                || app.getSystemService(TelephonyManager.class).isEmergencyNumber(number)) {
                end("Check SIM setup, Telecom access and the phone number. No call placed.");
                return;
            }
            try {
                bridge.bind(() -> main.post(() -> {
                    if (current == Session.this) pipe.reserve(() -> main.post(Session.this::dial));
                }), () -> main.post(() -> end("Shizuku disconnected.")));
            } catch (RuntimeException refused) {
                end("Shizuku could not start the call audio service.");
            }
        }

        void dial() {
            if (current != this || dialing || pipe.isClosed()) return;
            try {
                if (!eligible() || telecom.isInCall() || !account.equals(selectedAccount(app, telecom))
                    || app.getSystemService(TelephonyManager.class).isEmergencyNumber(number)) {
                    end("Call conditions changed. No call placed.");
                    return;
                }
                Bundle extras = new Bundle();
                Bundle outgoing = new Bundle();
                outgoing.putString(EXTRA, nonce);
                extras.putBundle(TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS, outgoing);
                extras.putParcelable(TelecomManager.EXTRA_PHONE_ACCOUNT_HANDLE, account);
                notifyOwner("Dialing");
                dialing = true;
                main.removeCallbacks(timeout);
                main.postDelayed(timeout, 45000);
                telecom.placeCall(Uri.fromParts("tel", number, null), extras);
                main.postDelayed(this::guard, 250);
            } catch (RuntimeException denied) {
                end("Android refused this call. Check the phone app.");
            }
        }

        void notifyOwner(String state) {
            PendingIntent stop = PendingIntent.getBroadcast(app, NOTICE, new Intent(app, CellularStop.class),
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            notices.notify(NOTICE, new Notification.Builder(app, CHANNEL).setSmallIcon(app.getApplicationInfo().icon)
                .setContentTitle("Outgoing AI call").setContentText(state + " • ending in " + number.substring(number.length() - 4))
                .setVisibility(Notification.VISIBILITY_SECRET).setOngoing(true).setOnlyAlertOnce(true)
                .addAction(new Notification.Action.Builder(null, "Stop AI call", stop).build()).build());
        }

        boolean matches(Call candidate) {
            Call.Details d = candidate.getDetails();
            Bundle extras = d.getIntentExtras();
            Bundle nested = extras == null ? null : extras.getBundle(TelecomManager.EXTRA_OUTGOING_CALL_EXTRAS);
            return extras != null && (nonce.equals(extras.getString(EXTRA)) || (nested != null && nonce.equals(nested.getString(EXTRA))))
                && d.getCallDirection() == Call.Details.DIRECTION_OUTGOING && account.equals(d.getAccountHandle())
                && Uri.fromParts("tel", number, null).equals(d.getHandle()) && candidate.getParent() == null && candidate.getChildren().isEmpty()
                && (d.getCallProperties() & (Call.Details.PROPERTY_CONFERENCE | Call.Details.PROPERTY_GENERIC_CONFERENCE
                    | Call.Details.PROPERTY_IS_EXTERNAL_CALL | Call.Details.PROPERTY_SELF_MANAGED | Call.Details.PROPERTY_ASSISTED_DIALING
                    | Call.Details.PROPERTY_EMERGENCY_CALLBACK_MODE | Call.Details.PROPERTY_NETWORK_IDENTIFIED_EMERGENCY_CALL)) == 0;
        }

        void guard() {
            if (current != this) return;
            try {
                if (!eligible()) { end("Cellular authorization changed."); return; }
                if (call != null) check();
                if (current == this) main.postDelayed(this::guard, starting && !active ? 25 : 250);
            } catch (RuntimeException denied) {
                end("Android withdrew access. Check the phone app.");
            }
        }

        void check() {
            if (current != this) return;
            int state = call.getDetails().getState();
            if (state == Call.STATE_DISCONNECTED) {
                telecomEnded();
                return;
            }
            if (state == Call.STATE_DISCONNECTING) {
                if (!disconnecting) {
                    disconnecting = true;
                    pipe.stopMedia();
                    main.postDelayed(() -> {
                        if (current == this) end("Call disconnected without a confirmed cause.");
                    }, 1500);
                }
                return;
            }
            if (disconnecting || service.getCalls().size() != 1 || !matches(call)) { end("Call ownership changed."); return; }
            if (state != Call.STATE_ACTIVE) {
                if (starting || state == Call.STATE_HOLDING) {
                    end("Call ended or changed.");
                }
                return;
            }
            AudioManager audio = app.getSystemService(AudioManager.class);
            if (!starting) {
                starting = true;
                answeredAt = android.os.SystemClock.elapsedRealtime();
                if (!audio.isMicrophoneMute()) {
                    service.setMuted(true);
                }
                main.removeCallbacks(timeout);
                main.postDelayed(timeout, 12000);
                if (!audio.isMicrophoneMute()) {
                    main.postDelayed(() -> {
                        if (current == this && !active) check();
                    }, 25);
                    return;
                }
            }
            if (!audio.isMicrophoneMute()) {
                if (active) end("Handset microphone isolation lost.");
                return;
            }
            if (!active) {
                active = true;
                notifyOwner("Connecting AI voice");
                pipe.start();
            }
        }

        // Allow the final buffered syllable to play, then recheck ownership on the main thread.
        void finishConversation() {
            if (current != this || disconnecting || agentEnding) return;
            try {
                if (!active || !audioWritten || call == null || service.getCalls().size() != 1
                        || call.getDetails().getState() != Call.STATE_ACTIVE
                        || !CallOwnership.mayDisconnect(call, service.getCalls(), matches(call))) {
                    end("Call ownership changed.");
                    return;
                }
                agentEnding = true;
                pipe.stopMedia();
                call.disconnect();
                main.postDelayed(() -> {
                    if (current == this) end("Call did not disconnect. Check the phone app.");
                }, 3000);
            } catch (RuntimeException denied) {
                end("Android refused to disconnect. Check the phone app.");
            }
        }

        void telecomEnded() {
            DisconnectCause cause = call == null ? null : call.getDetails().getDisconnectCause();
            boolean completed = CallOwnership.completed(active, audioWritten,
                cause != null && cause.getCode() == DisconnectCause.REMOTE,
                cause != null && cause.getCode() == DisconnectCause.LOCAL, agentEnding);
            end(completed ? "Call completed." : "Call ended or changed.", completed);
        }

        void end(String message) {
            end(message, false);
        }

        void end(String message, boolean completed) {
            if (current != this) return;
            current = null;
            main.removeCallbacks(timeout);
            if (completed) pipe.closeNormally(); else pipe.close();
            notices.cancel(NOTICE);
            if (call != null) {
                call.unregisterCallback(callback);
                // Telecom restores call audio on hangup. Never unmute while local audio could reach a participant.
                try {
                    if (CallOwnership.mayDisconnect(call, service.getCalls(), matches(call))
                        && call.getDetails().getState() != Call.STATE_DISCONNECTED) {
                        call.disconnect();
                    }
                } catch (RuntimeException denied) {
                    message = "Check the phone app to end the call.";
                }
            }
            show(app, service != null && service.getCalls().size() > 1
                ? "Automation stopped. Check mute in the phone app for the other call." : message);
        }
    }
}
