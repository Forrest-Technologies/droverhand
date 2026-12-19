package com.forresttechnologies.drover.companion.cellular;

import android.annotation.SuppressLint;
import android.app.AppOpsManager;
import android.content.AttributionSource;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.PackageManager;
import android.content.pm.PackageManager.NameNotFoundException;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFormat;
import android.media.AudioRouting;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioTrack;
import android.os.Binder;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Parcel;
import android.os.Process;
import android.os.RemoteException;
import android.os.SystemClock;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Shizuku UserService that exposes fixed-size call PCM and scoped Telecom setup to this Companion package.
 * The service runs as shell, refuses every other caller, and cannot execute arbitrary commands.
 *
 * <p>Lint's NewApi and MissingPermission checks stop at this class boundary: the service starts
 * only from {@code CellularCalls.enable}, which refuses every build below Android 16 (API 36),
 * and it records audio as the shell identity, which holds RECORD_AUDIO even though this package
 * deliberately does not request it.
 */
@SuppressLint({"NewApi", "MissingPermission"})
public final class CallAudio extends Binder {
    public static final String DESCRIPTOR = "com.forresttechnologies.drover.companion.cellular.CallAudio";

    static final int ALLOW_CALLBACKS = IBinder.FIRST_CALL_TRANSACTION + 6;
    static final String CALLBACK_OP = "android:manage_ongoing_calls";
    public static final int CHECK = IBinder.FIRST_CALL_TRANSACTION + 5;
    public static final int START = IBinder.FIRST_CALL_TRANSACTION;
    public static final int READ = IBinder.FIRST_CALL_TRANSACTION + 1;
    public static final int WRITE = IBinder.FIRST_CALL_TRANSACTION + 2;
    public static final int FLUSH = IBinder.FIRST_CALL_TRANSACTION + 3;
    public static final int STOP = IBinder.FIRST_CALL_TRANSACTION + 4;

    private static final String COMPANION_PACKAGE = ShellIdentity.COMPANION;
    private static final String CALL_AUDIO_INTERCEPTION = "android.permission.CALL_AUDIO_INTERCEPTION";
    private static final int DESTROY = 16_777_115;
    private static final int FRAME_BYTES = Uplink.FRAME_BYTES;
    private static final String SHELL_PACKAGE = ShellIdentity.PACKAGE;
    private static final int CALL_REDIRECT_PSTN = 1;
    private static final int USAGE_CALL_ASSISTANT = 17;
    private static final int VOICE_DOWNLINK = 3;
    private static final long UNSTARTED_MILLISECONDS = 75_000;
    private static final long WATCHDOG_MILLISECONDS = 5_000;

    private final Object stateLock = new Object();
    private final Context context;
    private Context shellContext;
    private AudioManager audioManager;
    private volatile boolean checked;
    private final ScheduledExecutorService watchdog;

    private final CallRedirect redirect = new CallRedirect();
    private final CallRedirect.Platform mode = new CallRedirect.Platform() {
        public boolean inCall() {
            return audioManager.getMode() == AudioManager.MODE_IN_CALL && audioManager.isMicrophoneMute();
        }

        public boolean redirected() {
            return audioManager.getMode() == AudioManager.MODE_CALL_REDIRECT && audioManager.isMicrophoneMute();
        }

        public void request() { audioManager.setMode(AudioManager.MODE_CALL_REDIRECT); }

        public void withdraw() {
            // MODE_NORMAL removes only this process's request. Telecom owns the underlying call.
            long identity = Binder.clearCallingIdentity();
            try {
                audioManager.setMode(AudioManager.MODE_NORMAL);
            } finally {
                Binder.restoreCallingIdentity(identity);
            }
        }

        public void waitForMode() { SystemClock.sleep(10); }
    };

    private AudioRecord capture;
    private AudioTrack injection;
    private int transmitPort;
    private final AudioRouting.OnRoutingChangedListener routeChanged = router -> {
        synchronized (stateLock) {
            if (router == injection && !onTransmitPort(injection, transmitPort)) stopLocked();
        }
    };
    private IBinder client;
    private IBinder.DeathRecipient clientDeath;
    private int clientUid = -1;
    private long lastAccess;
    private boolean awaitingFirstFrame;

    // Shizuku cannot report a constructor failure to the client. Defer platform checks to CHECK.
    public CallAudio(Context context) {
        this.context = context;
        this.watchdog = Executors.newSingleThreadScheduledExecutor(task -> {
            Thread thread = new Thread(task, "drover-call-audio-watchdog");
            thread.setDaemon(true);
            return thread;
        });
        attachInterface(null, DESCRIPTOR);
        lastAccess = SystemClock.elapsedRealtime();
        watchdog.scheduleAtFixedRate(this::expire, 1, 1, TimeUnit.SECONDS);
    }

    @Override
    protected boolean onTransact(int code, Parcel data, Parcel reply, int flags) throws RemoteException {
        if (code == INTERFACE_TRANSACTION) {
            reply.writeString(DESCRIPTOR);
            return true;
        }

        data.enforceInterface(DESCRIPTOR);
        if (code == DESTROY) {
            if (Binder.getCallingUid() != Process.SHELL_UID) {
                throw new SecurityException("Only Shizuku may destroy its UserService.");
            }
            data.enforceNoDataAvail();
            destroy();
            return true;
        }
        authorizeCaller();
        if (!checked && code != CHECK && code != STOP) {
            throw new SecurityException("Call audio has not passed the support check.");
        }
        if (code == ALLOW_CALLBACKS) {
            data.enforceNoDataAvail();
            allowCallbacks();
            reply.writeNoException();
            return true;
        }

        switch (code) {
            case CHECK:
                data.enforceNoDataAvail();
                int status = prepare();
                reply.writeNoException();
                reply.writeInt(status);
                return true;
            case START:
                IBinder owner = data.readStrongBinder();
                data.enforceNoDataAvail();
                int route = start(owner);
                reply.writeNoException();
                reply.writeInt(route);
                return true;
            case READ:
                data.enforceNoDataAvail();
                byte[] frame = readFrame();
                reply.writeNoException();
                reply.writeByteArray(frame);
                return true;
            case WRITE:
                byte[] samples = data.createByteArray();
                data.enforceNoDataAvail();
                writeFrame(samples);
                reply.writeNoException();
                return true;
            case FLUSH:
                data.enforceNoDataAvail();
                flushInjection();
                reply.writeNoException();
                return true;
            case STOP:
                data.enforceNoDataAvail();
                stop();
                reply.writeNoException();
                return true;
            default:
                return super.onTransact(code, data, reply, flags);
        }
    }

    /** Called by Shizuku when this non-daemon UserService is removed. */
    public void destroy() {
        stop();
        watchdog.shutdownNow();
        System.exit(0);
    }

    private void authorizeCaller() {
        int uid = Binder.getCallingUid();
        String[] packages = context.getPackageManager().getPackagesForUid(uid);
        if (Process.myUid() != Process.SHELL_UID
                || context.checkPermission(CALL_AUDIO_INTERCEPTION,
                Process.myPid(), Process.myUid()) != PackageManager.PERMISSION_GRANTED
                || packages == null
                || packages.length != 1
                || !COMPANION_PACKAGE.equals(packages[0])) {
            throw new SecurityException("Call audio is available only to the installed Companion package through shell Shizuku.");
        }

        synchronized (stateLock) {
            if (clientUid != -1 && clientUid != uid) {
                throw new SecurityException("A different caller owns this call audio session.");
            }
        }
    }

    // Neither the target nor the operation nor a raw mode comes from the parcel.
    private synchronized void allowCallbacks() {
        int uid = Binder.getCallingUid();
        long token = Binder.clearCallingIdentity();
        try {
            if (shellContext.getPackageManager().getPackageUid(COMPANION_PACKAGE, 0) != uid) {
                throw new SecurityException("Companion identity changed.");
            }
            AppOpsManager ops = shellContext.getSystemService(AppOpsManager.class);
            int before = ops.unsafeCheckOpRawNoThrow(CALLBACK_OP, uid, COMPANION_PACKAGE);
            if (before != AppOpsManager.MODE_DEFAULT) {
                throw new SecurityException("Existing Telecom policy must be preserved.");
            }
            int target = AppOpsManager.MODE_ALLOWED;
            AppOpsManager.class.getMethod("setMode", String.class, int.class, String.class, int.class)
                    .invoke(ops, CALLBACK_OP, uid, COMPANION_PACKAGE, target);
            if (ops.unsafeCheckOpRawNoThrow(CALLBACK_OP, uid, COMPANION_PACKAGE) != target) {
                throw new SecurityException("Android refused the Telecom change.");
            }
        } catch (ReflectiveOperationException | NameNotFoundException denied) {
            throw new SecurityException("Android refused Telecom setup.", denied);
        } finally {
            Binder.restoreCallingIdentity(token);
        }
    }

    private synchronized int prepare() {
        if (checked) return CallbackSetup.SUPPORTED;
        long token = Binder.clearCallingIdentity();
        int failure = CallbackSetup.CONTEXT_FAILED;
        try {
            Context base = context.createPackageContext(SHELL_PACKAGE, 0);
            AttributionSource source = base.getAttributionSource();
            int uid = Process.myUid();
            int packageUid = context.getPackageManager().getPackageUid(SHELL_PACKAGE, 0);
            failure = CallbackSetup.IDENTITY_FAILED;
            boolean inherited = ShellIdentity.needsOwnSource(Process.SHELL_UID, uid, packageUid,
                    base.getPackageName(), source.getUid(), source.getPackageName(), source.getNext() != null);
            shellContext = new ShellAudioContext(base, uid);
            // Check existing shell grants before dialing. Companion never requests these permissions.
            failure = CallbackSetup.MODE_DENIED;
            if (context.checkPermission("android.permission.MODIFY_PHONE_STATE", Process.myPid(), uid)
                    != PackageManager.PERMISSION_GRANTED
                    || context.checkPermission("android.permission.MODIFY_AUDIO_SETTINGS", Process.myPid(), uid)
                    != PackageManager.PERMISSION_GRANTED) return failure;
            failure = CallbackSetup.MANAGER_FAILED;
            // AudioManager.setMode uses its application context for app-ops attribution.
            // A service from the loader context may have no Application or name Companion.
            audioManager = AudioManager.class.getConstructor(Context.class).newInstance(shellContext);
            if (audioManager == null) return failure;
            failure = CallbackSetup.REDIRECT_FAILED;
            checkSupport();
            checked = true;
            return inherited ? CallbackSetup.SUPPORTED_OWN_SOURCE : CallbackSetup.SUPPORTED;
        } catch (NameNotFoundException | ReflectiveOperationException | RuntimeException | LinkageError unavailable) {
            return failure;
        } finally {
            Binder.restoreCallingIdentity(token);
        }
    }

    // ContextImpl.createPackageContext inherits the loader's op package. Attribute both
    // PCM builders only to this verified process, without forwarding a caller's chain.
    private static final class ShellAudioContext extends ContextWrapper {
        private final AttributionSource source;

        ShellAudioContext(Context base, int uid) {
            super(base);
            source = new AttributionSource.Builder(uid).setPackageName(SHELL_PACKAGE).build();
        }

        @Override public Context getApplicationContext() { return this; }
        @Override public String getOpPackageName() { return SHELL_PACKAGE; }
        @Override public AttributionSource getAttributionSource() { return source; }
    }

    /** Refuse an unsupported build before the server permits dialing. No audio is opened here. */
    private void checkSupport() {
        if (audioManager == null || !callAudio("isPstnCallAudioInterceptable", null, Boolean.class)) {
            throw new UnsupportedOperationException("Android does not support cellular audio on this device.");
        }
        try {
            AudioAttributes.Builder.class.getMethod("setInternalCapturePreset", int.class);
            AudioAttributes.Builder.class.getMethod("setSystemUsage", int.class);
            AudioRecord.Builder.class.getMethod("setContext", Context.class);
            AudioRecord.Builder.class.getMethod("setAudioAttributes", AudioAttributes.class);
            AudioRecord.Builder.class.getMethod("setCallRedirectionMode", int.class);
            AudioTrack.class.getMethod("getRoutedDevices");
            AudioTrack.Builder.class.getMethod("setContext", Context.class);
            AudioTrack.Builder.class.getMethod("setCallRedirectionMode", int.class);
        } catch (NoSuchMethodException missing) {
            throw new UnsupportedOperationException("Required call audio methods are unavailable.", missing);
        }
    }

    private int start(IBinder owner) {
        if (owner == null) {
            throw new SecurityException("A live client token is required.");
        }

        synchronized (stateLock) {
            if (capture != null || injection != null) {
                throw new IllegalStateException("Call audio is already active.");
            }

            int uid = Binder.getCallingUid();
            IBinder.DeathRecipient death = this::stop;
            long identity = Binder.clearCallingIdentity();
            try {
                owner.linkToDeath(death, 0);
                client = owner;
                clientDeath = death;
                clientUid = uid;
                if (!owner.isBinderAlive() || !redirect.acquire(mode)) {
                    stopLocked();
                    return Uplink.REDIRECT_REFUSED;
                }
                requirePstnCall();
                AudioFormat captureFormat = new AudioFormat.Builder()
                        .setSampleRate(24_000)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                        .build();
                AudioFormat injectionFormat = new AudioFormat.Builder()
                        .setSampleRate(24_000)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .build();
                AudioDeviceInfo target = transmitDevice();
                if (target == null) {
                    stopLocked();
                    return Uplink.NO_PORT;
                }
                transmitPort = target.getId();
                // The recipient may speak while the output track is still being primed.
                // Keep the opening frames inside AudioRecord until the media handshake.
                capture = buildCapture(captureFormat);
                if (capture.getState() != AudioRecord.STATE_INITIALIZED || !owner.isBinderAlive()) {
                    throw new IllegalStateException("Android could not initialize call capture.");
                }
                requirePstnCall();
                capture.startRecording();
                if (capture.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                    throw new IllegalStateException("Android did not start call capture.");
                }

                // Android policy uses explicit voice communication on TELEPHONY_TX
                // for the in-call playback mixer. A reported port alone can be misleading.
                injection = openInjection(injectionFormat, target, false);
                boolean assistant = injection == null;
                if (assistant) {
                    requirePstnCall();
                    injection = openInjection(injectionFormat, target, true);
                }
                if (injection == null) {
                    stopLocked();
                    return Uplink.WRONG_ROUTE;
                }
                injection.addOnRoutingChangedListener(routeChanged, new Handler(Looper.getMainLooper()));
                requirePstnCall();
                if (!owner.isBinderAlive()
                        || capture.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING
                        || injection.getState() != AudioTrack.STATE_INITIALIZED) {
                    throw new IllegalStateException("Call audio stopped during setup.");
                }
                awaitingFirstFrame = true;
                lastAccess = SystemClock.elapsedRealtime();
                return assistant ? Uplink.ASSISTANT_READY : Uplink.READY;
            } catch (RemoteException exception) {
                stopLocked();
                throw new IllegalStateException("The Companion process ended before call audio started.", exception);
            } catch (RuntimeException exception) {
                stopLocked();
                throw exception;
            } finally {
                Binder.restoreCallingIdentity(identity);
            }
        }
    }

    private byte[] readFrame() {
        AudioRecord source;
        synchronized (stateLock) {
            requireActiveCaller();
            requirePstnCall();
            awaitingFirstFrame = false;
            source = capture;
            lastAccess = SystemClock.elapsedRealtime();
        }

        byte[] frame = new byte[FRAME_BYTES];
        int offset = 0;
        while (offset < frame.length) {
            int read = source.read(frame, offset, frame.length - offset, AudioRecord.READ_BLOCKING);
            if (read <= 0) {
                stop();
                throw new IllegalStateException("Android stopped call audio capture.");
            }
            offset += read;
        }
        touch();
        return frame;
    }

    private void writeFrame(byte[] frame) {
        if (frame == null || frame.length != FRAME_BYTES) {
            throw new IllegalArgumentException("One 20 ms PCM frame is required.");
        }

        AudioTrack sink;
        synchronized (stateLock) {
            requireActiveCaller();
            requirePstnCall();
            if (!onTransmitPort(injection, transmitPort)) {
                if (!prime(injection, transmitPort)) {
                    stopLocked();
                    throw new IllegalStateException("Cellular transmit route lost.");
                }
                requirePstnCall();
            }
            sink = injection;
            lastAccess = SystemClock.elapsedRealtime();
        }

        int offset = 0;
        while (offset < frame.length) {
            int written = sink.write(frame, offset, frame.length - offset, AudioTrack.WRITE_BLOCKING);
            if (written <= 0) {
                stop();
                throw new IllegalStateException("Android stopped call audio injection.");
            }
            offset += written;
        }
        touch();
    }

    private void flushInjection() {
        synchronized (stateLock) {
            requireActiveCaller();
            requirePstnCall();
            injection.pause();
            injection.flush();
            injection.play();
            if (!prime(injection, transmitPort)) {
                stopLocked();
                throw new IllegalStateException("Cellular transmit route lost after interruption.");
            }
            lastAccess = SystemClock.elapsedRealtime();
        }
    }

    private void requireActiveCaller() {
        if (capture == null || injection == null || clientUid != Binder.getCallingUid()) {
            throw new SecurityException("This caller does not own active call audio.");
        }
    }

    private boolean pstnMode() {
        return audioManager.getMode() == AudioManager.MODE_CALL_REDIRECT;
    }

    private void requirePstnCall() {
        if (audioManager == null
                || !audioManager.isMicrophoneMute()
                || !pstnMode()
                || !callAudio("isPstnCallAudioInterceptable", null, Boolean.class)) {
            stopLocked();
            throw new IllegalStateException("An interceptable cellular call is not active.");
        }
    }

    private AudioRecord buildCapture(AudioFormat format) {
        AudioAttributes.Builder attributes = new AudioAttributes.Builder();
        invoke(attributes, "setInternalCapturePreset", int.class, VOICE_DOWNLINK);
        AudioRecord.Builder builder = new AudioRecord.Builder()
                .setContext(shellContext)
                .setBufferSizeInBytes(Uplink.CAPTURE_BYTES)
                .setAudioFormat(format);
        invoke(builder, "setAudioAttributes", AudioAttributes.class, attributes.build());
        invoke(builder, "setCallRedirectionMode", int.class, CALL_REDIRECT_PSTN);
        return builder.build();
    }

    private AudioDeviceInfo transmitDevice() {
        AudioDeviceInfo target = null;
        for (AudioDeviceInfo device : audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
            if (!device.isSink() || device.getType() != AudioDeviceInfo.TYPE_TELEPHONY) continue;
            if (target != null) return null;
            target = device;
        }
        return target;
    }

    private static boolean onTransmitPort(AudioTrack track, int port) {
        java.util.List<AudioDeviceInfo> routes = track.getRoutedDevices();
        if (routes.isEmpty()) return false;
        AudioDeviceInfo output = routes.get(0);
        return Uplink.matches(port, routes.size(), output.getId(),
                output.isSink() && output.getType() == AudioDeviceInfo.TYPE_TELEPHONY);
    }

    private static boolean prime(AudioTrack track, int port) {
        byte[] silence = new byte[FRAME_BYTES / 2];
        return Uplink.prime(new Uplink.Probe() {
            public boolean routed() { return onTransmitPort(track, port); }
            public boolean writeSilence() {
                return track.write(silence, 0, silence.length, AudioTrack.WRITE_NON_BLOCKING) >= 0;
            }
            public void waitForRoute() { SystemClock.sleep(10); }
        });
    }

    private AudioTrack openInjection(AudioFormat format, AudioDeviceInfo target, boolean assistant) {
        AudioTrack track = null;
        boolean accepted = false;
        try {
            track = buildInjection(format, assistant);
            if (track.getState() != AudioTrack.STATE_INITIALIZED || !track.setPreferredDevice(target)) return null;
            track.play();
            accepted = prime(track, target.getId());
            return accepted ? track : null;
        } catch (IllegalArgumentException | IllegalStateException | UnsupportedOperationException refused) {
            return null;
        } finally {
            if (!accepted && track != null) track.release();
        }
    }

    private AudioTrack buildInjection(AudioFormat format, boolean assistant) {
        AudioAttributes.Builder attributes = new AudioAttributes.Builder()
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH);
        if (assistant) invoke(attributes, "setSystemUsage", int.class, USAGE_CALL_ASSISTANT);
        else attributes.setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION);
        AudioTrack.Builder builder = new AudioTrack.Builder()
                .setContext(shellContext)
                .setAudioAttributes(attributes.build())
                .setAudioFormat(format);
        invoke(builder, "setCallRedirectionMode", int.class, CALL_REDIRECT_PSTN);
        return builder.build();
    }

    private static void invoke(Object target, String name, Class<?> parameterType, Object argument) {
        try {
            Method method = target.getClass().getMethod(name, parameterType);
            method.invoke(target, argument);
        } catch (NoSuchMethodException | IllegalAccessException exception) {
            throw new UnsupportedOperationException(
                    "This Android build does not expose authorized cellular audio.", exception);
        } catch (InvocationTargetException exception) {
            Throwable cause = exception.getCause();
            if (cause instanceof RuntimeException) {
                throw (RuntimeException) cause;
            }
            throw new IllegalStateException("Android refused cellular audio.", cause);
        }
    }

    private <T> T callAudio(String name, AudioFormat format, Class<T> resultType) {
        try {
            Method method = format == null
                    ? AudioManager.class.getMethod(name)
                    : AudioManager.class.getMethod(name, AudioFormat.class);
            Object result = format == null ? method.invoke(audioManager) : method.invoke(audioManager, format);
            return resultType.cast(result);
        } catch (NoSuchMethodException | IllegalAccessException exception) {
            throw new UnsupportedOperationException("This Android build does not expose authorized cellular audio.", exception);
        } catch (InvocationTargetException exception) {
            Throwable cause = exception.getCause();
            if (cause instanceof RuntimeException) {
                throw (RuntimeException) cause;
            }
            throw new IllegalStateException("Android refused cellular audio.", cause);
        }
    }

    private void touch() {
        synchronized (stateLock) {
            if (capture != null && injection != null) {
                lastAccess = SystemClock.elapsedRealtime();
            }
        }
    }

    private void expire() {
        boolean unstarted;
        synchronized (stateLock) {
            long elapsed = SystemClock.elapsedRealtime() - lastAccess;
            unstarted = capture == null && client == null && elapsed > UNSTARTED_MILLISECONDS;
            if (capture != null) {
                try {
                    if (audioManager == null
                            || !audioManager.isMicrophoneMute()
                            || !pstnMode()
                            || elapsed > (awaitingFirstFrame ? 15_000 : WATCHDOG_MILLISECONDS)
                            || !callAudio("isPstnCallAudioInterceptable", null, Boolean.class)) {
                        stopLocked();
                    }
                } catch (RuntimeException exception) {
                    stopLocked();
                }
            }
        }
        if (unstarted) {
            watchdog.shutdownNow();
            System.exit(0);
        }
    }

    private void stop() {
        synchronized (stateLock) {
            stopLocked();
        }
    }

    private void stopLocked() {
        try {
            releaseAudioLocked();
        } finally {
            try {
                redirect.release(mode);
            } catch (RuntimeException refused) {
                // Android also withdraws this isolated UserService's mode on process death.
                System.exit(1);
            }
        }
    }

    private void releaseAudioLocked() {
        AudioRecord oldCapture = capture;
        AudioTrack oldInjection = injection;
        IBinder oldClient = client;
        IBinder.DeathRecipient oldDeath = clientDeath;
        capture = null;
        injection = null;
        client = null;
        clientDeath = null;
        clientUid = -1;
        lastAccess = SystemClock.elapsedRealtime();

        if (oldClient != null && oldDeath != null) {
            oldClient.unlinkToDeath(oldDeath, 0);
        }
        if (oldInjection != null) {
            try {
                oldInjection.removeOnRoutingChangedListener(routeChanged);
                oldInjection.pause();
                oldInjection.flush();
                oldInjection.stop();
            } catch (IllegalStateException ignored) {
                // Release still tears down an already stopped track.
            }
            oldInjection.release();
        }
        if (oldCapture != null) {
            try {
                oldCapture.stop();
            } catch (IllegalStateException ignored) {
                // Release still tears down an already stopped record.
            }
            oldCapture.release();
        }
    }
}
