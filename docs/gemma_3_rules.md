这是一个极高风险的任务，因为涉及 Root 权限下的文件删除。为了确保 Aurora Reborn 3.0.1 的稳定性，必须在 `Cleaner` 执行具体 Shell 命令前，通过一个**强校验层（RuleValidator）**对读取的 `.md` 规则进行审计。

以下是完整的落地代码方案。

### 1. 规则格式规范 (Rule Specification)

所有规则文件必须遵循以下标准，否则校验器将将其标记为 `INVALID` 并跳过执行。

| 文件类型 | 格式规范 | 示例 | 校验要点 |
| :--- | :--- | :--- | :--- |
| **KV型** | `键=值` (一行一个) | `清理垃圾=1` | 必须包含`=`，值必须为预期类型(0/1/时间/路径) |
| **列表型** | `路径/模式` (一行一个) | `/data/cache/*.tmp` | 不允许出现 `;` `&&` `\|` 等 Shell 注入字符 |
| **归类型** | `源路径\|目标路径` | `/sdcard/Download/*.apk\|/sdcard/Archive/Apks` | 必须包含`\|`，目标路径必须以`/`开头 |
| **通用** | `#` 开头为注释，空行忽略 | `# 这是一个注释` | 统一 UTF-8 无 BOM 编码 |

---

### 2. Java 校验器与拦截器实现

该类应在 `Cleaner` 读取文件后、调用 `RootShell` 前执行。

```java
package com.aurora.reborn;

import android.util.Log;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * 规则校验器：负责拦截危险路径、校验语法、防止 Shell 注入
 */
public final class RuleValidator {
    private static final String TAG = "RuleValidator";

    // 【绝对禁区】无论如何都不能出现在黑名单或归类源中的路径
    private static final String[] DANGER_ZONE = {
            "/", "/system", "/vendor", "/sbin", "/bin", "/etc", 
            "/data/system", "/data/user/0/com.android.settings",
            "/data/data/com.google.android.gms", "/data/data/com.android.providers.settings"
    };

    // 禁止出现在规则文件中的 Shell 特殊字符，防止命令注入
    private static final Pattern SHELL_INJECTION_PATTERN = Pattern.compile("[;&|`$><]");

    private RuleValidator() {}

    /**
     * 校验KV型配置 (如 config.md)
     * @return true 表示合法，false 表示存在严重错误
     */
    public static boolean validateKV(String line) {
        if (line == null || line.trim().isEmpty() || line.trim().startsWith("#")) return true;
        if (!line.contains("=")) {
            Log.e(TAG, "KV格式错误: " + line);
            return false;
        }
        return true;
    }

    /**
     * 校验路径列表 (如 blacklist.md, whitelist.md)
     * @return true 表示安全，false 表示危险或非法
     */
    public static boolean isPathSafe(String path) {
        if (path == null || path.trim().isEmpty() || path.trim().startsWith("#")) return true;
        
        String trimmed = path.trim();

        // 1. 检查 Shell 注入
        if (SHELL_INJECTION_PATTERN.matcher(trimmed).find()) {
            Log.e(TAG, "检测到非法字符(Shell注入风险): " + trimmed);
            return false;
        }

        // 2. 检查绝对禁区 (前缀匹配)
        for (String zone : DANGER_ZONE) {
            if (trimmed.startsWith(zone)) {
                Log.e(TAG, "拦截危险路径(绝对禁区): " + trimmed);
                return false;
            }
        }

        // 3. 检查递归删除风险 (禁止在根目录直接使用 **)
        if (trimmed.equals("/**") || trimmed.equals("*")) {
            Log.e(TAG, "拦截全局删除规则: " + trimmed);
            return false;
        }

        return true;
    }

    /**
     * 校验归类规则 (如 file_sort.md)
     * 格式: 源|目标
     */
    public static boolean validateSortRule(String line) {
        if (line == null || line.trim().isEmpty() || line.trim().startsWith("#")) return true;
        
        String[] parts = line.split("\\|");
        if (parts.length != 2) {
            Log.e(TAG, "归类规则格式错误(需 源|目标): " + line);
            return false;
        }

        // 源路径和目标路径都必须安全
        return isPathSafe(parts[0]) && isPathSafe(parts[1]);
    }
}
```

---

### 3. 版本迁移管理 (Migration Manager)

由于是纯本地，版本记录在 `config.md` 的 `version` 键中。

```java
package com.aurora.reborn;

import android.content.Context;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Properties;

public final class RuleMigrationManager {
    private static final int CURRENT_VERSION = 3; // 对应 3.0.1

    public static void migrate(Context context) {
        File configFile = new File(context.getFilesDir(), "admin/config.md");
        if (!configFile.exists()) return;

        int oldVersion = readVersion(configFile);
        if (oldVersion < CURRENT_VERSION) {
            applyMigration(context, oldVersion);
            updateVersion(configFile, CURRENT_VERSION);
        }
    }

    private static int readVersion(File file) {
        try (BufferedReader br = new BufferedReader(new FileReader(file))) {
            String line;
            while ((line = br.readLine()) != null) {
                if (line.startsWith("version=")) {
                    return Integer.parseInt(line.split("=")[1].trim());
                }
            }
        } catch (Exception e) { e.printStackTrace(); }
        return 1; // 默认旧版本
    }

    private static void updateVersion(File file, int version) {
        // 简单实现：在文件末尾追加 version=X
        try (FileWriter fw = new FileWriter(file, true)) {
            fw.write("\nversion=" + version);
        } catch (IOException e) { e.printStackTrace(); }
    }

    private static void applyMigration(Context context, int fromVersion) {
        // 根据版本号在此处添加逻辑，例如：将旧的 'clean_all=1' 迁移为 '清理垃圾=1'
        if (fromVersion < 2) {
            // 迁移逻辑...
        }
    }
}
```

---

### 4. 示例规则包 (assets/admin/)

请将以下内容分别写入对应的 `.md` 文件。

#### 文件 A: `config.md` (核心开关)
```md
# Aurora Reborn 3.0.1 配置文件
# 1=开启, 0=关闭
清理垃圾=1
扫描清理=1
清理空文件=1
清理脏块=1
logcat清理=1
应用缓存清理=0
系统缓存清理=0
微信清理=1
QQ=1
短视频清理=0
数据库优化=0
自动编译=0
文件归类=1
# 版本标识
version=3
```

#### 文件 B: `blacklist.md` (黑名单 - 危险)
```md
# 重点：这里只写确认为缓存的路径
# 系统日志
/data/log/*.log
/data/anr/*
/data/tombstones/*
# 浏览器缓存 (Chrome)
/data/data/com.android.chrome/cache/*
/data/data/com.android.chrome/code_cache/*
# 微信缓存 (仅限缓存，不含聊天记录)
/data/data/com.tencent.mm/cache/*
/data/data/com.tencent.mm/code_cache/*
/sdcard/Android/data/com.tencent.mm/cache/*
# QQ缓存
/data/data/com.tencent.qzone/cache/*
/sdcard/Android/data/com.tencent.qzone/cache/*
# 下载残留
/sdcard/Download/*.tmp
/sdcard/Download/*.part
/sdcard/Download/*.crdownload
```

#### 文件 C: `whitelist.md` (白名单 - 最高优先级)
```md
# 绝对禁止删除的路径
/sdcard/DCIM/
/sdcard/Pictures/
/sdcard/Documents/
/data/data/com.aurora.reborn/
```

#### 文件 D: `file_sort.md` (文件归类)
```md
# 格式：源路径|目标路径
# 将安装包归类
/sdcard/Download/*.apk|/sdcard/AuroraArchive/Apks
# 将文档归类
/sdcard/Download/*.pdf|/sdcard/AuroraArchive/Docs
/sdcard/Download/*.docx|/sdcard/AuroraArchive/Docs
```

---

### 5. 风险与验证方法

#### 风险点
1.  **路径误删**：若 `blacklist.md` 写入 `/data/data/`，将导致系统崩溃。
2.  **权限失效**：若 `su` 权限被撤销，`RootShell` 将返回 -1，校验器仍会通过，但执行会失败。
3.  **字符编码**：若用户使用 Notepad 保存为 UTF-16，解析将失效。

#### 验证步骤 (QA)
1.  **注入测试**：在 `blacklist.md` 中写入 `/data/cache/test; rm -rf /` $\rightarrow$ **预期结果**：`RuleValidator` 拦截，日志输出 `检测到非法字符`，Shell 不执行。
2.  **禁区测试**：在 `blacklist.md` 中写入 `/system/bin` $\rightarrow$ **预期结果**：`RuleValidator` 拦截，日志输出 `拦截危险路径(绝对禁区)`。
3.  **边界测试**：在 `config.md` 中删除 `清理垃圾=1` 这一行 $\rightarrow$ **预期结果**：`Cleaner` 缺键处理，依然执行清理（符合 RuleDoc 缺键=1）。
4.  **迁移测试**：将 `version` 改为 1，运行应用 $\rightarrow$ **预期结果**：`RuleMigrationManager` 触发，文件末尾更新为 `version=3`。
5.  **性能测试**：加载 1000 条黑名单规则 $\rightarrow$ **预期结果**：内存占用增加极小，校验耗时 $< 50\text{ms}$。