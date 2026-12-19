package android.os;

/**
 * JVM stand-in that reports ample free space so Fresco disk-cache eviction
 * checks can run. Experiment-only. Not an Android runtime.
 */
public class StatFs {
    public StatFs(String path) {
    }

    public long getBlockSizeLong() {
        return 4096L;
    }

    public long getBlockCountLong() {
        return 1_000_000L;
    }

    public long getFreeBlocksLong() {
        return 900_000L;
    }

    public long getAvailableBlocksLong() {
        return 900_000L;
    }
}
