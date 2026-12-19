package android.os;

import java.io.File;

/**
 * JVM stand-in for the Android Environment methods Fresco disk cache calls.
 * Experiment-only. Not an Android runtime and not a shipped class.
 */
public class Environment {
    public static File getDataDirectory() {
        return new File(System.getProperty("drover.android.dataDir", "/tmp"));
    }

    public static File getExternalStorageDirectory() {
        return new File(System.getProperty("drover.android.externalDir", "/tmp"));
    }

    public static String getExternalStorageState() {
        return "mounted";
    }
}
