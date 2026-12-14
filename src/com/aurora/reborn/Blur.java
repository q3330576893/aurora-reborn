package com.aurora.reborn;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.View;

public final class Blur {
    private Blur() {}
    private static final int MAX_BLUR_SIDE = 1280;
    private static final int MAX_BLUR_PIXELS = 1280 * 920;

    public static int dp(Context c, float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics());
    }
    public static float dpf(Context c, float v) {
        return TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics());
    }
    public static Bitmap capture(View src, float scale, int radius) {
        return snapshotBlur(src, scale, radius);
    }
    public static Bitmap blur(Bitmap src, int radius) {
        return boxBlur(src, radius);
    }
    public static Bitmap snapshotBlur(View src, float scale, int radius) {
        return snapshotBlurInto(src, scale, radius, null);
    }
    public static Bitmap snapshotBlurInto(View src, float scale, int radius, Bitmap reuse) {
        if (src == null) return null;
        return snapshotBlurRegion(src, 0, 0, src.getWidth(), src.getHeight(), scale, radius, reuse);
    }
    public static Bitmap snapshotBlurRegion(View src, int offX, int offY, int regionW, int regionH, 
                                            float scale, int radius, Bitmap reuse) {
        if (src == null) return null;
        int w = Math.max(1, regionW);
        int h = Math.max(1, regionH);
        if (src.getWidth() <= 0 || src.getHeight() <= 0) return null;
        float s = scale > 0f ? scale : 1f;
        if (s < 0.5f) s = 0.5f; 
        int sw = Math.max(1, Math.round(w * s));
        int sh = Math.max(1, Math.round(h * s));
        float k = 1f;
        float maxSide = Math.max(sw, sh);
        if (maxSide > MAX_BLUR_SIDE) k = MAX_BLUR_SIDE / maxSide;
        double pixels = (double) sw * k * sh * k;
        if (pixels > MAX_BLUR_PIXELS) k *= (float) Math.sqrt(MAX_BLUR_PIXELS / pixels);
        int finalW = Math.max(1, Math.round(sw * k));
        int finalH = Math.max(1, Math.round(sh * k));
        Bitmap target;
        boolean fresh = false;
        if (reuse != null && !reuse.isRecycled() && reuse.getWidth() == finalW && reuse.getHeight() == finalH 
            && reuse.getConfig() == Bitmap.Config.ARGB_8888) {
            target = reuse;
        } else {
            try {
                target = Bitmap.createBitmap(finalW, finalH, Bitmap.Config.ARGB_8888);
                fresh = true;
            } catch (Throwable t) {
                return null;
            }
        }
        try {
            Canvas c = new Canvas(target);
            c.scale(finalW / (float) w, finalH / (float) h);
            c.translate(-offX, -offY);
            src.draw(c);
            Bitmap blurred = boxBlur(target, radius);
            ColorMatrix cm = new ColorMatrix();
            cm.setSaturation(1.2f);
            Paint p = new Paint(Paint.FILTER_BITMAP_FLAG);
            p.setColorFilter(new ColorMatrixColorFilter(cm));
            Bitmap saturated = Bitmap.createBitmap(blurred.getWidth(), blurred.getHeight(), Bitmap.Config.ARGB_8888);
            Canvas satCanvas = new Canvas(saturated);
            satCanvas.drawBitmap(blurred, 0, 0, p);
            if (fresh && blurred != target) blurred.recycle();
            return saturated;
        } catch (Throwable t) {
            if (fresh) target.recycle();
            return null;
        }
    }
    public static Bitmap boxBlur(Bitmap src, int radius) {
        if (src == null || src.isRecycled()) return src;
        int w = src.getWidth(), h = src.getHeight();
        if (w <= 0 || h <= 0) return src;
        int r = Math.max(1, radius);
        int n = w * h;
        int[] a = new int[n];
        int[] b = new int[n];
        src.getPixels(a, 0, w, 0, 0, w, h);
        for (int i = 0; i < n; i++) a[i] = premultiply(a[i]);
        int max = Math.max(w, h);
        long[] sa = new long[max + 1], sr = new long[max + 1], sg = new long[max + 1], sb = new long[max + 1];
        for (int i = 0; i < 3; i++) {
            blurPass(a, b, w, h, r, true, sa, sr, sg, sb);
            blurPass(b, a, w, h, r, false, sa, sr, sg, sb);
        }
        for (int i = 0; i < n; i++) a[i] = unpremultiply(a[i]);
        Bitmap res = src.copy(src.getConfig(), true);
        res.setPixels(a, 0, w, 0, 0, w, h);
        return res;
    }
    private static int premultiply(int p) {
        int a = p >>> 24;
        if (a == 0) return 0;
        if (a == 255) return p;
        return (a << 24) | (((p >>> 16) & 0xFF) * a / 255 << 16) | (((p >>> 8) & 0xFF) * a / 255 << 8) | ((p & 0xFF) * a / 255);
    }
    private static int unpremultiply(int p) {
        int a = p >>> 24;
        if (a == 0 || a == 255) return p;
        return (a << 24) | (Math.min(255, ((p >>> 16) & 0xFF) * 255 / a) << 16) | (Math.min(255, ((p >>> 8) & 0xFF) * 255 / a) << 8) | (Math.min(255, (p & 0xFF) * 255 / a));
    }
    private static void blurPass(int[] src, int[] dst, int w, int h, int r, boolean horizontal, long[] sa, long[] sr, long[] sg, long[] sb) {
        int len = horizontal ? w : h;
        int lines = horizontal ? h : w;
        int step = horizontal ? 1 : w;
        for (int ln = 0; ln < lines; ln++) {
            int base = horizontal ? ln * w : ln;
            sa[0] = sr[0] = sg[0] = sb[0] = 0;
            for (int i = 0; i < len; i++) {
                int p = src[base + i * step];
                sa[i + 1] = sa[i] + ((p >>> 24) & 0xFF);
                sr[i + 1] = sr[i] + ((p >>> 16) & 0xFF);
                sg[i + 1] = sg[i] + ((p >>> 8) & 0xFF);
                sb[i + 1] = sb[i] + (p & 0xFF);
            }
            for (int i = 0; i < len; i++) {
                int l = Math.max(0, i - r);
                int rr = Math.min(len - 1, i + r);
                int cnt = rr - l + 1;
                dst[base + i * step] = ((int)((sa[rr + 1] - sa[l]) / cnt) << 24) | ((int)((sr[rr + 1] - sr[l]) / cnt) << 16) | ((int)((sg[rr + 1] - sg[l]) / cnt) << 8) | (int)((sb[rr + 1] - sb[l]) / cnt);
            }
        }
    }
    public static GradientDrawable glass(int fill, int stroke, float radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setCornerRadius(radiusPx);
        d.setColor(fill);
        if (stroke != 0) d.setStroke(1, stroke);
        return d;
    }
    public static GradientDrawable grad(int top, int bottom, float radiusPx) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM, new int[]{top, bottom});
        d.setShape(GradientDrawable.RECTANGLE);
        d.setCornerRadius(radiusPx);
        return d;
    }
    public static void drawAurora(Canvas c, int w, int h) {
        if (c == null || w <= 0 || h <= 0) return;
        Paint bg = new Paint();
        bg.setShader(new LinearGradient(0, 0, w * 0.4f, h, new int[]{0xFF070A12, 0xFF0C1424, 0xFF0A101C, 0xFF060910}, new float[]{0f, 0.42f, 0.72f, 1f}, Shader.TileMode.CLAMP));
        c.drawRect(0, 0, w, h, bg);
    }
    public static void tone(Canvas c, RectF r, float radius, int top, int bottom, int stroke) {
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setShader(new LinearGradient(r.left, r.top, r.left, r.bottom, new int[]{top, bottom}, new float[]{0f, 1f}, Shader.TileMode.CLAMP));
        c.drawRoundRect(r, radius, radius, p);
        if (stroke != 0) {
            Paint s = new Paint(Paint.ANTI_ALIAS_FLAG);
            s.setStyle(Paint.Style.STROKE);
            s.setStrokeWidth(1f);
            s.setColor(stroke);
            c.drawRoundRect(r, radius, radius, s);
        }
    }
    public static int alpha(int color, int a) {
        return (color & 0x00FFFFFF) | ((a & 0xFF) << 24);
    }
    public static int mix(int a, int b, float t) {
        return Color.argb(255, (int)(Color.red(a) + (Color.red(b) - Color.red(a)) * t), (int)(Color.green(a) + (Color.green(b) - Color.green(a)) * t), (int)(Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t));
    }
}
