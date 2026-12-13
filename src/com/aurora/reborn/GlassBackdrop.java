package com.aurora.reborn;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.view.View;

/**
 * 极光渐变背景层，铺满窗口。
 *
 * 多层 radial 色斑 + 斜向极光带 + 暗角 + 确定性噪点。
 * 所有 Paint / Shader 在 onSizeChanged 里构建并缓存，onDraw 零 new；
 * 噪点用固定种子的 LCG 生成一次，不用 Random，也没有每帧随机。
 */
public class GlassBackdrop extends View {

    private static final int BLOB_COUNT = 7;
    private static final int GRAIN_COUNT = 220;

    private final Paint basePaint = new Paint();
    private final Paint[] blobPaints = new Paint[BLOB_COUNT];
    private final Paint ribbonPaint = new Paint();
    private final Paint vignettePaint = new Paint();
    private final Paint bottomShadePaint = new Paint();
    private final Paint grainPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final float[] grainPoints = new float[GRAIN_COUNT * 2];

    private int builtW;
    private int builtH;
    private float grainRadius = 1f;

    /** cx / cy / radius(相对 max(w,h)) / color。 */
    private static final float[][] BLOB_DEFS = {
            {0.10f, 0.08f, 0.62f},
            {0.92f, 0.18f, 0.55f},
            {0.78f, 0.72f, 0.60f},
            {0.04f, 0.84f, 0.52f},
            {0.48f, 0.98f, 0.46f},
            {0.55f, 0.42f, 0.72f},
            {0.30f, 0.60f, 0.40f}
    };

    private static final int[] BLOB_COLORS = {
            0x2E3A5F8A, 0x243D4A7A, 0x1E2A6B72, 0x183A4A6B,
            0x142E5C46, 0x103A5F8A, 0x0E2A6B72
    };

    public GlassBackdrop(Context c) {
        super(c);
        setWillNotDraw(false);
        for (int i = 0; i < BLOB_COUNT; i++) blobPaints[i] = new Paint();
        grainPaint.setStrokeCap(Paint.Cap.ROUND);
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        build(w, h);
    }

    private void build(int w, int h) {
        if (w <= 0 || h <= 0) return;
        builtW = w;
        builtH = h;
        float max = Math.max(w, h);

        basePaint.setShader(new LinearGradient(0, 0, w * 0.38f, h,
                new int[]{0xFF0B0B0D, 0xFF101014, 0xFF0D0D10, 0xFF08080A},
                new float[]{0f, 0.38f, 0.70f, 1f}, Shader.TileMode.CLAMP));

        for (int i = 0; i < BLOB_COUNT; i++) {
            float[] d = BLOB_DEFS[i];
            int color = BLOB_COLORS[i];
            int mid = Blur.alpha(color, (int) (((color >>> 24) & 0xFF) * 0.42f));
            blobPaints[i].setShader(new RadialGradient(d[0] * w, d[1] * h, max * d[2],
                    new int[]{color, mid, color & 0x00FFFFFF},
                    new float[]{0f, 0.52f, 1f}, Shader.TileMode.CLAMP));
        }

        // 斜向极光带：一段很淡的青蓝光带，让极光有方向感。
        ribbonPaint.setShader(new LinearGradient(0, 0, w, h,
                new int[]{0x00000000, 0x0A35D0E0, 0x00000000},
                new float[]{0.16f, 0.52f, 0.88f}, Shader.TileMode.CLAMP));

        vignettePaint.setShader(new RadialGradient(w * 0.5f, h * 0.42f, max * 0.82f,
                new int[]{0x00000000, 0x1C000000, 0x5A000000, 0x9E000000},
                new float[]{0f, 0.52f, 0.80f, 1f}, Shader.TileMode.CLAMP));

        bottomShadePaint.setShader(new LinearGradient(0, h * 0.72f, 0, h,
                new int[]{0x00000000, 0x32000000, 0x66000000},
                new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP));

        // 确定性伪随机噪点：固定种子，只在尺寸变化时重算。
        long state = 0x5DEECE66DL;
        for (int i = 0; i < GRAIN_COUNT; i++) {
            state = state * 6364136223846793005L + 1442695040888963407L;
            float fx = ((state >>> 17) & 0xFFFF) / 65535f;
            state = state * 6364136223846793005L + 1442695040888963407L;
            float fy = ((state >>> 17) & 0xFFFF) / 65535f;
            grainPoints[i * 2] = fx * w;
            grainPoints[i * 2 + 1] = fy * h;
        }
        grainRadius = Math.max(0.7f, Blur.dpf(getContext(), 0.45f));
        grainPaint.setStrokeWidth(grainRadius);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        int w = getWidth(), h = getHeight();
        if (w <= 0 || h <= 0) return;
        if (w != builtW || h != builtH) build(w, h);

        canvas.drawRect(0, 0, w, h, basePaint);
        for (int i = 0; i < BLOB_COUNT; i++) {
            float[] d = BLOB_DEFS[i];
            canvas.drawCircle(d[0] * w, d[1] * h, Math.max(w, h) * d[2], blobPaints[i]);
        }

        canvas.save();
        canvas.rotate(-17f, w * 0.5f, h * 0.28f);
        canvas.drawRect(-w * 0.4f, h * 0.02f, w * 1.4f, h * 0.34f, ribbonPaint);
        canvas.restore();

        canvas.drawRect(0, 0, w, h, vignettePaint);
        canvas.drawRect(0, h * 0.72f, w, h, bottomShadePaint);

        grainPaint.setColor(0x0AFFFFFF);
        canvas.drawPoints(grainPoints, grainPaint);
    }
}
