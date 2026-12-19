package com.forresttechnologies.drover.companion.cellular;

import android.os.ParcelFileDescriptor;
import android.system.Os;
import android.system.OsConstants;
import java.io.DataInputStream;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.util.concurrent.atomic.AtomicBoolean;

/** A private socket pair, never a listener. Closing either end stops the whole call. */
final class CellularPipe {
    private static final int AUDIO = 0;
    private static final int NORMAL_END = 5;
    private static final int REQUEST_DISCONNECT = 6;

    private final ParcelFileDescriptor fd;
    private final AudioBridge bridge;
    private final Runnable disconnect;
    private final Runnable lost;
    private final Runnable firstAudio;
    private final DataInputStream input;
    private final FileOutputStream output;
    private final AtomicBoolean stopped = new AtomicBoolean();
    private final AtomicBoolean closed = new AtomicBoolean();

    CellularPipe(ParcelFileDescriptor fd, AudioBridge bridge, Runnable firstAudio, Runnable disconnect, Runnable lost) {
        this.fd = fd;
        this.bridge = bridge;
        this.firstAudio = firstAudio;
        this.disconnect = disconnect;
        this.lost = lost;
        input = new DataInputStream(new FileInputStream(fd.getFileDescriptor()));
        output = new FileOutputStream(fd.getFileDescriptor());
    }

    void reserve(Runnable accepted) {
        run(() -> {
            bridge.checkSupport();
            output.write(1);
            if (input.readUnsignedByte() != 2) throw new IOException();
            accepted.run();
            if (input.readUnsignedByte() != 4) throw new IOException();
            run(() -> {
                while (!stopped.get()) {
                    byte[] samples = bridge.read();
                    if (samples.length != 960) throw new IOException();
                    writeAudio(samples);
                }
            });
            boolean sent = false;
            byte[] frame = new byte[960];
            while (!stopped.get()) {
                int type = input.readUnsignedByte();
                if (type == REQUEST_DISCONNECT) {
                    if (!sent) throw new IOException();
                    disconnect.run();
                    return;
                }
                if (type == 1) {
                    bridge.flush();
                } else if (type == 0) {
                    input.readFully(frame);
                    if (stopped.get()) return;
                    bridge.write(frame);
                    if (!sent) {
                        sent = true;
                        firstAudio.run();
                    }
                } else {
                    throw new IOException();
                }
            }
        });
    }

    void start() {
        run(() -> {
            bridge.start();
            if (stopped.get()) return;
            output.write(3);
        });
    }

    boolean isClosed() {
        return stopped.get();
    }

    void close() {
        close(false);
    }

    void closeNormally() {
        close(true);
    }

    void stopMedia() {
        if (stopped.compareAndSet(false, true)) {
            new Thread(bridge::close, "cellular-release").start();
        }
    }

    private void close(boolean normal) {
        if (!closed.compareAndSet(false, true)) return;
        stopMedia();
        if (normal) {
            // Keep the receive side open briefly so an in-flight reply cannot race
            // the terminal record. Bound cleanup even if the peer stops reading.
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(this::finishClose, 1000);
            new Thread(this::sendEnd, "cellular-end").start();
        } else {
            finishClose();
        }
    }

    private void sendEnd() {
        synchronized (output) {
            try {
                output.write(NORMAL_END);
                output.flush();
            } catch (IOException disconnected) {
                // The peer already knows that this media stream ended.
            }
        }
    }

    private void finishClose() {
        try {
            Os.shutdown(fd.getFileDescriptor(), OsConstants.SHUT_RDWR);
        } catch (android.system.ErrnoException alreadyClosed) {
            // A peer closing during teardown is normal.
        }
        try {
            fd.close();
        } catch (IOException alreadyClosed) {
            // The socket has already been shut down.
        }
    }

    private void writeAudio(byte[] bytes) throws IOException {
        synchronized (output) {
            if (stopped.get()) return;
            output.write(AUDIO);
            output.write(bytes);
            output.flush();
        }
    }

    private void run(Operation action) {
        new Thread(() -> {
            try {
                if (!stopped.get()) action.run();
            } catch (Exception failure) {
                if (!stopped.get()) {
                    stopMedia();
                    lost.run();
                }
            }
        }, "cellular-media").start();
    }

    private interface Operation {
        void run() throws Exception;
    }
}
