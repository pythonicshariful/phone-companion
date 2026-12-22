package com.shariful.phonecompanion;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.Handler;
import android.os.HandlerThread;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.view.WindowManager;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/** MediaProjection capture. Only ever started from an explicit consent result.
 *  Frames: scaled to max width 720, JPEG, sent ~every 2s when paired. */
public final class ScreenCapture {
    private static MediaProjection projection;
    private static VirtualDisplay virtualDisplay;
    private static ImageReader reader;
    private static HandlerThread thread;
    private static Handler handler;
    private static volatile boolean active = false;
    private static volatile long frames = 0;
    private static volatile Bitmap lastBitmap;
    private static long lastSentAt = 0;
    private static final AtomicBoolean sending = new AtomicBoolean(false);
    private static final ExecutorService net = Executors.newSingleThreadExecutor();

    private ScreenCapture() {}

    public static boolean isActive() { return active; }
    public static long frameCount() { return frames; }
    public static Bitmap lastBitmap() { return lastBitmap; }

    public static synchronized void start(final Context ctx, int resultCode, Intent data) {
        stopInternal();
        try {
            MediaProjectionManager mpm = (MediaProjectionManager)
                    ctx.getSystemService(Context.MEDIA_PROJECTION_SERVICE);
            projection = mpm.getMediaProjection(resultCode, data);
            if (projection == null) {
                Prefs.log(ctx, "screen capture: no projection (consent denied?)");
                return;
            }
            thread = new HandlerThread("screen-capture");
            thread.start();
            handler = new Handler(thread.getLooper());
            projection.registerCallback(new MediaProjection.Callback() {
                @Override public void onStop() { stopInternal(); }
            }, handler);

            DisplayMetrics dm = new DisplayMetrics();
            WindowManager wm = (WindowManager) ctx.getSystemService(Context.WINDOW_SERVICE);
            wm.getDefaultDisplay().getRealMetrics(dm);
            int w = dm.widthPixels, h = dm.heightPixels;
            int density = dm.densityDpi;
            if (w <= 0 || h <= 0) { w = 720; h = 1280; }

            reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2);
            virtualDisplay = projection.createVirtualDisplay("PhoneCompanionScreen",
                    w, h, density, DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                    reader.getSurface(), null, handler);
            final Context app = ctx.getApplicationContext();
            final int width = w, height = h;
            reader.setOnImageAvailableListener(new ImageReader.OnImageAvailableListener() {
                @Override public void onImageAvailable(ImageReader r) {
                    Image image = null;
                    try {
                        image = r.acquireLatestImage();
                        if (image == null) return;
                        long now = System.currentTimeMillis();
                        if (now - lastSentAt < 2000) return; // ~every 2s
                        lastSentAt = now;
                        Bitmap bmp = imageToBitmap(image, width, height);
                        if (bmp == null) return;
                        Bitmap scaled = scale(bmp, 720);
                        if (scaled != bmp) bmp.recycle();
                        Bitmap prev = lastBitmap;
                        lastBitmap = scaled;
                        if (prev != null && prev != scaled) prev.recycle();
                        frames++;
                        if (frames % 5 == 0) Prefs.setFrameCount(app, frames);
                        if (Prefs.paired(app)) sendFrame(app, scaled);
                    } catch (Exception ignored) {
                    } finally {
                        if (image != null) image.close();
                    }
                }
            }, handler);
            active = true;
            Prefs.log(ctx, "screen capture started (consent given)");
        } catch (Exception e) {
            Prefs.log(ctx, "screen capture failed: " + e.getMessage());
            stopInternal();
        }
    }

    private static Bitmap imageToBitmap(Image image, int w, int h) {
        Image.Plane[] planes = image.getPlanes();
        if (planes.length == 0) return null;
        ByteBuffer buffer = planes[0].getBuffer();
        int pixelStride = planes[0].getPixelStride();
        int rowStride = planes[0].getRowStride();
        int rowPadding = rowStride - pixelStride * w;
        int bitmapWidth = w + (pixelStride == 0 ? 0 : rowPadding / pixelStride);
        Bitmap bmp = Bitmap.createBitmap(bitmapWidth, h, Bitmap.Config.ARGB_8888);
        bmp.copyPixelsFromBuffer(buffer);
        if (bitmapWidth != w) {
            Bitmap cropped = Bitmap.createBitmap(bmp, 0, 0, w, h);
            bmp.recycle();
            return cropped;
        }
        return bmp;
    }

    private static Bitmap scale(Bitmap bmp, int maxWidth) {
        if (bmp.getWidth() <= maxWidth) return bmp;
        float ratio = (float) maxWidth / bmp.getWidth();
        int nh = Math.max(1, Math.round(bmp.getHeight() * ratio));
        return Bitmap.createScaledBitmap(bmp, maxWidth, nh, true);
    }

    public static String jpegBase64(Bitmap bmp) {
        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        bmp.compress(Bitmap.CompressFormat.JPEG, 60, baos);
        return Base64.encodeToString(baos.toByteArray(), Base64.NO_WRAP);
    }

    private static void sendFrame(final Context app, final Bitmap bmp) {
        if (!sending.compareAndSet(false, true)) return; // skip if previous still sending
        // copy pixels so recycle of lastBitmap can't corrupt the send
        final Bitmap copy;
        try {
            copy = bmp.copy(Bitmap.Config.ARGB_8888, false);
        } catch (Exception e) {
            sending.set(false);
            return;
        }
        net.execute(new Runnable() {
            @Override public void run() {
                try {
                    JSONObject args = Api.authArgs(app);
                    args.put("imageBase64", jpegBase64(copy));
                    args.put("mimeType", "image/jpeg");
                    Api.call(app, "reportscreenframe", args);
                } catch (Exception e) {
                    Prefs.log(app, "screen frame send failed: " + e.getMessage());
                } finally {
                    if (copy != null) copy.recycle();
                    sending.set(false);
                }
            }
        });
    }

    /** Send current frame once (screenshot command). Returns false if no active session. */
    public static boolean sendScreenshotNow(final Context ctx) {
        Bitmap bmp = lastBitmap;
        if (!active || bmp == null) return false;
        if (!Prefs.paired(ctx)) return false;
        final Bitmap copy = bmp.copy(Bitmap.Config.ARGB_8888, false);
        net.execute(new Runnable() {
            @Override public void run() {
                try {
                    JSONObject args = Api.authArgs(ctx);
                    args.put("imageBase64", jpegBase64(copy));
                    args.put("mimeType", "image/jpeg");
                    Api.call(ctx, "reportscreenframe", args);
                } catch (Exception e) {
                    Prefs.log(ctx, "screenshot send failed: " + e.getMessage());
                } finally {
                    if (copy != null) copy.recycle();
                }
            }
        });
        return true;
    }

    public static synchronized void stop() {
        stopInternal();
    }

    private static synchronized void stopInternal() {
        active = false;
        try { if (virtualDisplay != null) virtualDisplay.release(); } catch (Exception ignored) {}
        virtualDisplay = null;
        try { if (reader != null) reader.close(); } catch (Exception ignored) {}
        reader = null;
        try { if (projection != null) projection.stop(); } catch (Exception ignored) {}
        projection = null;
        try { if (thread != null) thread.quitSafely(); } catch (Exception ignored) {}
        thread = null;
        handler = null;
    }
}
