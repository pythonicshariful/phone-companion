package com.shariful.phonecompanion;

import android.app.Activity;
import android.content.Intent;
import android.media.projection.MediaProjectionManager;
import android.os.Build;
import android.os.Bundle;

/** Transparent activity whose only job is the MediaProjection consent dialog.
 *  Opened by the user (button or tap-to-consent notification), never silently. */
public class ConsentActivity extends Activity {
    private static final int REQ = 4242;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        try {
            MediaProjectionManager mpm = (MediaProjectionManager)
                    getSystemService(MEDIA_PROJECTION_SERVICE);
            startActivityForResult(mpm.createScreenCaptureIntent(), REQ);
        } catch (Exception e) {
            Prefs.log(this, "consent dialog failed: " + e.getMessage());
            finish();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ) {
            if (resultCode == RESULT_OK && data != null) {
                Intent svc = new Intent(this, CompanionService.class);
                svc.setAction(CompanionService.ACTION_SCREEN_ON);
                svc.putExtra("resultCode", resultCode);
                svc.putExtra("data", data);
                try {
                    if (Build.VERSION.SDK_INT >= 26) startForegroundService(svc);
                    else startService(svc);
                } catch (Exception e) {
                    Prefs.log(this, "start capture service failed: " + e.getMessage());
                }
            } else {
                Prefs.log(this, "screen capture consent denied");
            }
        }
        finish();
    }
}
