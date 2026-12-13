package com.aurora.reborn;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Shader;
import android.widget.LinearLayout;

/**
 * 玻璃卡片：5% 白填充 + 顶部 1px 内高光 + 底部 1px 暗描边 + 自绘柔和外阴影。
 *
 * 阴影使用多层圆角描边模拟（大半径、低透明度），不调用 setShadowLayer，
 * 因此不需要 SOFTWARE 层，列表里滚动也不掉帧。
 */
public class GlassCard extends LinearLayout {

    /** 阴影层数：层数越多过渡越柔，7 层在移动端足够。 */
    private static final int SHADOW_LAYERS = 7;

    private float radius;
    private int fill = 0x0DFFFFFF;          // 5% 白
    private int stroke = 0x1AFFFFFF;        // 10% 白，发丝边
    private float shadowRadius;
    private float shadowDy;
    private boolean shadowEnabled = true;

    private final Paint fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint sheenPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint topLinePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint bottomLinePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadowPaint = new Paint(Paint.ANTI_ALIAS_FLAG);

    private final RectF r = new RectF();
    private final RectF shadowRect = new RectF();

    public GlassCard(Context c) {
        this(c, 20);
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
    }

    public void setFill(int color) { fill = color; invalidate(); }

    public void setStrokeColor(int color) { stroke = color; invalidate(); }

    /** 需要更平的卡片（例如贴在列表里的信息卡）可关掉外阴影。 */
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
                new int[]{0x26FFFFFF, 0x0CFFFFFF, 0x00FFFFFF},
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

        fillPaint.setColor(fill);
        fillPaint.setStyle(Paint.Style.FILL);
        canvas.drawRoundRect(r, radius, radius, fillPaint);

        // 顶部内侧高光：一条 1px 渐变亮线 + 一层很淡的纵向泛光，只贴上边缘。
        float inset = Math.min(radius * 0.55f, w * 0.24f);
        canvas.drawRect(r.left + inset, r.top, r.right - inset, r.top + 1f, topLinePaint);
        float glowH = Math.min(Blur.dpf(getContext(), 13f), h * 0.35f);
        if (glowH > 1f) {
            canvas.drawRect(r.left + inset, r.top, r.right - inset, r.top + glowH, sheenPaint);
        }

        // 底部内侧 1px 暗描边，增加玻璃厚度的层次。
        canvas.drawRect(r.left + inset, r.bottom - 1f, r.right - inset, r.bottom, bottomLinePaint);

        strokePaint.setColor(stroke);
        canvas.drawRoundRect(r, radius, radius, strokePaint);

        super.onDraw(canvas);
    }

    /**
     * 自绘外阴影：多层同心圆角描边，向外逐层变淡。
     * 每层描边跨住自身边界，重叠后形成连续柔和的光晕，不需要软件层。
     */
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
            shadowRect.set(r.left - grow, r.top - grow + shadowDy,
                    r.right + grow, r.bottom + grow + shadowDy);
            canvas.drawRoundRect(shadowRect, radius + grow, radius + grow, shadowPaint);
        }
    }
}
