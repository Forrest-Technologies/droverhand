package com.forresttechnologies.drover.companion.cellular;

import java.util.Arrays;
import java.util.Collections;

public final class CellularChecks {
    public static void main(String[] args) {
        setupChecks();
        BindingProof<String> binding = new BindingProof<>();
        require(!binding.observe("SIM 1", 1));
        binding.arm(100);
        require(!binding.observe(null, 101));
        require(!binding.observe("SIM 1", 120100));
        binding.arm(130000);
        require(binding.observe("SIM 1", 130001));
        require(!binding.observe("SIM 2", 130002));
        require(!binding.matches("SIM 2", 130002));
        require(binding.matches("SIM 1", 130002));
        require(!binding.matches("SIM 1", 730001));
        binding.arm(800000);
        require(binding.observe("SIM 1", 800001));
        binding.clear();
        require(!binding.matches("SIM 1", 800002));

        String owned = new String("same number");
        String waiting = new String("same number");
        require(CallOwnership.mayDisconnect(owned, Arrays.asList(waiting, owned), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(waiting), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(owned), false));
        require(!CallOwnership.mayDisconnect(null, Collections.singletonList(waiting), true));
    }

    private static void setupChecks() {
        CallbackSetup previous = new CallbackSetup();
        previous.cancel();
        CallbackSetup replacement = new CallbackSetup();
        java.util.Set<String> services = new java.util.HashSet<>();
        services.add(previous.serviceTag);
        services.add(replacement.serviceTag);
        services.remove(previous.serviceTag);
        require(services.contains(replacement.serviceTag));

        Phone phone = new Phone();
        require(phone.setup.check(phone) == CallbackSetup.Result.READY);
        require(phone.changes == 1 && phone.audioChecks == 1);
        // A resumed setup verifies the retained permission without writing it again.
        require(new CallbackSetup().check(phone) == CallbackSetup.Result.READY);
        require(phone.changes == 1 && phone.audioChecks == 2);

        phone = new Phone();
        phone.audioSupported = false;
        require(phone.setup.check(phone) == CallbackSetup.Result.AUDIO_UNAVAILABLE && phone.changes == 0);
        phone = new Phone();
        phone.refuse = true;
        require(phone.setup.check(phone) == CallbackSetup.Result.TELECOM_DENIED);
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

        @Override public boolean hasAccess() { return allowed; }

        @Override public void allowCallbacks() {
            if (refuse) throw new SecurityException();
            changes++;
            allowed = !ineffective;
            if (pauseDuringGrant) setup.cancel();
        }
    }

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }
}
