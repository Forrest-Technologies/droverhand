package com.forresttechnologies.drover.companion.cellular;

import java.util.ArrayList;
import java.util.List;
import java.util.function.IntFunction;
import java.util.function.ToIntFunction;

/** A call-capable account matched by Android to an active cellular subscription. */
final class VoiceSim<T> {
    final T handle;
    final int subscription;
    final String label;

    private VoiceSim(T handle, int subscription, String label) {
        this.handle = handle;
        this.subscription = subscription;
        this.label = label;
    }

    static <T> List<VoiceSim<T>> available(List<T> enabled, ToIntFunction<T> subscriptionId,
            IntFunction<String> activeLabel) {
        List<VoiceSim<T>> result = new ArrayList<>();
        for (T handle : enabled) {
            int id = subscriptionId.applyAsInt(handle);
            if (id < 0 || id == Integer.MAX_VALUE) continue;
            String label = activeLabel.apply(id);
            if (label != null) result.add(new VoiceSim<>(handle, id, label));
        }
        return result;
    }

    static String label(int slot, CharSequence name) {
        String prefix = slot >= 0 ? "SIM " + (slot + 1) : "SIM";
        String text = name == null ? "" : name.toString().trim();
        return text.isEmpty() ? prefix : prefix + " • " + text;
    }

    boolean matches(T account, int id) {
        return handle.equals(account) && subscription == id;
    }
}
