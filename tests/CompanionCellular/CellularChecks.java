package com.forresttechnologies.drover.companion.cellular;

import java.util.Arrays;
import java.util.Collections;

public final class CellularChecks {
    public static void main(String[] args) {
        setupChecks();
        String owned = new String("same number");
        String waiting = new String("same number");
        require(CallOwnership.mayDisconnect(owned, Arrays.asList(waiting, owned), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(waiting), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(owned), false));
        require(!CallOwnership.mayDisconnect(null, Collections.singletonList(waiting), true));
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
