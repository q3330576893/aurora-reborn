# OPTIMIZE-LOG

## 第 1 轮（2026-12-17）— 主题 A：清理引擎性能

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 阅读 `app-tool-deduplicator/.../scanner/checksum/ChecksumSleuth.kt`：先按文件大小分桶并过滤 `size >= 2` 的桶，只对同大小候选做 SHA-256，哈希阶段并发执行；不读取/哈希唯一大小的文件。
  - 阅读 `app-tool-deduplicator/.../scanner/DuplicatesScanner.kt`：把候选流物化一次，避免多个 sleuth 重复遍历文件系统；默认跳过 Android/data、Android/obb、Android/media。
  - 阅读 `app-common/.../hashing/Hasher.kt`：8KB 缓冲流式计算 SHA-256。
  - 采纳：单次大小分桶/过滤思路（消除重复扫描同尺寸列表的二次复杂度）；不采纳并发 SHA-256（当前 shell 选择流程要保序与错误传播，且真机 I/O 并发收益未测，留待后续）。
- **ClearBox**（`FLYCOM-E/ClearBox`，GPL-3.0）：
  - 阅读 `src/storage_clean.c`：白名单文件打开一次后 `fseek` 复用，按包检查；`ModuleFiles/service.sh` 启动时缓存一次应用列表。
  - 阅读 `ModuleFiles/DirtyClear.sh`、`service.sh`：模块配置迁移/初始化一次性完成，避免运行期反复处理。
  - 采纳：把白名单的规范化/真实路径解析从“每个候选 × 每条规则”提前到每轮脚本一次，并缓存到临时文件；不照搬 C 侧目录遍历和包名白名单语义。
- **AutoPurge Pro**（`yunyu614/AutoPurge-Pro`）：`source/Main.sh` 仅为 9 行入口包装，未找到可借鉴的扫描实现，本轮不采纳。
- 只借鉴思路和参数，未复制任何上游代码；两个参考项目均为 GPL-3.0，仅作阅读对照。

### 本轮改动

改动文件：`app/src/com/adgod/app/Cleaner.java`

1. **重复文件扫描：消除按尺寸重复扫描（O(候选数 × 重复尺寸数) → O(候选数)）**
   - `dupScan` 报告分支与 `scanListScript("dupscan")` 原来用 `while read sz; do awk '$1==sz' "$T/sized"; done < "$T/dupsizes"`，每个重复尺寸都重读整份 `$T/sized`。
   - 改为按大小排序后单次 awk 相邻分组输出（`$1==p` 时首次补印前一行），去掉 `cut|uniq -d` 和 `dupsizes` 中间文件；选择流程仍用 Base64 路径字段，特殊文件名（空格/中文/TAB/换行）回归通过。
2. **规则垃圾清理：白名单规范化预计算**
   - 原 `WHITE_SKIP_CASE` 对每个候选文件逐条执行白名单的 `readlink -f` + 两次 `tr`（文件数 × 规则数 个子进程）。
   - `trashScript` 在写入 `$T/white` 后一次生成 `$T/white.lc`（词法小写 + 解析链接后小写、去重），通过 `ADGOD_WHITE_NORM` 导出；`WHITE_SKIP_CASE` 优先读取该缓存，并保留原逐条逻辑作为仅设置 `ADGOD_WHITE_LIST` 时的兼容回退。候选自身只在真实路径与词法路径不同时多做一次 `tr`。
3. **`adgod_rm_list` 预估并行与回收站分支去冗余**
   - 将 `xargs -P` 能力探测提前，预估模式（`ADGOD_EST=1`）也使用 `-P 4`（不支持时自动退串行）。
   - 回收站模式不再为每个文件执行未使用的 `stat`（原逻辑只为打印 `1 0` 仍先 stat）。
   - 回收站 worker 的时间戳由每文件一次 `date` 改为每批一次（`adgod_stamp`），目标名仍用 `时间戳_$$_序号` 保证唯一；`deleteSelectedScript` 回收站分支同样每轮只取一次时间戳。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**5 项通过，退出码 0**。
  - 测试从真实 `Cleaner.java` 编译（带最小 Android/RootEnv/RootShell stub），导出实际 shell，先 `sh -n`，在隔离临时文件树中执行并用 host 工具包装器计数：
    - `dupscan` 选择/报告：正确识别重复组，排除同大小不同内容/唯一大小，含 TAB/换行/中文文件名往返；awk 调用 ≤2 次（旧实现随重复尺寸数线性增长）。
    - `trash1` 预估：90 个候选中 50 个受白名单（含符号链接别名与大小写）保护，`STAT=40|820`；readlink/tr 调用量随文件数线性而非文件数×规则数；预估 xargs 使用 `-P 4`。
    - 回收站实际清理 70 个文件：`STAT=71|0`（含 1 个空目录），70 个对象及索引记录，`date` 仅 2 次（每 64 文件 worker 一次），`stat` 0 次。
    - 勾选回收站删除 3 个 APK：`STAT=3|0`，3 个对象入回收站，`date` 仅 1 次。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_trash_legacy_warnings.py`：**12 项通过，退出码 0**（旧索引迁移/警告回归未受影响）。
- `git diff --check`：通过。
- `javac --release 17`：单独编译 `Cleaner.java` 仅有缺少 `android.*`/同包 `RootShell` 的预期符号错误，无语法错误；带 stub 的完整编译通过。
- 未做真机/root/Android toybox 兼容性验证。

### 下一轮建议

- 按轮换进入 **主题 B：玻璃 GPU 渲染**（基线 avg 10.9ms / p95 21.2ms）：先调研 mochi-compose/LiquidDock/Haze/Cloudy 的模糊采样、重组与弹簧参数，再审查 `MainActivity.kt` 与 `liquid-dock` 的渲染路径。
- 本轮遗留可继续深入的点（主题 A 二次深挖候选）：
  - `dupScan` 选择流程串行 `sha256sum` 与每候选两次 Base64 校验，可在保持协议/错误语义下评估受限并发。
  - 默认 `blacklist.md` 中的 `Android/data/<pkg>/cache` 与 `trashScript` 的 `Android/data/*/cache` 广扫存在重复遍历，预估模式会把同一文件重复计数；可考虑去重候选或跳过被广扫覆盖的显式根。
  - `emptyDirScript` 每轮最多 3 次全存储 `find`，可研究 `find -depth` 与删除交错方案。
