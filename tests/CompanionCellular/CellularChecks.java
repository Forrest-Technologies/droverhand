package com.forresttechnologies.drover.companion.cellular;

import java.util.Arrays;
import java.util.Collections;

public final class CellularChecks {
    public static void main(String[] args) {
        setupChecks();
        voiceSimChecks();
        String owned = new String("same number");
        String waiting = new String("same number");
        require(CallOwnership.mayDisconnect(owned, Arrays.asList(waiting, owned), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(waiting), true));
        require(!CallOwnership.mayDisconnect(owned, Collections.singletonList(owned), false));
        require(!CallOwnership.mayDisconnect(null, Collections.singletonList(waiting), true));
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
