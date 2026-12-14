package com.adgod.app;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.view.MotionEvent;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.OvershootInterpolator;

/**
 * iOS Style Toggle Switch
 * Pure Java UI, Hardware Accelerated, No AndroidX.
 */
public class IOSToggle extends View {
    public interface OnChanged {
        void onChanged(boolean checked);
    }
    private boolean checked;
    private float anim = 0f;
    private final Paint trackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint thumbPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF trackRect = new RectF();
    private Shader onShader;
    private Shader offShader;
    private OnChanged listener;
    private ValueAnimator switchAnim;
    private boolean pressed;
    private static final int ON_TOP = 0xFFF3D98B;
    private static final int ON_BOTTOM = 0xFFC9A227;
    private static final int OFF_TOP = 0xFF3A352A;
    private static final int OFF_BOTTOM = 0xFF2A261C;

    public IOSToggle(Context c) {
        super(c);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        setClickable(true);
        setFocusable(true);
        thumbPaint.setShader(null);
        thumbPaint.setColor(0xFFFFFFFF);
        shadowPaint.setStyle(Paint.Style.FILL);
    }

    public void setChecked(boolean v) { setChecked(v, false); }

    public void setChecked(boolean v, boolean animate) {
        if (this.checked == v && !animate) return;
        this.checked = v;
        float target = v ? 1f : 0f;
        if (switchAnim != null) switchAnim.cancel();
        if (!animate) {
            anim = target;
            invalidate();
            return;
        }
        switchAnim = ValueAnimator.ofFloat(anim, target);
        switchAnim.setDuration(300);
        switchAnim.setInterpolator(new OvershootInterpolator(1.3f));
        switchAnim.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override
            public void onAnimationUpdate(ValueAnimator va) {
                anim = (Float) va.getAnimatedValue();
                invalidate();
            }
        });
        switchAnim.start();
    }

    public boolean isChecked() { return checked; }
    public void setOnChanged(OnChanged l) { this.listener = l; }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        int defW = Blur.dp(getContext(), 51);
        int defH = Blur.dp(getContext(), 31);
        setMeasuredDimension(resolveSize(defW, widthMeasureSpec), resolveSize(defH, heightMeasureSpec));
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        if (h <= 0) return;
        offShader = new LinearGradient(0, 0, 0, h, OFF_TOP, OFF_BOTTOM, Shader.TileMode.CLAMP);
        onShader = new LinearGradient(0, 0, 0, h, ON_TOP, ON_BOTTOM, Shader.TileMode.CLAMP);
        thumbPaint.setShader(new LinearGradient(0, 0, 0, h, 0xFFFFFFFF, 0xFFE9EDF3, Shader.TileMode.CLAMP));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        float w = getWidth(), h = getHeight();
        if (w <= 0f || h <= 0f) return;
        float rad = h / 2f;
        trackRect.set(0, 0, w, h);
        float enabledAlpha = isEnabled() ? 1f : 0.45f;
        trackPaint.setStyle(Paint.Style.FILL);
        trackPaint.setShader(offShader);
        trackPaint.setAlpha((int) (255 * enabledAlpha));
        canvas.drawRoundRect(trackRect, rad, rad, trackPaint);
        if (anim > 0.001f) {
            trackPaint.setShader(onShader);
            trackPaint.setAlpha((int) (255 * anim * enabledAlpha));
            canvas.drawRoundRect(trackRect, rad, rad, trackPaint);
        }
        float pad = Blur.dpf(getContext(), 2f);
        float thumbSize = h - pad * 2f;
        float cy = h / 2f;
        float cx = pad + thumbSize / 2f + anim * (w - thumbSize - pad * 2f);
        float radius = thumbSize / 2f;
        shadowPaint.setColor(0x26000000);
        canvas.drawCircle(cx, cy + Blur.dpf(getContext(), 1.5f), radius + 0.5f, shadowPaint);
        shadowPaint.setColor(0x4D000000);
        canvas.drawCircle(cx, cy + Blur.dpf(getContext(), 0.8f), radius + 0.2f, shadowPaint);
        thumbPaint.setAlpha((int) (255 * enabledAlpha));
        float stretch = pressed ? Blur.dpf(getContext(), 5f) : 0f;
        float dir = checked ? -1f : 1f;
        canvas.drawRoundRect(cx - radius + 0.5f + Math.min(0f, dir * stretch), cy - radius + 0.5f,
                cx + radius - 0.5f + Math.max(0f, dir * stretch), cy + radius - 0.5f,
                radius, radius, thumbPaint);
        thumbPaint.setAlpha(255);
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (!isEnabled()) return false;
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            pressed = true;
            invalidate();
            animate().cancel();
            animate().scaleX(0.93f).scaleY(0.93f).setDuration(100).setInterpolator(new DecelerateInterpolator()).start();
            return true;
        }
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            pressed = false;
            invalidate();
            bounceBack();
            if (action == MotionEvent.ACTION_UP) {
                performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
                checked = !checked;
                setChecked(checked, true);
                if (listener != null) listener.onChanged(checked);
                performClick();
            }
            return true;
        }
        return super.onTouchEvent(e);
    }

    private void bounceBack() {
        animate().cancel();
        animate().scaleX(1f).scaleY(1f).setDuration(180).setInterpolator(new OvershootInterpolator(1.6f)).start();
    }

    @Override
    public boolean performClick() { return super.performClick(); }

    @Override
    protected void onDetachedFromWindow() {
        if (switchAnim != null) {
            switchAnim.cancel();
            switchAnim = null;
        }
        animate().cancel();
        super.onDetachedFromWindow();
    }
}
