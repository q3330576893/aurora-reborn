package com.aurora.reborn;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.RectF;
import android.graphics.Shader;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.View;

/**
 * 玻璃拟态基础工具：高斯近似模糊、圆角/渐变 Drawable、dp 换算。
 * 不依赖 RenderScript / RenderEffect，minSdk24 全兼容。
 */
public final class Blur {

    private Blur() {}

    /** 模糊前允许的最大边长（px），超过则继续降采样，避免大图 OOM。 */
    private static final int MAX_BLUR_SIDE = 1280;
    /** 模糊前允许的最大像素数（约 4.7MB ARGB_8888）。 */
    private static final int MAX_BLUR_PIXELS = 1280 * 920;

    public static int dp(Context c, float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics());
    }

    public static float dpf(Context c, float v) {
        return TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics());
    }

    /** 抓取 View 当前显示内容 → 缩小 → 三次盒滤（近似高斯）→ 返回。 */
    public static Bitmap snapshotBlur(View src, float scale, int radius) {
        return snapshotBlurInto(src, scale, radius, null);
    }

    /**
     * 与 {@link #snapshotBlur(View, float, int)} 相同，但优先复用传入的 Bitmap 缓冲。
     * 尺寸一致时不会产生新的 Bitmap 分配；尺寸变化时会新建并返回新对象（调用方负责回收旧对象）。
     */
    public static Bitmap snapshotBlurInto(View src, float scale, int radius, Bitmap reuse) {
        return snapshotBlurRegion(src, 0, 0, src == null ? 0 : src.getWidth(),
                src == null ? 0 : src.getHeight(), scale, radius, reuse);
    }

    /** 只抓取 src 中与玻璃条重叠的区域并模糊，避免整页压缩成条纹。 */
    public static Bitmap snapshotBlurRegion(View src, int offX, int offY, int regionW, int regionH,
                                            float scale, int radius, Bitmap reuse) {
        if (src == null) return null;
        int w = Math.max(1, regionW), h = Math.max(1, regionH);
        if (src.getWidth() <= 0 || src.getHeight() <= 0) return null;

        float s = scale > 0f ? scale : 1f;
        float dw = w / s;
        float dh = h / s;

        // downscale 上限：先限制最长边，再限制总像素，双保险。
        float k = 1f;
        float maxSide = Math.max(dw, dh);
        if (maxSide > MAX_BLUR_SIDE) k = MAX_BLUR_SIDE / maxSide;
        double pixels = (double) dw * k * dh * k;
        if (pixels > MAX_BLUR_PIXELS) {
            k *= (float) Math.sqrt(MAX_BLUR_PIXELS / pixels);
        }
        int sw = Math.max(1, Math.round(dw * k));
        int sh = Math.max(1, Math.round(dh * k));

        Bitmap target;
        boolean fresh = false;
        if (reuse != null && !reuse.isRecycled()
                && reuse.getWidth() == sw && reuse.getHeight() == sh
                && reuse.getConfig() == Bitmap.Config.ARGB_8888) {
            target = reuse;
        } else {
            try {
                target = Bitmap.createBitmap(sw, sh, Bitmap.Config.ARGB_8888);
                fresh = true;
            } catch (Throwable t) {
                return null;
            }
        }

        try {
            target.eraseColor(Color.TRANSPARENT);
            Canvas c = new Canvas(target);
            c.scale(sw / (float) w, sh / (float) h);
            c.translate(-offX, -offY);
            src.draw(c);
            return boxBlur(target, Math.max(1, radius));
        } catch (Throwable t) {
            if (fresh) target.recycle();
            return null;
        }
    }

    /** 三次盒式模糊近似高斯。输入会被消耗（可能返回同一对象）。 */
    public static Bitmap boxBlur(Bitmap src, int radius) {
        if (src == null || src.isRecycled()) return src;
        int w = src.getWidth(), h = src.getHeight();
        if (w <= 0 || h <= 0) return src;
        int r = Math.max(1, radius);
        int n = w * h;
        int[] a = new int[n];
        int[] b = new int[n];
        src.getPixels(a, 0, w, 0, 0, w, h);

        // 预乘 alpha：透明像素的 RGB 不参与颜色平均，边缘不会发黑。
        for (int i = 0; i < n; i++) a[i] = premultiply(a[i]);

        int max = Math.max(w, h);
        long[] sa = new long[max + 1];
        long[] sr = new long[max + 1];
        long[] sg = new long[max + 1];
        long[] sb = new long[max + 1];

        for (int i = 0; i < 3; i++) {
            blurPass(a, b, w, h, r, true, sa, sr, sg, sb);
            blurPass(b, a, w, h, r, false, sa, sr, sg, sb);
        }

        for (int i = 0; i < n; i++) a[i] = unpremultiply(a[i]);
        src.setPixels(a, 0, w, 0, 0, w, h);
        return src;
    }

    private static int premultiply(int p) {
        int a = p >>> 24;
        if (a == 0) return 0;
        if (a == 255) return p;
        int r = ((p >>> 16) & 0xFF) * a / 255;
        int g = ((p >>> 8) & 0xFF) * a / 255;
        int b = (p & 0xFF) * a / 255;
        return (a << 24) | (r << 16) | (g << 8) | b;
    }

    private static int unpremultiply(int p) {
        int a = p >>> 24;
        if (a == 0 || a == 255) return p;
        int r = Math.min(255, ((p >>> 16) & 0xFF) * 255 / a);
        int g = Math.min(255, ((p >>> 8) & 0xFF) * 255 / a);
        int b = Math.min(255, (p & 0xFF) * 255 / a);
        return (a << 24) | (r << 16) | (g << 8) | b;
    }

    private static void blurPass(int[] src, int[] dst, int w, int h, int r, boolean horizontal,
                                 long[] sa, long[] sr, long[] sg, long[] sb) {
        int len = horizontal ? w : h;
        int lines = horizontal ? h : w;
        int step = horizontal ? 1 : w;
        for (int ln = 0; ln < lines; ln++) {
            int base = horizontal ? ln * w : ln;
            sa[0] = 0;
            sr[0] = 0;
            sg[0] = 0;
            sb[0] = 0;
            for (int i = 0; i < len; i++) {
                int p = src[base + i * step];
                sa[i + 1] = sa[i] + ((p >>> 24) & 0xFF);
                sr[i + 1] = sr[i] + ((p >>> 16) & 0xFF);
                sg[i + 1] = sg[i] + ((p >>> 8) & 0xFF);
                sb[i + 1] = sb[i] + (p & 0xFF);
            }
            for (int i = 0; i < len; i++) {
                int l = i - r;
                if (l < 0) l = 0;
                int rr = i + r;
                if (rr >= len) rr = len - 1;
                int cnt = rr - l + 1;
                int half = cnt / 2;
                int a = (int) ((sa[rr + 1] - sa[l] + half) / cnt);
                int red = (int) ((sr[rr + 1] - sr[l] + half) / cnt);
                int g = (int) ((sg[rr + 1] - sg[l] + half) / cnt);
                int b = (int) ((sb[rr + 1] - sb[l] + half) / cnt);
                dst[base + i * step] = (a << 24) | (red << 16) | (g << 8) | b;
            }
        }
    }

    /** 半透明圆角卡片底：fill + 1px 描边。 */
    public static GradientDrawable glass(int fill, int stroke, float radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setCornerRadius(radiusPx);
        d.setColor(fill);
        if (stroke != 0) d.setStroke(1, stroke);
        return d;
    }

    /** 竖向线性渐变圆角底（按钮/高亮卡）。 */
    public static GradientDrawable grad(int top, int bottom, float radiusPx) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{top, bottom});
        d.setShape(GradientDrawable.RECTANGLE);
        d.setCornerRadius(radiusPx);
        return d;
    }

    // ------------------------------------------------------------------ 极光背景

    private static int auroraW;
    private static int auroraH;
    private static final Paint AURORA_BG = new Paint();
    private static final Paint AURORA_VIG = new Paint();
    private static final Paint[] AURORA_BLOBS = new Paint[5];

    private static final int[] AURORA_COLORS = {
            0x663B82F6, 0x558B5CF6, 0x4406B6D4, 0x33EC4899, 0x205B8CFF
    };
    private static final float[][] AURORA_POS = {
            {0.12f, 0.10f, 0.55f},
            {0.92f, 0.22f, 0.48f},
            {0.78f, 0.78f, 0.52f},
            {0.06f, 0.86f, 0.45f},
            {0.50f, 0.45f, 0.80f}
    };

    static {
        for (int i = 0; i < AURORA_BLOBS.length; i++) AURORA_BLOBS[i] = new Paint();
    }

    private static void ensureAurora(int w, int h) {
        if (w == auroraW && h == auroraH && AURORA_BG.getShader() != null) return;
        auroraW = w;
        auroraH = h;
        AURORA_BG.setShader(new LinearGradient(0, 0, w * 0.4f, h,
                new int[]{0xFF070A12, 0xFF0C1424, 0xFF0A101C, 0xFF060910},
                new float[]{0f, 0.42f, 0.72f, 1f}, Shader.TileMode.CLAMP));
        float max = Math.max(w, h);
        for (int i = 0; i < AURORA_BLOBS.length; i++) {
            float[] pos = AURORA_POS[i];
            int color = AURORA_COLORS[i];
            AURORA_BLOBS[i].setShader(new RadialGradient(pos[0] * w, pos[1] * h, max * pos[2],
                    new int[]{color, color & 0x00FFFFFF}, new float[]{0f, 1f}, Shader.TileMode.CLAMP));
        }
        AURORA_VIG.setShader(new RadialGradient(w * 0.5f, h * 0.45f, max * 0.85f,
                new int[]{0x00000000, 0x33000000, 0x99000000},
                new float[]{0f, 0.62f, 1f}, Shader.TileMode.CLAMP));
    }

    /** 极光色斑：背景装饰（静态缓存 Paint，可安全在 onDraw 中反复调用）。 */
    public static void drawAurora(Canvas c, int w, int h) {
        if (c == null || w <= 0 || h <= 0) return;
        ensureAurora(w, h);
        c.drawRect(0, 0, w, h, AURORA_BG);
        for (int i = 0; i < AURORA_BLOBS.length; i++) {
            float[] pos = AURORA_POS[i];
            c.drawCircle(pos[0] * w, pos[1] * h, Math.max(w, h) * pos[2], AURORA_BLOBS[i]);
        }
        c.drawRect(0, 0, w, h, AURORA_VIG);
    }

    public static void tone(Canvas c, RectF r, float radius, int top, int bottom, int stroke) {
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setShader(new LinearGradient(r.left, r.top, r.left, r.bottom, top, bottom, Shader.TileMode.CLAMP));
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
        int ar = Color.red(a), ag = Color.green(a), ab = Color.blue(a);
        int br = Color.red(b), bg = Color.green(b), bb = Color.blue(b);
        return Color.argb(255,
                (int) (ar + (br - ar) * t),
                (int) (ag + (bg - ag) * t),
                (int) (ab + (bb - ab) * t));
    }
}
