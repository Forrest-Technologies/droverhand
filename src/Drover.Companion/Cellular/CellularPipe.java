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
    private final ParcelFileDescriptor fd;
    private final AudioBridge bridge;
    private final Runnable lost;
    private final Runnable firstAudio;
    private final DataInputStream input;
    private final FileOutputStream output;
    private final AtomicBoolean closed = new AtomicBoolean();

    CellularPipe(ParcelFileDescriptor fd, AudioBridge bridge, Runnable firstAudio, Runnable lost) {
        this.fd = fd;
        this.bridge = bridge;
        this.firstAudio = firstAudio;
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
                while (!closed.get()) {
                    byte[] samples = bridge.read();
                    if (samples.length != 960) throw new IOException();
                    output.write(samples);
                }
            });
            boolean sent = false;
            byte[] frame = new byte[960];
            while (!closed.get()) {
                int type = input.readUnsignedByte();
                if (type == 1) {
                    bridge.flush();
                } else if (type == 0) {
                    input.readFully(frame);
                    if (closed.get()) return;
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
            if (closed.get()) return;
            output.write(3);
        });
    }

    boolean isClosed() {
        return closed.get();
    }

    void close() {
        if (!closed.compareAndSet(false, true)) return;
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
        new Thread(bridge::close, "cellular-release").start();
    }

    private void run(Operation action) {
        new Thread(() -> {
            try {
                if (!closed.get()) action.run();
            } catch (Exception failure) {
                if (!closed.get()) {
                    close();
                    lost.run();
                }
            }
        }, "cellular-media").start();
    }

    private interface Operation {
        void run() throws Exception;
    }
}
