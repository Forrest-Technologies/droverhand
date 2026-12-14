package com.forresttechnologies.drover.companion.cellular;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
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
import android.telecom.InCallService;
import android.telecom.PhoneAccount;
import android.telecom.PhoneAccountHandle;
import android.telecom.TelecomManager;
import android.telephony.TelephonyManager;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.Toast;
import java.util.ArrayList;
import java.util.UUID;
import org.json.JSONObject;
import rikka.shizuku.Shizuku;
import rikka.shizuku.ShizukuProvider;

/** The ordinary dialer keeps its UI. Only one explicitly placed call may enter the media bridge. */
public final class CellularCalls extends InCallService {
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static final String EXTRA = "com.forresttechnologies.drover.companion.CALL_NONCE";
    private static final String CHANNEL = "cellular-test";
    private static final int NOTICE = 47;
    private static Session current;
    private static final BindingProof<PhoneAccountHandle> binding = new BindingProof<>();

    private static Setup setup;

    private static void component(Activity activity, Class<?> type, boolean enabled) {
        int state = enabled ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED : PackageManager.COMPONENT_ENABLED_STATE_DISABLED;
        activity.getPackageManager().setComponentEnabledSetting(new ComponentName(activity, type), state, PackageManager.DONT_KILL_APP);
    }

    public static void enable(Activity activity) {
        if (current != null || setup != null) {
            show(activity, "Finish the current setup or call first.");
            return;
        }
        binding.clear();
        setup = new Setup(activity);
        setup.begin();
    }

    public static void disable(Activity activity) {
        if (setup != null) setup.close();
        binding.clear();
        stop();
        component(activity, CellularCalls.class, false);
        component(activity, ShizukuProvider.class, false);
        show(activity, "Cellular calling paused. Android access is saved. Use setup to resume.");
    }

    private static final class Setup implements CallbackSetup.Platform {
        final Activity activity;
        final CancellationSignal auth = new CancellationSignal();
        final CallbackSetup attempt = new CallbackSetup();
        final Runnable timeout = () -> fail("Setup timed out. Check Shizuku and try again.");
        AudioBridge bridge;

        Setup(Activity activity) {
            this.activity = activity;
        }

        void begin() {
            main.postDelayed(timeout, 90000);
            AlertDialog dialog = new AlertDialog.Builder(activity).setTitle("Allow cellular call access?")
                .setMessage("Shizuku will check two-way audio support and, if needed, allow Companion to manage ongoing calls. Android can send details of all calls while enabled. Only approved outgoing AI calls are controlled. Pausing stops callbacks and keeps the Android setting. Your dialer stays in place.")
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
                fail("Start or restart Shizuku locally, then repeat setup.");
            } else if (Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                close();
                Shizuku.requestPermission(47);
                show(activity, "After granting Shizuku access, open cellular setup again.");
            } else {
                new BiometricPrompt.Builder(activity).setTitle("Allow Companion to manage ongoing calls")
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
        }

        void connect() {
            if (!live()) return;
            main.removeCallbacks(timeout);
            main.postDelayed(timeout, 15000);
            try {
                bridge = new AudioBridge(activity, attempt);
                bridge.bind(() -> main.post(() -> {
                    if (!live()) return;
                    new Thread(() -> {
                        CallbackSetup.Result result = attempt.check(this);
                        main.post(() -> finish(result));
                    }, "cellular-setup").start();
                }), () -> main.post(() -> {
                    if (bridge != null) fail("Could not reach the Shizuku shell service. Check Shizuku and retry.");
                }));
            } catch (RuntimeException refused) {
                fail("Shizuku could not start cellular setup.");
            }
        }

        @Override public void checkAudio() throws Exception {
            bridge.checkSupport();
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
            main.removeCallbacks(timeout);
            releaseBridge();
            main.postDelayed(timeout, 90000);
            new AlertDialog.Builder(activity).setTitle("Verify Telecom callbacks")
                .setMessage("Audio support and call access checks passed. Within two minutes, make a manual outgoing call to an authorized test endpoint. Companion will only check the SIM callback. Two-way audio still needs a live test.")
                .setNegativeButton("Cancel", (d, i) -> close())
                .setOnCancelListener(d -> close())
                .setPositiveButton("Check next call", (d, i) -> {
                    if (!live()) return;
                    if (!authorized()) {
                        fail("Call access changed. Repeat setup.");
                        return;
                    }
                    close();
                    component(activity, CellularCalls.class, true);
                    binding.arm(android.os.SystemClock.elapsedRealtime());
                    show(activity, "Use the phone app to place and end the authorized test call.");
                }).show();
        }

        void fail(String message) {
            if (setup != this) return;
            close();
            show(activity, message);
        }

        void close() {
            if (setup != this) return;
            setup = null;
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

    private static boolean permissions(Context context) {
        return context.checkSelfPermission(Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
            && context.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED
            && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
    }

    private static void show(Context context, String text) {
        Toast.makeText(context, text, Toast.LENGTH_LONG).show();
    }

    public static void confirm(Activity activity, String json, ParcelFileDescriptor fd) throws Exception {
        if (current != null || setup != null) return;
        Session session = new Session(activity, new JSONObject(json), fd);
        current = session;
        try {
            session.choose(activity);
        } catch (Exception unavailable) {
            session.end("Android could not verify cellular access.");
        }
    }

    public static void stop() {
        if (current != null) current.end("Cellular automation stopped. Check the dialer for any remaining call.");
    }

    @Override public void onCallAdded(Call call) {
        Session session = current;
        if (session == null) {
            long now = android.os.SystemClock.elapsedRealtime();
            if (binding.armed(now) && getCalls().size() == 1
                && call.getDetails().getCallDirection() == Call.Details.DIRECTION_OUTGOING
                && binding.observe(call.getDetails().getAccountHandle(), now)) {
                show(this, "Telecom callback verified for this SIM. End the test call in the phone app.");
            }
            return;
        }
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
        if (current != null && current.call == call) current.end("Call ended.");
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
        final String voice;
        final String nonce = UUID.randomUUID().toString();
        final CancellationSignal auth = new CancellationSignal();
        final CellularPipe pipe;
        final AudioBridge bridge;
        PhoneAccountHandle account;
        CellularCalls service;
        Call call;
        boolean dialing;
        boolean starting;
        boolean active;
        final Runnable timeout = () -> end("Call setup timed out. Check the phone app.");
        final Call.Callback callback = new Call.Callback() {
            @Override public void onStateChanged(Call c, int state) { check(); }
            @Override public void onDetailsChanged(Call c, Call.Details details) { check(); }
            @Override public void onParentChanged(Call c, Call parent) { check(); }
            @Override public void onChildrenChanged(Call c, java.util.List<Call> children) { check(); }
        };

        Session(Activity activity, JSONObject offer, ParcelFileDescriptor fd) throws Exception {
            app = activity.getApplicationContext();
            number = offer.getString("destination");
            voice = offer.getString("voice");
            if (!Build.FINGERPRINT.equals(offer.getString("verifiedBuild"))) throw new SecurityException();
            telecom = app.getSystemService(TelecomManager.class);
            notices = app.getSystemService(NotificationManager.class);
            bridge = new AudioBridge(app);
            pipe = new CellularPipe(fd, bridge, () -> main.post(() -> end("Cellular connection closed. Check the phone app.")));
        }

        boolean eligible() {
            return permissions(app) && enabled(app) && telecom.hasManageOngoingCallsPermission()
                && Shizuku.pingBinder() && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
                && notices.areNotificationsEnabled() && notices.getNotificationChannel(CHANNEL).getImportance() != NotificationManager.IMPORTANCE_NONE;
        }

        void choose(Activity activity) {
            main.postDelayed(timeout, 60000);
            notices.createNotificationChannel(new NotificationChannel(CHANNEL, "Cellular AI calls", NotificationManager.IMPORTANCE_DEFAULT));
            if (!binding.valid(android.os.SystemClock.elapsedRealtime())) {
                end("Use setup to verify outgoing Telecom callbacks first. No call placed.");
                return;
            }
            if (!eligible() || telecom.isInCall() || !number.matches("[+][1-9][0-9]{6,14}")
                || app.getSystemService(TelephonyManager.class).isEmergencyNumber(number)) {
                end("Check setup, Telecom companion access and the test number. No call placed.");
                return;
            }
            ArrayList<PhoneAccountHandle> accounts = new ArrayList<>();
            ArrayList<String> labels = new ArrayList<>();
            for (PhoneAccountHandle handle : telecom.getCallCapablePhoneAccounts()) {
                PhoneAccount phone = telecom.getPhoneAccount(handle);
                if (binding.matches(handle, android.os.SystemClock.elapsedRealtime()) && phone != null && phone.isEnabled() && phone.hasCapabilities(PhoneAccount.CAPABILITY_SIM_SUBSCRIPTION)) {
                    accounts.add(handle);
                    labels.add(phone.getLabel().toString());
                }
            }
            if (accounts.isEmpty()) {
                end("No active voice SIM is available.");
                return;
            }
            new AlertDialog.Builder(activity).setTitle("Choose the SIM for one AI call")
                .setItems(labels.toArray(new String[0]), (dialog, index) -> {
                    if (current != this) return;
                    account = accounts.get(index);
                    approve(activity, labels.get(index));
                }).setOnCancelListener(dialog -> end("Cancelled.")).show();
        }

        void approve(Activity activity, String label) {
            EditText input = new EditText(activity);
            input.setHint("Re-enter the authorized number with +");
            input.setInputType(android.text.InputType.TYPE_CLASS_PHONE);
            input.setFilterTouchesWhenObscured(true);
            AlertDialog dialog = new AlertDialog.Builder(activity).setTitle("Authorize one AI call")
                .setMessage("Call " + number + " on " + label + " using " + voice
                    + "? Confirm the participant agreed to speak with AI and to send call audio to the live voice provider. No recording in Companion.")
                .setView(input).setNegativeButton("Cancel", (d, i) -> end("Cancelled."))
                .setOnCancelListener(d -> end("Cancelled."))
                .setPositiveButton("Confirm consent", (d, i) -> {
                    if (current != this || !number.contentEquals(input.getText())) {
                        end("The number did not match. No call placed.");
                        return;
                    }
                    authenticate(activity);
                }).create();
            dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
            dialog.show();
        }

        void authenticate(Activity activity) {
            new BiometricPrompt.Builder(activity).setTitle("Approve one AI call to " + number)
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL)
                .build().authenticate(auth, app.getMainExecutor(), new BiometricPrompt.AuthenticationCallback() {
                    @Override public void onAuthenticationError(int code, CharSequence message) { end("Call approval cancelled."); }
                    @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                        if (current != Session.this || activity.isDestroyed() || activity.isFinishing()) return;
                        try {
                            bridge.bind(() -> main.post(() -> {
                                if (current == Session.this) pipe.reserve(() -> main.post(Session.this::dial));
                            }), () -> main.post(() -> end("Shizuku disconnected.")));
                        } catch (RuntimeException refused) {
                            end("Shizuku could not start the call audio service.");
                        }
                    }
                });
        }

        void dial() {
            if (current != this || dialing || pipe.isClosed()) return;
            try {
                if (!binding.matches(account, android.os.SystemClock.elapsedRealtime()) || !eligible() || telecom.isInCall() || !telecom.getCallCapablePhoneAccounts().contains(account)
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
                binding.clear();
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
                if (current == this) main.postDelayed(this::guard, 250);
            } catch (RuntimeException denied) {
                end("Android withdrew access. Check the phone app.");
            }
        }

        void check() {
            if (current != this) return;
            if (service.getCalls().size() != 1 || !matches(call)) { end("Call ownership changed."); return; }
            int state = call.getDetails().getState();
            if (state != Call.STATE_ACTIVE) {
                if (starting || state == Call.STATE_HOLDING || state == Call.STATE_DISCONNECTED || state == Call.STATE_DISCONNECTING) {
                    end("Call ended or changed.");
                }
                return;
            }
            AudioManager audio = app.getSystemService(AudioManager.class);
            if (!starting) {
                starting = true;
                if (!audio.isMicrophoneMute()) {
                    service.setMuted(true);
                }
                main.removeCallbacks(timeout);
                main.postDelayed(timeout, 12000);
                return;
            }
            if (!audio.isMicrophoneMute()) {
                if (active) end("Handset microphone isolation lost.");
                return;
            }
            if (!active) {
                active = true;
                notifyOwner("AI speaking");
                pipe.start(() -> main.post(() -> {
                    if (current == this) main.removeCallbacks(timeout);
                }));
            }
        }

        void end(String message) {
            if (current != this) return;
            current = null;
            main.removeCallbacks(timeout);
            auth.cancel();
            pipe.close();
            notices.cancel(NOTICE);
            if (call != null) {
                call.unregisterCallback(callback);
                // Telecom restores call audio on hangup. Never unmute while local audio could reach a participant.
                if (CallOwnership.mayDisconnect(call, service.getCalls(), matches(call))
                    && call.getDetails().getState() != Call.STATE_DISCONNECTED) {
                    call.disconnect();
                }
            }
            show(app, service != null && service.getCalls().size() > 1
                ? "Automation stopped. Check mute in the phone app for the other call." : message);
        }
    }
}
