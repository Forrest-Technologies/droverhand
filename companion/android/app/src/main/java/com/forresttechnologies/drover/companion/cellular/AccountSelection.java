package com.forresttechnologies.drover.companion.cellular;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import javax.crypto.Mac;

/** Builds an opaque, keyed identity for a Telecom account without retaining its raw identifier. */
final class AccountSelection {
    private AccountSelection() {}

    static String fingerprint(Mac signer, String component, String id) {
        byte[] name = component.getBytes(StandardCharsets.UTF_8);
        byte[] account = id.getBytes(StandardCharsets.UTF_8);
        byte[] input = new byte[8 + name.length + account.length];
        putLength(input, 0, name.length);
        System.arraycopy(name, 0, input, 4, name.length);
        putLength(input, 4 + name.length, account.length);
        System.arraycopy(account, 0, input, 8 + name.length, account.length);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(signer.doFinal(input));
    }

    static boolean matches(String expected, String actual) {
        if (expected == null || actual == null) return false;
        return MessageDigest.isEqual(expected.getBytes(StandardCharsets.US_ASCII),
            actual.getBytes(StandardCharsets.US_ASCII));
    }

    private static void putLength(byte[] destination, int offset, int value) {
        destination[offset] = (byte) (value >>> 24);
        destination[offset + 1] = (byte) (value >>> 16);
        destination[offset + 2] = (byte) (value >>> 8);
        destination[offset + 3] = (byte) value;
    }
}
