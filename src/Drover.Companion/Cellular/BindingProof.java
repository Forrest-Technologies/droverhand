package com.forresttechnologies.drover.companion.cellular;

/** Process-local evidence of Telecom binding. All calls are serialized on the main looper. */
final class BindingProof<T> {
    private long until;
    private T observed;

    void arm(long now) {
        observed = null;
        until = now + 120_000;
    }

    boolean armed(long now) {
        return observed == null && now < until;
    }

    boolean observe(T account, long now) {
        if (!armed(now) || account == null) return false;
        observed = account;
        until = now + 600_000;
        return true;
    }

    boolean valid(long now) {
        return observed != null && now < until;
    }

    boolean matches(T account, long now) {
        return valid(now) && observed.equals(account);
    }

    void clear() {
        observed = null;
        until = 0;
    }
}
