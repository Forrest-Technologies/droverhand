package android.os;

/**
 * JVM stand-in for StatFsHelper timing. Experiment-only.
 */
public class SystemClock {
    public static long uptimeMillis() {
        return System.nanoTime() / 1_000_000L;
    }
}
