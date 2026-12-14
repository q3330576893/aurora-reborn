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
 * High-performance Gradient Ring with Spinning Animation.
 */
public class Ring extends View {
    private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint arcPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint glowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint textPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF ringRect = new RectF();
    private float sweep = 0f;
    private float startAngle = -90f;
    private boolean spinning = false;
    private ValueAnimator spinAnimator;
    private float progress = 0f;
    private float max = 100f;
    private float strokeWidth;
    private String centerText = "";
    private int textColor = 0xFFFFFFFF;

    public Ring(Context c) {
        super(c);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        strokeWidth = Blur.dpf(c, 7);
        trackPaint.setStyle(Paint.Style.STROKE);
        trackPaint.setStrokeWidth(strokeWidth);
        trackPaint.setColor(0x26FFFFFF);
        trackPaint.setStrokeCap(Paint.Cap.ROUND);
        arcPaint.setStyle(Paint.Style.STROKE);
        arcPaint.setStrokeWidth(strokeWidth);
        arcPaint.setStrokeCap(Paint.Cap.ROUND);
        glowPaint.setStyle(Paint.Style.STROKE);
        glowPaint.setStrokeWidth(strokeWidth + Blur.dpf(c, 3f));
        glowPaint.setStrokeCap(Paint.Cap.ROUND);
        textPaint.setTextAlign(Paint.Align.CENTER);
        textPaint.setAntiAlias(true);
        textPaint.setColor(textColor);
    }

    public void setProgress(float p) {
        this.progress = (max <= 0) ? 0 : Math.max(0, Math.min(max, p));
        if (!spinning) invalidate();
    }

    public float getProgress() {
        return progress;
    }

    public void setMax(float m) {
        this.max = m > 0 ? m : 100f;
        if (progress > max) progress = max;
        if (!spinning) invalidate();
    }

    public float getMax() {
        return max;
    }

    public void setSpinning(boolean s) {
        if (spinning == s) return;
        spinning = s;
        if (s) {
            if (isAttachedToWindow()) startSpin();
            invalidate();
        } else {
            stopSpin();
            startAngle = -90f;
            sweep = 0f;
            invalidate();
        }
    }

    public boolean isSpinning() {
        return spinning;
    }

    public void setText(String text) {
        this.centerText = text == null ? "" : text;
        invalidate();
    }

    public void setTextColor(int color) {
        this.textColor = color;
        textPaint.setColor(color);
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        float cx = w / 2f;
        float cy = h / 2f;
        float radius = Math.min(w, h) / 2f - strokeWidth / 2f - Blur.dpf(getContext(), 4f);
        if (radius < 1f) radius = Math.min(w, h) / 2f;
        ringRect.set(cx - radius, cy - radius, cx + radius, cy + radius);
        SweepGradient gradient = new SweepGradient(cx, cy, 
            new int[]{0xFF5B8CFF, 0xFF9B6BFF, 0xFF35D0E0, 0xFF5B8CFF}, 
            new float[]{0f, 0.33f, 0.66f, 1f});
        arcPaint.setShader(gradient);
        glowPaint.setShader(gradient);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (ringRect.isEmpty()) return;
        canvas.drawArc(ringRect, 0, 360, false, trackPaint);
        float drawStart;
        float drawSweep;
        if (spinning) {
            drawStart = startAngle;
            drawSweep = sweep;
        } else {
            if (max <= 0 || progress <= 0) {
                if (!centerText.isEmpty()) drawCenterText(canvas);
                return;
            }
            drawStart = -90f;
            drawSweep = 360f * Math.min(1f, progress / max);
        }
        glowPaint.setAlpha(spinning ? 50 : 40);
        canvas.drawArc(ringRect, drawStart, drawSweep, false, glowPaint);
        arcPaint.setAlpha(255);
        canvas.drawArc(ringRect, drawStart, drawSweep, false, arcPaint);
        if (!centerText.isEmpty()) {
            drawCenterText(canvas);
        }
    }

    private void drawCenterText(Canvas canvas) {
        float cx = ringRect.centerX();
        float cy = ringRect.centerY();
        Paint.FontMetrics fm = textPaint.getFontMetrics();
        float baseline = cy + (fm.descent + fm.ascent) / 2f;
        canvas.drawText(centerText, cx, baseline, textPaint);
    }

    private void startSpin() {
        stopSpin();
        spinAnimator = ValueAnimator.ofFloat(0f, 360f);
        spinAnimator.setDuration(1200);
        spinAnimator.setRepeatCount(ValueAnimator.INFINITE);
        spinAnimator.setInterpolator(new LinearInterpolator());
        spinAnimator.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override
            public void onAnimationUpdate(ValueAnimator animator) {
                float v = (Float) animator.getAnimatedValue();
                startAngle = -90f + v;
                sweep = 100f + 60f * (float) Math.sin(Math.toRadians(v));
                invalidate();
            }
        });
        spinAnimator.start();
    }

    private void stopSpin() {
        if (spinAnimator != null) {
            spinAnimator.cancel();
            spinAnimator = null;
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
