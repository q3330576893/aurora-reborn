package com.adgod.app;

import android.content.Context;
import android.content.res.AssetManager;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.Charset;
import java.util.ArrayList;
import java.util.List;

/**
 * 配置仓库：7 份 .md 规则文件（纯本地，不联网、无 daemon）。
 *
 * 设计要点：
 *  1) 权威副本放在应用私有目录 filesDir/admin/，app 自己可读写，不依赖 root，改配置不会失败。
 *  2) 磁盘上统一用 ASCII 内部名（config.md / scan.md ...），界面用中文显示名；
 *     read/write/reset/fileNameOf 既接受内部名也接受显示名，displayNameOf 只接受内部名。
 *  3) 首次启动或文件缺失时从 assets/admin 释放；已有文件绝不覆盖，保留用户修改。
 *     旧版本若把文件存成了中文名，会自动把内容迁移到内部名，不丢编辑。
 *  4) 写入是原子的：先写独立临时文件并 fsync，再 rename 覆盖；失败返回 false，旧内容不受影响。
 *  5) 读取一律 UTF-8；文件为空或缺失时回退到 assets 里的内置默认，UI 永远不会拿到 null。
 *  6) 计算下发的配置文本会内联进 shell（不把路径交给 shell 去读），避开 SELinux 限制。
 */
public final class RootEnv {

    private RootEnv() {}

    /** assets 里的 ASCII 名 → 用户看到的中文名，顺序即默认顺序（保留旧字段）。 */
    public static final String[][] CONF = {
            {"config.md",          "配置文件.md"},
            {"dex2oat.md",         "Dex2oat.md"},
            {"file_sort.md",       "文件归类.md"},
            {"mounter_mover.md",   "MounterMover.md"},
            {"whitelist.md",       "白名单.md"},
            {"blacklist.md",       "黑名单.md"},
            {"scan.md",            "扫描规则.md"}
    };

    private static final Charset UTF8 = Charset.forName("UTF-8");

    /** 私有目录名：<filesDir>/admin。 */
    private static final String DIR_NAME = "admin";
    /** assets 里的目录前缀。 */
    private static final String ASSET_DIR = "admin/";
    /** 原子写的临时后缀。 */
    private static final String TMP_SUFFIX = ".tmp";
    /** 单个配置文件的读取上限，防止异常大文件撑爆内存。 */
    private static final int MAX_FILE_BYTES = 8 * 1024 * 1024;

    // ------------------------------------------------------------ 路径与命名

    /** 配置目录（不存在则创建）。 */
    public static File dir(Context c) {
        if (c == null) return new File(DIR_NAME);
        File d = new File(c.getFilesDir(), DIR_NAME);
        if (!d.isDirectory()) {
            try { d.mkdirs(); } catch (Throwable ignored) {}
        }
        return d;
    }

    /**
     * 中文显示名 → 内部文件名（ASCII）。
     * 内部名、去掉 .md 的简写、带路径前缀的写法都能识别；未知名字原样返回。
     */
    public static String fileNameOf(String display) {
        if (display == null || display.length() == 0) return "";
        return resolveName(display);
    }

    /** 内部名 → 中文显示名；未知名字原样返回。 */
    public static String displayNameOf(String internal) {
        if (internal == null || internal.length() == 0) return "";
        String n = baseName(internal);
        for (String[] p : CONF) if (p[0].equals(n)) return p[1];
        return internal;
    }

    /** 是否是内置的 7 份配置之一。 */
    public static boolean isKnown(String name) {
        if (name == null || name.length() == 0) return false;
        String n = resolveName(name);
        for (String[] p : CONF) if (p[0].equals(n)) return true;
        return false;
    }

    /**
     * 归一化名字：
     *  1) 只取最后一段（挡掉 a/b、..\..\ 之类的穿越写法）；
     *  2) 识别显示名 / 内部名 / 大小写差异 / 省略 .md 的简写；
     *  3) 未知名字原样返回（旧 API 允许自定义文件名）。
     */
    private static String resolveName(String name) {
        if (name == null || name.length() == 0) return "";
        String d = baseName(name);
        if (d.length() == 0) return "";
        for (String[] p : CONF) {
            if (p[1].equals(d) || p[0].equalsIgnoreCase(d)) return p[0];
        }
        if (!(d.length() >= 3 && d.charAt(d.length() - 1) == 'd'
                && d.charAt(d.length() - 2) == 'm' && d.charAt(d.length() - 3) == '.')) {
            for (String[] p : CONF) {
                if (p[0].equalsIgnoreCase(d + ".md")) return p[0];
            }
        }
        return d;
    }

    /** 取路径最后一段，拒绝 . / .. 。 */
    private static String baseName(String raw) {
        String s = raw == null ? "" : raw.trim();
        int cut = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\'));
        if (cut >= 0) s = s.substring(cut + 1);
        if (s.length() == 0 || ".".equals(s) || "..".equals(s)) return "";
        if (s.indexOf("..") >= 0) return "";
        return s;
    }

    // ------------------------------------------------------------ 生命周期

    private static final Object ENSURE_LOCK = new Object();
    private static volatile boolean ensureStarted;
    private static volatile boolean ensureDone;

    /**
     * 首次运行/补齐缺失：assets/admin 里有的，私有目录没有（或为空）才释放。
     * 已存在的文件不覆盖，用户改过的内容保留。
     *
     * @return 本次真正写入的份数（0 表示全部已存在）
     */
    public static synchronized int ensureAll(Context c) {
        File d = dir(c);
        int n = 0;
        for (String[] pair : CONF) {
            File target = new File(d, pair[0]);
            if (target.isFile() && target.length() > 0) continue;

            adoptLegacy(d, pair);   // 旧版中文名文件 → 迁移内容
            if (target.isFile() && target.length() > 0) continue;

            byte[] def = readAssetBytes(c, pair[0]);
            if (def != null && def.length > 0 && writeFileBytes(target, def)) n++;
        }
        return n;
    }

    /**
     * 在后台线程释放缺失的默认配置，避免首次启动在主线程执行 7 次 fsync。
     * 每进程只启动一次；执行任务的入口在读取配置前通过 awaitEnsure() 等待完成。
     */
    public static void ensureAllAsync(Context c) {
        if (c == null) return;
        synchronized (ENSURE_LOCK) {
            if (ensureStarted) return;
            ensureStarted = true;
        }
        Thread t = new Thread(() -> {
            try {
                ensureAll(c);
            } catch (Throwable ignored) {
            } finally {
                ensureDone = true;
                synchronized (ENSURE_LOCK) { ENSURE_LOCK.notifyAll(); }
            }
        }, "adgod-config-init");
        t.setDaemon(true);
        t.start();
    }

    /** 若后台默认配置尚未释放完成则等待；仅后台任务线程调用。 */
    private static void awaitEnsure(long timeoutMs) {
        if (!ensureStarted || ensureDone) return;
        long deadline = System.nanoTime() + timeoutMs * 1_000_000L;
        synchronized (ENSURE_LOCK) {
            while (!ensureDone) {
                long leftMs = (deadline - System.nanoTime()) / 1_000_000L;
                if (leftMs <= 0L) return;
                try {
                    ENSURE_LOCK.wait(leftMs);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }
    }

    /** 旧版本可能把配置存成中文名：内部名缺失时把内容迁过来，不丢用户编辑。 */
    private static void adoptLegacy(File d, String[] pair) {
        File legacy = new File(d, pair[1]);
        if (!legacy.isFile() || legacy.length() == 0) return;

        File target = new File(d, pair[0]);
        if (target.isFile() && target.length() > 0) return;

        if (legacy.renameTo(target)) return;
        byte[] data = readFileBytes(d, pair[1]);
        if (data != null && writeFileBytes(target, data) && target.length() > 0) {
            try { legacy.delete(); } catch (Throwable ignored) {}
        }
    }

    /**
     * 用 assets 覆盖全部 7 份（危险操作：用户改动会丢，调用方必须二次确认）。
     *
     * @return 恢复成功的份数
     */
    public static synchronized int resetAll(Context c) {
        File d = dir(c);
        int n = 0;
        for (String[] pair : CONF) {
            File target = new File(d, pair[0]);
            byte[] def = readAssetBytes(c, pair[0]);
            if (def != null && def.length > 0 && writeFileBytes(target, def)) n++;
        }
        return n;
    }

    /** 恢复单份默认。 */
    public static boolean reset(Context c, String name) {
        String internal = resolveName(name);
        if (internal.length() == 0) return false;
        byte[] def = readAssetBytes(c, internal);
        if (def == null || def.length == 0) return false;
        return writeFileBytes(new File(dir(c), internal), def);
    }

    // ------------------------------------------------------------ 读

    /**
     * 读配置：私有目录存在则读它，否则回落 assets 内置默认。
     * 参数可以是显示名或内部名。永远不返回 null。
     */
    public static String read(Context c, String name) {
        if (c == null) return "";
        String internal = resolveName(name);
        if (internal.length() == 0) return "";
        byte[] data = readFileBytes(dir(c), internal);
        if (data == null || data.length == 0) data = readAssetBytes(c, internal);
        return decode(data);
    }

    /** 仅载入编辑草稿，不创建私有目录、不覆盖已保存配置；读取失败返回 null。 */
    static String defaultForEdit(Context c, String name) {
        String internal = resolveName(name);
        if (c == null || !isKnown(internal)) return null;
        byte[] data = readAssetBytes(c, internal);
        if (data == null || data.length == 0) return null;
        return decode(data);
    }

    /** 执行任务时不能用默认规则代替读取失败的用户配置，尤其是白名单和回收站。 */
    static String readForTask(Context c, String name) {
        String internal = resolveName(name);
        if (c == null || !isKnown(internal)) throw new IllegalArgumentException("配置文件无效");
        awaitEnsure(5000L);
        File d = dir(c);
        byte[] data = readFileBytes(d, internal);
        if (data == null || data.length == 0) throw new IllegalStateException("读取配置失败：" + displayNameOf(internal));
        return decode(data);
    }

    // ------------------------------------------------------------ 写

    /**
     * 写配置（原子）：写 .tmp → fsync → rename 覆盖。
     * 失败返回 false，原文件保持不动。
     */
    public static boolean write(Context c, String name, String content) {
        String internal = resolveName(name);
        if (internal.length() == 0) return false;
        return writeFileBytes(new File(dir(c), internal), encode(content));
    }

    /** 7 份配置的中文显示名列表（顺序与 CONF 一致）。 */
    public static List<String> displayNames() {
        List<String> l = new ArrayList<String>();
        for (String[] p : CONF) l.add(p[1]);
        return l;
    }

    // ------------------------------------------------------------ io

    /** 字符串 → 无 BOM 的 UTF-8 字节。 */
    private static byte[] encode(String text) {
        String s = text == null ? "" : text;
        if (s.length() > 0 && s.charAt(0) == '\uFEFF') s = s.substring(1);   // 去掉手贴的 BOM
        return s.getBytes(UTF8);
    }

    /** 字节 → 字符串，容忍文件里残留的 BOM。 */
    private static String decode(byte[] data) {
        if (data == null || data.length == 0) return "";
        int off = 0;
        if (data.length >= 3
                && (data[0] & 0xFF) == 0xEF
                && (data[1] & 0xFF) == 0xBB
                && (data[2] & 0xFF) == 0xBF) {
            off = 3;
        }
        return off == 0 ? new String(data, UTF8) : new String(data, off, data.length - off, UTF8);
    }

    private static byte[] readAssetBytes(Context c, String name) {
        if (name == null || name.length() == 0) return null;
        InputStream in = null;
        try {
            AssetManager am = c.getAssets();
            in = am.open(ASSET_DIR + name);
            return readAll(in);
        } catch (Throwable t) {
            return null;
        } finally {
            closeQuietly(in);
        }
    }

    private static byte[] readFileBytes(File dir, String name) {
        if (name == null || name.length() == 0) return null;
        File f = new File(dir, name);
        if (!f.isFile()) return null;
        FileInputStream in = null;
        try {
            long flen = f.length();
            if (flen > MAX_FILE_BYTES) return null;
            in = new FileInputStream(f);
            if (flen == 0L) return readAll(in);
            // 按文件长度一次分配，常规路径零拷贝；并发缩小/变大时仍保持原语义与 8MB 上限。
            byte[] data = new byte[(int) flen];
            int off = 0;
            while (off < data.length) {
                int n = in.read(data, off, data.length - off);
                if (n < 0) break;
                if (n == 0) continue;
                off += n;
            }
            if (off < data.length) return java.util.Arrays.copyOf(data, off);
            int extra = in.read();
            if (extra < 0) return data;
            int cap = (int) Math.min((long) MAX_FILE_BYTES, (long) data.length + 8192L);
            ByteArrayOutputStream bo = new ByteArrayOutputStream(cap);
            bo.write(data, 0, data.length);
            int total = data.length;
            bo.write(extra);
            total++;
            if (total > MAX_FILE_BYTES) throw new java.io.IOException("配置文件过大");
            int n;
            while ((n = in.read(data)) >= 0) {
                if (n == 0) continue;
                total += n;
                if (total > MAX_FILE_BYTES) throw new java.io.IOException("配置文件过大");
                bo.write(data, 0, n);
            }
            return bo.toByteArray();
        } catch (Throwable t) {
            return null;
        } finally {
            closeQuietly(in);
        }
    }

    private static byte[] readAll(InputStream in) throws java.io.IOException {
        ByteArrayOutputStream bo = new ByteArrayOutputStream(8192);
        byte[] b = new byte[8192];
        int total = 0;
        int n;
        while ((n = in.read(b)) >= 0) {
            if (n == 0) continue;
            total += n;
            if (total > MAX_FILE_BYTES) throw new java.io.IOException("配置文件过大");
            bo.write(b, 0, n);
        }
        return bo.toByteArray();
    }

    /**
     * 原子写：独立临时文件写完 fsync 再 rename。
     * Linux 上 rename(2) 覆盖同名文件是原子的，读者要么看到旧内容要么看到新内容。
     */
    private static synchronized boolean writeFileBytes(File f, byte[] data) {
        if (f == null || data == null || data.length > MAX_FILE_BYTES) return false;
        File parent = f.getParentFile();
        if (parent != null && !parent.isDirectory()) {
            try { if (!parent.mkdirs()) return false; } catch (Throwable t) { return false; }
        }

        File tmp = null;
        try {
            tmp = File.createTempFile("admin-", TMP_SUFFIX, parent);
            try (FileOutputStream out = new FileOutputStream(tmp)) {
                out.write(data);
                out.getFD().sync();
            }
            if (!tmp.renameTo(f)) return false;
            tmp = null;
            return true;
        } catch (java.io.IOException | SecurityException e) {
            return false;
        } finally {
            if (tmp != null) try { tmp.delete(); } catch (SecurityException ignored) {}
        }
    }

    private static void closeQuietly(java.io.Closeable c) {
        if (c == null) return;
        try { c.close(); } catch (Throwable ignored) {}
    }
}
