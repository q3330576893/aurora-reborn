package com.adgod.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.DialogInterface;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.view.animation.DecelerateInterpolator;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * adgod 3.0 —— iOS 玻璃拟态主界面。
 *
 * 信息层级（首页）：Hero（环形进度 + 本次已清理 + 唯一主按钮）→ 快捷统计条（任务数/已清理/耗时）
 * → 基础清理 → 缓存清理 → 最近日志。深度优化、空间分析、规则配置一律下沉到后三个页签。
 *
 * 视觉规则：8pt 间距网格（4/8/12/16/20/24/28）、卡片间距 14dp、卡片内容内边距 16dp、
 * 可点行高 ≥ 56dp、可点元素最小 48dp；按钮三档：主（渐变+高光）/次（半透明描边）/幽灵（纯文字），
 * 同屏只允许一个主按钮。分组列表统一 section 小标题（10.5sp + 0.08em 字距）与 1px 发丝分隔线。
 *
 * 交互规则：页签淡入 + 上移 8dp（200ms，ViewPropertyAnimator）；选中页签图标/文字主色 + 1.04 缩放；
 * 顶栏 root 胶囊三态并带呼吸点（alpha 动画，onPause 停止）；执行中主按钮进入「处理中」并禁用；
 * 日志卡默认折叠 5 行、点击展开至 260dp 内部滚动，空态显示居中淡提示。
 */
public class MainActivity extends Activity {

    // ---------- 配色 ----------
    static final int BG        = 0xFF06070B;
    static final int TEXT      = 0xFFFFFFFF;
    static final int SUB       = 0xFFD6DBE6;
    static final int MUTED     = 0xFFA8B0C0;
    static final int ACCENT    = 0xFFE8C874;
    static final int PURPLE    = 0xFFC9A227;
    static final int CYAN      = 0xFF7EE8D8;
    static final int GREEN     = 0xFF34C759;
    static final int ORANGE    = 0xFFFFA24C;
    static final int RED       = 0xFFFF5A52;
    static final int HAIR      = 0x14FFFFFF;
    static final int LINE      = 0x1FFFFFFF;
    static final int CARD_FILL = 0x14FFFFFF;
    static final int LOG_TEXT  = 0xFFE6EAF2;

    // ---------- 8pt 网格 ----------
    private static final int G4 = 4;
    private static final int G8 = 8;
    private static final int G12 = 12;
    private static final int G16 = 16;
    private static final int G20 = 20;
    private static final int G24 = 24;
    private static final int G28 = 28;
    private static final int CARD_GAP = 14;

    // ---------- 视图 ----------
    private FrameLayout root;
    private FrameLayout contentHost;
    private FrameLayout pageHost;
    private GlassBar topBar, tabBar;
    private TextView titleView, subtitleView, rootPillText;
    private TextView rootDot;
    private FrameLayout rootPill;
    private TextView heroNum, heroUnit, heroBytes, heroHint, runBtn;
    private TextView statTasks, statBytes, statTime;
    private Ring ring;
    private ProgressBar busyBar;
    private GlassCard heroCard;
    private ScrollView logScroll;
    private TextView logView, logMeta, logChevron, emptyIcon, emptyText;
    private LinearLayout emptyBox;
    private ScrollView[] pages = new ScrollView[4];
    private LinearLayout[] tabItems = new LinearLayout[4];
    private TextView[] tabIcons = new TextView[4];
    private TextView[] tabLabels = new TextView[4];

    private int currentTab = -1;
    private int topInset, bottomInset;
    private int logCollapsedH = 0;

    // ---------- 状态 ----------
    private boolean running = false;
    private long totalItems = 0, totalBytes = 0, lastDurationMs = -1;
    private String fullLog = "";
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean rootOk = false;
    private boolean logExpanded = false;
    private boolean blurOn = true;
    private boolean motionOn = true;
    private boolean breatheUp = true;

    private static final String PREF_UI = "adgod_ui";
    private static final String PREF_BLUR = "bar_blur";
    private static final String PREF_MOTION = "tab_motion";

    private static final String[] TAB_NAMES = {"清理", "优化", "分析", "设置"};
    private static final String[] TAB_EMOJI = {"✦", "⚡", "◎", "⚙"};

    // ---------- 常驻动画任务（可停，绝不泄漏） ----------
    private final Runnable breatheTask = new Runnable() {
        public void run() {
            if (rootDot == null) return;
            breatheUp = !breatheUp;
            rootDot.animate().alpha(breatheUp ? 1f : 0.3f).setDuration(820).start();
            ui.postDelayed(this, 880);
        }
    };

    private final Runnable refreshStatsTask = new Runnable() {
        public void run() {
            if (statTasks != null) statTasks.setText(cleanTaskCount() + " 项");
            if (statBytes != null) statBytes.setText(human(totalBytes));
            if (statTime != null) statTime.setText(lastDurationMs < 0 ? "—" : duration(lastDurationMs));
        }
    };

    // =============================================================== 生命周期

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        setupWindow();
        RootEnv.ensureAll(this);
        loadUiPrefs();
        loadStats();
        AdgodScheduler.rescheduleAll(this);

        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        contentHost = new FrameLayout(this);
        contentHost.addView(new GlassBackdrop(this), match());
        pageHost = new FrameLayout(this);
        contentHost.addView(pageHost, match());
        root.addView(contentHost, match());

        buildTopBar();
        buildPages();
        buildTabBar();

        setContentView(root);
        topBar.setSource(contentHost);
        tabBar.setSource(contentHost);
        applyBlurPref();
        accumulate(0, 0);
        switchTab(0, false);
        checkRootAsync();
    }

    @Override
    protected void onResume() {
        super.onResume();
        ui.removeCallbacks(breatheTask);
        ui.postDelayed(breatheTask, 480);
        refreshBarsSoon();
    }

    @Override
    protected void onPause() {
        super.onPause();
        ui.removeCallbacks(breatheTask);
        ui.removeCallbacks(refreshTask);
        if (rootDot != null) rootDot.animate().cancel();
    }

    private void setupWindow() {
        Window w = getWindow();
        w.setStatusBarColor(Color.TRANSPARENT);
        w.setNavigationBarColor(0x66000000);
        w.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS);
        w.getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);

        int sb = res("status_bar_height");
        int nb = res("navigation_bar_height");
        topInset = sb > 0 ? sb : dp(G24);
        bottomInset = nb > 0 ? nb : dp(G16);
    }

    private int res(String name) {
        int id = getResources().getIdentifier(name, "dimen", "android");
        return id > 0 ? getResources().getDimensionPixelSize(id) : 0;
    }

    // =============================================================== 顶栏

    private void buildTopBar() {
        topBar = new GlassBar(this);
        topBar.setBorder(false, true);
        topBar.setScrim(0x14FFFFFF);

        int h = dp(58) + topInset;
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, h, Gravity.TOP);
        root.addView(topBar, lp);

        LinearLayout inner = new LinearLayout(this);
        inner.setOrientation(LinearLayout.HORIZONTAL);
        inner.setGravity(Gravity.BOTTOM | Gravity.CENTER_VERTICAL);
        inner.setPadding(dp(G20), 0, dp(G16), dp(G8));

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        titleView = tv("清理", 17, TEXT, true);
        titleView.setLetterSpacing(0.02f);
        subtitleView = tv("adgod 3.2.8 · 全部本地执行", 10.5f, SUB, false);
        subtitleView.setLetterSpacing(0.06f);
        col.addView(titleView);
        col.addView(subtitleView, top(dp(G4)));
        inner.addView(col, weight(1));

        rootPill = new FrameLayout(this);
        rootPill.setMinimumHeight(dp(48));
        rootPill.setMinimumWidth(dp(104));
        rootPill.setClickable(true);
        rootPill.setFocusable(true);
        rootPill.setContentDescription("ROOT 状态，点击重新检测");
        rootPill.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { checkRootAsync(); }
        });

        LinearLayout capsule = new LinearLayout(this);
        capsule.setOrientation(LinearLayout.HORIZONTAL);
        capsule.setGravity(Gravity.CENTER_VERTICAL);
        capsule.setPadding(dp(G12), dp(G8), dp(G12), dp(G8));
        capsule.setBackground(Blur.glass(0x14FFFFFF, 0x1FFFFFFF, dpf(20)));

        rootDot = tv("●", 9, MUTED, false);
        rootPillText = tv("检测中", 10.5f, MUTED, true);
        rootPillText.setMinimumWidth(dp(56));
        capsule.addView(rootDot);
        LinearLayout.LayoutParams dotGap = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        dotGap.leftMargin = dp(G4);
        capsule.addView(rootPillText, dotGap);

        rootPill.addView(capsule, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER_VERTICAL | Gravity.RIGHT));
        inner.addView(rootPill);
        topBar.addView(inner, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, h - topInset, Gravity.BOTTOM));
    }

    /** 0 = 检测中（灰），1 = 已授权（绿），2 = 未授权（红）。 */
    private void setRootState(int state) {
        if (rootPillText == null || rootDot == null) return;
        String text;
        int color;
        String desc;
        if (state == 1) {
            text = "ROOT 已授权";
            color = GREEN;
            desc = "ROOT 已授权，点击重新检测";
        } else if (state == 2) {
            text = "未授权";
            color = RED;
            desc = "ROOT 未授权，点击重新检测";
        } else {
            text = "检测中";
            color = MUTED;
            desc = "正在检测 ROOT 权限";
        }
        rootPillText.setText(text);
        rootPillText.setTextColor(color);
        rootDot.setTextColor(color);
        if (rootPill != null) rootPill.setContentDescription(desc);
    }

    // =============================================================== 标签栏

    private void buildTabBar() {
        tabBar = new GlassBar(this);
        tabBar.setBorder(false, false);
        tabBar.setScrim(0x14FFFFFF);
        tabBar.setTabCount(4);
        tabBar.setSelectedIndex(0, false);
        tabBar.setOnTabSelectListener(new GlassBar.OnTabSelectListener() {
            public void onTabSelect(int idx) { switchTab(idx, true); }
        });
        tabBar.setCorners(dpf(32), dpf(32), dpf(32), dpf(32));
        tabBar.setElevation(dpf(18));

        int h = dp(64);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, h, Gravity.BOTTOM);
        lp.leftMargin = dp(16); lp.rightMargin = dp(16);
        lp.bottomMargin = bottomInset + dp(10);
        root.addView(tabBar, lp);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setPadding(dp(G8), dp(G8), dp(G8), 0);
        for (int i = 0; i < 4; i++) {
            final int idx = i;
            LinearLayout item = new LinearLayout(this);
            item.setOrientation(LinearLayout.VERTICAL);
            item.setGravity(Gravity.CENTER);
            item.setMinimumHeight(dp(48));
            item.setPadding(0, dp(G4), 0, 0);
            item.setBackground(Blur.glass(0x00000000, 0, dpf(16)));
            item.setContentDescription("切换到" + TAB_NAMES[i] + "页");

            TextView icon = tv(TAB_EMOJI[i], 17, SUB, false);
            icon.setGravity(Gravity.CENTER);
            TextView label = tv(TAB_NAMES[i], 9.5f, SUB, true);
            label.setGravity(Gravity.CENTER);
            label.setLetterSpacing(0.04f);

            item.addView(icon, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, dp(22)));
            item.addView(label, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, dp(14)));
            item.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) { switchTab(idx, true); }
            });
            row.addView(item, weight(1));
            tabItems[i] = item;
            tabIcons[i] = icon;
            tabLabels[i] = label;
        }
        tabBar.addView(row, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, h, Gravity.TOP));
    }

    private void switchTab(int idx, boolean animate) {
        if (idx < 0 || idx > 3 || idx == currentTab) return;
        currentTab = idx;
        boolean motion = animate && motionOn;

        for (int i = 0; i < 4; i++) {
            boolean on = i == idx;
            View p = pages[i];
            if (p != null) {
                p.animate().cancel();
                if (on) {
                    p.setVisibility(View.VISIBLE);
                    p.setAlpha(motion ? 0f : 1f);
                    p.setTranslationY(motion ? dpf(8) : 0f);
                } else {
                    p.setVisibility(View.GONE);
                    p.setAlpha(1f);
                    p.setTranslationY(0f);
                }
            }
            if (tabIcons[i] != null) tabIcons[i].setTextColor(on ? ACCENT : 0xFFC9D1DF);
            if (tabLabels[i] != null) tabLabels[i].setTextColor(on ? ACCENT : 0xFFC9D1DF);
            if (tabItems[i] != null) {
                tabItems[i].setBackground(Blur.glass(0x00000000, 0, dpf(20)));
                tabItems[i].setContentDescription((on ? "当前页：" : "切换到") + TAB_NAMES[i]);
                tabItems[i].animate().scaleX(on ? 1.04f : 1f).scaleY(on ? 1.04f : 1f)
                        .setDuration(motion ? 180 : 0).start();
            }
        }

        if (pages[idx] != null && motion) {
            pages[idx].animate().alpha(1f).translationY(0f).setDuration(320)
                    .setInterpolator(new android.view.animation.OvershootInterpolator(0.9f))
                    .start();
        }

        if (tabBar != null) tabBar.setSelectedIndex(idx, motion);
        if (titleView != null) titleView.setText(TAB_NAMES[idx]);
        
        if (idx == 0) scrollLogToBottom();
        refreshBarsSoon();
    }

    // =============================================================== 页面

    private void buildPages() {
        pages[0] = page();
        pages[1] = page();
        pages[2] = page();
        pages[3] = page();
        for (ScrollView sv : pages) pageHost.addView(sv, match());
        buildHome(pageCol(pages[0]));
        buildOptimize(pageCol(pages[1]));
        buildAnalysis(pageCol(pages[2]));
        buildSettings(pageCol(pages[3]));
    }

    private LinearLayout pageCol(ScrollView sv) {
        View child = sv == null ? null : sv.getChildAt(0);
        return child instanceof LinearLayout ? (LinearLayout) child : new LinearLayout(this);
    }

    private ScrollView page() {
        ScrollView sv = new ScrollView(this);
        sv.setClipToPadding(false);
        sv.setVerticalScrollBarEnabled(false);
        sv.setOverScrollMode(View.OVER_SCROLL_NEVER);
        sv.setPadding(0, dp(58) + topInset + dp(G8), 0,
                dp(64) + bottomInset + dp(34));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(20), 0, dp(20), 0);
        sv.addView(col, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        sv.setOnScrollChangeListener(new View.OnScrollChangeListener() {
            public void onScrollChange(View v, int sx, int sy, int osx, int osy) {
                refreshBarsSoon();
            }
        });
        return sv;
    }

    // --------------------------------------------------------------- 首页

    private void buildHome(LinearLayout col) {
        buildHero(col);
        buildStats(col);

        col.addView(section("基础清理", "日常维护 · 建议每天一次"));
        LinearLayout basicCard = groupCard();
        addTaskRows(basicCard, "basic");
        col.addView(basicCard, bottom(CARD_GAP));

        col.addView(section("缓存清理", "只清缓存，不碰聊天记录与照片"));
        LinearLayout cacheCard = groupCard();
        addTaskRows(cacheCard, "cache");
        col.addView(cacheCard, bottom(CARD_GAP));

        col.addView(section("最近日志", "默认显示最近 5 行 · 点击展开"));
        buildLogCard(col);
    }

    private void buildHero(LinearLayout col) {
        heroCard = new GlassCard(this, 28);
        heroCard.setFill(0x1FFFFFFF);
        heroCard.setPadding(dp(20), dp(20), dp(20), dp(20));

        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);

        FrameLayout ringBox = new FrameLayout(this);
        int rs = dp(96);
        ring = new Ring(this);
        ringBox.addView(ring, new FrameLayout.LayoutParams(rs, rs));
        TextView ringIcon = tv("✦", 22, ACCENT, false);
        ringIcon.setGravity(Gravity.CENTER);
        ringBox.addView(ringIcon, new FrameLayout.LayoutParams(rs, rs));
        topRow.addView(ringBox, new LinearLayout.LayoutParams(rs, rs));

        LinearLayout statCol = new LinearLayout(this);
        statCol.setOrientation(LinearLayout.VERTICAL);
        statCol.setPadding(dp(G16), 0, 0, 0);

        TextView cap = tv("累计已清理", 11, SUB, false);
        cap.setLetterSpacing(0.08f);
        LinearLayout numRow = new LinearLayout(this);
        numRow.setOrientation(LinearLayout.HORIZONTAL);
        numRow.setGravity(Gravity.BOTTOM);
        heroNum = tv("0", 40, TEXT, true);
        heroUnit = tv(" 项", 12, SUB, false);
        numRow.addView(heroNum);
        numRow.addView(heroUnit);

        heroBytes = tv("0 B", 12, CYAN, true);
        heroHint = tv("就绪", 10.5f, MUTED, false);

        statCol.addView(cap);
        statCol.addView(numRow, top(G4));
        statCol.addView(heroBytes, top(G4));
        statCol.addView(heroHint, top(G4));
        topRow.addView(statCol, weight(1));
        heroCard.addView(topRow, full());

        runBtn = primaryButton("开始一键清理", 15);
        runBtn.setContentDescription("开始一键清理，将执行已开启的全部任务");
        runBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (running) return;
                press(v);
                confirmAll();
            }
        });
        heroCard.addView(runBtn, top(G16));

        busyBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        busyBar.setIndeterminate(true);
        busyBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3));
        blp.topMargin = dp(G12);
        heroCard.addView(busyBar, blp);

        col.addView(heroCard, bottom(CARD_GAP));
    }

    private void buildStats(LinearLayout col) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);

        LinearLayout c1 = statCell("清理任务", cleanTaskCount() + " 项", TEXT);
        statTasks = (TextView) c1.getTag();
        LinearLayout c2 = statCell("已清理", "0 B", CYAN);
        statBytes = (TextView) c2.getTag();
        LinearLayout c3 = statCell("耗时", "—", GREEN);
        statTime = (TextView) c3.getTag();

        LinearLayout.LayoutParams p1 = new LinearLayout.LayoutParams(0, dp(72), 1);
        LinearLayout.LayoutParams p2 = new LinearLayout.LayoutParams(0, dp(72), 1);
        p2.leftMargin = dp(G8);
        LinearLayout.LayoutParams p3 = new LinearLayout.LayoutParams(0, dp(72), 1);
        p3.leftMargin = dp(G8);
        row.addView(c1, p1);
        row.addView(c2, p2);
        row.addView(c3, p3);
        col.addView(row, bottom(CARD_GAP));
    }

    private static int cleanTaskCount() {
        int n = 0;
        for (String[] t : Cleaner.TASKS) if (!"analysis".equals(t[2])) n++;
        return n;
    }

    private LinearLayout statCell(String label, String value, int valueColor) {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        box.setPadding(dp(G12), dp(G12), dp(G12), dp(G12));
        box.setBackground(Blur.glass(CARD_FILL, 0x2EFFFFFF, dpf(28)));
        TextView v = tv(value, 15, valueColor, true);
        TextView l = tv(label, 9.5f, MUTED, false);
        l.setLetterSpacing(0.06f);
        box.addView(v);
        box.addView(l, top(G4));
        box.setTag(v);
        return box;
    }

    // --------------------------------------------------------------- 日志卡

    private void buildLogCard(LinearLayout col) {
        GlassCard card = new GlassCard(this, 20);
        card.setPadding(0, 0, 0, 0);

        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        head.setMinimumHeight(dp(48));
        head.setPadding(dp(G16), dp(G12), dp(G12), dp(G12));
        head.setClickable(true);
        head.setFocusable(true);
        head.setContentDescription("最近日志，点击展开或收起");
        head.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                press(v);
                toggleLog();
            }
        });
        head.addView(tv("最近日志", 13.5f, TEXT, true), weight(1));

        logMeta = tv("暂无", 10.5f, MUTED, false);
        head.addView(logMeta);

        logChevron = tv("展开", 10.5f, ACCENT, true);
        logChevron.setPadding(dp(G8), dp(G4), 0, dp(G4));
        head.addView(logChevron);
        card.addView(head, full());

        int lineH = (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_SP,
                11f * 1.35f, getResources().getDisplayMetrics()) + 1;
        logCollapsedH = lineH * 5 + dp(G4);

        logScroll = new ScrollView(this);
        logScroll.setVerticalScrollBarEnabled(false);
        logScroll.setFillViewport(false);
        logScroll.setClipToPadding(false);
        logScroll.setPadding(dp(G16), 0, dp(G16), dp(G4));
        logView = tv("", 11, LOG_TEXT, false);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextIsSelectable(false);
        logView.setLineSpacing(0f, 1.35f);
        logView.setPadding(0, dp(G4), 0, dp(G4));
        logScroll.addView(logView, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        logScroll.setOnTouchListener(new View.OnTouchListener() {
            public boolean onTouch(View v, MotionEvent e) {
                int a = e.getActionMasked();
                if (!logExpanded) {
                    if (a == MotionEvent.ACTION_UP) toggleLog();
                    return true;
                }
                // 嵌套滚动：展开后禁止外层页面拦截手势，日志自己上下滑
                if (a == MotionEvent.ACTION_DOWN || a == MotionEvent.ACTION_MOVE) {
                    v.getParent().requestDisallowInterceptTouchEvent(true);
                } else if (a == MotionEvent.ACTION_UP || a == MotionEvent.ACTION_CANCEL) {
                    v.getParent().requestDisallowInterceptTouchEvent(false);
                }
                return false;
            }
        });
        card.addView(logScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, logCollapsedH));

        emptyBox = new LinearLayout(this);
        emptyBox.setOrientation(LinearLayout.VERTICAL);
        emptyBox.setGravity(Gravity.CENTER);
        emptyBox.setMinimumHeight(dp(88));
        emptyBox.setPadding(dp(G16), dp(G12), dp(G16), dp(G16));
        emptyIcon = tv("🗒", 20, MUTED, false);
        emptyIcon.setGravity(Gravity.CENTER);
        emptyText = tv("暂无日志 · 点上方按钮开始清理", 10.5f, MUTED, false);
        emptyText.setGravity(Gravity.CENTER);
        emptyText.setLineSpacing(dpf(2), 1f);
        emptyBox.addView(emptyIcon);
        emptyBox.addView(emptyText, top(G4));
        card.addView(emptyBox, full());

        card.addView(hairLine(), lineParams());

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);
        btns.setPadding(dp(G8), dp(G4), dp(G8), dp(G4));
        TextView copy = ghostButton("复制", 12, ACCENT);
        copy.setContentDescription("复制执行日志到剪贴板");
        copy.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                press(v);
                copyLog();
            }
        });
        TextView clear = ghostButton("清空", 12, RED);
        clear.setContentDescription("清空执行日志");
        clear.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                press(v);
                confirmClearLog();
            }
        });
        btns.addView(copy, weight(1));
        btns.addView(clear, weight(1));
        card.addView(btns, full());

        col.addView(card, bottom(G24));
        applyLogState();
        setLogEmptyState(true);
    }

    private void toggleLog() {
        logExpanded = !logExpanded;
        applyLogState();
    }

    private void applyLogState() {
        if (logScroll == null) return;
        ViewGroup.LayoutParams raw = logScroll.getLayoutParams();
        if (raw instanceof LinearLayout.LayoutParams) {
            LinearLayout.LayoutParams lp = (LinearLayout.LayoutParams) raw;
            lp.height = logExpanded ? dp(340) : logCollapsedH;
            logScroll.setLayoutParams(lp);
        }
        logScroll.setVerticalScrollBarEnabled(logExpanded);
        if (logChevron != null) {
            logChevron.setText(logExpanded ? "收起" : "展开");
            logChevron.setContentDescription(logExpanded ? "收起执行日志" : "展开执行日志");
        }
        scrollLogToBottom();
    }

    private void setLogEmptyState(boolean empty) {
        if (logScroll != null) logScroll.setVisibility(empty ? View.GONE : View.VISIBLE);
        if (emptyBox != null) emptyBox.setVisibility(empty ? View.VISIBLE : View.GONE);
    }

    private void updateLogMeta() {
        if (logMeta == null) return;
        int lines = 0;
        for (int i = 0; i < fullLog.length(); i++) if (fullLog.charAt(i) == '\n') lines++;
        logMeta.setText(lines == 0 ? "暂无" : lines + " 行");
    }

    private void scrollLogToBottom() {
        if (logScroll == null || logView == null) return;
        logScroll.post(new Runnable() {
            public void run() {
                if (logScroll != null) logScroll.fullScroll(View.FOCUS_DOWN);
            }
        });
    }

    // --------------------------------------------------------------- 优化页

    private void buildOptimize(LinearLayout col) {
        col.addView(section("深度优化", "编译 / 数据库 / 归档 · 耗时较长"));
        LinearLayout c1 = groupCard();
        addTaskRows(c1, "opt");
        col.addView(c1, bottom(CARD_GAP));

        GlassCard tip = new GlassCard(this, 18);
        tip.setPadding(dp(G16), dp(G16), dp(G16), dp(G16));
        tip.addView(tv("小贴士", 12, ORANGE, true));
        TextView t = tv("Dex2oat 全量编译耗时较长（3~10 分钟），建议插电时执行；"
                + "数据库瘦身先 integrity_check 校验通过才 VACUUM，绝不删库；"
                + "安装包清理先扫描勾选，勾什么删什么。", 10.5f, SUB, false);
        t.setLineSpacing(dpf(3), 1f);
        tip.addView(t, top(G8));
        col.addView(tip, bottom(G24));
    }

    // --------------------------------------------------------------- 分析页

    /** 分析页：四扫描只报告不删除，按钮只写「分析」。 */
    private void buildAnalysis(LinearLayout col) {
        col.addView(section("空间分析", "只报告不删除 · 先看清再决定删什么"));
        LinearLayout c1 = groupCard();
        addTaskRows(c1, "analysis");
        col.addView(c1, bottom(CARD_GAP));

        GlassCard info = new GlassCard(this, 18);
        info.setPadding(dp(G16), dp(G16), dp(G16), dp(G16));
        info.addView(tv("分析本身不会删除任何文件", 12, CYAN, true));
        TextView d = tv("重复文件用 SHA256 验真、残留与已安装包名比对、大文件列 TOP100。"
                + "重复/残留/旧文件可点「处理」勾选删除，勾什么删什么；"
                + "阈值在 设置 → 扫描规则.md 里改。", 10.5f, SUB, false);
        d.setLineSpacing(dpf(3), 1f);
        info.addView(d, top(G8));
        col.addView(info, bottom(G24));
    }

    // --------------------------------------------------------------- 设置页

    private void buildSettings(LinearLayout col) {
        col.addView(section("外观与体验", "界面细节，随时可改"));
        LinearLayout look = groupCard();
        addRow(look, prefToggleRow("毛玻璃模糊", "关闭后顶栏底栏改为实色，更省电", PREF_BLUR, blurOn), false);
        addRow(look, prefToggleRow("页签切换动效", "淡入并上移 8dp", PREF_MOTION, motionOn), true);
        col.addView(look, bottom(CARD_GAP));

        col.addView(section("规则与配置", "全部本地文件，改完立即生效"));
        LinearLayout rule = groupCard();
        addRow(rule, actionRow("📖", "规则说明与模板", "7 个配置文件怎么填", new View.OnClickListener() {
            public void onClick(View v) { showRuleDoc(); }
        }, false), false);
        addRow(rule, actionRow("✏️", "编辑配置文件", "规则 / 名单 / 清理参数", new View.OnClickListener() {
            public void onClick(View v) { showConfigMenu(); }
        }, false), false);
        addRow(rule, actionRow("⌨", "自定义 ROOT 命令", "直接以 root 执行", new View.OnClickListener() {
            public void onClick(View v) { showCmdDialog(); }
        }, false), false);
        addRow(rule, actionRow("🔍", "重新检测 ROOT", "刷新顶栏状态", new View.OnClickListener() {
            public void onClick(View v) { checkRootAsync(); }
        }, false), true);
        col.addView(rule, bottom(CARD_GAP));

        col.addView(section("定时与通知", "在配置文件.md 里改开关与时间"));
        LinearLayout sched = groupCard();
        addRow(sched, actionRow("⏰", "重新排程定时任务", "按配置文件的时间重新排，保存配置也会自动排", new View.OnClickListener() {
            public void onClick(View v) {
                int n = AdgodScheduler.rescheduleAll(MainActivity.this);
                String msg = n > 0 ? "已排程 " + n + " 个定时任务"
                        : "未排程：定时任务总开关或任务开关未开（配置文件.md）";
                toast(msg);
                appendLog("⏰ " + msg + "  " + now());
            }
        }, false), false);
        addRow(sched, actionRow("🔔", "通知权限", "清理完成通知需要此权限", new View.OnClickListener() {
            public void onClick(View v) { requestNotifyPermission(); }
        }, false), true);
        col.addView(sched, bottom(CARD_GAP));

        col.addView(section("回收站", "配置文件.md 里 回收站=1 时删除先移入回收站"));
        LinearLayout trash = groupCard();
        addRow(trash, actionRow("♻", "恢复回收站全部", "按索引把文件移回原位置", new View.OnClickListener() {
            public void onClick(View v) { confirmTrashRestore(); }
        }, false), false);
        addRow(trash, actionRow("🗑", "清空回收站", "永久删除回收站里的全部文件", new View.OnClickListener() {
            public void onClick(View v) { confirmTrashEmpty(); }
        }, true), true);
        col.addView(trash, bottom(CARD_GAP));

        col.addView(section("危险操作", "不可撤销，请谨慎"));
        LinearLayout danger = groupCard();
        addRow(danger, actionRow("↺", "恢复全部默认", "覆盖 7 个配置文件的所有修改", new View.OnClickListener() {
            public void onClick(View v) { resetAllConfig(); }
        }, true), false);
        addRow(danger, actionRow("🗑", "清空执行日志", "删除本次会话的全部记录", new View.OnClickListener() {
            public void onClick(View v) { confirmClearLog(); }
        }, true), true);
        col.addView(danger, bottom(G24));

        GlassCard about = new GlassCard(this, 18);
        about.setPadding(dp(G16), dp(G16), dp(G16), dp(G16));
        about.addView(tv("adgod  3.2.8", 15, TEXT, true));
        TextView v = tv("纯本地清理引擎 · 无服务器 · 无账号 · 不采集任何数据\n"
                + "所有清理动作都在本机 root 权限下完成，规则完全透明可改。", 10.5f, SUB, false);
        v.setLineSpacing(dpf(3), 1f);
        about.addView(v, top(G8));
        col.addView(about, bottom(G24));
    }

    // =============================================================== 组件

    private LinearLayout groupCard() {
        LinearLayout c = new LinearLayout(this);
        c.setOrientation(LinearLayout.VERTICAL);
        c.setBackground(Blur.glass(CARD_FILL, 0x2EFFFFFF, dpf(28)));
        c.setPadding(dp(18), dp(6), dp(18), dp(6));
        return c;
    }

    private void addRow(LinearLayout card, View row, boolean last) {
        card.addView(row, full());
        if (!last) card.addView(hairLine(), lineParams());
    }

    private View hairLine() {
        View line = new View(this);
        line.setBackgroundColor(LINE);
        return line;
    }

    private LinearLayout.LayoutParams lineParams() {
        return new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1);
    }

    private void addTaskRows(LinearLayout card, String group) {
        int total = 0;
        for (String[] t : Cleaner.TASKS) if (t[2].equals(group)) total++;
        int i = 0;
        for (String[] t : Cleaner.TASKS) {
            if (!t[2].equals(group)) continue;
            i++;
            addRow(card, taskRow(t[0], t[3], t[1], t[4], group), i == total);
        }
    }

    private View taskRow(final String id, String emoji, final String title, String desc, final String group) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(64));
        row.setPadding(0, dp(8), 0, dp(8));

        row.addView(bubble(emoji), new LinearLayout.LayoutParams(dp(40), dp(40)));

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(G12), 0, dp(G8), 0);
        col.addView(tv(title, 15f, TEXT, true));
        col.addView(tv(desc, 11.5f, SUB, false), top(dp(3)));
        row.addView(col, weight(1));

        final boolean analysis = "analysis".equals(group);
        final boolean selectable = Cleaner.isSelectable(id);
        String goText = analysis ? "分析"
                : (("apkclean".equals(id) || "logfiles".equals(id)) ? "选择" : "清理");
        TextView go = secondaryButton(goText, 12);
        go.setContentDescription((analysis ? "分析任务（只报告）：" : "清理任务：") + title + "，" + desc);
        go.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                press(v);
                if (analysis) runAnalysis(id, title);
                else if ("apkclean".equals(id) || "logfiles".equals(id)) scanSelect(id, title);
                else confirmTask(id, title);
            }
        });
        row.addView(go);
        if (analysis && selectable) {
            TextView handle = secondaryButton("处理", 12);
            handle.setTextColor(ACCENT);
            handle.setContentDescription("勾选处理：" + title + "，扫描后勾选删除");
            LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            hp.leftMargin = dp(G8);
            handle.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    press(v);
                    scanSelect(id, title);
                }
            });
            row.addView(handle, hp);
        }
        return row;
    }

    private View prefToggleRow(String title, String desc, final String key, boolean value) {
        final IOSToggle tg = new IOSToggle(this);
        tg.setChecked(value);
        tg.setOnChanged(new IOSToggle.OnChanged() {
            public void onChanged(boolean checked) {
                applyUiPref(key, checked);
            }
        });
        FrameLayout hit = toggleHit(title, tg, new Runnable() {
            public void run() {
                boolean next = !tg.isChecked();
                tg.setChecked(next, true);
                applyUiPref(key, next);
            }
        });
        return toggleRowView(title, desc, hit);
    }

    private FrameLayout toggleHit(String title, IOSToggle tg, final Runnable action) {
        tg.setContentDescription(title + " 开关");
        FrameLayout hit = new FrameLayout(this);
        hit.setMinimumHeight(dp(48));
        hit.setMinimumWidth(dp(56));
        hit.setClickable(true);
        hit.setFocusable(true);
        hit.setContentDescription(title + " 开关，点击切换");
        hit.addView(tg, new FrameLayout.LayoutParams(dp(50), dp(30), Gravity.CENTER));
        hit.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { action.run(); }
        });
        return hit;
    }

    private View toggleRowView(String title, String desc, View control) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(56));
        row.setPadding(0, dp(G8), 0, dp(G8));

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(0, 0, dp(G12), 0);
        col.addView(tv(title, 13.5f, TEXT, true));
        col.addView(tv(desc, 10.5f, MUTED, false), top(dp(G4)));
        row.addView(col, weight(1));
        row.addView(control);
        return row;
    }

    private View actionRow(String emoji, String title, String desc,
                          final View.OnClickListener l, boolean danger) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setMinimumHeight(dp(56));
        row.setPadding(0, dp(G8), 0, dp(G8));
        row.setClickable(true);
        row.setFocusable(true);
        row.setContentDescription(title + (desc.length() > 0 ? "，" + desc : ""));

        row.addView(bubble(emoji), new LinearLayout.LayoutParams(dp(34), dp(34)));

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(G12), 0, dp(G8), 0);
        col.addView(tv(title, 13.5f, danger ? RED : TEXT, true));
        if (desc.length() > 0) col.addView(tv(desc, 10.5f, MUTED, false), top(dp(G4)));
        row.addView(col, weight(1));
        row.addView(tv("›", 20, danger ? 0x88FF5A52 : MUTED, false));

        row.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                press(v);
                l.onClick(v);
            }
        });
        return row;
    }

    private View bubble(String emoji) {
        TextView t = tv(emoji, 15, TEXT, false);
        t.setGravity(Gravity.CENTER);
        t.setBackground(Blur.glass(0x24FFFFFF, 0x33FFFFFF, dpf(13)));
        t.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        return t;
    }

    private View section(String title, String sub) {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setPadding(dp(6), dp(14), dp(6), dp(10));
        TextView t = tv(title, 13f, TEXT, true);
        t.setLetterSpacing(0.08f);
        l.addView(t);
        if (sub != null && sub.length() > 0) {
            TextView s = tv(sub, 11f, MUTED, false);
            s.setLetterSpacing(0.02f);
            l.addView(s, top(dp(G4)));
        }
        return l;
    }

    private TextView primaryButton(String text, float size) {
        TextView t = tv(text, size, 0xFF1A1405, true);
        t.setGravity(Gravity.CENTER);
        t.setMinimumHeight(dp(54));
        t.setPadding(dp(G20), 0, dp(G20), 0);
        t.setBackground(primaryBg());
        t.setElevation(dpf(3));
        elasticTouch(t);
        return t;
    }

    /** 主按钮底：竖向渐变 + 1px 高光描边 + 顶部白色柔光层。 */
    private Drawable primaryBg() {
        float r = dpf(27);
        GradientDrawable base = Blur.grad(0xFFF3D98B, 0xFFC9A227, r);
        base.setStroke(1, 0x66FFE9B0);
        GradientDrawable shine = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0x2EFFFFFF, 0x00FFFFFF});
        shine.setShape(GradientDrawable.RECTANGLE);
        shine.setCornerRadius(r);
        return new LayerDrawable(new Drawable[]{base, shine});
    }

    private TextView secondaryButton(String text, float size) {
        TextView t = tv(text, size, TEXT, true);
        t.setGravity(Gravity.CENTER);
        t.setMinimumHeight(dp(48));
        t.setPadding(dp(G16), 0, dp(G16), 0);
        t.setBackground(Blur.glass(0x2EFFFFFF, 0x40FFFFFF, dpf(24)));
        elasticTouch(t);
        return t;
    }

    private TextView ghostButton(String text, float size, int color) {
        TextView t = tv(text, size, color, true);
        t.setGravity(Gravity.CENTER);
        t.setMinimumHeight(dp(48));
        t.setPadding(dp(G8), 0, dp(G8), 0);
        t.setBackgroundColor(0x00000000);
        elasticTouch(t);
        return t;
    }

    private TextView tv(String text, float sizeSp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        return t;
    }

    private void press(final View v) {
        if (!motionOn) return;
        v.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
        v.animate().scaleX(0.94f).scaleY(0.94f).setDuration(80)
                .setInterpolator(new DecelerateInterpolator(1.5f))
                .withEndAction(new Runnable() {
                    public void run() {
                        v.animate().scaleX(1f).scaleY(1f).setDuration(220)
                                .setInterpolator(
                                        new android.view.animation.OvershootInterpolator(2.4f))
                                .start();
                    }
                }).start();
    }

    /** 所有按钮统一弹性按压：按下缩小+触感，松手弹簧回弹（不拦截点击）。 */
    private void elasticTouch(final View v) {
        v.setOnTouchListener(new View.OnTouchListener() {
            public boolean onTouch(View view, android.view.MotionEvent e) {
                if (!motionOn) return false;
                int a = e.getActionMasked();
                if (a == android.view.MotionEvent.ACTION_DOWN) {
                    view.performHapticFeedback(
                            android.view.HapticFeedbackConstants.VIRTUAL_KEY);
                    view.animate().scaleX(0.94f).scaleY(0.94f).setDuration(80)
                            .setInterpolator(new DecelerateInterpolator(1.5f)).start();
                } else if (a == android.view.MotionEvent.ACTION_UP
                        || a == android.view.MotionEvent.ACTION_CANCEL) {
                    view.animate().scaleX(1f).scaleY(1f).setDuration(240)
                            .setInterpolator(
                                    new android.view.animation.OvershootInterpolator(2.4f))
                            .start();
                }
                return false;
            }
        });
    }

    // =============================================================== 偏好

    private void loadUiPrefs() {
        SharedPreferences sp = getSharedPreferences(PREF_UI, MODE_PRIVATE);
        blurOn = sp.getBoolean(PREF_BLUR, true);
        motionOn = sp.getBoolean(PREF_MOTION, true);
    }

    private void applyUiPref(String key, boolean value) {
        SharedPreferences sp = getSharedPreferences(PREF_UI, MODE_PRIVATE);
        sp.edit().putBoolean(key, value).apply();
        if (PREF_BLUR.equals(key)) {
            blurOn = value;
            applyBlurPref();
        } else if (PREF_MOTION.equals(key)) {
            motionOn = value;
        }
    }

    private void applyBlurPref() {
        if (topBar == null || tabBar == null) return;
        topBar.setSolidMode(!blurOn);
        tabBar.setSolidMode(!blurOn);
        if (blurOn) refreshBarsSoon();
    }

    // =============================================================== 逻辑

    private List<String> enabledIds() {
        String cfg = RootEnv.read(this, "config.md");
        List<String> ids = new ArrayList<String>();
        String[][] map = {
                {"trash1", "清理垃圾"}, {"scan", "扫描清理"}, {"empty", "清理空文件"},
                {"f2fs", "清理脏块"}, {"logcat", "logcat清理"}, {"app", "应用缓存清理"},
                {"system", "系统缓存清理"}, {"wx", "微信清理"}, {"qq", "QQ清理"},
                {"sjk", "数据库优化"}, {"dy", "短视频清理"}, {"dex2", "自动编译"},
                {"guilei", "文件归类"}, {"mover", "文件归档"}, {"apkclean", "安装包清理"},
                {"thumbclean", "缩略图清理"}, {"dbvacuum", "数据库瘦身"},
                {"memtrim", "内存整理"}, {"emptydir", "空文件夹清理"},
                {"logfiles", "日志文件清理"}
        };
        for (String[] m : map) {
            String v = valueOf(cfg, m[1]);
            if (v.isEmpty()) v = "1";
            if ("1".equals(v)) ids.add(m[0]);
        }
        return ids;
    }

    private boolean requireRoot() {
        if (rootOk) return true;
        toast("未检测到 ROOT，先重新检测");
        appendLog("✘ 未检测到 ROOT：请在 root 管理器中授权 adgod 后点顶栏重新检测");
        checkRootAsync();
        return false;
    }

    private void confirmAll() {
        if (!requireRoot()) return;
        final List<String> ids = enabledIds();
        if (ids.isEmpty()) {
            toast("配置里没有开启任何任务");
            return;
        }
        dark("一键清理", "将执行 " + ids.size() + " 项已开启的任务。\n清理不可撤销，是否继续？",
                "全部开始", new Runnable() {
                    public void run() { runAll(ids.toArray(new String[0])); }
                });
    }

    private void confirmTask(final String id, String label) {
        if (!requireRoot()) return;
        dark(label, "将立即执行「" + label + "」。\n清理不可撤销，是否继续？", "开始", new Runnable() {
            public void run() { runTask(id, titleOf(id)); }
        });
    }

    private void runTask(final String id, final String label) {
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("▶ " + label + "  " + now());
        final long t0 = System.currentTimeMillis();
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = Cleaner.run(MainActivity.this, id);
                long ms = System.currentTimeMillis() - t0;
                long[] st = Cleaner.parseStats(r.combined());
                accumulate(st[0], st[1]);
                lastDurationMs = ms;
                appendLog("✔ " + label + "  退出码=" + r.exit + "  耗时=" + ms + "ms  " + now());
                Notifier.maybeNotify(MainActivity.this, "adgod 清理完成",
                        label + "：清理 " + st[0] + " 项，释放 " + human(st[1]));
                String body = r.combined().trim();
                if (body.length() > 0) appendLog(clip(body, 2500));
                setBusy(false);
                ui.post(refreshStatsTask);
            }
        }, "task-" + id).start();
    }

    /** 分析：走 estimateScript 只报告，结果进日志，不计入已清理统计。 */
    private void runAnalysis(final String id, final String label) {
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("◎ 分析 " + label + "（只报告）  " + now());
        final long t0 = System.currentTimeMillis();
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = RootShell.run(
                        Cleaner.estimateScript(MainActivity.this, id), 240000L);
                long ms = System.currentTimeMillis() - t0;
                lastDurationMs = ms;
                String body = r.combined().trim();
                if (body.length() > 0) appendLog(clip(body, 6000));
                appendLog("◎ 分析完成 " + label + "  耗时=" + ms + "ms  " + now());
                setBusy(false);
                ui.post(refreshStatsTask);
            }
        }, "analysis-" + id).start();
    }

    private void runAll(final String[] ids) {
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("▶▶ 一键清理开始（" + ids.length + " 项）  " + now());
        final long t0 = System.currentTimeMillis();
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = Cleaner.runAllOnce(MainActivity.this, ids);
                long ms = System.currentTimeMillis() - t0;
                long[] st = Cleaner.parseStats(r.combined());
                accumulate(st[0], st[1]);
                lastDurationMs = ms;
                String body = r.combined().trim();
                if (body.length() > 0) appendLog(clip(body, 6000));
                appendLog("✔✔ 一键清理完成  退出码=" + r.exit + "  耗时=" + ms + "ms  " + now());
                Notifier.maybeNotify(MainActivity.this, "adgod 一键清理完成",
                        ids.length + " 项任务：清理 " + st[0] + " 项，释放 " + human(st[1]));
                setBusy(false);
                ui.post(refreshStatsTask);
            }
        }, "run-all").start();
    }

    private void setBusy(final boolean busy) {
        running = busy;
        ui.post(new Runnable() {
            public void run() {
                if (busyBar != null) busyBar.setVisibility(busy ? View.VISIBLE : View.GONE);
                if (ring != null) ring.setSpinning(busy);
                if (heroHint != null) {
                    heroHint.setText(busy ? "正在执行，完成前请勿离开" : "就绪");
                    heroHint.setTextColor(busy ? ACCENT : MUTED);
                }
                if (runBtn != null) {
                    runBtn.setText(busy ? "处理中…" : "开始一键清理");
                    runBtn.setEnabled(!busy);
                    runBtn.setAlpha(busy ? 0.72f : 1f);
                    runBtn.setContentDescription(busy
                            ? "正在执行清理，请稍候"
                            : "开始一键清理，将执行已开启的全部任务");
                }
            }
        });
    }

    /** 累计统计跨会话保存；config.md「统计清零=1」时清零一次并自动改回 0。 */
    private void loadStats() {
        SharedPreferences sp = getSharedPreferences(PREF_UI, MODE_PRIVATE);
        String cfg = RootEnv.read(this, "config.md");
        if ("1".equals(valueOf(cfg, "统计清零"))) {
            totalItems = 0;
            totalBytes = 0;
            sp.edit().putLong("total_items", 0).putLong("total_bytes", 0).apply();
            RootEnv.write(this, "config.md",
                    cfg.replaceAll("(?m)^统计清零=1", "统计清零=0"));
        } else {
            totalItems = sp.getLong("total_items", 0);
            totalBytes = sp.getLong("total_bytes", 0);
        }
    }

    private void accumulate(final long n, final long b) {
        totalItems += n;
        totalBytes += b;
        getSharedPreferences(PREF_UI, MODE_PRIVATE).edit()
                .putLong("total_items", totalItems)
                .putLong("total_bytes", totalBytes).apply();
        ui.post(new Runnable() {
            public void run() {
                if (heroNum != null) {
                    long from = 0;
                    try { from = Long.parseLong(heroNum.getText().toString()); }
                    catch (Throwable ignored) {}
                    if (motionOn && from != totalItems) {
                        android.animation.ValueAnimator va =
                                android.animation.ValueAnimator.ofFloat(from, totalItems);
                        va.setDuration(650);
                        va.setInterpolator(new DecelerateInterpolator(1.6f));
                        va.addUpdateListener(new android.animation.ValueAnimator
                                .AnimatorUpdateListener() {
                            public void onAnimationUpdate(
                                    android.animation.ValueAnimator a) {
                                heroNum.setText(String.valueOf(
                                        Math.round((Float) a.getAnimatedValue())));
                            }
                        });
                        va.start();
                    } else {
                        heroNum.setText(String.valueOf(totalItems));
                    }
                }
                if (heroBytes != null) heroBytes.setText(human(totalBytes));
                if (statBytes != null) statBytes.setText(human(totalBytes));
            }
        });
    }

    private static String human(long b) {
        if (b < 1024) return b + " B";
        if (b < 1024L * 1024) return String.format(Locale.US, "%.1f KB", b / 1024.0);
        if (b < 1024L * 1024 * 1024) return String.format(Locale.US, "%.1f MB", b / 1048576.0);
        return String.format(Locale.US, "%.2f GB", b / 1073741824.0);
    }

    private static String duration(long ms) {
        if (ms < 1000) return ms + " ms";
        if (ms < 60000) return String.format(Locale.US, "%.1f s", ms / 1000.0);
        long m = ms / 60000;
        long s = (ms % 60000) / 1000;
        return m + " 分 " + s + " 秒";
    }

    private void appendLog(final String s) {
        ui.post(new Runnable() {
            public void run() {
                fullLog = fullLog + s + "\n";
                if (fullLog.length() > 24000) fullLog = fullLog.substring(fullLog.length() - 24000);
                if (logView != null) {
                    logView.setText(fullLog);
                    updateLogMeta();
                    setLogEmptyState(false);
                    scrollLogToBottom();
                }
            }
        });
    }

    private String titleOf(String id) {
        for (String[] t : Cleaner.TASKS) if (t[0].equals(id)) return t[1];
        return id;
    }

    private void checkRootAsync() {
        setRootState(0);
        new Thread(new Runnable() {
            public void run() {
                final boolean ok = RootShell.hasRoot();
                rootOk = ok;
                ui.post(new Runnable() {
                    public void run() { setRootState(ok ? 1 : 2); }
                });
                if (!ok) appendLog("✘ 未检测到 root：请确认已在 root 管理器中授权本应用");
            }
        }, "root-check").start();
    }

    // =============================================================== 弹窗

    private void dark(String title, String msg, String okText, final Runnable onOk) {
        AlertDialog d = new AlertDialog.Builder(this).create();
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        int p = dp(G20);
        box.setPadding(p, p, p, dp(G8));
        box.setBackground(Blur.glass(0xFF17130A, 0x33E8C874, dpf(22)));

        TextView t = tv(title, 15, TEXT, true);
        TextView m = tv(msg, 12, SUB, false);
        m.setLineSpacing(dpf(3), 1f);
        box.addView(t);
        box.addView(m, top(G8));

        LinearLayout btns = new LinearLayout(this);
        btns.setOrientation(LinearLayout.HORIZONTAL);

        TextView cancel = tv("取消", 13, SUB, true);
        cancel.setGravity(Gravity.CENTER);
        cancel.setMinimumHeight(dp(48));
        cancel.setBackground(Blur.glass(0x0DFFFFFF, 0x1FFFFFFF, dpf(14)));
        cancel.setContentDescription("取消");
        elasticTouch(cancel);

        TextView ok = tv(okText, 13, 0xFF1A1405, true);
        ok.setGravity(Gravity.CENTER);
        ok.setMinimumHeight(dp(48));
        ok.setBackground(primaryBg());
        ok.setContentDescription(okText);
        elasticTouch(ok);

        LinearLayout.LayoutParams l1 = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        l1.rightMargin = dp(G4);
        LinearLayout.LayoutParams l2 = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1);
        l2.leftMargin = dp(G4);
        btns.addView(cancel, l1);
        btns.addView(ok, l2);
        box.addView(btns, top(G16));

        d.setView(box);
        d.setCanceledOnTouchOutside(true);
        final AlertDialog dd = d;
        cancel.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { dd.dismiss(); }
        });
        ok.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) { dd.dismiss(); onOk.run(); }
        });
        d.show();
        Window win = d.getWindow();
        if (win != null) {
            win.setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(0x00000000));
            win.setLayout((int) (getResources().getDisplayMetrics().widthPixels * 0.88f),
                    ViewGroup.LayoutParams.WRAP_CONTENT);
        }
    }

    private void showRuleDoc() {
        final String[] names = RootEnv.displayNames().toArray(new String[0]);
        final String[] items = new String[names.length + 1];
        items[0] = "总览：怎么用";
        for (int i = 0; i < names.length; i++) items[i + 1] = names[i];
        new AlertDialog.Builder(this)
                .setTitle("规则说明")
                .setItems(items, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int which) {
                        String text = which == 0 ? RuleDoc.intro() : RuleDoc.docFor(items[which]);
                        showText(items[which], text);
                    }
                }).show();
    }

    private void showText(String title, String text) {
        AlertDialog d = new AlertDialog.Builder(this).create();
        ScrollView sv = new ScrollView(this);
        TextView t = tv(text, 11.5f, 0xFFEDE3C8, false);
        t.setLineSpacing(dpf(4), 1f);
        t.setTextIsSelectable(true);
        int p = dp(G16);
        sv.setPadding(p, p, p, p);
        sv.addView(t);
        sv.setBackground(Blur.glass(0xFF17130A, 0x33E8C874, dpf(20)));
        d.setView(sv);
        d.setTitle(title);
        d.show();
        Window w = d.getWindow();
        if (w != null) {
            w.setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(0x00000000));
            w.setLayout((int) (getResources().getDisplayMetrics().widthPixels * 0.92f),
                    (int) (getResources().getDisplayMetrics().heightPixels * 0.7f));
        }
    }

    private void showConfigMenu() {
        final String[] names = RootEnv.displayNames().toArray(new String[0]);
        new AlertDialog.Builder(this)
                .setTitle("编辑配置文件")
                .setItems(names, new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int i) { editConfig(names[i]); }
                }).show();
    }

    private void editConfig(final String display) {
        final String name = RootEnv.fileNameOf(display);
        final EditText et = new EditText(this);
        et.setText(RootEnv.read(this, name));
        et.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        et.setTypeface(Typeface.MONOSPACE);
        et.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        et.setMinLines(12);
        et.setTextColor(TEXT);
        et.setBackground(Blur.glass(0x14FFFFFF, 0x22FFFFFF, dpf(14)));
        int p = dp(G12);
        et.setPadding(p, p, p, p);

        AlertDialog d = new AlertDialog.Builder(this)
                .setTitle(display)
                .setView(et)
                .setPositiveButton("保存", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dd, int w) {
                        boolean ok = RootEnv.write(MainActivity.this, name, et.getText().toString());
                        toast(ok ? "已保存 " + display : "保存失败");
                        appendLog((ok ? "✔ 保存 " : "✘ 保存失败 ") + display + "  " + now());
                        if (ok && "config.md".equals(name)) {
                            int n = AdgodScheduler.rescheduleAll(MainActivity.this);
                            appendLog("⏰ 定时任务已重新排程：" + n + " 个  " + now());
                            if (Notifier.enabled(MainActivity.this)
                                    && !Notifier.hasPermission(MainActivity.this)) {
                                requestNotifyPermission();
                            }
                        }
                    }
                })
                .setNegativeButton("取消", null)
                .setNeutralButton("重置此项", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface dd, int w) {
                        boolean ok = RootEnv.reset(MainActivity.this, name);
                        toast(ok ? "已重置 " + display : "重置失败");
                        appendLog((ok ? "✔ 重置 " : "✘ 重置失败 ") + display + "  " + now());
                        if ("config.md".equals(name)) AdgodScheduler.rescheduleAll(MainActivity.this);
                    }
                })
                .create();
        d.show();
        Window win = d.getWindow();
        if (win != null) win.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
    }

    private void resetAllConfig() {
        dark("恢复默认", "将覆盖全部 7 个配置文件的修改，是否继续？", "恢复", new Runnable() {
            public void run() {
                final int n = RootEnv.resetAll(MainActivity.this);
                AdgodScheduler.rescheduleAll(MainActivity.this);
                toast("已恢复 " + n + "/7 个配置");
                appendLog("✔ 恢复默认配置 " + n + "/7  " + now());
            }
        });
    }

    private void showCmdDialog() {
        if (!requireRoot()) return;
        final EditText et = new EditText(this);
        et.setHint("例如：pm list packages | grep tencent");
        et.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        et.setTypeface(Typeface.MONOSPACE);
        et.setTextColor(TEXT);
        et.setBackground(Blur.glass(0x14FFFFFF, 0x22FFFFFF, dpf(14)));
        int p = dp(G12);
        et.setPadding(p, p, p, p);

        new AlertDialog.Builder(this)
                .setTitle("自定义 ROOT 命令")
                .setView(et)
                .setPositiveButton("执行", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        final String cmd = et.getText().toString().trim();
                        if (cmd.length() == 0) { toast("请输入要执行的命令"); return; }
                        appendLog("▶ 自定义命令: " + cmd);
                        new Thread(new Runnable() {
                            public void run() {
                                RootShell.Result r = RootShell.run(cmd, 60000L);
                                appendLog("退出码=" + r.exit + "\n" + clip(r.combined(), 3000));
                            }
                        }, "cmd").start();
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void copyLog() {
        if (fullLog.length() == 0) { toast("暂无日志可复制"); return; }
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            cm.setPrimaryClip(ClipData.newPlainText("adgodLog",
                    fullLog));
            toast("日志已复制");
        } catch (Throwable t) {
            toast("复制失败");
        }
    }

    private void confirmClearLog() {
        dark("清空日志", "将删除本次会话的全部执行记录，是否继续？", "清空", new Runnable() {
            public void run() { clearLog(); }
        });
    }

    private void clearLog() {
        fullLog = "";
        logExpanded = false;
        if (logView != null) logView.setText("");
        applyLogState();
        updateLogMeta();
        setLogEmptyState(true);
        toast("日志已清空");
    }

    // =============================================================== 勾选处理

    /** 扫描可处理项 → 勾选框 → 只删勾选的。apk/旧文件/残留/重复共用。 */
    private void scanSelect(final String id, final String label) {
        if (!requireRoot()) return;
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("◎ 扫描可处理项 " + label + "  " + now());
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = RootShell.run(
                        Cleaner.scanListScript(MainActivity.this, id), 240000L);
                final List<String> paths = new ArrayList<String>();
                final List<String> labels = new ArrayList<String>();
                for (String line : r.combined().split("\n")) {
                    String[] parts = line.split("\t", 3);
                    if (parts.length != 3 || !"ADGOD_ITEM".equals(parts[0])) continue;
                    long sz = 0;
                    try { sz = Long.parseLong(parts[1].trim()); } catch (Throwable ignored) {}
                    paths.add(parts[2]);
                    labels.add(human(sz) + "  " + parts[2]);
                }
                setBusy(false);
                ui.post(new Runnable() {
                    public void run() {
                        if (paths.isEmpty()) {
                            toast(label + "：未发现可处理项");
                            appendLog("◎ " + label + " 未发现可处理项  " + now());
                            return;
                        }
                        showSelectDialog(id, label, paths, labels);
                    }
                });
            }
        }, "scan-select-" + id).start();
    }

    private void showSelectDialog(final String id, final String label,
                                  final List<String> paths, List<String> labels) {
        final boolean[] checked = new boolean[paths.size()];
        for (int i = 0; i < checked.length; i++) checked[i] = true;
        new AlertDialog.Builder(this)
                .setTitle(label + "（" + paths.size() + " 项，勾选才删）")
                .setMultiChoiceItems(labels.toArray(new String[0]), checked,
                        new DialogInterface.OnMultiChoiceClickListener() {
                            public void onClick(DialogInterface d, int which, boolean isChecked) {
                                checked[which] = isChecked;
                            }
                        })
                .setPositiveButton("删除所选", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        List<String> chosen = new ArrayList<String>();
                        for (int i = 0; i < paths.size(); i++) {
                            if (checked[i]) chosen.add(paths.get(i));
                        }
                        if (chosen.isEmpty()) { toast("未勾选任何项"); return; }
                        deleteSelected(id, label, chosen);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private void deleteSelected(final String id, final String label,
                                final List<String> chosen) {
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("▶ 处理 " + label + "（" + chosen.size() + " 项）  " + now());
        final long t0 = System.currentTimeMillis();
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = RootShell.run(Cleaner.deleteSelectedScript(
                        MainActivity.this, chosen, "corpse".equals(id) || "cachetop".equals(id)), 240000L);
                long[] st = Cleaner.parseStats(r.combined());
                accumulate(st[0], st[1]);
                lastDurationMs = System.currentTimeMillis() - t0;
                String body = r.combined().trim();
                if (body.length() > 0) appendLog(clip(body, 4000));
                appendLog("✔ 处理完成 " + label + "  " + now());
                Notifier.maybeNotify(MainActivity.this, "adgod 处理完成",
                        label + "：处理 " + st[0] + " 项，释放 " + human(st[1]));
                setBusy(false);
                ui.post(refreshStatsTask);
            }
        }, "delete-selected-" + id).start();
    }

    // =============================================================== 回收站 / 通知权限

    private void confirmTrashRestore() {
        if (!requireRoot()) return;
        dark("恢复回收站", "把回收站里的文件按索引移回原位置。\n原位置已有同名文件时会跳过，是否继续？",
                "恢复", new Runnable() {
                    public void run() { runTrashScript(Cleaner.trashRestoreScript(), "恢复回收站"); }
                });
    }

    private void confirmTrashEmpty() {
        if (!requireRoot()) return;
        dark("清空回收站", "永久删除回收站里的全部文件，不可撤销。是否继续？",
                "清空", new Runnable() {
                    public void run() { runTrashScript(Cleaner.trashEmptyScript(), "清空回收站"); }
                });
    }

    private void runTrashScript(final String script, final String label) {
        if (running) { toast("正在执行，请稍候"); return; }
        setBusy(true);
        appendLog("▶ " + label + "  " + now());
        new Thread(new Runnable() {
            public void run() {
                RootShell.Result r = RootShell.run(script, 120000L);
                String body = r.combined().trim();
                if (body.length() > 0) appendLog(clip(body, 3000));
                appendLog("✔ " + label + "完成  " + now());
                setBusy(false);
            }
        }, "trash").start();
    }

    private void requestNotifyPermission() {
        if (Notifier.hasPermission(this)) {
            toast(Notifier.enabled(this) ? "通知权限已授予，清理完成会通知"
                    : "通知权限已授予，但配置文件.md 里 通知=0");
            return;
        }
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 42);
        } else {
            toast("当前系统版本无需单独授予通知权限");
        }
    }

    // =============================================================== 工具

    private void refreshBarsSoon() {
        ui.removeCallbacks(refreshTask);
        ui.postDelayed(refreshTask, 48);
    }

    private final Runnable refreshTask = new Runnable() {
        public void run() {
            if (!blurOn) return;
            if (tabBar != null) tabBar.refresh();
            if (topBar != null) topBar.refresh();
        }
    };

    private static String valueOf(String text, String key) {
        if (text == null) return "";
        for (String raw : text.split("\n")) {
            String s = raw.trim();
            if (s.startsWith("#")) continue;
            int eq = s.indexOf('=');
            if (eq < 0) eq = s.indexOf('＝');
            if (eq < 0) continue;
            if (s.substring(0, eq).trim().equals(key)) return s.substring(eq + 1).trim();
        }
        return "";
    }

    private static String clip(String s, int max) {
        if (s == null) return "";
        return s.length() <= max ? s : s.substring(0, max) + "\n…(已截断)";
    }

    private static String now() {
        return new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
    }

    private void toast(String s) { Toast.makeText(this, s, Toast.LENGTH_SHORT).show(); }

    private int dp(int v) { return Blur.dp(this, v); }

    private float dpf(float v) { return Blur.dpf(this, v); }

    

    private static FrameLayout.LayoutParams match() {
        return new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT);
    }

    private static LinearLayout.LayoutParams weight(float w) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, w);
    }

    private static LinearLayout.LayoutParams top(int px) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = px;
        return p;
    }

    private static LinearLayout.LayoutParams full() {
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
    }

    private static LinearLayout.LayoutParams bottom(int px) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.bottomMargin = px;
        return p;
    }

    @Override
    public void onBackPressed() {
        if (currentTab != 0) switchTab(0, true);
        else super.onBackPressed();
    }
}