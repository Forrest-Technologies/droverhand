import bolts.Task;
import com.facebook.cache.common.NoOpCacheErrorLogger;
import com.facebook.cache.common.NoOpCacheEventListener;
import com.facebook.cache.common.SimpleCacheKey;
import com.facebook.cache.disk.DefaultDiskStorage;
import com.facebook.cache.disk.DefaultEntryEvictionComparatorSupplier;
import com.facebook.cache.disk.DiskStorageCache;
import com.facebook.common.disk.NoOpDiskTrimmableRegistry;
import com.facebook.common.memory.PooledByteStreams;
import com.facebook.common.references.CloseableReference;
import com.facebook.imageformat.DefaultImageFormats;
import com.facebook.imagepipeline.cache.BufferedDiskCache;
import com.facebook.imagepipeline.cache.NoOpImageCacheStatsTracker;
import com.facebook.imagepipeline.cache.StagingArea;
import com.facebook.imagepipeline.image.EncodedImage;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executor;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Runs Fresco 3.7.0 BufferedDiskCache against a real DefaultDiskStorage
 * directory, using the Bolts JAR on the classpath. Staging is cleared before
 * disk reads so a hit has to come from disk.
 */
public final class FrescoDiskCacheTest {
    public static void main(String[] args) throws Exception {
        var root = new File(args[0]);
        if (!root.mkdirs() && !root.isDirectory()) {
            throw new IllegalStateException("cannot create cache dir " + root);
        }
        System.setProperty("drover.android.dataDir", root.getAbsolutePath());
        System.setProperty("drover.android.externalDir", root.getAbsolutePath());

        var index = Executors.newSingleThreadExecutor();
        var read = Executors.newSingleThreadExecutor();
        var write = Executors.newSingleThreadExecutor();
        try {
            var files = fileCache(root, index);
            var disk = buffered(files, read, write);
            var payload = "sample-disk-cache-bytes".getBytes(StandardCharsets.UTF_8);
            var key = new SimpleCacheKey("sample-image");
            var image = encoded(payload);
            disk.put(key, image);
            write.submit(() -> null).get();
            StagingArea.getInstance().clearAll();

            Task<Boolean> contains = disk.contains(key);
            contains.waitForCompletion();
            require("disk contains", !contains.isFaulted() && Boolean.TRUE.equals(contains.getResult()), contains);

            Task<EncodedImage> got = disk.get(key, new AtomicBoolean(false));
            got.waitForCompletion();
            require("disk get", !got.isFaulted() && got.getResult() != null && got.getResult().getSize() == payload.length, got);
            got.getResult().close();

            var index2 = Executors.newSingleThreadExecutor();
            var read2 = Executors.newSingleThreadExecutor();
            var write2 = Executors.newSingleThreadExecutor();
            try {
                var reopened = buffered(fileCache(root, index2), read2, write2);
                Task<EncodedImage> again = reopened.get(key, new AtomicBoolean(false));
                again.waitForCompletion();
                require("reopened disk get", again.getResult() != null && again.getResult().getSize() == payload.length, again);
                again.getResult().close();

                Task<EncodedImage> missing = reopened.get(new SimpleCacheKey("missing-image"), new AtomicBoolean(false));
                missing.waitForCompletion();
                require("missing key", !missing.isFaulted() && missing.getResult() == null, missing);

                Task<Void> removed = reopened.remove(key);
                removed.waitForCompletion();
                require("remove", !removed.isFaulted(), removed);
                Task<Boolean> gone = reopened.contains(key);
                gone.waitForCompletion();
                require("removed key absent", !gone.isFaulted() && Boolean.FALSE.equals(gone.getResult()), gone);
            } finally {
                index2.shutdownNow();
                read2.shutdownNow();
                write2.shutdownNow();
            }
            image.close();
        } finally {
            index.shutdownNow();
            read.shutdownNow();
            write.shutdownNow();
        }

        rejectingReadExecutor(root);
        System.out.println("FRESCO_DISK_CACHE_OK");
        System.exit(0);
    }

    private static void rejectingReadExecutor(File root) throws Exception {
        var index = Executors.newSingleThreadExecutor();
        Executor rejecting = command -> {
            throw new RejectedExecutionException("read-executor-rejected");
        };
        var write = Executors.newSingleThreadExecutor();
        try {
            var disk = buffered(fileCache(new File(root, "reject"), index), rejecting, write);
            Task<Boolean> contains = disk.contains(new SimpleCacheKey("reject-image"));
            contains.waitForCompletion();
            if (!contains.isFaulted() || contains.getError() == null) {
                throw new AssertionError("rejected read executor did not fault the Task: faulted="
                    + contains.isFaulted() + " error=" + contains.getError());
            }
            System.out.println("PASS rejected read executor faults Task: " + contains.getError());
        } finally {
            index.shutdownNow();
            write.shutdownNow();
        }
    }

    private static DiskStorageCache fileCache(File root, ExecutorService executor) {
        root.mkdirs();
        var errorLogger = NoOpCacheErrorLogger.getInstance();
        var storage = new DefaultDiskStorage(root, 1, errorLogger);
        var cache = new DiskStorageCache(
            storage,
            new DefaultEntryEvictionComparatorSupplier(),
            new DiskStorageCache.Params(1024 * 1024, 2 * 1024 * 1024, 4 * 1024 * 1024),
            NoOpCacheEventListener.getInstance(),
            errorLogger,
            NoOpDiskTrimmableRegistry.INSTANCE,
            executor,
            true);
        cache.awaitIndex();
        return cache;
    }

    private static BufferedDiskCache buffered(DiskStorageCache cache, Executor read, Executor write) {
        var pool = new HeapByteArrayPool();
        return new BufferedDiskCache(
            cache,
            new HeapByteBufferFactory(),
            new PooledByteStreams(pool),
            read,
            write,
            NoOpImageCacheStatsTracker.getInstance(),
            false,
            false,
            () -> false);
    }

    private static EncodedImage encoded(byte[] payload) {
        var image = new EncodedImage(CloseableReference.of(new HeapByteBufferFactory().newByteBuffer(payload)));
        image.setWidth(1);
        image.setHeight(1);
        image.setImageFormat(DefaultImageFormats.JPEG);
        return image;
    }

    private static void require(String name, boolean condition, Task<?> task) {
        if (!condition) {
            throw new AssertionError(name + " failed faulted=" + task.isFaulted()
                + " cancelled=" + task.isCancelled()
                + " result=" + task.getResult()
                + " error=" + task.getError());
        }
        System.out.println("PASS " + name);
    }
}
