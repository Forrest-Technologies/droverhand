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

    private static void components(Activity activity, boolean enabled) {
        PackageManager pm = activity.getPackageManager();
        int state = enabled ? PackageManager.COMPONENT_ENABLED_STATE_ENABLED : PackageManager.COMPONENT_ENABLED_STATE_DISABLED;
        for (Class<?> component : new Class<?>[] { ShizukuProvider.class, CellularCalls.class }) {
            pm.setComponentEnabledSetting(new ComponentName(activity, component), state, PackageManager.DONT_KILL_APP);
        }
    }

    public static void enable(Activity activity) {
        new AlertDialog.Builder(activity).setTitle("Set up one-call tests")
            .setMessage("Enable the Shizuku connection and Android call callbacks? Each outgoing call needs your approval. Incoming calls stay manual.")
            .setNegativeButton("Cancel", null)
            .setPositiveButton("Enable", (dialog, which) -> {
                components(activity, true);
                if (!permissions(activity)) {
                    activity.requestPermissions(new String[] { Manifest.permission.CALL_PHONE,
                        Manifest.permission.READ_PHONE_STATE, Manifest.permission.POST_NOTIFICATIONS }, 47);
                } else if (!Shizuku.pingBinder()) {
                    show(activity, "Start or restart Shizuku locally, then repeat setup.");
                } else if (Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                    Shizuku.requestPermission(47);
                } else if (!activity.getSystemService(TelecomManager.class).hasManageOngoingCallsPermission()) {
                    show(activity, "Android has not granted Telecom companion access. Calls are blocked.");
                } else {
                    new AlertDialog.Builder(activity).setTitle("Verify Telecom callbacks")
                        .setMessage("For the next two minutes, check whether Android reports a manual outgoing test call on your SIM. Use only an authorized test endpoint. Companion will not control the call, read its number or open audio.")
                        .setNegativeButton("Cancel", null)
                        .setPositiveButton("Check next call", (d, i) -> {
                            binding.arm(android.os.SystemClock.elapsedRealtime());
                            show(activity, "Use the phone app to place and end the authorized test call.");
                        }).show();
                }
            }).show();
    }

    public static void disable(Activity activity) {
        stop();
        binding.clear();
        components(activity, false);
        show(activity, "Cellular calling is off. You can revoke access in Shizuku and Android settings.");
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
        if (current != null) return;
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
            return permissions(app) && app.getPackageManager().getComponentEnabledSetting(new ComponentName(app, CellularCalls.class))
                == PackageManager.COMPONENT_ENABLED_STATE_ENABLED && telecom.hasManageOngoingCallsPermission()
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
