package com.adgod.app;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.RuntimeShader;
import android.graphics.Shader;
import android.os.Build;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.OvershootInterpolator;
import android.widget.FrameLayout;

/**
 * adgod 悬浮液态玻璃底栏：真透明采样模糊 + 金色透镜高光。
 * 真透明：删旧不透明 fallback 渐变，采样失败只画 0x1AFFFFFF；
 * 快照降采样 2 倍（旧 8 倍=马赛克）radius18，scrim 封顶 0x14；
 * 选中=圆形玻璃透镜（模糊图 1.07 倍放大重绘=折射 + 高光环 + 镜面光，
 * 220ms 弹性滑动）；API33+ AGSL SDF 边缘高光，失败降级绝不崩；
 * onDraw 零分配，刷新 16ms 节流合并。RenderEffect 不作用整栏（会糊文字）。
 */
public class GlassBar extends FrameLayout {

    private static final String AGSL =
            "uniform float2 iSize;\n"
            + "uniform float iRadius;\n"
            + "uniform float2 iLens;\n"
            + "uniform float iLensR;\n"
            + "half4 main(float2 p) {\n"
            + "  float2 c = iSize * 0.5;\n"
            + "  float2 q = abs(p - c) - (c - iRadius);\n"
            + "  float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - iRadius;\n"
            + "  float edge = smoothstep(2.5, 0.0, abs(d));\n"
            + "  float top = smoothstep(iSize.y * 0.55, 0.0, p.y);\n"
            + "  float ring = smoothstep(2.0, 0.0, abs(length(p - iLens) - iLensR));\n"
            + "  float a = edge * (0.10 + 0.22 * top) + ring * 0.30;\n"
            + "  return half4(a, a, a, a);\n"
            + "}\n";

    private Bitmap blur;
    private View source;
    private final Paint bitmapPaint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
    private final Paint scrimPaint = new Paint();
    private final Paint fadePaint = new Paint();
    private final Paint hairPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint lensFill = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint lensRing = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint lensSpec = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint agslPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path clip = new Path();
    private final Path lensClip = new Path();
    private final RectF rect = new RectF();
    private final RectF lensRect = new RectF();
    private final RectF borderRect = new RectF();
    private final Rect srcRect = new Rect();
    private final int[] selfLoc = new int[2];
    private final int[] srcLoc = new int[2];
    private float[] radii = new float[8];
    private boolean borderTop, borderBottom;
    private boolean solidMode;
    private final Paint solidPaint = new Paint();
    private RuntimeShader agslShader;
    private boolean agslTried;
    private int tabCount;
    private float lensPos = -1f;
    // LiquidDock 式交互：按住透镜鼓起跟手拖动，停留 95ms 或松手切换
    public interface OnTabSelectListener { void onTabSelect(int idx); }
    private OnTabSelectListener tabListener;
    private float lensScale = 1f;
    private ValueAnimator scaleAnim;
    private boolean dragging;
    private int hoverIdx = -1;
    private final Runnable dwellRunnable = new Runnable() {
        @Override public void run() {
            if (dragging && hoverIdx >= 0 && tabListener != null) {
                performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
                tabListener.onTabSelect(hoverIdx);
            }
        }
    };

    public void setOnTabSelectListener(OnTabSelectListener l) { tabListener = l; }

    private void animateLensScale(float target) {
        if (scaleAnim != null) scaleAnim.cancel();
        scaleAnim = ValueAnimator.ofFloat(lensScale, target);
        scaleAnim.setDuration(180);
        scaleAnim.setInterpolator(new OvershootInterpolator(1.8f));
        scaleAnim.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override public void onAnimationUpdate(ValueAnimator a) {
                lensScale = (Float) a.getAnimatedValue(); invalidate();
            }
        });
        scaleAnim.start();
    }

    @Override public boolean onInterceptTouchEvent(MotionEvent e) {
        return tabCount > 0 && tabListener != null
                && e.getActionMasked() == MotionEvent.ACTION_DOWN;
    }

    @Override public boolean onTouchEvent(MotionEvent e) {
        if (tabCount <= 0 || tabListener == null) return super.onTouchEvent(e);
        float cell = getWidth() / (float) tabCount;
        if (cell <= 0f) return true;
        int idx = Math.max(0, Math.min(tabCount - 1, (int) (e.getX() / cell)));
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                dragging = true;
                hoverIdx = idx;
                if (lensAnim != null) { lensAnim.cancel(); lensAnim = null; }
                lensPos = Math.max(0f, Math.min(tabCount - 1f, e.getX() / cell - 0.5f));
                animateLensScale(1.16f);
                performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
                invalidate();
                return true;
            case MotionEvent.ACTION_MOVE:
                lensPos = Math.max(0f, Math.min(tabCount - 1f, e.getX() / cell - 0.5f));
                if (idx != hoverIdx) {
                    hoverIdx = idx;
                    removeCallbacks(dwellRunnable);
                    postDelayed(dwellRunnable, 95);
                }
                invalidate();
                return true;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                dragging = false;
                removeCallbacks(dwellRunnable);
                animateLensScale(1f);
                if (e.getActionMasked() == MotionEvent.ACTION_UP) {
                    performHapticFeedback(HapticFeedbackConstants.CLOCK_TICK);
                    tabListener.onTabSelect(idx);
                    setSelectedIndex(idx, true);
                } else {
                    setSelectedIndex(Math.round(lensPos), true);
                }
                hoverIdx = -1;
                return true;
            default:
                return true;
        }
    }
    private ValueAnimator lensAnim;
    private long lastRefreshMs;
    private final Runnable refreshRunnable = new Runnable() {
        @Override public void run() { refresh(); }
    };

    public GlassBar(Context c) {
        super(c);
        ColorMatrix cm = new ColorMatrix();
        cm.setSaturation(1.45f);
        bitmapPaint.setColorFilter(new ColorMatrixColorFilter(cm));
        setWillNotDraw(false);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        scrimPaint.setColor(0x14FFFFFF);
        hairPaint.setColor(0x66FFFFFF);
        hairPaint.setStrokeWidth(1f);
        hairPaint.setStyle(Paint.Style.STROKE);
        lensFill.setColor(0x2EFFFFFF);
        lensRing.setColor(0x8CFFFFFF);
        solidPaint.setColor(0xFF12141C);
        lensRing.setStrokeWidth(1f);
        lensRing.setStyle(Paint.Style.STROKE);
    }

    public void setSource(View v) { source = v; scheduleRefresh(16); }

    /** 实色模式：关闭毛玻璃时整栏画深色实底，不再采样模糊（省电）。 */
    public void setSolidMode(boolean solid) {
        solidMode = solid;
        if (solid) removeCallbacks(refreshRunnable);
        else scheduleRefresh(16);
        invalidate();
    }

    /** scrim alpha 封顶 0x14：玻璃模式下调用方改不出实心底栏。 */
    public void setScrim(int color) {
        int a = Math.min((color >>> 24) & 0xFF, 0x14);
        scrimPaint.setColor((a << 24) | (color & 0x00FFFFFF));
        invalidate();
    }

    public void setBorder(boolean top, boolean bottom) {
        borderTop = top; borderBottom = bottom; invalidate();
    }

    public void setCorners(float tl, float tr, float br, float bl) {
        radii = new float[]{tl, tl, tr, tr, br, br, bl, bl};
        rebuildClip(); invalidate();
    }

    public void setTabCount(int count) {
        tabCount = Math.max(0, count);
        if (tabCount == 0) lensPos = -1f;
        invalidate();
    }

    public void setSelectedIndex(int idx, boolean animate) {
        if (tabCount <= 0 || idx < 0 || idx >= tabCount) return;
        if (lensAnim != null) { lensAnim.cancel(); lensAnim = null; }
        if (!animate || lensPos < 0f) { lensPos = idx; invalidate(); return; }
        lensAnim = ValueAnimator.ofFloat(lensPos, idx);
        lensAnim.setDuration(340);
        lensAnim.setInterpolator(new OvershootInterpolator(1.15f));
        lensAnim.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override public void onAnimationUpdate(ValueAnimator a) {
                lensPos = (Float) a.getAnimatedValue(); invalidate();
            }
        });
        lensAnim.start();
    }

    public void scheduleRefresh(long delayMs) {
        removeCallbacks(refreshRunnable);
        if (getWidth() > 0 && getHeight() > 0) postDelayed(refreshRunnable, delayMs);
    }

    public void refresh() {
        if (solidMode || source == null || getWidth() <= 0 || getHeight() <= 0) return;
        long now = System.currentTimeMillis();
        if (now - lastRefreshMs < 16) { scheduleRefresh(16); return; }
        lastRefreshMs = now;
        getLocationOnScreen(selfLoc);
        source.getLocationOnScreen(srcLoc);
        Bitmap b = Blur.snapshotBlurRegion(source, selfLoc[0] - srcLoc[0],
                selfLoc[1] - srcLoc[1], getWidth(), getHeight(), 0.5f, 28, blur);
        if (b == null) return;
        if (b != blur) { Bitmap old = blur; blur = b; if (old != null) old.recycle(); }
        invalidate();
    }

    @Override protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        rect.set(0, 0, w, h);
        borderRect.set(0.5f, 0.5f, Math.max(0.5f, w - 0.5f), Math.max(0.5f, h - 0.5f));
        fadePaint.setShader(new LinearGradient(0, 0, 0, Math.max(1, h),
                new int[]{0x2EFFFFFF, 0x14FFFFFF, 0x0AFFFFFF},
                new float[]{0f, 0.45f, 1f}, Shader.TileMode.CLAMP));
        hairPaint.setShader(new LinearGradient(0, 0, Math.max(1, w), 0,
                new int[]{0x99E8C874, 0x664ECDC4, 0x99A855F7, 0x99E8C874},
                new float[]{0f, 0.38f, 0.72f, 1f}, Shader.TileMode.CLAMP));
        hairPaint.setStrokeWidth(Math.max(1f, Blur.dpf(getContext(), 1.1f)));
        lensSpec.setShader(new LinearGradient(0, 0, 0, Math.max(1, h),
                new int[]{0x59FFFFFF, 0x1AFFFFFF, 0x00FFFFFF},
                new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP));
        rebuildClip();
        scheduleRefresh(32);
    }

    private void rebuildClip() {
        if (getWidth() <= 0 || getHeight() <= 0) return;
        clip.reset();
        clip.addRoundRect(rect, radii, Path.Direction.CW);
    }

    private void ensureAgsl(int w, int h, float cx, float cy, float r) {
        if (Build.VERSION.SDK_INT < 33) return;
        try {
            if (!agslTried) {
                agslTried = true;
                agslShader = new RuntimeShader(AGSL);
                agslPaint.setShader(agslShader);
            }
            if (agslShader != null) {
                agslShader.setFloatUniform("iSize", w, h);
                agslShader.setFloatUniform("iRadius", radii[0]);
                agslShader.setFloatUniform("iLens", cx, cy);
                agslShader.setFloatUniform("iLensR", r);
            }
        } catch (Throwable t) { agslShader = null; }
    }

    @Override protected void onAttachedToWindow() {
        super.onAttachedToWindow(); scheduleRefresh(48);
    }

    @Override protected void onDetachedFromWindow() {
        removeCallbacks(refreshRunnable);
        removeCallbacks(dwellRunnable);
        if (lensAnim != null) { lensAnim.cancel(); lensAnim = null; }
        if (scaleAnim != null) { scaleAnim.cancel(); scaleAnim = null; }
        if (blur != null) { blur.recycle(); blur = null; }
        super.onDetachedFromWindow();
    }

    @Override protected void onDraw(Canvas canvas) {
        int w = getWidth(), h = getHeight();
        if (w == 0 || h == 0) return;
        if (clip.isEmpty()) rebuildClip();
        canvas.save();
        canvas.clipPath(clip);
        Bitmap b = solidMode ? null : blur;
        if (solidMode) canvas.drawRect(rect, solidPaint);
        else if (b != null && !b.isRecycled()) canvas.drawBitmap(b, null, rect, bitmapPaint);
        else canvas.drawRect(rect, scrimPaint);
        if (!solidMode) canvas.drawRect(rect, fadePaint);
        float lensCx = -1000f, lensCy = h * 0.5f, lensR = 0f;
        if (tabCount > 0 && lensPos >= 0f) {
            float cell = w / (float) tabCount;
            lensCx = cell * (lensPos + 0.5f);
            lensR = Math.min(cell, h) * 0.5f - Blur.dpf(getContext(), 4f);
            if (lensR > 0f) drawLens(canvas, b, lensCx, lensCy, lensR);
        }
        if (!solidMode) {
            ensureAgsl(w, h, lensCx, lensCy, lensR);
            if (agslShader != null) canvas.drawRect(rect, agslPaint);
        }
        if (borderTop) canvas.drawLine(0, 0.5f, w, 0.5f, hairPaint);
        if (borderBottom) canvas.drawLine(0, h - 0.5f, w, h - 0.5f, hairPaint);
        canvas.restore();
        canvas.drawRoundRect(borderRect, radii[0], radii[1], hairPaint);
        super.onDraw(canvas);
    }

    private void drawLens(Canvas canvas, Bitmap b, float cx, float cy, float r) {
        float cell = tabCount > 0 ? getWidth() / (float) tabCount : r * 2f;
        float lw = Math.min(cell - Blur.dpf(getContext(), 10f), r * 2.6f) * lensScale;
        float lh = Math.min(getHeight() - Blur.dpf(getContext(), 12f), r * 2f) * lensScale;
        RectF lens = new RectF(cx - lw / 2f, cy - lh / 2f, cx + lw / 2f, cy + lh / 2f);
        float lr = lh / 2f;
        if (b != null && !b.isRecycled()) {
            canvas.save();
            lensClip.reset();
            lensClip.addRoundRect(lens, lr, lr, Path.Direction.CW);
            canvas.clipPath(lensClip);
            float mag = 1.08f + (lensScale - 1f) * 0.45f;
            float bw = getWidth() * mag, bh = getHeight() * mag;
            float left = cx - (cx / (float) getWidth()) * bw;
            float top = cy - (cy / (float) getHeight()) * bh;
            srcRect.set(0, 0, b.getWidth(), b.getHeight());
            lensRect.set(left, top, left + bw, top + bh);
            canvas.drawBitmap(b, srcRect, lensRect, bitmapPaint);
            canvas.restore();
        }
        canvas.drawRoundRect(lens, lr, lr, lensFill);
        canvas.save();
        lensClip.reset();
        lensClip.addRoundRect(lens, lr, lr, Path.Direction.CW);
        canvas.clipPath(lensClip);
        lensRect.set(lens.left, lens.top, lens.right, lens.top + lh * 0.55f);
        canvas.drawRect(lensRect, lensSpec);
        canvas.restore();
        canvas.drawRoundRect(lens, lr, lr, lensRing);
    }
}
