package com.forresttechnologies.drover.companion.cellular;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

public final class CellularStop extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent) {
        CellularCalls.stop();
    }
}
