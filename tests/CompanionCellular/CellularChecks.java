package com.forresttechnologies.drover.companion.cellular;

import java.util.Arrays;
import java.util.Collections;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

public final class CellularChecks {
    public static void main(String[] args) {
        redirectChecks();
        accountSelectionChecks();
        uplinkChecks();
        shellChecks();
        setupChecks();
        voiceSimChecks();
        String owned = new String("same number");
        require(!CallOwnership.mayDisconnect(owned, Collections.emptyList(), true));
        require(CallOwnership.completed(true, true, true, false, false));
        require(CallOwnership.completed(true, true, false, true, true));
        require(!CallOwnership.completed(true, true, false, true, false));
        require(!CallOwnership.completed(true, true, false, false, true));
        require(!CallOwnership.completed(true, false, false, true, true));
        require(!CallOwnership.completed(false, true, true, false, false));
        require(!CallOwnership.completed(true, false, true, false, false));
        require(!CallOwnership.completed(true, true, false, false, false));
        String waiting = new String("same number");
        require(CallOwnership.mayDisconnect(owned, Arrays.asList(waiting, owned), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(waiting), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(owned), false));
        require(!CallOwnership.mayDisconnect(null, Collections.singletonList(waiting), true));
    }

    private static void accountSelectionChecks() {
        String one = accountToken("secret one", "component", "account");
        String same = accountToken("secret one", "component", "account");
        require(AccountSelection.matches(one, same));
        require(!AccountSelection.matches(one, accountToken("secret two", "component", "account")));
        require(!AccountSelection.matches(one, accountToken("secret one", "component two", "account")));
        require(!AccountSelection.matches(one, accountToken("secret one", "component", "account two")));
        require(!accountToken("secret one", "ab", "c").equals(accountToken("secret one", "a", "bc")));
        require(one.length() == 43 && one.matches("[A-Za-z0-9_-]+"));
        require(!one.contains("component") && !one.contains("account"));
        require(!AccountSelection.matches(one, null));
    }

    private static String accountToken(String key, String component, String id) {
        try {
            Mac signer = Mac.getInstance("HmacSHA256");
            signer.init(new SecretKeySpec(key.getBytes(java.nio.charset.StandardCharsets.UTF_8), "HmacSHA256"));
            return AccountSelection.fingerprint(signer, component, id);
        } catch (java.security.GeneralSecurityException failure) {
            throw new AssertionError(failure);
        }
    }

    private static void redirectChecks() {
        CallRedirect redirect = new CallRedirect();
        Mode existing = new Mode(0);
        existing.call = false;
        require(!redirect.acquire(existing));
        redirect.release(existing);
        require(existing.requests == 0 && existing.withdrawals == 0);

        Mode delayed = new Mode(3);
        require(redirect.acquire(delayed) && delayed.waits == 3);
        require(!redirect.acquire(delayed) && delayed.requests == 1);
        redirect.release(delayed);
        redirect.release(delayed);
        require(delayed.withdrawals == 1);

        Mode ignored = new Mode(100);
        require(!redirect.acquire(ignored));
        require(ignored.waits == 30 && ignored.withdrawals == 1);
        Mode hangup = new Mode(100);
        hangup.loseCall = true;
        require(!redirect.acquire(hangup) && hangup.waits == 1 && hangup.withdrawals == 1);
        Mode denied = new Mode(-1);
        reject(() -> redirect.acquire(denied));
        require(denied.withdrawals == 1);
        require(Uplink.failure(Uplink.REDIRECT_REFUSED) != null);
        require(Uplink.failure(Uplink.ASSISTANT_READY) == null);
    }

    private static final class Mode implements CallRedirect.Platform {
        final int readyAfter;
        int requests;
        int waits;
        int withdrawals;
        boolean call = true;
        boolean loseCall;

        Mode(int readyAfter) { this.readyAfter = readyAfter; }
        public boolean inCall() { return call; }
        public boolean redirected() { return waits >= readyAfter; }
        public void request() {
            requests++;
            if (readyAfter < 0) throw new SecurityException();
        }
        public void withdraw() { withdrawals++; }
        public void waitForMode() {
            waits++;
            if (loseCall) call = false;
        }
    }

    private static void uplinkChecks() {
        require(Uplink.matches(12, 1, 12, true));
        require(!Uplink.matches(12, 1, 12, false));
        require(!Uplink.matches(12, 1, 13, true));
        require(!Uplink.matches(12, 2, 12, true));
        require(!Uplink.matches(12, 0, 12, true));
        require(!Uplink.matches(0, 1, 0, true));
        require(Uplink.failure(Uplink.READY) == null);
        require(Uplink.failure(Uplink.NO_PORT) != null && Uplink.failure(Uplink.WRONG_ROUTE) != null);
        require(Uplink.failure(0) != null && Uplink.failure(99) != null);

        Route immediate = new Route(0);
        require(Uplink.prime(immediate) && immediate.writes == 0);
        Route delayed = new Route(4);
        require(Uplink.prime(delayed) && delayed.writes == 4);
        Route local = new Route(Integer.MAX_VALUE);
        require(!Uplink.prime(local) && local.writes == 30);
        int startupMillis = 12_000 + 2 * local.writes * 10;
        require(Uplink.CAPTURE_BYTES >= startupMillis * 24 * 2);
        require(Uplink.CAPTURE_BYTES <= 13 * 24_000 * 2);
        require(Uplink.CAPTURE_BYTES % 960 == 0);
        Route failed = new Route(-1);
        require(!Uplink.prime(failed) && failed.writes == 1);
    }

    private static final class Route implements Uplink.Probe {
        final int readyAfter;
        int writes;

        Route(int readyAfter) { this.readyAfter = readyAfter; }
        public boolean routed() { return writes == readyAfter; }
        public boolean writeSilence() { writes++; return readyAfter >= 0; }
        public void waitForRoute() { }
    }

    private static void shellChecks() {
        String shell = ShellIdentity.PACKAGE;
        require(!ShellIdentity.needsOwnSource(2000, 2000, 2000, shell, 2000, shell, false));
        for (String loader : Arrays.asList(ShellIdentity.COMPANION, "android", null)) {
            require(ShellIdentity.needsOwnSource(2000, 2000, 2000, shell, 2000, loader, false));
        }
        reject(() -> ShellIdentity.needsOwnSource(2000, 0, 2000, shell, 2000, shell, false));
        reject(() -> ShellIdentity.needsOwnSource(2000, 2000, 12345, shell, 2000, shell, false));
        reject(() -> ShellIdentity.needsOwnSource(2000, 2000, 2000, "other", 2000, shell, false));
        reject(() -> ShellIdentity.needsOwnSource(2000, 2000, 2000, shell, 12345, shell, false));
        reject(() -> ShellIdentity.needsOwnSource(2000, 2000, 2000, shell, 2000, "other", false));
        reject(() -> ShellIdentity.needsOwnSource(2000, 2000, 2000, shell, 2000, shell, true));

        CallbackSetup.Trace trace = new CallbackSetup.Trace();
        CallbackSetup.verifySupport(CallbackSetup.SUPPORTED, null);
        CallbackSetup.verifySupport(CallbackSetup.SUPPORTED_OWN_SOURCE, trace);
        require(trace.report(37).contains("SHELL_SOURCE_SELECTED"));
        for (int status : new int[] {0, CallbackSetup.CONTEXT_FAILED, CallbackSetup.IDENTITY_FAILED,
                CallbackSetup.MANAGER_FAILED, CallbackSetup.REDIRECT_FAILED, CallbackSetup.MODE_DENIED, 99}) {
            try {
                CallbackSetup.verifySupport(status, trace);
                throw new AssertionError();
            } catch (UnsupportedOperationException expected) { }
        }
        String report = trace.report(37);
        for (String failure : Arrays.asList("SHELL_CONTEXT_FAILED", "SHELL_IDENTITY_FAILED",
                "AUDIO_MANAGER_FAILED", "CALL_REDIRECT_FAILED", "CALL_MODE_DENIED", "INVALID_SERVICE_REPLY")) {
            require(report.contains(failure));
        }
    }

    private static void reject(Runnable check) {
        try {
            check.run();
            throw new AssertionError();
        } catch (SecurityException expected) { }
    }

    private static void voiceSimChecks() {
        java.util.List<VoiceSim<String>> sims = VoiceSim.available(
            Arrays.asList("voip", "default", "inactive", "personal", "work"),
            handle -> {
                switch (handle) {
                    case "voip": return -1;
                    case "default": return Integer.MAX_VALUE;
                    case "inactive": return 6;
                    case "personal": return 12;
                    default: return 18;
                }
            },
            id -> {
                require(id == 6 || id == 12 || id == 18);
                if (id == 6) return null;
                return VoiceSim.label(id == 12 ? 0 : 1, "Carrier");
            });
        require(sims.size() == 2);
        require(sims.get(0).label.equals("SIM 1 • Carrier"));
        require(sims.get(1).label.equals("SIM 2 • Carrier"));
        require(sims.get(0).matches("personal", 12));
        require(!sims.get(0).matches("personal", 18));
        require(!sims.get(0).matches("work", 12));
        require(VoiceSim.label(0, null).equals("SIM 1"));
        require(VoiceSim.label(1, "  ").equals("SIM 2"));
        require(VoiceSim.available(Collections.singletonList("voice"), ignored -> 7,
            ignored -> VoiceSim.label(0, null)).size() == 1);
        require(VoiceSim.available(Collections.singletonList("no sim"), ignored -> -1,
            ignored -> "unused").isEmpty());
    }

    private static void setupChecks() {
        CallbackSetup previous = new CallbackSetup();
        require(previous.stage() == CallbackSetup.Stage.CONNECTING);
        require(previous.mayRetry(false));
        require(!previous.mayRetry(true));
        previous.cancel();
        require(!previous.mayRetry(false));
        CallbackSetup replacement = new CallbackSetup();
        java.util.Set<String> services = new java.util.HashSet<>();
        services.add(previous.serviceTag);
        services.add(replacement.serviceTag);
        services.remove(previous.serviceTag);
        require(services.contains(replacement.serviceTag));

        Phone phone = new Phone();
        require(phone.setup.check(phone) == CallbackSetup.Result.READY);
        require(phone.changes == 1 && phone.audioChecks == 1);
        require(phone.setup.stage() == CallbackSetup.Stage.TELECOM);
        require(!phone.setup.mayRetry(false));
        // A resumed setup verifies the retained permission without writing it again.
        require(new CallbackSetup().check(phone) == CallbackSetup.Result.READY);
        require(phone.changes == 1 && phone.audioChecks == 2);

        phone = new Phone();
        phone.audioSupported = false;
        require(phone.setup.check(phone) == CallbackSetup.Result.AUDIO_UNAVAILABLE && phone.changes == 0);
        require(phone.setup.stage() == CallbackSetup.Stage.AUDIO);
        require(!phone.setup.mayRetry(false));
        phone = new Phone();
        phone.refuse = true;
        require(phone.setup.check(phone) == CallbackSetup.Result.TELECOM_DENIED);
        String report = phone.setup.trace.report(35);
        require(report.contains("TELECOM_REQUEST") && report.contains("ACCESS_DENIED"));
        require(!report.contains("private details") && !report.contains(phone.setup.serviceTag));
        require(report.indexOf("AUDIO_READY") < report.indexOf("TELECOM_REQUEST"));
        phone = new Phone();
        phone.ineffective = true;
        require(phone.setup.check(phone) == CallbackSetup.Result.TELECOM_DENIED && phone.changes == 1);

        phone = new Phone();
        phone.setup.cancel();
        require(phone.setup.check(phone) == CallbackSetup.Result.CANCELLED && phone.audioChecks == 0);
        phone = new Phone();
        phone.pauseDuringCheck = true;
        require(phone.setup.check(phone) == CallbackSetup.Result.CANCELLED && phone.changes == 0);
        phone = new Phone();
        phone.pauseDuringGrant = true;
        require(phone.setup.check(phone) == CallbackSetup.Result.CANCELLED && phone.allowed);
    }

    private static final class Phone implements CallbackSetup.Platform {
        final CallbackSetup setup = new CallbackSetup();
        int changes;
        int audioChecks;
        boolean allowed;
        boolean audioSupported = true;
        boolean refuse;
        boolean ineffective;
        boolean pauseDuringCheck;
        boolean pauseDuringGrant;

        @Override public void checkAudio() {
            audioChecks++;
            if (!audioSupported) throw new UnsupportedOperationException();
            if (pauseDuringCheck) setup.cancel();
        }

        @Override public boolean hasAccess() {
            return allowed;
        }

        @Override public void allowCallbacks() {
            require(setup.stage() == CallbackSetup.Stage.TELECOM);
            if (refuse) throw new SecurityException("private details");
            changes++;
            allowed = !ineffective;
            if (pauseDuringGrant) setup.cancel();
        }
    }

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }
}
