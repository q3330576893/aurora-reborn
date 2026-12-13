package com.aurora.reborn;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.nio.charset.Charset;
import java.util.concurrent.TimeUnit;

/**
 * root 命令执行器：一次性 su -c，不常驻 shell、不起 daemon、不联网。
 *
 * 本轮加固要点：
 *  1) 参数一律用 String[] 传递（new String[]{su, "-c", cmd} / {"/system/bin/sh","-c",cmd}），
 *     绝不 Runtime.exec(String) 拼整串 —— 空格、单双引号、换行、中文都不会被再解析一次。
 *  2) stdout 与 stderr 各起一条守护线程实时消费：管道缓冲区（约 64KB）写满时 su 会阻塞，
 *     只 waitFor 不读流是最常见的“清理卡死”原因。
 *  3) 输出按 byte[] 收集，最后 new String(bytes, UTF-8)：二进制安全，遇到 \0、截断的多字节
 *     序列也不会像 Reader 那样抛异常或提前断流。
 *  4) 单次采集上限 4MB，stdout + stderr 共享同一份预算；超出后仍然继续读（保证进程不阻塞），
 *     只是丢弃超出部分，并在文本尾部与 Result.truncated 上标记。
 *  5) 超时 → destroyForcibly()（API 24 没有此方法，反射探测失败时降级 destroy()）→
 *     有界等待回收（exitValue 触发回收器收尸）→ 关闭 stdin/stdout/stderr 三个 fd。
 *  6) su 不存在或无法启动 → code=-1，err 写明原因，不抛异常给 UI。
 *
 * 与旧实现的差异：之前用常驻 su 会话 + 哨兵行复用进程，省 fork，但哨兵会被命令自己的
 * 二进制输出误命中，超时后整条会话状态也不可信。Cleaner 的一键清理本来就把所有任务拼成
 * 一段脚本，单次 fork 可忽略，所以这里回到一次性执行，换来可预期的超时与零残留 fd。
 *
 * 兼容：run(String)、run(String,long)、runOnce(String,long)、rootCheck()、hasRoot()、
 * pathExists(String)、quote(String)、Result(int,String,String) 全部保留。
 */
public final class RootShell {

    private RootShell() {}

    private static final Charset UTF8 = Charset.forName("UTF-8");

    /** 非 root 直通 shell；与 su 一样只作为 argv[0]，不参与拼串。 */
    public static final String SH = "/system/bin/sh";

    /** 默认超时。 */
    public static final long DEFAULT_TIMEOUT_MS = 30000L;

    /** 单次采集上限：stdout + stderr 合计 4MB。 */
    public static final int MAX_CAPTURE_BYTES = 4 * 1024 * 1024;

    private static final int READ_CHUNK = 8192;
    private static final int KILL_WAIT_MS = 2000;
    private static final int DRAIN_JOIN_MS = 1500;

    /** su 的常见安装位置，按顺序探测。 */
    private static final String[] SU_CANDIDATES = {
            "/system/bin/su", "/system/xbin/su", "/sbin/su", "/su/bin/su",
            "/vendor/bin/su", "/system/sbin/su", "/data/local/bin/su", "/data/local/xbin/su"
    };

    /** which() 的默认搜索目录，不依赖进程环境变量。 */
    private static final String[] PATH_DIRS = {
            "/system/bin", "/system/xbin", "/sbin", "/su/bin", "/vendor/bin",
            "/system/sbin", "/data/local/bin", "/data/local/xbin"
    };

    // API 26 才有的 Process 方法；API 24 上反射失败 → 走降级实现。
    private static final Method M_WAIT_TIMEOUT =
            find(Process.class, "waitFor", new Class<?>[]{long.class, TimeUnit.class});
    private static final Method M_DESTROY_FORCIBLY =
            find(Process.class, "destroyForcibly", new Class<?>[0]);
    private static final Method M_IS_ALIVE =
            find(Process.class, "isAlive", new Class<?>[0]);
    private static final Method M_PID =
            find(Process.class, "pid", new Class<?>[0]);

    // ---------------------------------------------------------------- Result

    /** 执行结果。exit 约定：0 成功；-1 没有 su；-99 超时；-100 启动失败。 */
    public static final class Result {

        public static final int OK = 0;
        public static final int NO_SU = -1;
        public static final int TIMEOUT = -99;
        public static final int SPAWN_FAILED = -100;

        public final int exit;
        public final String out;
        public final String err;

        /** 是否因超时被强制终止。 */
        public final boolean timeout;
        /** 是否因超过 4MB 上限被截断。 */
        public final boolean truncated;
        /** 原始字节数（截断前）；异常路径下可能是 0。 */
        public final long outBytes;
        public final long errBytes;

        public Result(int exit, String out, String err) {
            this(exit, out, err, exit == TIMEOUT, false, 0L, 0L);
        }

        Result(int exit, String out, String err,
               boolean timeout, boolean truncated, long outBytes, long errBytes) {
            this.exit = exit;
            this.out = out == null ? "" : out;
            this.err = err == null ? "" : err;
            this.timeout = timeout;
            this.truncated = truncated;
            this.outBytes = outBytes;
            this.errBytes = errBytes;
        }

        public boolean ok() { return exit == OK; }

        /** 退出码别名，方便按 {code, out, err} 的写法取用。 */
        public int code() { return exit; }

        public String combined() {
            if (err.length() == 0) return out;
            if (out.length() == 0) return err;
            return out + "\n" + err;
        }
    }

    // ---------------------------------------------------------------- 采集

    /** 采集预算：stdout 与 stderr 共享 4MB。 */
    private static final class Budget {
        private final int limit;
        private int used;

        Budget(int limit) { this.limit = limit; }

        synchronized int take(int want) {
            int room = limit - used;
            if (room <= 0 || want <= 0) return 0;
            int got = want < room ? want : room;
            used += got;
            return got;
        }
    }

    /**
     * 单路管道消费者。
     * 读取永不停止（否则子进程会阻塞），只对“留存”做预算控制。
     */
    private static final class Drain extends Thread {

        private final InputStream in;
        private final Budget budget;
        private final ByteArrayOutputStream buf = new ByteArrayOutputStream(8192);

        private long total;
        private long dropped;
        private boolean truncated;

        Drain(String name, InputStream in, Budget budget) {
            super(name);
            this.in = in;
            this.budget = budget;
            setDaemon(true);
        }

        @Override
        public void run() {
            byte[] b = new byte[READ_CHUNK];
            try {
                int n;
                while ((n = in.read(b)) >= 0) {
                    if (n == 0) continue;
                    feed(b, n);
                }
            } catch (Throwable ignored) {
                // 进程被 kill 或读端被关闭：正常收尾
            } finally {
                closeQuietly(in);
            }
        }

        private synchronized void feed(byte[] b, int n) {
            total += n;
            int allow = budget.take(n);
            if (allow > 0) buf.write(b, 0, allow);
            if (allow < n) {
                truncated = true;
                dropped += (n - allow);
            }
        }

        synchronized long total() { return total; }

        synchronized boolean truncated() { return truncated; }

        synchronized String text() {
            String s = new String(buf.toByteArray(), UTF8);
            if (truncated) {
                s = s + "\n[输出已截断：累计 " + total + " 字节，超过上限 "
                        + MAX_CAPTURE_BYTES + " 字节（4MB），已丢弃 " + dropped + " 字节]";
            }
            return s;
        }
    }

    // ---------------------------------------------------------------- 执行

    /**
     * 以 root 执行命令。
     *
     * @param cmd       交给 su 的脚本内容（可以多行；原样作为一个 argv 元素传给 su -c）
     * @param timeoutMs 超时毫秒；&lt;=0 时用默认 30s
     */
    public static Result exec(String cmd, long timeoutMs) {
        if (cmd == null || cmd.length() == 0) {
            return new Result(Result.NO_SU, "", "命令为空");
        }
        if (timeoutMs <= 0) timeoutMs = DEFAULT_TIMEOUT_MS;
        String su = suPath();
        if (su.length() == 0) {
            return new Result(Result.NO_SU, "",
                    "未找到 su：设备未 root，或 su 未安装/未授权（检查 Magisk/KernelSU 的授权与 PATH）");
        }
        Result r = spawn(new String[]{su, "-c", cmd}, timeoutMs);
        if (r.exit == Result.SPAWN_FAILED) {
            // su 文件在、但 fork/exec 失败（被删、无执行权限、SELinux 拒绝等）：
            // 对上层统一按“没有可用的 su”处理，返回 -1 并保留具体原因。
            forgetSu();   // 换一个候选路径再试
            return new Result(Result.NO_SU, r.out, "无法启动 su：" + r.err,
                    false, r.truncated, r.outBytes, r.errBytes);
        }
        return r;
    }

    public static Result exec(String cmd) {
        return exec(cmd, DEFAULT_TIMEOUT_MS);
    }

    /**
     * 以 /system/bin/sh 执行（非 root 场景 / 本地探测用）。
     * 依然是 String[] 传参，不拼整串。
     */
    public static Result execSh(String cmd, long timeoutMs) {
        if (cmd == null || cmd.length() == 0) {
            return new Result(Result.NO_SU, "", "命令为空");
        }
        if (timeoutMs <= 0) timeoutMs = DEFAULT_TIMEOUT_MS;
        return spawn(new String[]{SH, "-c", cmd}, timeoutMs);
    }

    public static Result execSh(String cmd) {
        return execSh(cmd, DEFAULT_TIMEOUT_MS);
    }

    /** 只关心退出码的静默执行：输出读完即弃，不在内存里留副本。 */
    public static int execQuiet(String cmd) {
        return execQuiet(cmd, DEFAULT_TIMEOUT_MS);
    }

    public static int execQuiet(String cmd, long timeoutMs) {
        return exec(cmd, timeoutMs).exit;
    }

    /** 是否已拿到 root：su -c "id -u" 输出 0 才算。 */
    public static boolean isRoot() {
        Result r = exec("id -u", 6000L);
        if (r.exit != 0) return false;
        String s = r.out.trim();
        int nl = s.lastIndexOf('\n');
        if (nl >= 0) s = s.substring(nl + 1).trim();
        return "0".equals(s);
    }

    /** 命令的绝对路径；找不到返回空串（永不返回 null）。 */
    public static String which(String cmd) {
        if (cmd == null) return "";
        String local = whichInPath(cmd);
        if (local.length() > 0) return local;
        if (suPath().length() == 0) return "";
        Result r = exec("command -v " + quote(cmd) + " 2>/dev/null", 5000L);
        String[] lines = r.out.split("\n");
        for (String line : lines) {
            String s = line.trim();
            if (s.startsWith("/")) return s;
        }
        return "";
    }

    /** 不走 su，只在已知目录 + PATH 里找可执行文件。 */
    public static String whichInPath(String cmd) {
        if (cmd == null) return "";
        String name = cmd.trim();
        if (name.length() == 0) return "";
        if (name.indexOf('/') >= 0) return isExecutable(name) ? name : "";
        for (String dir : PATH_DIRS) {
            String p = dir + "/" + name;
            if (isExecutable(p)) return p;
        }
        String path = null;
        try { path = System.getenv("PATH"); } catch (Throwable ignored) {}
        if (path != null) {
            String[] parts = path.split(":");
            for (String dir : parts) {
                if (dir == null || dir.length() == 0) continue;
                String p = dir + "/" + name;
                if (isExecutable(p)) return p;
            }
        }
        return "";
    }

    /** su 可执行文件路径；不存在返回空串。 */
    public static String suPath() {
        String cached = suCache;
        if (cached != null) return cached;
        synchronized (SU_LOCK) {
            if (suCache != null) return suCache;
            String found = "";
            for (String cand : SU_CANDIDATES) {
                if (isExecutable(cand)) { found = cand; break; }
            }
            if (found.length() == 0) found = whichInPath("su");
            // 只缓存成功结果：用户可能稍后才在 Magisk 里授权
            if (found.length() > 0) suCache = found;
            return found;
        }
    }

    public static boolean suAvailable() { return suPath().length() > 0; }

    /** 清掉 su 路径缓存（授权状态变化、或启动失败换候选时调用）。 */
    public static void forgetSu() {
        synchronized (SU_LOCK) { suCache = null; }
    }

    private static volatile String suCache;
    private static final Object SU_LOCK = new Object();

    // ---------------------------------------------------------------- 兼容入口

    /** 兼容旧 API：以前是常驻会话，现在等价于 exec(script, timeoutMs)。 */
    public static Result run(String script) {
        return run(script, DEFAULT_TIMEOUT_MS);
    }

    public static Result run(String script, long timeoutMs) {
        return exec(script, timeoutMs);
    }

    /** 兼容旧 API：一次性执行，等价于 exec。 */
    public static Result runOnce(String script, long timeoutMs) {
        return exec(script, timeoutMs);
    }

    /** 兼容旧 API：id 输出（含 uid=0 时说明是 root）。 */
    public static Result rootCheck() {
        return exec("id", 6000L);
    }

    /** 兼容旧 API：id 里出现 uid=0 才算 root。 */
    public static boolean hasRoot() {
        Result r = rootCheck();
        if (r.exit != 0) return false;
        return r.out.contains("uid=0") || r.combined().contains("uid=0");
    }

    /** 兼容旧 API：路径是否存在。 */
    public static boolean pathExists(String path) {
        Result r = exec("[ -e " + quote(path) + " ] && echo YES || echo NO", 5000L);
        return r.combined().contains("YES");
    }

    /** 单引号转义，供拼 shell 片段的调用方使用。 */
    public static String quote(String s) {
        if (s == null) return "''";
        return "'" + s.replace("'", "'\\''") + "'";
    }

    // ---------------------------------------------------------------- 进程细节

    private static Result spawn(String[] argv, long timeoutMs) {
        Process p = null;
        Drain out = null;
        Drain err = null;
        Budget budget = new Budget(MAX_CAPTURE_BYTES);
        try {
            ProcessBuilder pb = new ProcessBuilder(argv);
            pb.redirectErrorStream(false);
            p = pb.start();

            out = new Drain("ar-su-out", p.getInputStream(), budget);
            err = new Drain("ar-su-err", p.getErrorStream(), budget);
            out.start();
            err.start();

            // 立即闭合子进程 stdin：命令若意外读 stdin，不该挂在我们的管道上
            closeQuietly(p.getOutputStream());

            boolean done = waitFor(p, timeoutMs);
            if (!done) {
                kill(p);
                join(out, DRAIN_JOIN_MS);
                join(err, DRAIN_JOIN_MS);
                String msg = "[超时] 命令超过 " + timeoutMs + "ms 未结束，已强制终止并回收"
                        + pidSuffix(p);
                return new Result(Result.TIMEOUT, out.text(), merge(msg, err.text()),
                        true, out.truncated() || err.truncated(), out.total(), err.total());
            }

            join(out, DRAIN_JOIN_MS);
            join(err, DRAIN_JOIN_MS);
            return new Result(exitCodeOf(p), out.text(), err.text(), false,
                    out.truncated() || err.truncated(), out.total(), err.total());

        } catch (IOException ioe) {
            return new Result(Result.SPAWN_FAILED,
                    out == null ? "" : out.text(), describe(ioe),
                    false, out != null && out.truncated(),
                    out == null ? 0L : out.total(), 0L);
        } catch (Throwable t) {
            return new Result(Result.SPAWN_FAILED,
                    out == null ? "" : out.text(), describe(t), false, false, 0L, 0L);
        } finally {
            if (p != null) {
                closeQuietly(p.getOutputStream());
                if (isAlive(p)) kill(p);
                // Drain 自己会关读端；这里再兜一次，保证异常路径也不泄漏 fd
                closeQuietly(p.getInputStream());
                closeQuietly(p.getErrorStream());
            }
        }
    }

    /** 有界等待；API 24 没有 waitFor(long,TimeUnit)，退化为轮询 exitValue()。 */
    private static boolean waitFor(Process p, long ms) {
        if (p == null) return true;
        if (M_WAIT_TIMEOUT != null) {
            try {
                Object r = M_WAIT_TIMEOUT.invoke(p, Long.valueOf(ms), TimeUnit.MILLISECONDS);
                return Boolean.TRUE.equals(r);
            } catch (Throwable ignored) {
                // 反射失败 → 降级
            }
        }
        long deadline = System.currentTimeMillis() + ms;
        while (System.currentTimeMillis() < deadline) {
            if (!isAlive(p)) return true;
            sleep(20);
        }
        return !isAlive(p);
    }

    private static boolean isAlive(Process p) {
        if (p == null) return false;
        if (M_IS_ALIVE != null) {
            try { return Boolean.TRUE.equals(M_IS_ALIVE.invoke(p)); }
            catch (Throwable ignored) { /* 降级 */ }
        }
        try {
            p.exitValue();
            return false;
        } catch (IllegalThreadStateException running) {
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    /**
     * 强制终止并回收：
     * destroyForcibly()（API 26+）→ 失败降级 destroy() → 有界等待 → exitValue() 触发收尸。
     */
    private static void kill(Process p) {
        if (p == null) return;
        boolean sent = false;
        if (M_DESTROY_FORCIBLY != null) {
            try { M_DESTROY_FORCIBLY.invoke(p); sent = true; }
            catch (Throwable ignored) { /* 降级 */ }
        }
        if (!sent) {
            try { p.destroy(); } catch (Throwable ignored) {}
        }
        long deadline = System.currentTimeMillis() + KILL_WAIT_MS;
        while (System.currentTimeMillis() < deadline && isAlive(p)) sleep(20);
        try { p.exitValue(); } catch (Throwable ignored) {}   // 触发回收，避免僵尸
    }

    private static int exitCodeOf(Process p) {
        if (p == null) return Result.SPAWN_FAILED;
        try {
            return p.exitValue();
        } catch (IllegalThreadStateException running) {
            return Result.SPAWN_FAILED;
        } catch (Throwable t) {
            return Result.SPAWN_FAILED;
        }
    }

    private static int pidOf(Process p) {
        if (p == null || M_PID == null) return -1;
        try {
            Object v = M_PID.invoke(p);
            if (v instanceof Integer) return ((Integer) v).intValue();
        } catch (Throwable ignored) {}
        return -1;
    }

    private static String pidSuffix(Process p) {
        int pid = pidOf(p);
        return pid > 0 ? "（pid=" + pid + "）" : "";
    }

    private static Method find(Class<?> cls, String name, Class<?>[] types) {
        try { return cls.getMethod(name, types); }
        catch (Throwable ignored) { return null; }
    }

    private static boolean isExecutable(String path) {
        if (path == null || path.length() == 0) return false;
        try {
            File f = new File(path);
            return f.isFile() && f.canExecute();
        } catch (Throwable ignored) {
            return false;
        }
    }

    private static void join(Thread t, long ms) {
        if (t == null) return;
        try { t.join(ms); } catch (Throwable ignored) {}
    }

    private static void sleep(long ms) {
        try { Thread.sleep(ms); }
        catch (InterruptedException ie) { Thread.currentThread().interrupt(); }
    }

    private static void closeQuietly(java.io.Closeable c) {
        if (c == null) return;
        try { c.close(); } catch (Throwable ignored) {}
    }

    private static void closeQuietly(OutputStream os) {
        if (os == null) return;
        try { os.close(); } catch (Throwable ignored) {}
    }

    private static String merge(String first, String second) {
        if (second == null || second.length() == 0) return first;
        if (first == null || first.length() == 0) return second;
        return first + "\n" + second;
    }

    private static String describe(Throwable t) {
        if (t == null) return "未知错误";
        String msg = t.getMessage();
        if (msg == null) msg = "";
        if (t instanceof IOException && msg.contains("Cannot run program")) {
            return "无法启动 su（设备未 root，或 su 未安装/未授权）: " + msg;
        }
        if (msg.contains("Permission denied")) {
            return "su 已执行但被拒绝（未授权或 SELinux 限制）: " + msg;
        }
        return t.getClass().getName() + (msg.length() == 0 ? "" : ": " + msg);
    }
}