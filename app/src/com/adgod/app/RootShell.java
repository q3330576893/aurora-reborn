package com.adgod.app;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Method;
import java.nio.charset.Charset;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.locks.ReentrantLock;

/**
 * root 命令执行器：一次性 su -c，不常驻 shell、不起 daemon、不联网。
 *
 * 本轮加固要点：
 *  1) 参数一律用 String[] 传递，绝不 Runtime.exec(String) 拼整串 —— 空格、单双引号、换行、中文都不会被再解析一次。
 *     脚本内容写入临时文件，su 只接收短小的 "sh <file>" 命令，避免 "Argument list too long"。
 *  2) stdout 与 stderr 各起一条守护线程实时消费：管道缓冲区（约 64KB）写满时 su 会阻塞，
 *     只 waitFor 不读流是最常见的“清理卡死”原因。
 *  3) 输出按 byte[] 收集，最后 new String(bytes, UTF-8)：二进制安全，遇到 \0、截断的多字节
 *     序列也不会像 Reader 那样抛异常或提前断流。
 *  4) 单次采集上限 4MB，stdout + stderr 共享同一份预算；超出后仍然继续读（保证进程不阻塞），
 *     只是丢弃超出部分，并在文本尾部与 Result.truncated 上标记。
 *  5) 超时 → destroyForcibly() →
 *     有界等待回收（exitValue 触发回收器收尸）→ 关闭 stdin/stdout/stderr 三个 fd。
 *  6) su 不存在或无法启动 → code=-1，err 写明原因，不抛异常给 UI。
 *
 * 与旧实现的差异：之前用常驻 su 会话 + 哨兵行复用进程，省 fork，但哨兵会被命令自己的
 * 二进制输出误命中，超时后整条会话状态也不可信。Cleaner 的一键清理本来就把所有任务拼成
 * 一段脚本，单次 fork 可忽略，所以这里回到一次性执行，换来可预期的超时与零残留 fd。
 *
 * 入口：exec/run(String)、run(String,long)、hasRoot()、quote(String)、Result(int,String,String)。
 */
public final class RootShell {

    private RootShell() {}

    private static final Charset UTF8 = Charset.forName("UTF-8");

    /** 默认超时。 */
    public static final long DEFAULT_TIMEOUT_MS = 30000L;

    /** 单次采集上限：stdout + stderr 合计 4MB。 */
    public static final int MAX_CAPTURE_BYTES = 4 * 1024 * 1024;

    private static final int READ_CHUNK = 8192;
    private static final int KILL_WAIT_MS = 2000;
    private static final int DRAIN_JOIN_MS = 1500;

    /** whichInPath() 的默认搜索目录，不依赖进程环境变量。 */
    private static final String[] PATH_DIRS = {
            "/system/bin", "/system/xbin", "/sbin", "/su/bin", "/vendor/bin",
            "/system/sbin", "/data/local/bin", "/data/local/xbin"
    };

    private static final Method M_PID =
            find(Process.class, "pid", new Class<?>[0]);

    // ---------------------------------------------------------------- Result

    /** 执行结果。exit 约定：0 成功；-1 没有 su；-99 超时；-100 启动失败；-101 中断。 */
    public static final class Result {

        public static final int OK = 0;
        public static final int NO_SU = -1;
        public static final int TIMEOUT = -99;
        public static final int SPAWN_FAILED = -100;
        public static final int INTERRUPTED = -101;

        public final int exit;
        public final String out;
        public final String err;

        /** 是否因超时被强制终止。 */
        public final boolean timeout;
        /** 输出超限、读取失败或未完全排空。 */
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
        private volatile boolean complete;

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
                complete = true;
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

        synchronized boolean truncated() { return truncated || !complete; }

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
        EXEC_LOCK.lock();
        try {
            return execRaw(cmd, timeoutMs);
        } finally {
            EXEC_LOCK.unlock();
        }
    }

    /** 实际执行体：公共入口 exec 已持有串行锁；isRoot 的只读探测直接调用以不阻塞在长任务后。 */
    private static Result execRaw(String cmd, long timeoutMs) {
        if (cmd == null || cmd.length() == 0) {
            return new Result(Result.NO_SU, "", "命令为空");
        }
        if (timeoutMs <= 0) timeoutMs = DEFAULT_TIMEOUT_MS;
        String su = suPath();
        if (su.length() == 0) {
            return new Result(Result.NO_SU, "",
                    "未找到 su：设备未 root，或 su 未安装/未授权（检查 Magisk/KernelSU 的授权与 PATH）");
        }
        // 不把整段脚本作为 su 的 argv 传入：超长脚本会触发 "Argument list too long" (E2BIG)。
        // 统一写入临时脚本文件，su 只接收短小的 "sh <file>" 命令，再由 sh 执行文件内容。
        java.io.File tmp = null;
        try {
            tmp = writeTempScript(cmd);
            String shellCmd = "sh " + quotePath(tmp.getAbsolutePath());
            Result r = spawn(new String[]{su, "-c", shellCmd}, timeoutMs);
            if (r.exit == Result.SPAWN_FAILED) {
                // su 文件在、但 fork/exec 失败（被删、无执行权限、SELinux 拒绝等）：
                // 对上层统一按“没有可用的 su”处理，返回 -1 并保留具体原因。
                forgetSu();   // 换一个候选路径再试
                return new Result(Result.NO_SU, r.out, "无法启动 su：" + r.err,
                        false, r.truncated, r.outBytes, r.errBytes);
            }
            return r;
        } catch (Throwable t) {
            String msg = t.getMessage();
            if (msg == null) msg = "";
            return new Result(Result.SPAWN_FAILED, "", "无法写入临时脚本：" + msg,
                    false, false, 0L, 0L);
        } finally {
            if (tmp != null) try { tmp.delete(); } catch (Throwable ignored) {}
        }
    }

    /** 把脚本写入可被 root 读取的临时文件，避免整段脚本进入 su 的 argv。 */
    private static java.io.File writeTempScript(String cmd) throws java.io.IOException {
        String t = System.getProperty("java.io.tmpdir");
        java.io.File dir = (t == null || t.length() == 0) ? new java.io.File("/data/local/tmp") : new java.io.File(t);
        if (!dir.isDirectory() || !dir.canWrite()) {
            dir = new java.io.File("/data/local/tmp");
        }
        java.io.File f = java.io.File.createTempFile("adgod-shell-", ".sh", dir);
        f.setReadable(true, false);
        java.io.FileOutputStream fos = new java.io.FileOutputStream(f);
        try {
            fos.write(cmd == null ? new byte[0] : cmd.getBytes(UTF8));
            fos.flush();
        } finally {
            fos.close();
        }
        return f;
    }

    /** 为 shell 命令引用路径：简单路径直接加单引号，避免空格/特殊字符破坏。 */
    private static String quotePath(String path) {
        if (path == null) return "''";
        return "'" + path.replace("'", "'\\''") + "'";
    }

    public static Result exec(String cmd) {
        return exec(cmd, DEFAULT_TIMEOUT_MS);
    }

    /** 是否已拿到 root：su -c "id -u" 输出 0 才算。 */
    public static boolean isRoot() {
        Result r = execRaw("id -u", 6000L);
        if (!r.ok() || r.truncated) return false;
        String s = r.out.trim();
        int start = s.lastIndexOf('\n') + 1;
        return s.length() > 0 && start == s.length() - 1 && s.charAt(start) == '0';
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
            int start = 0, len = path.length();
            while (start <= len) {
                int end = path.indexOf(':', start);
                if (end < 0) end = len;
                if (end > start) {
                    String p = path.substring(start, end) + "/" + name;
                    if (isExecutable(p)) return p;
                }
                if (end == len) break;
                start = end + 1;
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
            String found = whichInPath("su");
            // 只缓存成功结果：用户可能稍后才在 Magisk 里授权
            if (found.length() > 0) suCache = found;
            return found;
        }
    }

    /** 清掉 su 路径缓存（授权状态变化、或启动失败换候选时调用）。 */
    public static void forgetSu() {
        synchronized (SU_LOCK) { suCache = null; }
    }

    private static volatile String suCache;
    private static final Object SU_LOCK = new Object();

    /**
     * 跨 UI / 定时广播 / 回收站操作串行化：同一进程同一时刻最多一个 root 脚本。
     * 避免定时任务与手动任务、多个闹钟并发操作回收站索引或互相干扰；
     * 使用公平锁避免高频短任务饿死已排队的定时任务。超时由各调用方的 timeoutMs 控制。
     */
    private static final ReentrantLock EXEC_LOCK = new ReentrantLock(true);

    /** 当前是否有 root 脚本正在执行（供回归测试与状态检查）。 */
    static boolean execBusy() { return EXEC_LOCK.isLocked(); }

    // ---------------------------------------------------------------- 兼容入口

    /** 兼容旧 API：以前是常驻会话，现在等价于 exec(script, timeoutMs)。 */
    public static Result run(String script) {
        return run(script, DEFAULT_TIMEOUT_MS);
    }

    public static Result run(String script, long timeoutMs) {
        return exec(script, timeoutMs);
    }

    /** 只检查成功命令的实际 uid，不使用 stderr。 */
    public static boolean hasRoot() {
        return isRoot();
    }

    /** 单引号转义，供拼 shell 片段的调用方使用。 */
    public static String quote(String s) {
        if (s == null) return "''";
        int idx = s.indexOf("'");
        if (idx < 0) return "'" + s + "'";
        StringBuilder sb = new StringBuilder(s.length() + 8);
        sb.append('\'');
        int start = 0;
        while (idx >= 0) {
            sb.append(s, start, idx).append("'\\''");
            start = idx + 1;
            idx = s.indexOf("'", start);
        }
        sb.append(s, start, s.length()).append('\'');
        return sb.toString();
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

            boolean done = p.waitFor(timeoutMs, TimeUnit.MILLISECONDS);
            if (!done) {
                kill(p);
                join(out, DRAIN_JOIN_MS);
                join(err, DRAIN_JOIN_MS);
                String msg = "[超时] 命令超过 " + timeoutMs + "ms 未结束，已请求终止"
                        + pidSuffix(p);
                return new Result(Result.TIMEOUT, out.text(), merge(msg, err.text()),
                        true, out.truncated() || err.truncated(), out.total(), err.total());
            }

            join(out, DRAIN_JOIN_MS);
            join(err, DRAIN_JOIN_MS);
            return new Result(exitCodeOf(p), out.text(), err.text(), false,
                    out.truncated() || err.truncated(), out.total(), err.total());

        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Result(Result.INTERRUPTED, "", "命令执行中断");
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
                if (p.isAlive()) kill(p);
                // Drain 自己会关读端；这里再兜一次，保证异常路径也不泄漏 fd
                closeQuietly(p.getInputStream());
                closeQuietly(p.getErrorStream());
            }
        }
    }

    /** 等待回收有上限，中断时交还给调用方。 */
    private static void kill(Process p) {
        try {
            p.destroyForcibly();
            p.waitFor(KILL_WAIT_MS, TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (RuntimeException e) {
            try { p.destroy(); } catch (RuntimeException ignored) {}
        }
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
            if (v instanceof Number) return ((Number) v).intValue();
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

    private static void join(Thread t, long ms) throws InterruptedException {
        if (t != null) t.join(ms);
    }

    private static void closeQuietly(java.io.Closeable c) {
        if (c == null) return;
        try { c.close(); } catch (Throwable ignored) {}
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
        if (t instanceof IOException && msg.indexOf("Cannot run program") >= 0) {
            return "无法启动 su（设备未 root，或 su 未安装/未授权）: " + msg;
        }
        if (msg.indexOf("Permission denied") >= 0) {
            return "su 已执行但被拒绝（未授权或 SELinux 限制）: " + msg;
        }
        return t.getClass().getName() + (msg.length() == 0 ? "" : ": " + msg);
    }
}
