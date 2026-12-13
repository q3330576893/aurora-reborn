package com.aurora.reborn;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.SweepGradient;
import android.view.View;
import android.view.animation.LinearInterpolator;

/**
 * 环形进度：支持静态进度与执行中转圈扫描。
 * 旋转动画只在 spinning 时运行，静止时没有任何 invalidate 循环。
 */
public class Ring extends View {

    private final Paint track = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint arc = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint glow = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF r = new RectF();

    private float sweep = 0f;
    private float start = -90f;
    private boolean spinning = false;
    private ValueAnimator spin;

    private float progress = 0f;
    private float max = 100f;
    private float strokeWidth;

    public Ring(Context c) {
        super(c);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        strokeWidth = Blur.dpf(c, 7);
        track.setStyle(Paint.Style.STROKE);
        track.setStrokeWidth(strokeWidth);
        track.setColor(0x1FFFFFFF);
        track.setStrokeCap(Paint.Cap.ROUND);
        arc.setStyle(Paint.Style.STROKE);
        arc.setStrokeWidth(strokeWidth);
        arc.setStrokeCap(Paint.Cap.ROUND);
        glow.setStyle(Paint.Style.STROKE);
        glow.setStrokeWidth(strokeWidth + Blur.dpf(c, 3f));
        glow.setStrokeCap(Paint.Cap.ROUND);
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        float cx = w / 2f, cy = h / 2f;
        float radius = Math.min(w, h) / 2f - strokeWidth / 2f - Blur.dpf(getContext(), 2f);
        if (radius < 1f) radius = Math.min(w, h) / 2f;
        r.set(cx - radius, cy - radius, cx + radius, cy + radius);
        SweepGradient g = new SweepGradient(cx, cy,
                new int[]{0xFF5B8CFF, 0xFF9B6BFF, 0xFF35D0E0, 0xFF5B8CFF},
                new float[]{0f, 0.34f, 0.68f, 1f});
        arc.setShader(g);
        glow.setShader(g);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (r.isEmpty()) return;
        canvas.drawArc(r, 0, 360, false, track);

        float drawStart;
        float drawSweep;
        if (spinning) {
            drawStart = start;
            drawSweep = sweep;
        } else {
            if (max <= 0f || progress <= 0f) return;
            drawStart = -90f;
            drawSweep = 360f * Math.min(1f, progress / max);
        }

        glow.setAlpha(spinning ? 46 : 34);
        canvas.drawArc(r, drawStart, drawSweep, false, glow);
        arc.setAlpha(255);
        canvas.drawArc(r, drawStart, drawSweep, false, arc);
    }

    /** 设置进度（0..max）。不会触发回调，也不会启动动画。 */
    public void setProgress(float p) {
        if (max <= 0f) {
            progress = 0f;
        } else {
            progress = Math.max(0f, Math.min(max, p));
        }
        if (!spinning) invalidate();
    }

    public float getProgress() { return progress; }

    /** 设置最大值（默认 100）。非法值按 100 处理。 */
    public void setMax(float m) {
        max = m > 0f ? m : 100f;
        if (progress > max) progress = max;
        if (!spinning) invalidate();
    }

    public float getMax() { return max; }

    /** 执行中转圈扫描；关闭后回到静态进度显示。 */
    public void setSpinning(boolean s) {
        if (spinning == s) return;
        spinning = s;
        if (s) {
            if (isAttachedToWindow()) startSpin();
            invalidate();
        } else {
            stopSpin();
            start = -90f;
            sweep = 0f;
            invalidate();
        }
    }

    public boolean isSpinning() { return spinning; }

    private void startSpin() {
        stopSpin();
        spin = ValueAnimator.ofFloat(0f, 360f);
        spin.setDuration(1100);
        spin.setRepeatCount(ValueAnimator.INFINITE);
        spin.setInterpolator(new LinearInterpolator());
        spin.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override
            public void onAnimationUpdate(ValueAnimator a) {
                float v = (Float) a.getAnimatedValue();
                start = -90f + v;
                sweep = 110f + 60f * (float) Math.sin(Math.toRadians(v));
                invalidate();
            }
        });
        spin.start();
    }

    private void stopSpin() {
        if (spin != null) {
            spin.cancel();
            spin = null;
        }
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        if (spinning) startSpin();
    }

    @Override
    protected void onDetachedFromWindow() {
        stopSpin();
        super.onDetachedFromWindow();
    }

    @Override
    protected void onVisibilityChanged(View changedView, int visibility) {
        super.onVisibilityChanged(changedView, visibility);
        if (visibility == VISIBLE) {
            if (spinning && isAttachedToWindow()) startSpin();
        } else {
            stopSpin();
        }
    }
}
