package com.aurora.reborn;

import android.content.Context;
import android.graphics.*;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewOutlineProvider;
import android.widget.LinearLayout;

/**
 * GlassCard: True frosted glass implementation.
 * Samples real background via GlassBackdrop or fallback to downsampled snapshot blur.
 */
public class GlassCard extends LinearLayout {
    private static final int SHADOW_LAYERS = 7;
    private float radius;
    private int fill = 0x1AFFFFFF;
    private int stroke = 0x2EFFFFFF;
    private float shadowRadius, shadowDy;
    private boolean shadowEnabled = true;

    private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint sheenPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint topLinePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bottomLinePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint blurPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF r = new RectF();
    private final RectF shadowRect = new RectF();

    public GlassCard(Context c) {
        this(c, 20f);
    }

    public GlassCard(Context c, float radiusDp) {
        super(c);
        setOrientation(LinearLayout.VERTICAL);
        radius = Blur.dpf(c, radiusDp);
        shadowRadius = Blur.dpf(c, 18f);
        shadowDy = Blur.dpf(c, 2f);
        setWillNotDraw(false);

        strokePaint.setStyle(Paint.Style.STROKE);
        strokePaint.setStrokeWidth(1f);
        shadowPaint.setStyle(Paint.Style.STROKE);
        sheenPaint.setStyle(Paint.Style.FILL);

        setOutlineProvider(new ViewOutlineProvider() {
            @Override
            public void getOutline(View view, Outline outline) {
                outline.setRoundRect(0, 0, view.getWidth(), view.getHeight(), radius);
            }
        });
        setClipToOutline(true);
    }

    public void setFill(int color) {
        fill = color;
        invalidate();
    }

    public void setStrokeColor(int color) {
        stroke = color;
        invalidate();
    }

    public void setShadowEnabled(boolean enabled) {
        shadowEnabled = enabled;
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        r.set(0.5f, 0.5f, w - 0.5f, h - 0.5f);
        
        float glowH = Math.min(Blur.dpf(getContext(), 13f), h * 0.35f);
        sheenPaint.setShader(new LinearGradient(0, r.top, 0, r.top + Math.max(1f, glowH),
                new int[]{0x38FFFFFF, 0x14FFFFFF, 0x00FFFFFF},
                new float[]{0f, 0.38f, 1f}, Shader.TileMode.CLAMP));

        float inset = Math.min(radius * 0.55f, w * 0.24f);
        topLinePaint.setShader(new LinearGradient(r.left + inset, 0, r.right - inset, 0,
                new int[]{0x00FFFFFF, 0x70FFFFFF, 0x00FFFFFF},
                new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP));

        bottomLinePaint.setShader(new LinearGradient(r.left + inset, 0, r.right - inset, 0,
                new int[]{0x1A000000, 0x40000000, 0x1A000000},
                new float[]{0f, 0.5f, 1f}, Shader.TileMode.CLAMP));
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int w = getWidth(), h = getHeight();
        if (w <= 0 || h <= 0) {
            super.onDraw(canvas);
            return;
        }

        drawShadow(canvas);

        GlassBackdrop backdrop = findBackdrop();
        if (backdrop != null) {
            backdrop.drawGlass(canvas, r, radius, backdrop.isDark());
        } else {
            View parent = (View) getParent();
            Bitmap bm = (parent != null) ? Blur.snapshotBlur(parent, 0.5f, (int) radius) : null;
            if (bm != null) {
                blurPaint.setShader(new BitmapShader(bm, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
                canvas.drawRoundRect(r, radius, radius, blurPaint);
            } else {
                fillPaint.setColor(0x20000000);
                canvas.drawRoundRect(r, radius, radius, fillPaint);
            }
        }

        fillPaint.setColor(fill);
        fillPaint.setStyle(Paint.Style.FILL);
        canvas.drawRoundRect(r, radius, radius, fillPaint);

        float inset = Math.min(radius * 0.55f, w * 0.24f);
        canvas.drawRect(r.left + inset, r.top, r.right - inset, r.top + 1f, topLinePaint);
        
        float glowH = Math.min(Blur.dpf(getContext(), 13f), h * 0.35f);
        if (glowH > 1f) {
            canvas.drawRect(r.left + inset, r.top, r.right - inset, r.top + glowH, sheenPaint);
        }
        
        canvas.drawRect(r.left + inset, r.bottom - 1f, r.right - inset, r.bottom, bottomLinePaint);

        strokePaint.setColor(stroke);
        canvas.drawRoundRect(r, radius, radius, strokePaint);

        super.onDraw(canvas);
    }

    private void drawShadow(Canvas canvas) {
        if (!shadowEnabled || shadowRadius <= 0f) return;
        float step = shadowRadius / SHADOW_LAYERS;
        shadowPaint.setStrokeWidth(step * 2.15f);
        for (int i = SHADOW_LAYERS; i >= 1; i--) {
            float grow = step * i;
            float t = 1f - (i - 1f) / SHADOW_LAYERS;
            int a = (int) (0x0C * t * t + 0.5f);
            if (a <= 0) continue;
            shadowPaint.setColor(a << 24);
            shadowRect.set(r.left - grow, r.top - grow + shadowDy, r.right + grow, r.bottom + grow + shadowDy);
            canvas.drawRoundRect(shadowRect, radius + grow, radius + grow, shadowPaint);
        }
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        switch (event.getAction()) {
            case MotionEvent.ACTION_DOWN:
                animateScale(0.97f, 0.85f);
                return true;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                animateScale(1.0f, 1.0f);
                return true;
        }
        return super.onTouchEvent(event);
    }

    private void animateScale(float s, float a) {
        setScaleX(s);
        setScaleY(s);
        setAlpha(a);
    }

    private GlassBackdrop findBackdrop() {
        android.view.ViewParent p = getParent();
        while (p instanceof View) {
            View v=(View)p;
            if (v instanceof GlassBackdrop) return (GlassBackdrop) v;
            p = v.getParent();
        }
        return null;
    }
}
