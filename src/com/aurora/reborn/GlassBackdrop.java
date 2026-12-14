package com.aurora.reborn;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.view.View;
import java.util.HashMap;

public class GlassBackdrop extends View {
    private boolean isDark = true;
    private final Paint basePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint[] blobPaints = new Paint[7];
    private final Paint ribbonPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint vignettePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bottomShadePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private int builtW, builtH;
    private Bitmap backdropCache;
    private final HashMap<String, Bitmap> blurCache = new HashMap<>();
    private static final float[][] BLOB_DEFS = {
            {0.10f, 0.08f, 0.62f}, {0.92f, 0.18f, 0.55f}, {0.78f, 0.72f, 0.60f},
            {0.04f, 0.84f, 0.52f}, {0.48f, 0.98f, 0.46f}, {0.55f, 0.42f, 0.72f}, {0.30f, 0.60f, 0.40f}
    };
    private static final int[] BLOB_COLORS = {
            0x2E3A5F8A, 0x243D4A7A, 0x1E2A6B72, 0x183A4A6B, 0x142E5C46, 0x103A5F8A, 0x0E2A6B72
    };
    public GlassBackdrop(Context c) {
        super(c);
        setWillNotDraw(false);
        for (int i = 0; i < 7; i++) blobPaints[i] = new Paint(Paint.ANTI_ALIAS_FLAG);
    }
    public void setDark(boolean dark) {
        if (this.isDark != dark) {
            this.isDark = dark;
            invalidate();
        }
    }
    public boolean isDark() {
        return isDark;
    }
    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        build(w, h);
        blurCache.clear();
    }
    private void build(int w, int h) {
        if (w <= 0 || h <= 0) return;
        builtW = w; builtH = h;
        float max = Math.max(w, h);
        basePaint.setShader(new LinearGradient(0, 0, w * 0.38f, h, 
                new int[]{0xFF0B0B0D, 0xFF101014, 0xFF0D0D10, 0xFF08080A}, 
                new float[]{0f, 0.38f, 0.70f, 1f}, Shader.TileMode.CLAMP));
        for (int i = 0; i < 7; i++) {
            blobPaints[i].setShader(new RadialGradient(BLOB_DEFS[i][0] * w, BLOB_DEFS[i][1] * h, max * BLOB_DEFS[i][2], 
                    new int[]{BLOB_COLORS[i], Blur.alpha(BLOB_COLORS[i], 60), 0x00000000}, 
                    new float[]{0f, 0.52f, 1f}, Shader.TileMode.CLAMP));
        }
        ribbonPaint.setShader(new LinearGradient(0, 0, w, h, new int[]{0x00000000, 0x0A35D0E0, 0x00000000}, new float[]{0.16f, 0.52f, 0.88f}, Shader.TileMode.CLAMP));
        vignettePaint.setShader(new RadialGradient(w * 0.5f, h * 0.42f, max * 0.82f, new int[]{0x00000000, 0x1C000000, 0x5A000000, 0x9E000000}, new float[]{0f, 0.52f, 0.80f, 1f}, Shader.TileMode.CLAMP));
        bottomShadePaint.setShader(new LinearGradient(0, h * 0.72f, 0, h, new int[]{0x00000000, 0x32000000, 0x66000000}, new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP));
    }
    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        int w = getWidth(), h = getHeight();
        if (w <= 0 || h <= 0) return;
        if (w != builtW || h != builtH) build(w, h);
        canvas.drawRect(0, 0, w, h, basePaint);
        for (int i = 0; i < 7; i++) canvas.drawCircle(BLOB_DEFS[i][0] * w, BLOB_DEFS[i][1] * h, Math.max(w, h) * BLOB_DEFS[i][2], blobPaints[i]);
        canvas.save();
        canvas.rotate(-17f, w * 0.5f, h * 0.28f);
        canvas.drawRect(-w * 0.4f, h * 0.02f, w * 1.4f, h * 0.34f, ribbonPaint);
        canvas.restore();
        canvas.drawRect(0, 0, w, h, vignettePaint);
        canvas.drawRect(0, h * 0.72f, w, h, bottomShadePaint);
    }
    public Bitmap getBackdropBitmap() {
        if (backdropCache != null && !backdropCache.isRecycled() && backdropCache.getWidth() == builtW && backdropCache.getHeight() == builtH) return backdropCache;
        backdropCache = Bitmap.createBitmap(builtW, builtH, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(backdropCache);
        draw(c);
        return backdropCache;
    }
    public void drawGlass(Canvas canvas, RectF rect, float radius, boolean dark) {
        if (rect == null || builtW <= 0 || builtH <= 0) return;
        int radiusPx = (int) radius;
        String key = rect.left + "_" + rect.top + "_" + rect.right + "_" + rect.bottom + "_" + radiusPx + "_" + dark;
        Bitmap blurred = blurCache.get(key);
        if (blurred == null) {
            int rw = Math.max(1, (int)(rect.width()));
            int rh = Math.max(1, (int)(rect.height()));
            int radiusDp = Blur.dp(getContext(), 24);
            blurred = Blur.snapshotBlurRegion(this, (int)rect.left, (int)rect.top, rw, rh, 0.6f, radiusDp, null);
            if (blurred != null) blurCache.put(key, blurred);
        }
        if (blurred == null) return;
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setShader(new BitmapShader(blurred, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
        canvas.save();
        Path path = new Path();
        path.addRoundRect(rect, radius, radius, Path.Direction.CW);
        canvas.clipPath(path);
        canvas.drawRoundRect(rect, radius, radius, p);
        Paint tint = new Paint(Paint.ANTI_ALIAS_FLAG);
        tint.setColor(dark ? 0x44000000 : 0x44FFFFFF);
        canvas.drawRoundRect(rect, radius, radius, tint);
        Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeWidth(1f);
        stroke.setColor(dark ? 0x33FFFFFF : 0x33000000);
        canvas.drawRoundRect(rect, radius, radius, stroke);
        canvas.restore();
    }
}
