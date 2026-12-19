package com.forresttechnologies.drover.companion.cellular;

/** The package context can inherit the loader's app-ops name, even in a shell process. */
final class ShellIdentity {
    static final String PACKAGE = "com.android.shell";
    static final String COMPANION = "com.forresttechnologies.drover.companion";

    static boolean needsOwnSource(int shellUid, int processUid, int packageUid, String packageName,
                                  int sourceUid, String sourcePackage, boolean chained) {
        if (processUid != shellUid || packageUid != shellUid || sourceUid != shellUid
                || !PACKAGE.equals(packageName) || chained) {
            throw new SecurityException("Unverified shell context.");
        }
        if (PACKAGE.equals(sourcePackage)) return false;
        if (sourcePackage == null || COMPANION.equals(sourcePackage) || "android".equals(sourcePackage)) {
            return true;
        }
        throw new SecurityException("Unexpected shell attribution.");
    }
}
