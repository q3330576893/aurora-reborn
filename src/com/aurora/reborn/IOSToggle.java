package com.aurora.reborn;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Shader;
import android.view.MotionEvent;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.OvershootInterpolator;

/** iOS 风格胶囊开关（自绘，无第三方依赖）。 */
public class IOSToggle extends View {

    public interface OnChanged { void onChanged(boolean checked); }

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

    private static final int ON_TOP = 0xFF3BE477;
    private static final int ON_BOTTOM = 0xFF28B84A;
    private static final int OFF_TOP = 0xFF3B4553;
    private static final int OFF_BOTTOM = 0xFF2C3440;

    public IOSToggle(Context c) {
        super(c);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        setClickable(true);
        setFocusable(true);
        thumbPaint.setColor(0xFFFFFFFF);
    }

    /** 设置状态，不触发 OnChanged 回调。 */
    public void setChecked(boolean v) { setChecked(v, false); }

    /** 设置状态；animate 为 true 时播放 180ms 过渡，同样不触发回调。 */
    public void setChecked(boolean v, boolean animate) {
        checked = v;
        float target = v ? 1f : 0f;
        if (switchAnim != null) {
            switchAnim.cancel();
            switchAnim = null;
        }
        if (!animate || Math.abs(anim - target) < 0.001f) {
            anim = target;
            invalidate();
            return;
        }
        switchAnim = ValueAnimator.ofFloat(anim, target);
        switchAnim.setDuration(180);
        switchAnim.setInterpolator(new DecelerateInterpolator(1.8f));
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

    public void setOnChanged(OnChanged l) { listener = l; }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        int defW = Blur.dp(getContext(), 51);
        int defH = Blur.dp(getContext(), 31);
        setMeasuredDimension(resolveSize(defW, widthMeasureSpec), resolveSize(defH, heightMeasureSpec));
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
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
        float enabledAlpha = isEnabled() ? 1f : 0.42f;

        // 关闭态灰轨
        trackPaint.setStyle(Paint.Style.FILL);
        trackPaint.setShader(offShader);
        trackPaint.setAlpha((int) (255 * enabledAlpha));
        canvas.drawRoundRect(trackRect, rad, rad, trackPaint);

        // 开启态渐变绿轨（按 anim 淡入，避免换 Shader）
        if (anim > 0.001f) {
            trackPaint.setShader(onShader);
            trackPaint.setAlpha((int) (255 * anim * enabledAlpha));
            canvas.drawRoundRect(trackRect, rad, rad, trackPaint);
        }
        trackPaint.setAlpha(255);

        float pad = Blur.dpf(getContext(), 2f);
        float d = h - pad * 2f;
        float cy = h / 2f;
        float cx = pad + d / 2f + anim * (w - d - pad * 2f);
        float radius = d / 2f;

        // 滑块阴影：多层低透明度圆模拟，不依赖 setShadowLayer，硬件层可用。
        shadowPaint.setStyle(Paint.Style.FILL);
        shadowPaint.setColor(0x1A000000);
        canvas.drawCircle(cx, cy + Blur.dpf(getContext(), 1.6f), radius + Blur.dpf(getContext(), 1.1f), shadowPaint);
        shadowPaint.setColor(0x33000000);
        canvas.drawCircle(cx, cy + Blur.dpf(getContext(), 0.8f), radius + Blur.dpf(getContext(), 0.35f), shadowPaint);

        thumbPaint.setAlpha((int) (255 * enabledAlpha));
        canvas.drawCircle(cx, cy, Math.max(1f, radius - Blur.dpf(getContext(), 0.2f)), thumbPaint);
        thumbPaint.setAlpha(255);
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (!isEnabled()) return false;
        int action = e.getActionMasked();
        if (action == MotionEvent.ACTION_DOWN) {
            pressed = true;
            animate().cancel();
            animate().scaleX(0.94f).scaleY(0.94f)
                    .setDuration(90).setInterpolator(new DecelerateInterpolator()).start();
            return true;
        }
        if (action == MotionEvent.ACTION_UP) {
            pressed = false;
            bounceBack();
            checked = !checked;
            setChecked(checked, true);
            if (listener != null) listener.onChanged(checked);
            performClick();
            return true;
        }
        if (action == MotionEvent.ACTION_CANCEL) {
            pressed = false;
            bounceBack();
            return true;
        }
        return super.onTouchEvent(e);
    }

    private void bounceBack() {
        animate().cancel();
        animate().scaleX(1f).scaleY(1f)
                .setDuration(170).setInterpolator(new OvershootInterpolator(1.8f)).start();
    }

    @Override
    public boolean performClick() {
        return super.performClick();
    }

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
