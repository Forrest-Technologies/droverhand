package com.forresttechnologies.drover.companion.cellular;

import java.util.Arrays;
import java.util.Collections;

public final class CellularChecks {
    public static void main(String[] args) {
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

    private static void require(boolean condition) {
        if (!condition) throw new AssertionError();
    }
}
