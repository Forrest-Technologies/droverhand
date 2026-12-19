package com.forresttechnologies.drover.companion.cellular;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.telecom.PhoneAccountHandle;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import javax.crypto.KeyGenerator;
import javax.crypto.Mac;
import javax.crypto.SecretKey;

/** Keeps the Telecom account matching key inside Android Keystore. */
final class AccountToken {
    private static final String ANDROID_KEYSTORE = "AndroidKeyStore";
    private static final String KEY_ALIAS = "drover.companion.cellular-account";

    private AccountToken() {}

    static String create(PhoneAccountHandle account) {
        return create(account.getComponentName().flattenToString(), account.getId());
    }

    static String create(String component, String id) {
        try {
            Mac signer = Mac.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256);
            signer.init(key());
            return AccountSelection.fingerprint(signer, component, id);
        } catch (GeneralSecurityException failure) {
            throw new IllegalStateException("Android could not protect the selected cellular account.", failure);
        }
    }

    static boolean matches(String expected, PhoneAccountHandle account) {
        return AccountSelection.matches(expected, create(account));
    }

    private static SecretKey key() throws GeneralSecurityException {
        KeyStore store = KeyStore.getInstance(ANDROID_KEYSTORE);
        try {
            store.load(null);
        } catch (java.io.IOException failure) {
            throw new GeneralSecurityException(failure);
        }
        java.security.Key kept = store.getKey(KEY_ALIAS, null);
        if (kept instanceof SecretKey) return (SecretKey) kept;

        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_HMAC_SHA256, ANDROID_KEYSTORE);
        generator.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_SIGN)
            .setDigests(KeyProperties.DIGEST_SHA256)
            .build());
        return generator.generateKey();
    }
}
