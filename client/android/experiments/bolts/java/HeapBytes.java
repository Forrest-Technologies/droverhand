import com.facebook.common.memory.ByteArrayPool;
import com.facebook.common.memory.MemoryTrimType;
import com.facebook.common.memory.PooledByteBuffer;
import com.facebook.common.memory.PooledByteBufferFactory;
import com.facebook.common.memory.PooledByteBufferOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;

final class HeapBytes implements PooledByteBuffer {
    private final byte[] data;
    private boolean closed;

    HeapBytes(byte[] data) {
        this.data = data;
    }

    public synchronized int size() {
        return data.length;
    }

    public synchronized byte read(int offset) {
        return data[offset];
    }

    public synchronized int read(int offset, byte[] buffer, int bufferOffset, int length) {
        System.arraycopy(data, offset, buffer, bufferOffset, length);
        return length;
    }

    public synchronized long getNativePtr() {
        throw new UnsupportedOperationException();
    }

    public synchronized ByteBuffer getByteBuffer() {
        return ByteBuffer.wrap(data);
    }

    public synchronized void close() {
        closed = true;
    }

    public synchronized boolean isClosed() {
        return closed;
    }
}

final class HeapByteArrayPool implements ByteArrayPool {
    public byte[] get(int size) {
        return new byte[size];
    }

    public void release(byte[] value) {
    }

    public void trim(MemoryTrimType type) {
    }
}

final class HeapByteBufferFactory implements PooledByteBufferFactory {
    public PooledByteBuffer newByteBuffer(int size) {
        return new HeapBytes(new byte[size]);
    }

    public PooledByteBuffer newByteBuffer(byte[] bytes) {
        return new HeapBytes(bytes.clone());
    }

    public PooledByteBuffer newByteBuffer(InputStream input) throws IOException {
        return newByteBuffer(input, Math.max(input.available(), 256));
    }

    public PooledByteBuffer newByteBuffer(InputStream input, int size) throws IOException {
        var out = new ByteArrayOutputStream(size);
        var buf = new byte[Math.max(size, 256)];
        int n;
        while ((n = input.read(buf)) >= 0) {
            out.write(buf, 0, n);
        }
        return new HeapBytes(out.toByteArray());
    }

    public PooledByteBufferOutputStream newOutputStream() {
        return newOutputStream(256);
    }

    public PooledByteBufferOutputStream newOutputStream(int size) {
        return new PooledByteBufferOutputStream() {
            private final ByteArrayOutputStream out = new ByteArrayOutputStream(size);

            public void write(int b) {
                out.write(b);
            }

            public void write(byte[] b, int off, int len) {
                out.write(b, off, len);
            }

            public PooledByteBuffer toByteBuffer() {
                return new HeapBytes(out.toByteArray());
            }

            public int size() {
                return out.size();
            }
        };
    }
}
