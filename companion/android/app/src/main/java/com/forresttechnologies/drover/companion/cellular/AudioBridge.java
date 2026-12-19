package com.forresttechnologies.drover.companion.cellular;

import android.content.ComponentName;
import android.content.Context;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.RemoteException;

import java.io.Closeable;
import java.io.IOException;
import java.util.Objects;

import rikka.shizuku.Shizuku;

/** App-side owner of one non-daemon Shizuku call-audio service. */
public final class AudioBridge implements Closeable {
    private static final int SERVICE_VERSION = 6;
    private volatile String routeFailure;
    private volatile boolean assistantRoute;
    private final CallbackSetup.Trace trace;

    private final Object stateLock = new Object();
    private final IBinder clientToken = new Binder();
    private final Shizuku.UserServiceArgs serviceArgs;

    private IBinder service;
    private IBinder.DeathRecipient serviceDeath;
    private Runnable ready;
    private Runnable lost;
    private boolean bound;
    private boolean closed;
    private boolean lossSent;

    private final ServiceConnection connection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            connected(binder);
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            disconnected();
        }
    };

    private final Shizuku.OnBinderDeadListener shizukuDeath = this::disconnected;

    public AudioBridge(Context context) {
        this(context, null);
    }

    AudioBridge(Context context, CallbackSetup setup) {
        trace = setup == null ? null : setup.trace;
        Context application = context.getApplicationContext();
        ComponentName component = new ComponentName(
                application.getPackageName(), CallAudio.class.getName());
        this.serviceArgs = new Shizuku.UserServiceArgs(component)
                .daemon(false)
                .processNameSuffix(setup != null ? "cellular_setup" : "cellular_audio")
                .debuggable(false)
                .version(SERVICE_VERSION);
        if (setup != null) serviceArgs.tag(setup.serviceTag);
    }

    /** Binds only after the user has granted this APK access in Shizuku. */
    public void bind(Runnable ready, Runnable lost) {
        Objects.requireNonNull(ready);
        Objects.requireNonNull(lost);
        synchronized (stateLock) {
            if (closed || bound) {
                throw new IllegalStateException("This audio bridge cannot be bound again.");
            }
            this.ready = ready;
            this.lost = lost;
            bound = true;
            lossSent = false;
        }

        if (!Shizuku.pingBinder()
                || Shizuku.getVersion() < 13
                || Shizuku.getUid() != Process.SHELL_UID
                || Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
            disconnected();
            return;
        }

        try {
            Shizuku.addBinderDeadListener(shizukuDeath);
            Shizuku.bindUserService(serviceArgs, connection);
        } catch (RuntimeException exception) {
            disconnected();
        }
    }

    // Peek re-delivers an attached binder. Serialize with removal to avoid re-registering a closed client.
    synchronized void probe() {
        synchronized (stateLock) {
            if (closed || lossSent || service != null || !bound || trace == null) return;
        }
        try {
            int version = Shizuku.peekUserService(serviceArgs, connection);
            trace.add(version >= 0 ? CallbackSetup.Event.SERVICE_ATTACHED : CallbackSetup.Event.SERVICE_PENDING);
        } catch (RuntimeException unavailable) {
            trace.add(CallbackSetup.Event.PROBE_FAILED);
        }
    }

    public void checkSupport() throws Exception {
        int status = transact(CallAudio.CHECK, null, Parcel::readInt);
        CallbackSetup.verifySupport(status, trace);
    }

    void allowCallbacks() throws Exception {
        transact(CallAudio.ALLOW_CALLBACKS, null, null);
    }

    public void start() throws Exception {
        int result = transact(CallAudio.START, data -> data.writeStrongBinder(clientToken), Parcel::readInt);
        assistantRoute = result == Uplink.ASSISTANT_READY;
        routeFailure = Uplink.failure(result);
        if (routeFailure != null) throw new IOException(routeFailure);
    }

    String activeRoute() {
        return assistantRoute ? "Call assistant" : "In-call playback";
    }

    String routeFailure() {
        return routeFailure;
    }

    public byte[] read() throws Exception {
        byte[] frame = transact(CallAudio.READ, null, Parcel::createByteArray);
        if (frame == null || frame.length != 960) {
            throw new IOException("Shizuku call audio returned an invalid frame.");
        }
        return frame;
    }

    public void write(byte[] frame) throws Exception {
        if (frame == null || frame.length != 960) {
            throw new IllegalArgumentException("One 20 ms PCM frame is required.");
        }
        transact(CallAudio.WRITE, data -> data.writeByteArray(frame), null);
    }

    public void flush() throws Exception {
        transact(CallAudio.FLUSH, null, null);
    }

    @Override
    public synchronized void close() {
        IBinder held;
        boolean wasBound;
        synchronized (stateLock) {
            if (closed) {
                return;
            }
            closed = true;
            held = service;
            service = null;
            wasBound = bound;
            bound = false;
            ready = null;
            lost = null;
        }

        if (held != null) {
            try {
                rawTransact(held, CallAudio.STOP, null, null);
            } catch (Exception ignored) {
                // Binder death already tears down the service's audio objects.
            }
            unlink(held);
        }
        Shizuku.removeBinderDeadListener(shizukuDeath);
        if (wasBound) {
            try {
                Shizuku.unbindUserService(serviceArgs, connection, true);
            } catch (RuntimeException ignored) {
                // Shizuku may already have stopped.
            }
        }
    }

    private void connected(IBinder binder) {
        Runnable callback;
        try {
            if (binder == null
                    || !binder.pingBinder()
                    || !CallAudio.DESCRIPTOR.equals(binder.getInterfaceDescriptor())) {
                disconnected();
                return;
            }
            IBinder.DeathRecipient death = this::disconnected;
            binder.linkToDeath(death, 0);
            synchronized (stateLock) {
                if (closed || lossSent || service != null) {
                    binder.unlinkToDeath(death, 0);
                    return;
                }
                service = binder;
                serviceDeath = death;
                lossSent = false;
                callback = ready;
            }
        } catch (RemoteException exception) {
            disconnected();
            return;
        }
        if (callback != null) {
            callback.run();
        }
    }

    private void disconnected() {
        Runnable callback;
        IBinder held;
        synchronized (stateLock) {
            if (closed || lossSent) {
                return;
            }
            held = service;
            service = null;
            callback = lost;
            lossSent = true;
        }
        if (held != null) {
            unlink(held);
        }
        if (callback != null) {
            callback.run();
        }
    }

    private void unlink(IBinder binder) {
        IBinder.DeathRecipient death;
        synchronized (stateLock) {
            death = serviceDeath;
            serviceDeath = null;
        }
        if (death != null) {
            binder.unlinkToDeath(death, 0);
        }
    }

    private <T> T transact(int code, Writer writer, Reader<T> reader) throws Exception {
        IBinder held;
        synchronized (stateLock) {
            if (closed || service == null) {
                throw new IOException("Shizuku call audio is not connected.");
            }
            held = service;
        }
        return rawTransact(held, code, writer, reader);
    }

    private static <T> T rawTransact(IBinder binder, int code, Writer writer, Reader<T> reader)
            throws Exception {
        Parcel data = Parcel.obtain();
        Parcel reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(CallAudio.DESCRIPTOR);
            if (writer != null) {
                writer.write(data);
            }
            if (!binder.transact(code, data, reply, 0)) {
                throw new IOException("Shizuku call audio rejected the operation.");
            }
            reply.readException();
            return reader == null ? null : reader.read(reply);
        } finally {
            reply.recycle();
            data.recycle();
        }
    }

    private interface Writer {
        void write(Parcel parcel);
    }

    private interface Reader<T> {
        T read(Parcel parcel);
    }
}
