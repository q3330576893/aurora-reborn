package com.aurora.reborn;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.*;
import android.graphics.drawable.Drawable;
import android.os.Build;
import android.util.AttributeSet;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.AccelerateDecelerateInterpolator;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.ImageView;
import java.util.ArrayList;
import java.util.List;

public class GlassBar extends FrameLayout {
    private Bitmap blurBitmap;
    private final Paint bitmapPaint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
    private final Paint scrimPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint borderPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint highlightPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint fallbackPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint indicatorPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Path clipPath = new Path();
    private final RectF rect = new RectF();
    private final RectF indicatorRect = new RectF();
    private final float[] radii = new float[8];
    private View source;
    private int scrimColor = 0x4DFFFFFF;
    private boolean isDark = false;
    private boolean borderTop = true;
    private boolean borderBottom = true;
    private LinearLayout itemsContainer;
    private final List<GlassItemView> items = new ArrayList<>();
    private int selectedIndex = 0;
    private float indicatorAnimValue = 0f;
    private final Runnable refreshRunnable = new Runnable() {
        @Override public void run() { refresh(); }
    };

    public GlassBar(Context context) {
        super(context);
        itemsContainer = new LinearLayout(context);
        itemsContainer.setOrientation(android.widget.LinearLayout.HORIZONTAL);
        itemsContainer.setGravity(Gravity.CENTER);
        itemsContainer.setLayoutParams(new android.view.ViewGroup.LayoutParams(android.view.ViewGroup.LayoutParams.WRAP_CONTENT, android.view.ViewGroup.LayoutParams.WRAP_CONTENT));
        addView(itemsContainer);
        initPaints();
        setWillNotDraw(false);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            setLayerType(View.LAYER_TYPE_HARDWARE, null);
        }
    }

    private void initPaints() {
        ColorMatrix cm = new ColorMatrix();
        cm.setSaturation(1.2f);
        bitmapPaint.setColorFilter(new ColorMatrixColorFilter(cm));
        scrimPaint.setStyle(Paint.Style.FILL);
        scrimPaint.setColor(scrimColor);
        borderPaint.setStyle(Paint.Style.STROKE);
        borderPaint.setStrokeWidth(1f);
        borderPaint.setColor(0x66FFFFFF);
        shadowPaint.setStyle(Paint.Style.FILL);
        shadowPaint.setColor(0x26000000);
        indicatorPaint.setStyle(Paint.Style.FILL);
        indicatorPaint.setAntiAlias(true);
        fallbackPaint.setStyle(Paint.Style.FILL);
    }

    public void setSource(View v) { this.source = v; }
    public void setScrim(int color) { this.scrimColor = color; this.scrimPaint.setColor(color); invalidate(); }
    public void setBorder(boolean top, boolean bottom) { this.borderTop = top; this.borderBottom = bottom; invalidate(); }
    public void setCorners(float tl, float tr, float br, float bl) {
        radii[0] = tl; radii[1] = tl; radii[2] = tr; radii[3] = tr;
        radii[4] = br; radii[5] = br; radii[6] = bl; radii[7] = bl;
        invalidate();
    }
    public void setDark(boolean dark) {
        this.isDark = dark;
        scrimPaint.setColor(dark ? 0x661C1C1E : 0x4DFFFFFF);
        for (GlassItemView item : items) item.setDark(dark);
        invalidate();
    }
    public void addItem(Drawable icon, String text, int id) {
        GlassItemView item = new GlassItemView(getContext(), icon, text, id);
        items.add(item);
        itemsContainer.addView(item);
        if (items.size() == 1) setSelected(id);
    }
    public void setSelected(int id) {
        int prev = selectedIndex;
        for (int i = 0; i < items.size(); i++) {
            if (items.get(i).id == id) { selectedIndex = i; break; }
        }
        ValueAnimator anim = ValueAnimator.ofFloat(prev, selectedIndex);
        anim.setDuration(300);
        anim.setInterpolator(new AccelerateDecelerateInterpolator());
        anim.addUpdateListener(new ValueAnimator.AnimatorUpdateListener() {
            @Override public void onAnimationUpdate(ValueAnimator va) {
                indicatorAnimValue = (float) va.getAnimatedValue();
                invalidate();
            }
        });
        anim.start();
        for (int i = 0; i < items.size(); i++) items.get(i).setSelected(i == selectedIndex);
    }
    public void refresh() {
        if (source == null || getWidth() <= 0 || getHeight() <= 0) return;
        int[] self = new int[2], src = new int[2];
        getLocationOnScreen(self);
        source.getLocationOnScreen(src);
        Bitmap b = Blur.snapshotBlurRegion(source, self[0] - src[0], self[1] - src[1], getWidth(), getHeight(), 0.5f, 24, blurBitmap);
        if (b != null) {
            if (blurBitmap != null && blurBitmap != b) blurBitmap.recycle();
            blurBitmap = b;
            invalidate();
        }
    }
    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        rect.set(0, 0, w, h);
        float highH = Math.min(Blur.dpf(getContext(), 12f), h * 0.3f);
        highlightPaint.setShader(new LinearGradient(0, 0, 0, highH, new int[]{0x4DFFFFFF, 0x1AFFFFFF, 0x00FFFFFF}, new float[]{0f, 0.4f, 1f}, Shader.TileMode.CLAMP));
        fallbackPaint.setShader(new LinearGradient(0, 0, w, h, new int[]{0xCC2C2C2E, 0xCC1C1C1E}, new float[]{0f, 1f}, Shader.TileMode.CLAMP));
        scheduleRefresh();
    }
    private void updateIndicatorRect() {
        if (items.isEmpty()) return;
        View first = itemsContainer.getChildAt(0);
        if (first == null) return;
        float itemW = first.getWidth(), itemH = first.getHeight();
        float startX = (getWidth() - itemsContainer.getWidth()) / 2f;
        float centerY = getHeight() / 2f;
        float currentX = startX + (indicatorAnimValue * itemW);
        float padding = Blur.dpf(getContext(), 4f);
        indicatorRect.set(currentX + padding, centerY - (itemH / 2) + padding, currentX + itemW - padding, centerY + (itemH / 2) - padding);
    }
    private void scheduleRefresh() {
        removeCallbacks(refreshRunnable);
        postDelayed(refreshRunnable, 64);
    }
    @Override protected void onAttachedToWindow() { super.onAttachedToWindow(); scheduleRefresh(); }
    @Override protected void onDetachedFromWindow() {
        removeCallbacks(refreshRunnable);
        if (blurBitmap != null) { blurBitmap.recycle(); blurBitmap = null; }
        super.onDetachedFromWindow();
    }
    @Override
    protected void onDraw(Canvas canvas) {
        int w = getWidth(), h = getHeight();
        if (w <= 0 || h <= 0) return;
        clipPath.reset();
        clipPath.addRoundRect(rect, radii, Path.Direction.CW);
        canvas.drawPath(clipPath, shadowPaint);
        canvas.save();
        canvas.clipPath(clipPath);
        canvas.drawRect(rect, fallbackPaint);
        if (blurBitmap != null && !blurBitmap.isRecycled()) canvas.drawBitmap(blurBitmap, null, rect, bitmapPaint);
        canvas.drawRect(rect, scrimPaint);
        canvas.drawRect(0, 0, w, Blur.dpf(getContext(), 12f), highlightPaint);
        canvas.restore();
        if (borderTop || borderBottom) canvas.drawPath(clipPath, borderPaint);
        updateIndicatorRect();
        indicatorPaint.setColor(isDark ? 0x33FFFFFF : 0x33000000);
        canvas.drawRoundRect(indicatorRect, Blur.dpf(getContext(), 8f), Blur.dpf(getContext(), 8f), indicatorPaint);
        super.onDraw(canvas);
    }
    private static class GlassItemView extends LinearLayout {
        final int id;
        private final TextView text;
        GlassItemView(Context c, Drawable icon, String label, int id) {
            super(c);
            this.id = id;
            setOrientation(android.widget.LinearLayout.VERTICAL);
            setGravity(Gravity.CENTER);
            android.widget.LinearLayout.LayoutParams lp = new android.widget.LinearLayout.LayoutParams(android.widget.LinearLayout.LayoutParams.WRAP_CONTENT, android.widget.LinearLayout.LayoutParams.WRAP_CONTENT);
            int m = (int)Blur.dpf(c, 8f);
            lp.setMargins(m, m, m, m);
            setLayoutParams(lp);
            setMinimumWidth((int)Blur.dpf(c, 48f));
            setMinimumHeight((int)Blur.dpf(c, 48f));
            ImageView img = new ImageView(c);
            img.setImageDrawable(icon);
            int p = (int)Blur.dpf(c, 4f);
            img.setPadding(p, p, p, p);
            addView(img);
            text = new TextView(c);
            text.setText(label);
            text.setTextSize(Blur.dpf(c, 11f));
            text.setGravity(Gravity.CENTER);
            addView(text);
            setClickable(true);
            setFocusable(true);
        }
        @Override public void setSelected(boolean s) {
            float a = s ? 1f : 0.5f;
            text.setAlpha(a);
            if (getChildAt(0) != null) getChildAt(0).setAlpha(a);
        }
        void setDark(boolean d) { text.setTextColor(d ? 0xFFFFFFFF : 0xFF1C1C1E); }
    }
}
