package com.aurora.reborn;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Shader;
import android.view.View;
import android.widget.FrameLayout;

/**
 * iOS 风格高斯模糊玻璃条。
 *
 * 工作原理：把"内容视图"当前画面缩到 1/7 再三次盒滤，得到真实内容模糊图，
 * 叠加白色蒙层 + 顶部高光 + 上下 1px 发丝边 —— 就是 iOS 导航栏/标签栏的观感。
 * 滚动时由外部调 refresh() 节流刷新；抓图失败自动回落到纯渐变底。
 */
public class GlassBar extends FrameLayout {

    private Bitmap blur;
    private final Paint bitmapPaint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
    private final Paint scrimPaint = new Paint();
    private final Paint hairPaint = new Paint();
    private final Paint highPaint = new Paint();
    private final Paint fallbackPaint = new Paint();
    private final Path clip = new Path();
    private final RectF rect = new RectF();

    private View source;
    private float[] radii = new float[]{0, 0, 0, 0, 0, 0, 0, 0};
    private int scrimColor = 0x521C1C1E;
    private boolean borderTop = false;
    private boolean borderBottom = false;
    private float highHeight;

    private final Runnable refreshRunnable = new Runnable() {
        @Override
        public void run() {
            refresh();
        }
    };

    public GlassBar(Context c) {
        super(c);
        ColorMatrix cm = new ColorMatrix();
        cm.setSaturation(1.45f);
        bitmapPaint.setColorFilter(new ColorMatrixColorFilter(cm));
        setWillNotDraw(false);
        setLayerType(LAYER_TYPE_HARDWARE, null);
        scrimPaint.setColor(scrimColor);
        hairPaint.setColor(0x38FFFFFF);
        hairPaint.setStrokeWidth(1f);
        hairPaint.setStyle(Paint.Style.STROKE);
        fallbackPaint.setStyle(Paint.Style.FILL);
    }

    public void setSource(View v) { this.source = v; }

    public void setScrim(int color) {
        scrimColor = color;
        scrimPaint.setColor(color);
        invalidate();
    }

    public void setBorder(boolean top, boolean bottom) {
        borderTop = top;
        borderBottom = bottom;
        invalidate();
    }

    /** 四角圆角（顺序：左上 右上 右下 左下）。 */
    public void setCorners(float tl, float tr, float br, float bl) {
        radii = new float[]{tl, tl, tr, tr, br, br, bl, bl};
        rebuildClip();
        invalidate();
    }

    /** 重新抓图并模糊。建议在滚动停止后调用（内部已做节流由调用方控制）。 */
    public void refresh() {
        if (source == null || getWidth() <= 0 || getHeight() <= 0) return;
        int[] self = new int[2]; int[] srcLoc = new int[2];
        getLocationOnScreen(self); source.getLocationOnScreen(srcLoc);
        Bitmap b = Blur.snapshotBlurRegion(source, self[0] - srcLoc[0], self[1] - srcLoc[1],
                getWidth(), getHeight(), 8f, 8, blur);
        if (b == null) return;
        if (b != blur) {
            Bitmap old = blur;
            blur = b;
            if (old != null && old != b) old.recycle();
        }
        invalidate();
    }

    @Override
    protected void onSizeChanged(int w, int h, int ow, int oh) {
        super.onSizeChanged(w, h, ow, oh);
        rect.set(0, 0, w, h);
        highHeight = Math.min(Blur.dpf(getContext(), 30f), h * 0.5f);
        highPaint.setShader(new LinearGradient(0, 0, 0, Math.max(1f, highHeight),
                new int[]{0x33FFFFFF, 0x14FFFFFF, 0x00FFFFFF},
                new float[]{0f, 0.42f, 1f}, Shader.TileMode.CLAMP));
        fallbackPaint.setShader(new LinearGradient(0, 0, w, h,
                new int[]{0xE62C2C2E, 0xE61C1C1E, 0xE6141416},
                new float[]{0f, 0.55f, 1f}, Shader.TileMode.CLAMP));
        rebuildClip();
        // 尺寸变化只挂一个待执行任务，连续 layout 不会堆一串 post。
        scheduleRefresh(32);
    }

    private void rebuildClip() {
        int w = getWidth(), h = getHeight();
        if (w <= 0 || h <= 0) return;
        clip.reset();
        clip.addRoundRect(new RectF(0, 0, w, h), radii, Path.Direction.CW);
    }

    private void scheduleRefresh(long delay) {
        removeCallbacks(refreshRunnable);
        if (getWidth() > 0 && getHeight() > 0) {
            postDelayed(refreshRunnable, delay);
        }
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        scheduleRefresh(48);
    }

    @Override
    protected void onDetachedFromWindow() {
        removeCallbacks(refreshRunnable);
        if (blur != null) {
            blur.recycle();
            blur = null;
        }
        super.onDetachedFromWindow();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        int w = getWidth(), h = getHeight();
        if (w == 0 || h == 0) return;

        if (clip.isEmpty()) rebuildClip();

        canvas.save();
        canvas.clipPath(clip);

        // 先铺渐变兜底，模糊图盖在上面：透明区域不会露出一片黑。
        canvas.drawRect(rect, fallbackPaint);

        Bitmap b = blur;
        if (b != null && !b.isRecycled()) {
            canvas.drawBitmap(b, null, rect, bitmapPaint);
        }

        canvas.drawRect(rect, scrimPaint);

        // 顶部高光（模拟玻璃边缘反光）
        if (highHeight > 0f) {
            canvas.drawRect(0, 0, w, highHeight, highPaint);
        }

        // 发丝边画在裁剪区内，圆角处不会露出直角线头。
        if (borderTop) canvas.drawLine(0, 0.5f, w, 0.5f, hairPaint);
        if (borderBottom) canvas.drawLine(0, h - 0.5f, w, h - 0.5f, hairPaint);

        canvas.restore();
        canvas.drawRoundRect(new RectF(0.5f, 0.5f, w - 0.5f, h - 0.5f),
                radii[0], radii[1], hairPaint);

        super.onDraw(canvas);
    }
}
