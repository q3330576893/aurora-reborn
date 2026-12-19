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

## 第 2 轮（2026-12-17）— 主题 B：玻璃 GPU 渲染

### 调研（/tmp/research，未进仓库）

- **mochi-compose**（`feice11/mochi-compose`，commit `018fe69`，另读 Maven Central `mochi-compose-0.3.0-sources.jar`，Apache-2.0）：
  - 读 `ui/feice/mochi/effect/glass/MochiBackdrop.kt`（0.3.0 源）：`RecordOnce` + `onDraw` 里 `once.replay = true` 包裹 `drawContent()`，正文录进 GraphicsLayer 后，kyant 来源节点上屏/录制两遍只执行一遍正文；注释明确指出多层来源会按 2^N 重放，列表滚动越久越卡。
  - 读 `ui/feice/mochi/effect/glass/MochiBackdropBlur.kt`（主仓库）与 `MochiBackdropBlur.kt` 的 `downsample`：按 sigma 选 1x/2x/4x 离屏录制，缓存命中按背景代次/位置/半径；读 `engine/LiquidNode.kt` 的 `GlassMotion`/`GlassScroll`：滚动/转场期间降分辨率，停下 150ms 后全分辨率重画；读 `basic/ButtonCore.kt`/`engine/GlassBody.kt`：正文玻璃用纯色 CanvasBackdrop 快路径、`adaptive=false` 避免 250ms 回读。
  - 采纳：`RecordOnce` 的“来源正文只画一次，backdrop 录制回放图层”模式，用于页面来源以及底栏 base/labels 两个来源层。
  - 不采纳：本次不引入降采样模糊/滚动降质（需要替换 kyant `drawBackdrop` 的目标层分辨率或全链路自定义节点，无真机视觉/性能数据，风险大于本轮收益）；不照搬 mochi 的 13 点金字塔/AGSL 管线。
- **Haze**（`chrisbanes/haze`，commit `e580f84`，Apache-2.0）：
  - 读 `docs/adr/0004-use-quality-gated-adaptive-input-scaling-for-blur.md`、`haze-blur/.../BlurInputScalePolicy.kt`、`HazeBlurDefaults.kt`：按物理模糊半径与图层像素面积分档（0.8 从 32px/30 万像素起，0.5 从 60px/50 万像素起），带 12.5% 滞回，按最近更新间隔加权工作量；`Fixed` 用总像素比例开方换算线性缩放。
  - 采纳：用“采样范围/工作量边界”做可验证参数调整，而不是凭感觉缩小 padding；本轮对镜头 shader 的采样坐标做数值上界验证后再收紧 padding。
  - 不采纳：Haze 的 0.8/0.5 固定档位（当前底栏模糊半径约 16px@3x，低于 Haze 32px 起档阈值；且 kyant Backdrop 2.0.1 的目标层分辨率由库内部控制）。
- **Cloudy**（`skydoves/Cloudy`，commit `552bc73`，Apache-2.0）：
  - 读 `cloudy/src/androidMain/.../internal/BackdropClearBlurrer.kt`：`captureScaleFor(radius, progressive)` 在 radius>=16 时 4x、>=8 时 2x 降采样快照，`contentVersion` 变化才重新捕获，`captureInline` 同帧完成避免 fling 拖影；注释说明静态时复用快照、仅绘制位图区域。
  - 采纳：快照/来源只在内容版本变化时重录、复用录制结果的思想（对应 `RecordOnce` 只在上屏时录制一次、backdrop 回放复用）。
  - 不采纳：位图快照/降采样捕获（会引入同步 Picture 栅格化与位图内存，且与当前 `LayerBackdrop` 架构不同，留待有真机帧数据后评估）。
- **LiquidDock 上游**（`allenyelger-hash/LiquidDock`，commit `90770d0`，Apache-2.0）：
  - 对照 vendored `liquid-dock`：除上一轮 `DockLens.kt` 的 `blurRatio 0.085` 外代码一致；上游 `dockLens`/`dockLabelLens` 仍用 `baseHeight * 0.22f` / `0.25f` padding。
  - 采纳：保持 vendored 渲染语义不变，仅在本仓库做有证据的局部收紧与录制复用。
- **compose-samples / Now in Android**（`android/compose-samples` `924e1b5`，`android/nowinandroid` `2982e63`）：
  - 读 `JetNews/.../LazyListUtils.kt`、`Jetchat/.../Conversation.kt`、`nowinandroid/.../NavigationState.kt`：用 `derivedStateOf` 让读取方只在派生布尔值真正变化时失效，避免滚动/输入期间的高频重组。
  - 采纳：勾选列表每行用 `derivedStateOf` 只让真正翻转的行重组，并把摘要/计数/按钮拆成独立小 composable 缩小失效范围。
- 许可证均已核对为 Apache-2.0；只借鉴思路/参数，未复制上游整段代码；`RecordOnce` 模式改编已在 `liquid-dock/NOTICE` 注明 mochi-compose 出处。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/BackdropReplay.kt`（新增）
- `app/src/com/adgod/app/MainActivity.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/BackdropReplay.kt`（新增）
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/DockLens.kt`
- `liquid-dock/NOTICE`
- `tools/test_glass_render.py`（新增）

1. **页面 backdrop 来源只执行一遍正文（RecordOnce）**
   - kyant `LayerBackdropNode.draw()` 先 `drawContent()` 上屏，再 `recordLayer` 重画一遍正文；滚动/重组时整棵页面树被画两遍。
   - `MainActivity` 改为 `rememberLayerBackdrop(onDraw = pageOnDraw)`，`onDraw` 期间置 `pageReplay.replay = true` 只回放录制层；来源链改为 `.graphicsLayer { }.layerBackdrop(backdrop).backdropRecordOnce(pageReplay)`（外层 graphicsLayer 隔离页面失效，内层 RecordOnce 录制一次并复用）。
2. **底栏 base/labels 来源录制同样只执行一遍**
   - `LiquidBottomTabs` 的 `recordedBase`/`recordedLabels` 改用带 replay 的 `onDraw`，在 `lensMounted` 时把 `Modifier.backdropReplay(baseReplay/labelReplay)` 放进 `layerBackdrop` 内侧；透镜动画期间基础玻璃的 blur+lens+AGSL 效果与标签不再被重复执行第二遍。
3. **收紧镜头 shader 目标层 padding**
   - 对 `DockRefractionShader` / `DockLabelRefractionShader` 的全部 `content.eval` 采样坐标做数值模拟：最远采样是折射 shader 边缘环境探针 `p + 0.043*h*n`，超出轮廓 0.043h；标签 shader 带 mask 的采样均在轮廓内；luma 5 点采样在可达几何范围内也在轮廓内。
   - `dockLens`/`dockLabelLens` 的 padding 从 `0.22f`/`0.25f * baseHeight` 收紧为统一常量 `DockLensSamplePadding = 0.065f * baseHeight`（约 50% 余量）。按静止/拖拽最大镜头尺寸估算，两个镜头目标层面积约减少 30%~42%，从而减少每次透镜动画帧的 fragment 调用数；shader 权重、uniform、轮廓、模糊参数不变。
4. **勾选/回收站重组范围缩小**
   - `SelectionDialog` 拆出 `SelectionSummary`、`SelectionCountText`、`SelectionDeleteButton`，父级不再直接读取 `batch.checked`；列表行用 `derivedStateOf { item.rowId in batch.checked }`，切换勾选只重组摘要/按钮和真正翻转的行。
   - 回收站弹窗从 `Dialogs` 抽成 `TrashDialog` + `TrashSummary`，`Dialogs` 不再订阅 `trashItems`/`trashChecked`；行勾选同样使用 `derivedStateOf`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_glass_render.py`：**3 项通过，退出码 0**。
  - 镜头 padding 数值模拟：`ratio=0.065h`，折射最大采样越界 `0.0430h`、标签 `0.0000h`；覆盖 7 组可达镜头/底栏几何 × 多种 glassMix/槽位，并校验 96~336px baseHeight 下 ceil padding 覆盖采样；同时断言旧 0.22/0.25 已移除、shader 关键 token 与 `blurRatio 0.085/0.118` 保留。
  - RecordOnce 接线静态断言：页面与底栏 base/labels 均使用带 replay 的 `onDraw` 和 `backdropReplay`/`backdropRecordOnce`，`onAttach/onDetach` 释放 GraphicsLayer。
  - 重组范围静态断言：`SelectionDialog` 不再含 `val total = batch.checked`/`batch.checked.keys.count`/`enabled = batch.checked.isNotEmpty()`，`Dialogs` 不再含 `state.trashItems`/`state.trashChecked`，两个列表行均使用 `derivedStateOf`。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：5 项通过，退出码 0。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_trash_legacy_warnings.py`：12 项通过，退出码 0。
- Kotlin 逐行自查语法/类型（无 kotlinc/Android SDK）：新增/修改文件括号配对检查通过；核对 Compose 1.12.1 `GraphicsLayer.record`/`drawLayer`/`requireGraphicsContext` 签名与 mochi 0.3.0 相同写法；`git diff --check` 通过。
- 未构建 APK、未在真机/模拟器运行；帧耗时、p95 与 shader 实际 GPU 耗时尚未实测，本轮不把静态/数值检查当作真机性能提升证据。

### 下一轮建议

- 按轮换进入 **主题 C：安全与正确性**：先通读当前 `Cleaner.java` 全文并对照 `OPTIMIZATION.md` 的未闭环 P1/P2（删除路径校验、回收站索引事务、勾选协议、root 脚本注入面、`Android/data` 白名单广扫、失效软链接、归档时间戳冲突、统一串行执行队列等），用现有 `tools/test_*.py` 先跑基线再改。
- 主题 B 后续深挖候选（留待再次轮到 B 时，需先有真机帧数据）：
  - 底栏基础玻璃仍为 blur + kyant lens + `DockAdaptiveBaseGlass` 三 pass；可评估在自定义节点中降采样目标层或合并折射（Haze/Cloudy 思路），但需真机对比视觉与帧时间。
  - 底栏 `recordingCanvasModifier` 的 `padY = opticalInset`（约 0.285h）远大于纯缩放所需，若确认标签/徽标不溢出可缩小，减少底栏来源层尺寸。
  - 滚动期间对底栏玻璃降质并在停下后重绘（mochi `GlassScroll` 思路），需要把各页面滚动状态汇总到共享状态。

## 第 3 轮（2026-12-17）— 主题 C：安全与正确性

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-tool-swiper/src/main/java/eu/darken/sdmse/swiper/core/deleter/SwiperDeleter.kt:46-78`：删除成功后才把条目置为 `DELETED`，失败标 `DELETE_FAILED` 保留重试。
  - 读 `app-tool-squeezer/src/main/java/eu/darken/sdmse/squeezer/core/processor/FileTransaction.kt:62-191`：替换前备份、失败恢复备份、遗留槽位可恢复，绝不删除无法恢复的备份。
  - 采纳：失败移动后回滚写前索引记录（不留下无法列出的僵尸条目），失败条目继续保留重试；不采纳完整备份槽/事务恢复（当前回收站是移动语义，不需要原文件备份）。
- **ClearBox**（`FLYCOM-E/ClearBox`，commit `16b2968`，GPL-3.0）：
  - 读 `src/file_manager.c:503-511`：目标已存在时用 `while (access(end_path, F_OK) == 0)` 循环生成 `name (n).ext` 再 rename。
  - 读 `src/INCLUDE/utils.c:18-72`：`lstat` 判断链接，删除链接本身而不跟随目标。
  - 采纳：重名时用时间戳+递增序号循环找唯一目标名，并配合 `mv -n` 与移动后存在性校验避免覆盖（ClearBox 是 check-then-rename，仍有竞态；我们用 `mv -n` 补上原子不覆盖语义），同时把悬空软链接视为已占用目标；不照搬 C 侧目录遍历。
- **AutoPurge-Pro**（`yunyu614/AutoPurge-Pro`，commit `c479bb4`，PolyForm Noncommercial 1.0.0）：
  - 读 `source/bin/autopurge_ctl.sh:52-101`：`path_is_child_of`、`path_has_symlink_component`、`get_path_val` 拒绝 `..` 和 `"'`|;&$<>` 等 shell 元字符。
  - 读 `source/engine/autopurge_scan.c:1106-1165`：`cmd_clean` 拒绝非绝对路径、`..`、非法字符、允许根之外路径和符号链接组件。
  - 读 `source/webroot/app.js:823-838`：清理路径拒绝 CR/LF/NUL 并 Base64 传输，不直接拼入 shell；`app.js:404,504,744,881,913` 在永久删除/清理前弹确认框。
  - 采纳：黑名单通配符只允许安全字符白名单并拒绝不安全路径组件；路径校验拒绝 `.`/`..`/重复斜杠；回收站永久删除增加二次确认；不采纳 `openat(O_NOFOLLOW)`/C 原生清理引擎（与当前 shell 架构不同，保留并记录已有 TOCTOU 边界）。
- **BasicCleaner**（`WeirdMidas/BasicCleaner`，commit `190ad0e`，无 LICENSE 文件）与 **Magisk**（`topjohnwu/Magisk`，commit `8f7824a`，GPL-3.0）：
  - 仅阅读 `BasicCleaner/service.sh` 与 Magisk `scripts/util_functions.sh` 作为反面对照（未引用变量、`rm -rf $MODPATH` 未校验等），未借鉴代码；Magisk 模块规范不适用于本轮路径/索引问题。
- 只借鉴思路和参数，未复制任何上游代码；GPL-3.0 项目仅作阅读对照，未引入其源码。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/Cleaner.java`
- `app/src/com/adgod/app/MainActivity.kt`
- `app/assets/admin/file_sort.md`
- `tools/test_security_safety.py`（新增）

1. **规则垃圾黑名单通配符 root 注入与路径组件绕过**
   - 原 `safeJunkPath` 允许任意 shell 元字符，只要路径含 `*`/`?` 且以 `/data/local/tmp/` 开头，就原样拼进 `for g in ...`；形如 `/data/local/tmp/$(id>...) *` 会在 root shell 中执行命令。
   - 新增 `safeGlobPath`：仅允许 `/data/local/tmp/[A-Za-z0-9._*?/-]+`，拒绝空格/引号/`;`/`$`/反引号/重定向/括号等，并复用组件校验；非通配符路径继续用 `q()` 单引号引用。
   - 新增 `hasUnsafePathComponents`，`safeJunkPath` 与 `safeRulePath` 统一拒绝 `/./`、`/../`、尾部 `/.` 与 `//`；此前 `/storage/emulated/0/./Download` 可绕过 Download 保护并删除其中的文件，`/storage/emulated/0/.` 可绕过 `sortScript` 根目录限制。合法 `/data/local/tmp/custom_*.tmp` 仍可工作。
2. **碎片清理不再扫描 `/Android/obb`**
   - 原 `scanScript` 对 `Android/obb` 全树套用 `SCAN_EXPR`（临时后缀或小于 4 KiB 且超过 1 天的任意文件），默认开启的一键清理会删除 OBB 数据/元数据；任务说明只要求缓存目录中的临时/残留文件。
   - 移除 OBB 的 `find` 分支，保留 `Android/data/*/cache` 等缓存路径；OBB 下的 `asset.dat`/`old.tmp` 不再进入候选，缓存目录中的旧临时文件仍按原规则清理。
3. **文件归类 / MounterMover 归档重名不再覆盖**
   - 原 `adgod_mv_list` 与 `sortScript` 单文件分支只在首目标重名时改用 `时间戳_basename`，未检查该退路是否存在且 `mv` 未加 `-n`；同一秒内两个源文件或预置退路文件会被覆盖，`[ -e ]` 也漏掉悬空软链接。
   - 新增 `uniqueMvFunction()` 的 `adgod_unique_dest`：首目标占用时按 `时间戳_basename`、`时间戳_1_basename`…最多 1000 个序号寻找空位，用 `-e`/`-L` 同时识别悬空软链接，并用 `${src##*/}` 代替 `basename` 命令替换避免尾部换行被吞。
   - 两处移动统一使用 `mv -n` 并校验源消失、目标存在，失败不计入移动数；`sortScript` 使用规范化后的 `ns`/`nd`；同步更新 `file_sort.md` 说明（默认配置资产）。
4. **回收站写前索引失败回滚**
   - 原 `adgod_trash_move` 先写索引再 `mv -n`，移动失败后只解锁返回，留下指向不存在目标的 V2 记录；`trashListScript` 不显示该记录，`adgod_consume_index` 也永久保留。
   - 新增 `adgod_index_drop_record_locked`（持锁下用临时文件重写并原子替换），仅在确认源仍存在且目标不存在时删除刚写入的匹配记录；已有其他索引记录和格式异常行原样保留；成功移动仍保持写前索引。
5. **回收站永久删除增加二次确认**
   - 原回收站弹窗“永久删除”直接关闭弹窗并执行 root 删除；现 `trashSelected(false)` 先弹出“确认永久删除”，展示勾选数量、字节合计和不可恢复提示，确认后才执行；恢复勾选保持直接执行。
   - 拆出 `startTrashSelected`，增加 `running` 保护；将 `TrashDialog` 移到确认弹窗之前组合，保证确认弹窗显示在回收站弹窗之上。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_security_safety.py`：**9 项通过，退出码 0**（修改前 8 项失败，已先验证可复现）。测试从真实 `Cleaner.java` 编译（带最小 Android/RootEnv/RootShell stub）导出实际 shell，先 `sh -n`，在隔离临时文件树执行：
  - 黑名单通配符命令注入不创建 marker；`/./` 不能绕过 Download 保护；合法 `/data/local/tmp/custom_*.tmp` 仍生效。
  - `scan` 任务保留 `Android/obb` 下 `asset.dat`/`old.tmp`，仍清理 `Android/data/.../cache/old.tmp`。
  - 目录归档与单文件归档遇到首目标、`时间戳_basename`、`时间戳_1_basename` 及悬空软链接时均不覆盖，落到下一个唯一名；`/.` 规则被拒绝。
  - 回收站 helper 注入移动失败时写前记录被回滚且旧索引不变，真实移动成功仍追加记录；静态断言永久删除必须经过 `confirm` 且确认前不关闭弹窗。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：5 项通过，退出码 0。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_trash_legacy_warnings.py`：12 项通过，退出码 0。
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_glass_render.py`：3 项通过（`ALL PASS`），退出码 0。
- `git diff --check`：通过。
- `javac --release 17` 单独编译 `Cleaner.java` 仅有缺少 `android.content.Context`/同包 `RootShell` 的预期符号错误，无语法错误；带 stub 的完整编译在测试中通过。
- Kotlin 改动逐行自查语法/类型（无 kotlinc/Android SDK）：`BigInteger.valueOf(Long)`、`confirm` 尾随 lambda、`List<Array<String>>` 与状态赋值类型核对；未构建 APK、未在真机/模拟器运行，`mv -n`/toybox 行为沿用既有实现并需设备验收。

### 下一轮建议

- 按轮换进入 **主题 D：UI 细节与动效**：审查 `MainActivity.kt` 的弹窗/空状态/状态恢复与异常路径（如回收站操作完成后刷新清单、配置编辑状态、折叠/恢复、图标与空行），先跑现有测试基线，再做小而可验证的改动。
- 主题 C 后续深挖候选（留待再次轮到 C）：
  - `ScheduleReceiver` 长任务仍在 `goAsync` 线程执行 90–240 秒（OPTIMIZATION.md 未闭环 P1），以及 `AdgodScheduler.onAlarm` 配置读取/排程失败导致续排丢失、时区/时间变更重排。
  - `Cleaner.cfg` 仍用 `RootEnv.read` 在配置缺失/为空时回落默认（可能关闭回收站或丢失自定义白名单），可评估破坏性任务 fail-closed 或明确拒绝执行。
  - `runAllOnce` 子任务失败仍整体返回 0；`openTrash` 无完成标记且 `trashListScript` 静默跳过坏索引行；删除输出中的原始文件名可能伪造 `STAT=` 统计；`dex2oat` 的 `强制重新编译=0` 仍硬编码 `-f` 且非法目标模式会退化为编译全部第三方应用。
  - UI 与定时入口的统一串行 root 队列（OPTIMIZATION.md P2）；`thumbClean` 等仍以换行文本传递路径的分析/清理分支。

## 第 4 轮补记（commit `0a7115c`，原日志缺失，基于提交与 `tools/test_ui_details.py` 补记）— 主题 D：UI 细节与动效

- 改动文件：`app/AndroidManifest.xml`、`MainActivity.kt`、`Notifier.java`、`RuleDoc.java`、`liquid-dock/.../LiquidDock.kt`、`liquid-dock/.../internal/LiquidButton.kt`、`tools/test_ui_details.py`（新增）。
- 摘要：Activity 状态保存/恢复（tab、日志展开、上次耗时）与配置变更/回前台刷新帧记录周期；日志启动时读取尾部 64KB、保留空行过滤与完整日志导出并发保护；配置解析支持空行/注释/全角等号并修正规则插入位置与单行字段；补齐 28 项任务图标；修复回收站打开异常路径与命令弹窗状态；LiquidDock 空 tabs/越界 selectedIndex 保护与 FAB 按压裁切；FAB 拖拽缩放由线性改为 `tanh` 饱和；RuleDoc/Notifier 文案与固定通知 ID；manifest 补全 `configChanges`。

## 第 5 轮（2026-12-17）— 主题 E：代码质量

### 调研（/tmp/research，未进仓库）

- **Now in Android**（`android/nowinandroid`，commit `2982e63`，Apache-2.0）：
  - 读 `AGENTS.md`、`docs/ModularizationLearningJourney.md`：按单一职责拆分 feature/core，公共辅助放到可复用位置；读 `core/common/.../Result.kt` 与 `core/common/.../ResultKtTest.kt`：小而纯的辅助逻辑配直接单测；读 `app/.../NiaApp.kt:282` 的 `private fun Modifier.notificationDot()` 与 `core/designsystem/.../AppScrollbars.kt:171` 的 `private fun Modifier.scrollThumb(...)`：同文件重复的 Modifier/UI 链抽成命名扩展。
  - 采纳：`Modifier.pageScroll(bottomPad)`、`DialogNote`、`FormDialog`、`guardIdle()` 等小范围命名辅助；把扫描模型/协议解码拆到独立 `ScanModels.kt`（单 Activity 工程不引入 Gradle 模块，避免无谓结构膨胀）。
  - 不采纳：NiA 的多模块 Gradle 拆分与 ViewModel/UDF 重构（当前是单 Activity + AppState 架构，且本机无 Android 构建链，整模块拆分风险远大于本轮收益）。
- **compose-samples**（`android/compose-samples`，commit `924e1b5`，Apache-2.0）：
  - 读 `JetNews/.../ui/home/HomeScreens.kt:556` `PostListDivider`、`HomeScreens.kt` 多个小 composable、`PostCards.kt:55,69` `AuthorAndReadTime`/`PostImage`：把重复的展示片段拆成同文件私有小组件，调用点保持语义不变。
  - 采纳：弹窗说明文字/表单壳/确认清空日志等重复 UI 片段抽成 `DialogNote`/`FormDialog`/`confirmClearLog()`，不改变布局顺序与样式参数。
  - 不采纳：新增 Preview/测试模块（无 Android 编译器与截图测试环境）。
- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-common-shell/.../cmd/FlowCmdExtensions.kt`、`FlowCmd.kt`：把命令执行/结果/错误拼装收口为共享类型与扩展，避免各工具重复拼装；读 `app-common/.../StringExtensions.kt:14,32`：公共字符串辅助集中放置。
  - 采纳：Cleaner 的重复 shell 片段收口为 `APP_DATA_BASES`、`COMMON_SCAN_DIRS`、`LOG_FIND`、`TMP_LOG_FIND` 常量，并删除无调用 helper/API；保留生成脚本逐字节不变（`adgod_size` 移除除外）。
  - 不采纳：FlowShell/FlowCmd 抽象与并发哈希命令管线（会改动执行协议、超时与错误传播语义，留待有真机/构建环境再评估）。
- **Magisk**（`topjohnwu/Magisk`，commit `8f7824a`，GPL-3.0）：
  - 读 `scripts/util_functions.sh`：通用 shell 能力集中在 helper 段（`ui_print`/`set_perm` 等），脚本正文不重复内联实现。
  - 采纳：只保留实际被调用的 shell helper（删除 `adgod_size` 死代码），重复查找片段集中定义。
  - 不采纳：Magisk 的 `eval`/全局变量式 shell 风格（与 Cleaner 的 POSIX/mksh 兼容与引号安全边界不一致）。
- 只借鉴思路与参数，未复制任何上游代码；GPL-3.0 项目仅作阅读对照，未引入其源码。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/Cleaner.java`
- `app/src/com/adgod/app/RootEnv.java`
- `app/src/com/adgod/app/RootShell.java`
- `app/src/com/adgod/app/Notifier.java`
- `app/src/com/adgod/app/AdgodScheduler.java`
- `app/src/com/adgod/app/RuleDoc.java`
- `app/src/com/adgod/app/MainActivity.kt`
- `app/src/com/adgod/app/ScanModels.kt`（新增）
- `app/AndroidManifest.xml`
- `app/assets/admin/blacklist.md`、`dex2oat.md`、`file_sort.md`、`scan.md`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/DockGeometry.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDockColors.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/BackdropReplay.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/DampedDragAnimation.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/DockLensScale.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/DragGestureInspector.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/InteractiveHighlight.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidButton.kt`
- `tools/test_glass_render.py`、`tools/test_ui_details.py`
- `tools/test_code_quality.py`（新增）

1. **Cleaner.java：死代码清理、重复 shell 片段收口、注释与文档对齐**
   - 删除未调用：`adgod_size` shell helper、`coversWhite`、`trashInfoScript()`、单 id `estimateScript(Context, String)` 重载；`oldFile` 去掉未使用的 `selection` 分支/参数；`corpseScan/storageScan/apkClean/thumbClean/dbVacuum` 去掉未使用的 `Context` 参数；`memTrimScript` 去掉未输出的 `diff` 计算。
   - 提取 `APP_DATA_BASES`（4 处复用）、`COMMON_SCAN_DIRS`（scan/empty 复用）、`LOG_FIND`/`TMP_LOG_FIND`（logcat/system 复用）；导出全部 28 项任务脚本与 7 项勾选脚本对比修改前，除删除 `adgod_size` 与 memtrim 未用变量外逐字节一致。
   - 修复 `dex2Script` 的死局部变量：`强制重新编译=0` 现在真正省略 `-f`（此前 `force` 未使用、两条 `cmd package compile` 硬编码 `-f`）；默认 `=1` 输出与旧版一致。
   - 修正误导注释：`SKIP_CASE` 不再声称保护 Download 非临时文件、`dupScan` 改为“排序首份”而非“最旧”、`estimateScript` 标明调试/回归用途；`oldfile` 报告注释与实际行为对齐。
2. **Java 工具类死 API/不可达分支与命名**
   - `RootEnv`：删除无调用的 `dirOf/fileOf/readRaw/readDefault/exists/writeRaw`；去掉 `resolveName` 被 `equalsIgnoreCase` 覆盖的精确比较与 `adoptLegacy` 恒假自比较；类注释说明各方法名字映射范围。
   - `RootShell`：删除无调用的 `code()`、`execSh`、`execQuiet`、`which`、`suAvailable`、`runOnce`、`rootCheck`、`pathExists`、`SH`、重复的 `closeQuietly(OutputStream)`；`SU_CANDIDATES` 与 `PATH_DIRS` 合并为 `whichInPath("su")`（搜索顺序不变）；退出码注释补 `-101`。
   - `Notifier`：minSdk=26 下删除不可达的 `SDK_INT >= 26`/`>= 23` 分支，固定使用带 channel 的 Builder 与 `FLAG_IMMUTABLE`。
   - `AdgodScheduler`：`nextTrigger` 删除正则后不可达的长度/解析/负数判断；`valueOf` 重命名为 `configValue`（配置键读取语义，更新 Notifier 调用）。
   - `AndroidManifest.xml`：移除与 Gradle 冲突的过期 `versionCode=55`/`versionName=3.3.5`，版本只保留 `app/build.gradle.kts` 单一来源；保留 `VIBRATE`（LiquidDock haptic 可能依赖，未在本轮冒险删除）。
3. **RuleDoc 与默认资产文档一致**
   - `RuleDoc` 删除无调用的 `templateFor`；配置模板补齐全部 12 个时间键；MounterMover 模板补齐应用宝规则；黑名单说明改为实际行为（白名单子路径删除时受保护，而非“祖先整条跳过”）。
   - 同步修正 `scan.md`（分析八项及五个可处理入口）、`dex2oat.md`（补 `quicken`、`all` 等同 `app`、包名通配而非正则）、`file_sort.md`（时间戳前置而非追加）、`blacklist.md`（明确不支持 `/data/data` 且会被忽略）。
4. **MainActivity.kt：拆分模型、消除重复 UI/守卫代码**
   - 新增 `ScanModels.kt`：迁出 `ScanItem`、`ScanSelection`、`decodeProtocolPath`、`displayCandidatePath`（改为 `internal`），移除 MainActivity 中对应 import；主文件缩小并保持同包引用。
   - 删除“规则说明与模板”点击时计算却从未显示的 `textDialogBody`（连带 `RuleDoc.templateFor` 死调用），标题收口为 `RULE_DOC_TITLE` 常量。
   - 抽取 `confirmClearLog()`（日志卡片/设置页 2 处）、`DialogNote`（5 处弹窗说明样式）、`FormDialog`（规则编辑/自定义命令 2 处）、`guardIdle()`（6 处运行中提示返回）、`pageScroll(bottomPad)`（首页/任务页滚动链）。
   - `enabledIds()` 的任务键列表提升为顶层 `OneClickTaskConfigKeys` 并注明第二项是 config 键；导入 `Dp`/`BigInteger` 替换全限定名；`TrashDialog` 原路径副标题使用 `displayCandidatePath` 转义控制字符。
5. **liquid-dock：死代码、重复绘制与手势签名清理**
   - `DockGeometry` 删除无调用的 `horizontalOverhang` 与未使用构造默认值；`DockLensScale` 复用 `usableMaxWidth = Math.nextDown(maxWidth)`（3 处）。
   - 删除未写入的 `DockSettledPage` 语义键；`InteractiveHighlight` 删除 shader 未使用的 `size` uniform 与 setter、成员改私有、局部变量改名避免遮蔽；`DragGestureInspector` 去掉未使用的 `dragAmount`/`onDragEnd` 参数并更新两处调用点；`DockMotion.lift(slot)` 合并原 `release(slot)+lift()` 两次状态切换（最终状态一致）。
   - 抽取 `DrawScope.drawDockFallbackSurface`（LiquidButton/LiquidBottomTabs 复用）、`replayOnDraw(replay)`（底栏 base/labels 复用）、LiquidButton `buttonTransform` 本地辅助、`DockFloatingShadowCache` 阴影层绘制辅助；更新 `LiquidBottomTabs` 过时注释（移除已删除类名/不存在的 AnimatedVisibility/Slot 3 描述）。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_code_quality.py`：**6 项通过，退出码 0**（新增）。
  - 用最小 Android stub 一次性 `javac --release 17` 编译全部 8 个真实 Java 源文件（含 Cleaner/RootEnv/RootShell/Notifier/AdgodScheduler/RuleDoc/ScheduleReceiver/BootReceiver），无语法/类型错误。
  - 导出 28 项任务脚本 + 7 项勾选脚本 + estimate 脚本，全部 `sh -n` 通过；校验旧文件报告不再含 `ADGOD_ITEM` 旧分支、`adgod_size` 不再生成。
  - `强制重新编译=0/1` 两种配置下 `cmd package compile` 的 `-f` 行为符合文档。
  - 运行 RuleDoc 文档、RootEnv 名字映射、RootShell quote/Result、AdgodScheduler.nextTrigger 合法/非法输入；校验 12 个时间键与 MounterMover 规则均在模板中；校验文档/资产旧错误表述已移除。
  - 校验 manifest 不再含过期版本属性、Gradle 版本仍为 3.4.9/52；校验 MainActivity 拆分与去重静态接线、liquid-dock 死代码/辅助函数接线。
- 既有回归全部通过：`tools/test_cleanup_perf.py` 5 项 OK；`tools/test_security_safety.py` 9 项 OK；`tools/test_trash_legacy_warnings.py` 12 项 OK；`tools/test_glass_render.py` ALL PASS（更新 `replayOnDraw` 静态断言）；`tools/test_ui_details.py` 8 项 OK（因 `FormDialog` 抽取调整一处缩进正则断言）。
- `git diff --check`：通过。
- 修改前/后对比全部 Cleaner 导出脚本：除删除 `adgod_size` 与 memtrim 未用 `diff` 变量外逐字节一致；默认 `强制重新编译=1` 下 dex2 脚本与旧版一致。
- 无 kotlinc/Android SDK：Kotlin 改动未编译，已逐行核对语法/类型、import 使用与括号配对；未构建 APK、未在真机运行。

### 下一轮建议

- 按轮换进入 **主题 F：体积与启动**：先调研成熟项目的启动路径/懒加载/资源裁剪做法（如 Now in Android 启动与 baseline profile、compose-samples 延迟初始化、LiquidDock/Haze 的按需加载），再审查 `MainActivity.onCreate`（`RootEnv.ensureAll`、`AppState.init` 日志读取、`checkRoot` 线程、Compose 首帧）与 `app/build.gradle.kts` 的 release 混淆/裁剪、assets、未用资源；先跑现有测试基线再改。
- 主题 E 后续可继续深入（留待再次轮到 E）：
  - `MainActivity.finishScan/openTrash` 的 `ADGOD_ITEM_B64` 协议解析仍有重复，可在保留 `invalidProtocol` 语义下提取解析 helper。
  - `MainActivity` 版本号/任务数/配置份数仍有多处硬编码；`RuleDoc` 与 `RootEnv` 各维护一份配置名映射；`Cleaner.imScript/videoScript` 包缓存循环可继续收口。
  - `LiquidBottomTabs` 可把阴影缓存拆到独立文件（需 Kotlin 构建验证）；`LiquidDockDefaults.occupiedHeight/contentClearance` 未暴露 `hasAction` 参数；`dbVacuum` 预估包含 `com.adgod.app` 而执行跳过，可统一口径。
  - 本轮未做真机/构建验证；涉及 Kotlin 可见性/Compose 行为的改动建议在 Android 构建环境编译并跑一次底栏/弹窗冒烟。

## 第 6 轮（2026-12-17）— 主题 F：体积与启动

### 调研（/tmp/research，未进仓库）

- **Now in Android**（`android/nowinandroid`，commit `2982e63`，Apache-2.0）：
  - 读 `app/src/main/kotlin/com/google/samples/apps/nowinandroid/NiaApplication.kt`：`ImageLoader` 用 `dagger.Lazy` 延迟实例化；debug 下 StrictMode 的 `detectAll()` 用来发现主线程磁盘/网络访问。
  - 读 `app/src/main/kotlin/com/google/samples/apps/nowinandroid/MainActivity.kt`：SplashScreen 保持到异步 UI 状态就绪，`onCreate` 不阻塞等待数据；读 `benchmarks/.../StartupBaselineProfile.kt`、`app/build.gradle.kts`：启动 profile 通过 `includeInStartupProfile = true`、`dexLayoutOptimization = true` 与 `androidx.profileinstaller` 落地。
  - 采纳：把启动关键路径上的磁盘 IO/进程启动移出主线程、重对象按需初始化；不采纳 Baseline Profile/宏基准模块（本机无 Android 构建与真机基准链，无法生成、验证 profile 收益）。
- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app/src/main/java/eu/darken/sdmse/main/ui/MainActivity.kt`：在 `super.onCreate` 前先按主题设置 `window.decorView` 背景色，避免 Compose 首帧前白/黑闪；读 `app/.../MainViewModel.kt`：首屏状态用阻塞初值播种，避免首帧先渲染默认值再跳变；读 `app/.../App.kt`：非 UI 初始化通过 `appScope.launch` 等异步展开，不阻塞 `onCreate`。
  - 采纳：`window.setBackgroundDrawable(ColorDrawable(BgTop.toArgb()))` 提前到 `mochiEnableEdgeToEdge()`/`super.onCreate` 前，窗口底色与页面 `BgTop` 一致；启动日志与默认配置释放异步化。不采纳 Hilt/DataStore/多组件初始化架构（与当前单 Activity + AppState 结构差异过大）；仅阅读 GPL-3.0 项目，未复制代码。
- **mochi-compose**（`feice11/mochi-compose`，commit `018fe69`，Apache-2.0；另核 `mochi-icons/api/android/mochi-icons.api`）：
  - 读 `mochi-compose/src/androidMain/kotlin/ui/feice/mochi/theme/MochiGraphics.kt`：`MochiRendererEffect` 只登记生命周期、不提前创建 EGL 上下文；`MochiGraphicsWindowEffect` 把 `MochiBlurWarmup.run()` 放到 `Dispatchers.Default` 后台预热。
  - 读 `mochi-icons/src/androidMain/kotlin/ui/feice/mochi/icons/MochiIonicons.android.kt` 与 `IconStore.kt`：首次取图标时 `IconStore.data()` 在主线程同步读取 `lucide.txt`（约 500KB）+ `lucide-aliases.txt`（约 20KB）并建 2170 项索引；`lucide-index.txt`（约 324KB）与 `lucide-zh.txt`（约 104KB）只在 `catalog()`/`search()` 使用；`preload()` 会同时预热数据表与搜索索引。
  - 采纳：用 `MochiIonicons.exists(applicationContext, "trash")` 在后台线程只预热图标数据表（不读 428KB 的 catalog 索引资源），并捕获 `Throwable` 防止后台线程异常退出进程；不采纳 `preload(context)`（会额外解析当前页面不用的搜索索引，且与主线程共用同一把锁，收益不确定）。
- **compose-samples**（`android/compose-samples`，commit `924e1b5`，Apache-2.0）：
  - 读 `JetNews/app/src/main/java/com/example/jetnews/ui/home/HomeScreens.kt`、`PostContent.kt`：列表状态用 `rememberLazyListState`/`remember` 保持，避免重建；当前 adgod 首页/任务页固定任务数仍沿用第 2/4 轮的 Column 方案，不因本轮体积主题改动列表结构。
  - 不采纳：把固定任务页改成 LazyColumn（会改变此前验证过的滚动/保留状态语义，无真机滚动数据支持）。
- 许可证核对：上述项目为 Apache-2.0 或 GPL-3.0；本轮只借鉴思路与参数，未复制任何上游代码。另核对本仓库 `mochi-compose` 源码：`mochi-compose`/`mochi-icons` 不依赖 `material3`，`androidx.compose.material3` 只被 `LiquidDock.kt` 的 `Text`/`Icon` 使用。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/RootEnv.java`
- `app/src/com/adgod/app/MainActivity.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt`
- `liquid-dock/build.gradle.kts`
- `app/build.gradle.kts`
- `gradle/libs.versions.toml`
- `tools/test_ui_details.py`
- `tools/test_size_startup.py`（新增）

1. **启动路径主线程减负**
   - `RootEnv.ensureAllAsync(Context)`：每进程启动一次后台线程执行 `ensureAll`，把首次启动 7 份默认配置的读取 + 原子写 + fsync 移出主线程；`readForTask` 在读取前 `awaitEnsure(5000)`，保证任务脚本不会因配置尚未释放而误报失败；同步 `ensureAll` 保留给测试/显式调用方。`MainActivity` 改调 `RootEnv.ensureAllAsync(applicationContext)`。
   - `AppState.init()` 的 `loadRecentLogLines()`（最多 64KB 日志读取）与“adgod 3.4.9 就绪”日志追加移到 daemon 线程 `adgod-startup-log`；先读旧日志再写新日志，保持原有顺序；日志预览赋值仍用 `logGeneration` 校验，清空日志后旧读取不会回填；线程体捕获 `Throwable`。`init()` 仍同步读 `config.md`，保留 `统计清零` 首次启动立即生效的语义。
   - `checkRoot()` 从 `init()` 移到 `AppState.onUiReady()`，由 `AdgodApp` 的 `LaunchedEffect(Unit)` 在首次组合提交后触发，避免 `su` 进程启动与首帧组合争抢；顶栏/设置页手动重新检测入口不变。
   - `MainActivity.onCreate` 在 `mochiEnableEdgeToEdge()` 与 `super.onCreate` 前设置窗口背景为 `BgTop`，消除主题默认底色到首帧的闪屏。
   - 启动时后台线程 `adgod-icon-warmup` 调用 `MochiIonicons.exists(applicationContext, "trash")` 预热图标数据表，减少首帧主线程解析 500KB `lucide.txt` 的阻塞；不调用 `preload`，不读取未使用的搜索索引资源；异常全部吞掉。
2. **APK 体积：移除未用依赖，liquid-dock 去掉 material3**
   - `LiquidDock.kt` 的 `Text` 改为 foundation `BasicText`（`labelStyle`/`badgeStyle` 显式合并 color/fontSize/fontWeight/lineHeight/shadow，保持原 `DockTextStyle`、行高、省略与徽标样式）；`Icon` 改为 foundation `Image` + `rememberVectorPainter` + `ColorFilter.tint`，保留 `contentDescription` 与 `Role.Image` 语义，`foreground == Color.Unspecified` 时不加 tint。
   - `liquid-dock/build.gradle.kts` 删除 `implementation(libs.compose.material3)`；`app/build.gradle.kts` 删除未使用的 `implementation(libs.mochi.ios)`；`gradle/libs.versions.toml` 删除 `compose-material3`、`mochi-ios` 条目。`mochi-compose`/`mochi-icons` 自身不依赖 material3，移除后该依赖不再进入应用运行时类路径。
3. **不采纳项与理由**
   - 不把 `MochiConfirmationDialog(visible = false)` 改成条件组合：mochi 的对话框关闭依赖保持组合时的退出动画，提前移除会截断动画。
   - 不移除 `compose-animation`：mochi-compose 源码使用 `AnimatedContent` 等完整 animation API，保留显式依赖避免构建解析风险。
   - 不引入 Baseline Profile/宏基准模块：当前环境无 Android SDK/真机，无法生成与验证。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_size_startup.py`：**3 项通过，退出码 0**（新增）。
  - 从真实 `RootEnv.java` 编译（stub `Context`/`AssetManager`，每次 asset 读取人为延迟 60ms）：`ensureAllAsync` 立即返回（<250ms），`readForTask("config.md")` 等待后台释放完成（>=300ms）并读到正确内容，7 份配置全部落盘，第二次 `ensureAllAsync` 立即返回（<100ms）。
  - 静态校验：`MainActivity` 窗口背景在 `mochiEnableEdgeToEdge`/`super.onCreate` 前且颜色取 `BgTop`；`ensureAllAsync(applicationContext)` 已接线；`init` 不再直接读日志/调 `checkRoot`；`initStartupLog` 用 daemon 线程 + generation 守卫 + try/catch；`onUiReady` 由 `LaunchedEffect(Unit)` 调用；图标预热只调 `exists` 不调 `preload`。
  - 静态校验依赖与渲染替代：`mochi-ios`/`compose-material3` 已从构建与版本目录移除；`LiquidDock.kt` 不再 import `androidx.compose.material3`，使用 `BasicText`×2、`rememberVectorPainter`、`ColorFilter.tint`、`Role.Image`；全仓库 Kotlin 源码无 material3 import。
- 既有回归全部通过：`tools/test_cleanup_perf.py` 5 项 OK；`tools/test_code_quality.py` 6 项 OK（含全部 8 个 Java 源文件带 stub `javac --release 17` 编译）；`tools/test_glass_render.py` ALL PASS；`tools/test_security_safety.py` 9 项 OK；`tools/test_trash_legacy_warnings.py` 12 项 OK；`tools/test_ui_details.py` 8 项 OK（日志断言改为异步 `val recent = loadRecentLogLines()` + generation 守卫）。合计 46 项通过。
- `git diff --check`：通过。
- `javac --release 17` 单独编译 `RootEnv.java` 仅有缺少 `android.content.Context`/`AssetManager` 的预期符号错误，无语法错误；带 stub 全量编译通过。
- 无 kotlinc/Android SDK：Kotlin 改动未编译，已逐行核对 `BasicText`/`Image`/`rememberVectorPainter`/`ColorFilter`/`semantics` 签名与类型、import 无重复、括号配对；未构建 APK、未在真机/模拟器运行，启动耗时与 APK 体积变化尚未实测。

### 下一轮建议

- 按轮换进入 **主题 G：电池与后台**：审查 `AdgodScheduler`/`ScheduleReceiver`/`BootReceiver`/`Notifier` 的唤醒与闹钟续排、`goAsync` 长任务、时区/时间变更重排、通知 channel 重复创建、root 命令并发队列与 IO 频率；先跑现有测试基线再改。
- 主题 F 后续可继续深入（留待再次轮到 F，最好先有真机冷启动/APK 体积数据）：
  - 用 `FrameMetrics` 对比本轮前后冷启动首帧与主线程阻塞，确认图标数据表后台预热是否与首帧有效重叠；若首帧仍有图标解析成本，可评估在后台预解析首页用到的少量 `ImageVector`（注意缓存 key 的 style/weight/optical）。
  - 评估把 `AppState.init` 的 `config.md` 读取与 `统计清零` 处理也移出主线程（需处理与用户编辑配置的竞态，以及 legacy 中文配置迁移时的首次读取顺序）。
  - 在可构建 Android 环境核对 `material3` 移除后的实际 APK 体积、`BasicText`/`Image` 底栏视觉与无障碍语义，并验证 `MochiIonicons.exists` 预热线程与 mochi 内部 `IconStore` 锁竞争；可再评估排除 `mochi-icons` 未用的 `lucide-index.txt`/`lucide-zh.txt` 资源（约 428KB 未压缩）是否值得。
  - `RootEnv.ensureAllAsync` 在旧版中文文件名迁移场景下，`init()` 读取 `config.md` 可能先回退 assets（影响一次启动的 `统计清零` 判定）；后续可让 `init` 等待或先同步迁移 `config.md`。

## 第 7 轮（2026-12-17）— 主题 G：电池与后台

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-tool-scheduler/src/main/java/eu/darken/sdmse/scheduler/core/SchedulerRestoreReceiver.kt`：恢复广播白名单包含 `MY_PACKAGE_REPLACED` 与 `BOOT_COMPLETED`；只做幂等重排，不执行清理；用 `goAsync()` 但仅等待调度状态就绪后迅速 `finish()`。
  - 读 `SchedulerManager.kt`：按唯一 work 名 `enqueueUniqueWork(..., REPLACE/APPEND_OR_REPLACE)` 保证每项只留一个待执行；可选 `setRequiresBatteryNotLow`/`setRequiresCharging` 约束；调度状态与配置变化统一对账。
  - 读 `SchedulerWorker.kt`：长任务交给 WorkManager worker；`finally` 里无条件重排下一次；失败/重试也不返回 `Result.failure` 以免切断循环链；需要长时运行时声明 foreground info。
  - 读 `SchedulerNotifications.kt`：通知 channel 在组件初始化时只创建一次；进度/结果通知分离。
  - 读 `Schedule.kt`：用本地时区 + `plusDays` 日历运算保持本地 H:mm（含 DST 说明）；对“过早重排”有保护。
  - 采纳：恢复广播幂等重排；配置/排程失败不静默停排；通知 channel 每进程只建一次；错误在 `finally` 之后仍可恢复续排的思路。
  - 不采纳：WorkManager + Hilt + foreground worker 整套迁移（需新增依赖/前台服务类型/通知与真机验证，本轮无 Android 构建与设备环境）；电量/充电约束（会改变用户明确设定的定时合同，且当前无对应配置项）。
- **Now in Android**（`android/nowinandroid`，commit `2982e63`，Apache-2.0）：
  - 读 `core/data/src/main/kotlin/com/google/samples/apps/nowinandroid/core/data/util/TimeZoneMonitor.kt`：监听 `ACTION_TIMEZONE_CHANGED`，Android R+ 读取 `EXTRA_TIMEZONE`，用 `distinctUntilChanged`/`conflate`/`shareIn` 合并重复通知，说明时区变化必须触发本地时间重算。
  - 读 `sync/work/src/main/kotlin/com/google/samples/apps/nowinandroid/sync/initializers/SyncInitializer.kt` 与 `SyncWorkHelpers.kt`：唯一工作名 + `ExistingWorkPolicy.KEEP` 去重；通知 channel 在构建通知时按需创建。
  - 读 `sync/workers/SyncWorker.kt`：`OneTimeWorkRequest` 的 `setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)`，配额不足时退化为普通任务而不是失败。
  - 采纳：时区/手动改时后重排；重排使用同 requestCode + `FLAG_UPDATE_CURRENT` 保持幂等，每个任务始终只有一个 PendingIntent 闹钟；不监听 `DATE_CHANGED`（每天午夜唤醒一次得不偿失）。
  - 不采纳：引入 WorkManager/Expedited 工作（同上，需构建与真机验证）。
- **Magisk**（`topjohnwu/Magisk`，commit `8f7824a`，GPL-3.0）：
  - 读 `app/core/src/main/java/com/topjohnwu/magisk/core/Receiver.kt`：广播按 action 白名单分发，`MY_PACKAGE_REPLACED` 有独立处理分支。
  - 读 `app/core/src/main/java/com/topjohnwu/magisk/core/JobService.kt`：长时后台工作用 `JobScheduler`/`JobService` + `jobFinished`，可声明周期/网络/空闲约束。
  - 采纳：广播 action 白名单 + 幂等恢复；`MY_PACKAGE_REPLACED` 只恢复排程、不触发清理。
  - 不采纳：本轮不把清理直接迁到 `JobService`（同 SD Maid 迁移理由；且 `setAndAllowWhileIdle` 触发后普通 Job 在 Doze 下可能延迟，需真机确认前台执行路径）。
- 只借鉴思路与参数，未复制任何上游代码；SD Maid SE/Magisk 为 GPL-3.0 仅作阅读对照，Now in Android 为 Apache-2.0。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/AdgodScheduler.java`
- `app/src/com/adgod/app/BootReceiver.java`
- `app/src/com/adgod/app/ScheduleReceiver.java`
- `app/src/com/adgod/app/Notifier.java`
- `app/src/com/adgod/app/MainActivity.kt`
- `app/src/com/adgod/app/RuleDoc.java`
- `app/AndroidManifest.xml`
- `app/assets/admin/config.md`
- `tools/test_code_quality.py`（补齐 Intent/Log stub）
- `tools/test_battery_background.py`（新增）

1. **系统时间/时区/应用更新后幂等重排**
   - `AndroidManifest.xml` 的 `BootReceiver` intent-filter 增加 `MY_PACKAGE_REPLACED`、`TIME_SET`、`TIMEZONE_CHANGED`（保留 `BOOT_COMPLETED`）；不加 `DATE_CHANGED`，避免每天午夜无意义唤醒耗电。
   - `BootReceiver` 新增 `handlesAction` 白名单（4 个系统受保护广播），只调用 `rescheduleAll` 重排、绝不执行清理；非白名单直接返回；保留 `goAsync()` + 后台线程 + `finally pending.finish()`。`rescheduleAll` 用同 requestCode + `FLAG_UPDATE_CURRENT`，重复触发保持每任务仅一个闹钟。
2. **配置读取失败不再静默永久停排 / 不再被默认配置误取消**
   - `AdgodScheduler.rescheduleAll` 改用 `RootEnv.readForTask`（严格读取）；读取失败返回 `-1` 并保留现有闹钟，不再用 assets 默认 `定时任务=0` 取消用户排程。保存配置/手动重排 toast 与设置页文案分别提示“读取配置失败”或“总开关/任务开关未开，或时间格式无效”。
   - `onAlarm` 改为返回结构化状态码（`SKIP/RUN/CONFIG_RETRY/CONFIG_STOPPED/RUN_RESCHEDULE_FAILED`）；配置读取失败时 fail-closed 不执行清理，按 30 分钟间隔最多重试 3 次（`MAX_CONFIG_RETRIES=3`），重试序号写入 PendingIntent extra `retry_attempt`（随进程重启保留，无需额外 SharedPreferences/IO），总唤醒次数有上限；成功读取后正常排下一天并重置 extra=0。
   - 检查 `schedule()` 返回值：`setAndAllowWhileIdle` 抛错时不再忽略，返回 `RESULT_RUN_RESCHEDULE_FAILED`，本次任务仍执行但通知文案明确提示“下次排程失败，请手动重新排程”。
3. **Receiver/通知路径的后台健壮性与耗电细节**
   - `ScheduleReceiver` 读取 `retry_attempt` 并按状态处理：首次配置失败通知“已延后”（后续重试不重复打扰），达到上限通知“已暂停”；`Cleaner.run` 抛 RuntimeException 也发失败通知；`pending.finish()` 仍在 `finally`；已有“先续排下一天再执行清理”的顺序保持不变。
   - `Notifier` 每进程只创建一次通知 channel（`channelReady`），避免每次通知重复 binder 调用；保留原 `IMPORTANCE_LOW`、固定通知 ID 与不可变 PendingIntent。
   - `MainActivity.runAsync` 把 `Notifier.maybeNotify` 移出 `runOnUiThread`，在后台线程完成读配置与通知调用，避免主线程磁盘 IO/系统服务绑定；`explainKey` 时间键说明补充“省电时可能延后”。
4. **Doze/非精确闹钟文案修正**
   - `AdgodScheduler` 类注释、`config.md`、`RuleDoc` 配置说明统一改为“非精确闹钟，省电/Doze 下可能延后数分钟至一小时以上；开机、时区/时间变更、应用更新后自动重排；配置读取失败会延后重试并通知”，替换原来“延迟几分钟”的过窄描述。
5. **不采纳项与理由**
   - 不把 90–240 秒清理从 `goAsync` 迁到 WorkManager/JobScheduler/前台服务：需新增依赖或前台服务类型、权限、通知与 Doze 行为验证，当前环境无 Android 构建与真机，贸然改会引入不可验证的后台执行风险；留作下一轮 G 深化项。
   - 不按同时间合并闹钟/串行化定时任务：默认配置 2:35 有三项任务，合并或串行会改变广播时限与通知行为，需真机验证后再做；也不做“运行中跳过”以免默认同刻任务被静默丢弃。
   - 不监听 `DATE_CHANGED`：每天午夜唤醒只为重排属于净增耗电；时区/手动改时/包更新已覆盖实际偏移场景。
   - 不新增“低电量/充电时才运行”约束：当前配置无此合同，自动跳过会改变用户明确开启的定时清理行为；如后续增加配置键再评估。
   - `Notifier.enabled` 保留配置缺失时回退 assets 默认（`通知=1`）：这样配置损坏时“配置读取失败/已暂停”告警仍能送达用户。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_battery_background.py`：**9 项通过，退出码 0**（新增）。
  - 用最小 Android stub 编译真实 `AdgodScheduler.java`、`BootReceiver.java`、`ScheduleReceiver.java`、`Notifier.java`、`RootEnv.java` 并运行真实逻辑（fake AlarmManager/PendingIntent/NotificationManager/Context）。
  - 覆盖：`onAlarm` 正常续排（`retry=0`、`RTC_WAKEUP`、次日时间未来且合理）与禁用任务取消；配置缺失时 30 分钟延迟、`retry_attempt` 递增 1→2→3、第 4 次停止且不再排闹钟、`rescheduleAll` 返回 -1 且不取消/不新增闹钟；`AlarmManager` 抛错时返回 `RESULT_RUN_RESCHEDULE_FAILED`；BootReceiver 四类系统广播白名单/非法广播忽略/重排计数；ScheduleReceiver 成功/失败/超时/异常通知、配置重试与停止通知（首次与最终各一次，中间重试不重复）、排程失败仍执行任务并在通知带提示；通知 channel 两次通知只创建一次。
  - 静态校验：manifest 新增 4 个 action 且无 `DATE_CHANGED`；`rescheduleAll`/`onAlarm` 均用严格 `readForTask`、检查 `schedule` 返回值；`Notifier.maybeNotify` 位于 `runOnUiThread` 之后；文案不再含“延迟几分钟”。
- 既有回归全部通过：`tools/test_cleanup_perf.py` 5 项 OK；`tools/test_code_quality.py` 6 项 OK（含全部 8 个 Java 源文件带 stub `javac --release 17` 编译）；`tools/test_glass_render.py` ALL PASS；`tools/test_security_safety.py` 9 项 OK；`tools/test_size_startup.py` 3 项 OK；`tools/test_trash_legacy_warnings.py` 12 项 OK；`tools/test_ui_details.py` 8 项 OK。合计 52 项 unittest + glass 脚本全部通过。
- `git diff --check`：通过。
- 单独 `javac --release 17` 检查改动的 4 个 Java 文件仅有缺少 `android.*` 的预期符号错误，无语法错误；带 stub 全量编译通过。
- 无 kotlinc/Android SDK：Kotlin 改动仅 `MainActivity.kt` 的 `runAsync` 通知顺序、toast 文案与 `explainKey` 文本，已逐行核对括号/缩进/字符串与 `when` 表达式类型；未构建 APK、未在真机/模拟器验证闹钟、Doze、通知与广播时限。

### 下一轮建议

- 按轮换进入 **主题 H：测试覆盖**：给核心逻辑补 Python 回归测试并运行；可优先覆盖尚未有直接测试的 `RootDirectory` 路径/大小解析、`ScanModels` 协议解码边界、`FrameMetricsRecorder` 统计/导出格式、`Cleaner` 关键 shell 函数边界，以及 `MainActivity` 配置解析/状态恢复的静态与逻辑回归；先跑现有 8 个脚本基线。
- 主题 G 后续可继续深入（留待再次轮到 G）：
  - 在可构建 Android/真机环境把定时清理从 `ScheduleReceiver` 的 `goAsync` 长任务迁到 `JobScheduler`/WorkManager 前台 worker（参考 SD Maid `SchedulerWorker`），验证 Doze 投递延迟、10 分钟 job 上限、进程回收续跑与通知权限拒绝路径；不要用唤醒锁硬扛。
  - 评估同一 `H:mm` 多个任务的闹钟合并/批处理（默认配置 2:35 有 logcat/数据库/短视频三项），减少唤醒与并发 root；需先设计单广播多任务协议与失败通知汇总，并在真机验证广播时限。
  - 统一 UI 手动清理与定时清理的串行 root 队列/互斥（`OPTIMIZATION.md` P2），避免回收站索引并发；需保证 UI 不被后台长任务无限阻塞。
  - 继续细化 `rescheduleAll` 结构化返回（scheduled/disabled/invalid/failed 分项）与 UI 失败条目展示；评估 `nextTrigger` 在 DST/时区边界用 `java.time`（minSdk 26 可用）替换 `Calendar` 的跨时区单测。
  - `RootShell` 超时路径仍存在“`kill()` 后再 `finally` 重复强杀”和只杀直系 `su` 子进程的问题，可在真机确认进程组清理方案后再改。

## 第 8 轮（2026-12-17）— 主题 H：测试覆盖

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-common/src/test/java/eu/darken/sdmse/common/hashing/HasherTest.kt`：对字符串与文件两种入口分别做直接输入/输出断言（MD5/SHA1/SHA256 固定向量），边界样例放在同一测试类中逐条断言。
  - 读 `app-common-io/src/test/java/eu/darken/sdmse/common/files/local/ipc/FileOpsHostTest.kt`：用真实临时目录跑文件操作，类注释明确列出因依赖设备 `android.system.Os`/Robolectric 而**不覆盖**的路径及原因；测试结束统一 `cancelAndJoin` 后清理目录。
  - 读 `app-common-io/src/test/java/eu/darken/sdmse/common/pkgs/PkgExtensionsTest.kt`：用小 fixture builder 覆盖纯分类逻辑的启用/禁用/系统/隐藏/归档矩阵。
  - 读 `app-tool-scheduler/src/test/java/eu/darken/sdmse/scheduler/core/ScheduleTest.kt`：按时间边界（时区、冲突、刚好错过、重排）列矩阵逐条断言；读 `app-common-io/src/test/java/eu/darken/sdmse/common/root/RootManagerTest.kt`：用计数 probe 验证记忆化与刷新失效。
  - 采纳：真实临时文件系统 + 边界矩阵 + 明确声明“本环境不覆盖的设备路径”；不采纳 kotest/mockk/Robolectric（本机无 Android 测试依赖与构建链），仅阅读 GPL-3.0 源码未复制。
- **Now in Android**（`android/nowinandroid`，commit `2982e63`，Apache-2.0）：
  - 读 `core/common/src/test/kotlin/com/google/samples/apps/nowinandroid/core/common/result/ResultKtTest.kt`：纯 JVM 测试只覆盖无 Android 依赖的公共逻辑，直接断言结果状态与错误分支，不启动 UI。
  - 采纳：把可执行的 Java/Shell 核心逻辑与无法在本机编译的 Kotlin UI 逻辑分开测试；不采纳其 JUnit/Turbine 依赖栈。
- **compose-samples**（`android/compose-samples`，commit `924e1b5`，Apache-2.0）：
  - 读 `Jetcaster/core/domain/src/test/kotlin/com/example/jetcaster/core/domain/PodcastCategoryFilterUseCaseTest.kt`：用 test double 驱动纯领域逻辑，覆盖空输入与正常输入分支；不依赖 Compose 渲染即可回归业务规则。
  - 采纳：对无 Kotlin 编译器的 Kotlin 逻辑采用“可执行 shell 模板 + 源码契约断言”的双层回归，并明确不把翻译后的 Python 模型当生产代码测试。
- 只借鉴思路与参数，未复制任何上游代码。

### 本轮改动

改动文件：
- `tools/test_core_logic.py`（新增，14 项 unittest）
- `app/src/com/adgod/app/Cleaner.java`（4 处边界修复）
- `OPTIMIZE-LOG.md`

1. **新增 `tools/test_core_logic.py`（14 项回归）**
   - **真实 Java 可执行测试**：用最小 Android stub `javac --release 17` 编译真实 `Cleaner.java`/`RootEnv.java`/`RootShell.java`/`AdgodScheduler.java` 与 `LogicHarness`，覆盖：
     - `Cleaner.parseStats` 空/多行/CRLF/非法数字/行首锚定/饱和累加；
     - `val`/`valInt`/`readList`/`normalizeWhitePath`/`isWhite`/`safeJunkPath`/`safeRulePath`/`selectionRoot`/`isSelectionPathAllowed`/`norm`/`classify` 边界矩阵；
     - `RootEnv` 名字映射（null/大小写/简写/穿越/未知）、BOM 读写、缺失/空/超 8MB 回退与 `readForTask` 失败关闭、`reset` 恢复默认与未知名校验、`ensureAll` 旧中文名迁移且不覆盖已有文件；
     - `RootShell.quote`/`Result` 字段与 `combined()`、`AdgodScheduler.configValue`（CRLF/全角等号/注释/重复键首项生效）；
     - `Cleaner.TASKS` 28 项分组、`SCHEDULE` 12 项、`MainActivity.OneClickTaskConfigKeys` 20 项与 `config.md` 键的三方一致性。
   - **真实生成 shell 沙盒执行**：覆盖 `deleteSelectedScript`（非回收站去重、范围/扩展名/软链/越界拒绝、含单引号/制表符/换行文件名、空列表拒绝）、`trashSelectedScript`（恢复/永久删除/字节统计/非法项忽略/Base64 键含特殊路径）、`trashRestoreScript`（尾斜杠原路径拒绝）、`trashListScript`（跳过缺失对象与非法记录）、`trash1`（黑名单尾斜杠根目录被拒绝）、`dex2`（实际编译按 `编译应用` 通配过滤并排除 `com.adgod.app`）、协议函数（空 Base64 拒绝、`adgod_pair_safe` 尾斜杠/穿越/保留叶名拒绝）。
   - **Kotlin 内嵌 shell 模板执行**：从 `RootDirectory.kt` 提取真实 `read`/`sizes` 模板在临时目录执行，覆盖空格/制表符/换行/中文/引号/短横线文件名、文件目标 `F` 头、缺失父目录退出 3、`sizes` 的 `?` 失败行与 `lines()` 尾空行契约；并静态锁定解析分支顺序、排序比较器与提示优先级。
   - **Kotlin 纯逻辑源码契约**：`ScanModels.kt` 的 Base64 正则/规范重编码/严格 UTF-8/路径与 NUL 校验、`displayCandidatePath` 分支顺序与 `\uXXXX` 小写格式；`FrameMetricsRecorder.kt` 的 22 列导出表头与逐行 22 字段、摘要/空标记、统计公式/阈值/阶段顺序/清理与关闭路径；`MainActivity.kt` 的 `logPath`/`dfPaths`/`duplicateSize` 实际正则用例，以及配置解析、状态恢复、日志保留/轮转、协议解析、`human`/`formatDuration` 契约。
2. **写测试时发现并修复的 4 处边界缺陷（均有回归覆盖）**
   - `Cleaner.parseStats` 改为仅匹配行首 `STAT=`/`EST=` 整行，并使用饱和加法：避免文件名中的 `/tmp/STAT=9|99` 被误计、`Long` 溢出回绕为负数。
   - `safeJunkPath`/`safeRulePath` 拒绝末尾 `/`：此前黑名单 `/storage/emulated/0/` 或 `/data/local/tmp/` 会绕过根目录/受保护目录判断，被当作整目录清理根；规则源/目标 `/storage/emulated/0/` 同样绕过根目录保护。
   - `selectionProtocolFunctions` 的 `adgod_decode_item` 拒绝空输入与解码后空路径：与 `adgod_decode_path` 和 `ScanModels.decodeProtocolPath` 的非空约定一致。
   - `trashShellFunctions` 的 `adgod_pair_safe` 拒绝原路径以 `/` 结尾：此前恢复时 `mkdir -p "${orig%/*}"` + `mv` 会把对象移进目录却报告成功并删除索引记录。
3. **不采纳项与理由**
   - 不引入 kotest/mockk/Robolectric/JUnit 测试栈：本机无 Android 构建链与依赖缓存，新增测试应能直接 `python3 tools/test_core_logic.py` 运行。
   - 不把 Kotlin 纯函数翻译成 Python 模型当作“生产代码测试”：Python 模型只能测模型自身；本轮仅对可执行的真实 Java/Shell 做行为测试，对 Kotlin 采用源码契约与真实 shell 模板执行，并在文件头明确列出设备专属未覆盖项。
   - 本轮未改 `MainActivity.kt`/其他 Kotlin 文件，避免无编译器环境下引入 UI 回归。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_core_logic.py`：**14 项通过，退出码 0**（新增；约 19s）。
  - 覆盖上述 Java 可执行边界、沙盒 shell 脚本、`RootDirectory` 真实模板执行、Kotlin 源码契约与跨文件配置一致性。
- 既有回归全部通过：`tools/test_cleanup_perf.py` 5 项 OK；`tools/test_security_safety.py` 9 项 OK；`tools/test_trash_legacy_warnings.py` 12 项 OK；`tools/test_code_quality.py` 6 项 OK（含全部 8 个 Java 源文件带 stub `javac --release 17` 编译与 28 项任务脚本 `sh -n`）；`tools/test_ui_details.py` 8 项 OK；`tools/test_size_startup.py` 3 项 OK；`tools/test_battery_background.py` 9 项 OK；`tools/test_glass_render.py` ALL PASS。合计 66 项 unittest + glass 脚本全部通过。
- `git diff --check`：通过。
- 单独 `javac --release 17` 检查 `Cleaner.java` 仅有缺少 `android.*`/`RootShell`/`RootEnv` 的预期符号错误，无语法错误；带 stub 全量编译通过。
- 本轮未改 Kotlin 源码，无需 Kotlin 语法自查；未构建 APK、未在真机/模拟器运行（真机行为仍以设备测试为准）。

### 下一轮建议

- 按轮换进入 **主题 I：调研轮**：深挖一个成熟开源项目（可结合本轮已读的 SD Maid SE 调度/去重/文件操作或 mochi-compose 渲染/主题），产出对比清单并落地性价比最高的一项；候选切入点包括 `Cleaner` 任务脚本的预估/实际口径统一（`dex2` 预估未按 `编译应用` 过滤且含自身、`dbvacuum` 预估含 `com.adgod.app`、`adgod_rmdir_list` 预估未套白名单）、`empty` 的 Android/data `.nomedia` 与 `.adgod.*` 保护、`loadRecentLogLines` 窗口起始行边界。
- 主题 H 后续可继续深入（留待再次轮到 H，最好在有 Android 构建环境后）：
  - 把 `MainActivity` 的配置解析/协议解析提取为可执行纯 Java 辅助并用现有 harness 做行为测试；目前 `parseKeyValue`/`valueOf`/`parseConfig`、`decodeProtocolPath`、`displayCandidatePath`、`FrameMetricsRecorder` 仅源码契约覆盖，Kotlin 编译型单测仍需 kotlinc/JVM 环境。
  - 继续补 Cleaner 未执行脚本的边界：`empty`/`logfiles`/`corpse`/`cachetop`/`brokenlink`/`oldfile`/`dbvacuum`/`storage` 的异常路径、超时/截断/符号链接与白名单交互；给 `deleteSelectedScript`/`trashSelectedScript` 增加路径含换行/单引号/超长/重复项的更多 fuzz 样例。
  - 评估把 `MainActivity` 配置解析中 `parseKeyValue` 与 `Cleaner.val`/`AdgodScheduler.configValue` 的混合分隔符语义统一（当前 `a＝b=c` 在三处结果不同），并为 `统计清零` 正则补全角空白（U+3000）与 CRLF 用例；修复前先确认旧配置兼容策略。
  - 在真机/Android 构建环境补 `FrameMetricsRecorder` 回调线程/导出格式与 LiquidDock 底栏冒烟测试，并记录基线（avg 10.9ms / p95 21.2ms）复测结果。

## 第 9 轮（2026-12-17）— 主题 I：调研轮（空文件/空目录清理保护与预估口径）

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-tool-systemcleaner/src/main/java/eu/darken/sdmse/systemcleaner/core/filter/stock/EmptyDirectoryFilter.kt`：`protectedBaseDirs` 保护 DCIM/Pictures/Movies/Music/Download/Documents 等顶层目录及 `Android/data`、`Android/media`、`Android/obb`；`pkgAreas` 排除 Android/data、Android/media、Android/obb 下的一级包名目录与二级 `files`/`cache`；`pathExclusions` 排除 `.stfolder`（Syncthing 标记）与 `.trash-storage`（Android 17 MediaProvider 回收站）；空目录判定递归检查子树并用 `subtreeCache` 合并同一目录的重复列举，遇到首个文件即停止列举。
  - 读 `app-tool-systemcleaner/src/test/java/eu/darken/sdmse/systemcleaner/core/filter/stock/EmptyDirectoryFilterTest.kt`：用例明确断言顶层受保护目录、Android/data 包名目录与 `files`/`cache` 不删，嵌套空目录只列一次，不可读目录阻断祖先。
  - 读 `app-tool-appcleaner/src/main/java/eu/darken/sdmse/appcleaner/core/forensics/filter/DefaultCachesPublicFilter.kt`、`ThumbnailsFilter.kt`：`IGNORED_FILES = listOf(".nomedia")`，匹配到 `.nomedia` 直接返回 null；读 `app-tool-corpsefinder/src/main/java/eu/darken/sdmse/corpsefinder/core/filter/PublicDataCorpseFilter.kt`：`excludedNames` 含 `.nomedia`、`hosts`、`lost+found`。
  - 采纳：`.nomedia` 作为媒体标记文件不参与删除（对应 adgod 的共享 `SKIP_CASE` 与 `empty` 的 Android/data 分支）；空目录清理保护 Android 子树与 `.stfolder`/`.trash-storage` 标记目录；清理前统一应用白名单/保护规则，而不是预估与实际各一套口径。
  - 不采纳：`subtreeCache`/递归空树单次列举与 `filterDistinctRoots` 删除框架（需要常驻状态和 Kotlin 侧文件系统抽象，当前纯 shell 脚本用有界 3 轮 `find -depth -empty` + `rmdir` 已可验证）；也不引入其 Hilt/DataStore/排除规则配置体系。
- **ClearBox**（`FLYCOM-E/ClearBox`，commit `16b2968`，GPL-3.0）：
  - 读 `src/storage_clean.c`：`storage_clear` 在内部存储根跳过 `Android` 目录（由专门缓存清理函数按白名单处理）；删除空文件时明确跳过 `.nomedia`；跳过符号链接；只在子目录清空后才 `remove` 目录本身，`home == 0` 不删除存储根；`.thumbnails` 单独处理。
  - 读 `src/INCLUDE/utils.c`：`s_remove` 返回实际删除字节数、`get_path_size` 跳过符号链接；`src/app_cache_clean.c` 通过包名白名单决定是否清缓存。
  - 采纳：空目录深度清理跳过整个 `SD/Android` 子树（宁可少删，不碰应用私有布局）；`empty` 的 Android/data 零字节扫描显式排除 `.nomedia`；共享 `SKIP_CASE` 统一保护 `.nomedia`。
  - 不采纳：ClearBox 的 C 程序整体架构、包名缓存白名单语义（与 adgod 现有 whitelist.md 前缀白名单不同）；仅阅读 GPL-3.0 源码，未复制代码。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/Cleaner.java`
- `tools/test_core_logic.py`
- `OPTIMIZE-LOG.md`

1. **`.nomedia` 媒体标记保护**
   - `SKIP_CASE` 增加 `*/.nomedia|.nomedia` 跳过：所有走 `adgod_rm_list` 的任务（`trash1`/`app`/`system`/`wx`/`qq`/`dy`/`thumbclean`/`logfiles` 等）都不再删除 `.nomedia`，避免缓存目录被媒体扫描器重新索引；`empty` 的 `COMMON_SCAN_DIRS` 分支原本已有 `! -name '.nomedia'`，本轮补齐 Android/data `*/cache/*` 分支缺失的 `! -name '.nomedia'`，使两处规则一致。
   - `adgod_rm_list` 的 `ADGOD_EST=1` 分支复用同一 `SKIP_CASE`，预估与实际删除口径一致。
2. **空目录清理保护 Android 子树与系统标记目录**
   - `emptyDirScript` 的 `find` 增加 `! -path '<SD>/Android' ! -path '<SD>/Android/*'`，不再删除 `Android/data`、`Android/obb`、`Android/media` 根目录、一级包名目录及 `files`/`cache` 等应用私有目录（对齐 ClearBox 跳过 Android 目录与 SD Maid 保护包目录/子目录的思路）。
   - 新增 `RMDIR_SKIP_CASE`，在 `adgod_rmdir_list` 实际删除与预估计数两条路径统一跳过 `*/.adgod-trash`、`*/.stfolder`、`*/.trash-storage` 及其子树；覆盖 `emptyDir`、`empty`、`trash1` 的空目录清理。
   - `emptyDirScript` 预估模式（`ADGOD_EST=1`）只跑一轮 `find`，修复原三轮回环把同一批空目录重复计入 3 次的问题。
3. **预估口径与实际执行对齐**
   - `adgod_rmdir_list` 的 `ADGOD_EST=1` 分支不再直接 `adgod_count` 列表项数，而是逐项套用 `RMDIR_SKIP_CASE` 与 `WHITE_SKIP_CASE` 后计数，白名单目录不再被算入预估。
   - `dex2Script` 预估分支复用实际执行的 `编译应用` 通配过滤、排除 `com.adgod.app`，并在 `cmd` 不存在时返回 `STAT=0|0`（原预估直接统计全部第三方包且不过滤）。
   - `dbVacuum` 预估分支改为与实际相同的 `/data/data/*/databases/*.db` 一级 glob，并排除 `*com.adgod.app*`（原 `find -path '*/databases/*.db'` 会统计嵌套子目录数据库和自身数据库）。
4. **不采纳项与理由**
   - 不把 `emptyDir` 改为 SD Maid 的递归子树缓存/单次根目录删除：当前 3 轮有界 `find -depth -empty` 已由回归覆盖嵌套空目录，且无需引入跨任务状态；深度超过 3 层的空链留待后续评估。
   - 不对 `emptydir` 增加更多相册目录白名单细化：现有 `*/DCIM*` 等整子树排除偏保守，本轮只补 Android 子树与标记目录，避免放宽既有保护。
   - 未改 `MainActivity`/Kotlin 源码：本轮聚焦清理引擎可执行 shell 逻辑，避免无 Kotlin 编译器环境下引入 UI 风险。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_core_logic.py`：**20 项通过，退出码 0**（新增 6 项，约 20s）。
  - 新增覆盖：`empty` 预估/实际一致保留 Android/data 与 `.cache` 的 `.nomedia`，删除零字节文件与空目录（`STAT=4|0`）；`trash1` 保留 `.thumbnails/.nomedia`（预估/实际均 `STAT=1|3`）；`emptydir` 保护 Android 子树、`.stfolder`、`.trash-storage`、`.adgod-trash`、DCIM，预估 `STAT=1|0` 不重复计数、实际两轮删除嵌套空目录 `STAT=2|0`；`trash1` 空目录预估尊重白名单（`STAT=2|1`）；`dex2` 预估按 `编译应用=com.example.*` 过滤并排除自身（`STAT=1|0`，`app` 模式 `STAT=2|0`）；`dbvacuum` 预估只计 `/data/data/*/databases/*.db` 且排除自身（`STAT=1|0`）。
  - 同步修正测试沙盒 `sandbox()` 对根 `/cache` 的替换，避免把 `find` 的 `'*/cache/*'` 模式误改；不改变生产代码。
- 既有回归全部通过：`tools/test_cleanup_perf.py` 5 项 OK；`tools/test_security_safety.py` 9 项 OK；`tools/test_trash_legacy_warnings.py` 12 项 OK；`tools/test_code_quality.py` 6 项 OK（含全部 8 个 Java 源文件带 stub `javac --release 17` 编译与 28 项任务脚本 `sh -n`）；`tools/test_ui_details.py` 8 项 OK；`tools/test_size_startup.py` 3 项 OK；`tools/test_battery_background.py` 9 项 OK；`tools/test_glass_render.py` ALL PASS。合计 72 项 unittest + glass 脚本全部通过。
- `git diff --check`：通过。
- 单独 `javac --release 17` 检查 `Cleaner.java` 仅有缺少 `android.content.Context`/`RootShell` 的预期符号错误，无语法错误；带 stub 全量编译通过。
- 本轮未改 Kotlin 源码，无需 Kotlin 语法自查；未构建 APK、未在真机/模拟器运行（`.nomedia`/Android 目录保护与预估口径均通过生成的真实 shell 脚本在临时文件系统执行验证，设备行为仍需真机确认）。

### 下一轮建议

- 按轮换进入 **主题 A：清理引擎性能（更深标准）**：先跑现有测试基线，再审查剩余重复遍历与 IO：
  - `trash1` 对每个 junk 根分别 `find` 文件与空目录，可评估合并遍历或一次 `find` 同时收集文件/目录；`empty` 对每个 COMMON 目录做文件+目录两次 `find`，可评估复用扫描结果。
  - `app`/`wx`/`qq`/`dy` 每个包循环 `find` 两个外部 cache 目录 + 两个内部 base，可评估合并 `find` 路径参数或减少子进程；`dupscan`/`bigFiles` 的 `stat` 与排序流程可对照 SD Maid `ChecksumSleuth` 继续评估。
  - 主题 A 关注点：保持预估/实际口径一致（本轮已对齐 `rmdir`/`dex2`/`dbvacuum`），性能优化后回归测试需同时锁定脚本输出与 `STAT`。
- 主题 I 后续可继续深入（留待再次轮到 I）：
  - 评估 `emptyDir` 深度超过 3 层的空目录链（当前 3 轮上限），参考 SD Maid `EmptyDirectoryFilter` 的递归空树判定设计单次 shell 方案，并用 4–6 层嵌套空目录做回归。
  - 评估 `trash1` 规则垃圾对 `Android/data` 广扫与白名单的交互是否还有可收紧处（例如 `.nomedia` 保护后空目录根保留行为），以及 `empty` 目录扫描是否应排除 `.stfolder`/`.trash-storage` 的 `find` 输出以减少无效 rmdir 尝试。
- 其他轮次可继续跟进：`MainActivity.loadRecentLogLines` 窗口起始字节恰在换行后的边界（当前 `substringAfter('\n', "")` 会丢第一条完整行，可用 `start > 0` 时读取 `start-1` 字节判断前驱是否为换行修复）；`FrameMetricsRecorder` 真机复测；主题 G 的串行 root 队列与 WorkManager/JobScheduler 评估仍待 Android 构建环境。

## 第 10 轮（2026-12-17）— 主题 A：清理引擎性能（更深标准：合并重复遍历，减少子进程孵化）

### 调研（/tmp/research，未进仓库）

- **SD Maid SE**（`d4rken-org/sdmaid-se`，commit `48f4871`，GPL-3.0）：
  - 读 `app-tool-systemcleaner/.../core/SystemCrawler.kt` 的 `crawl()`：把所有 filter 声明的 `targetAreas()` 求并集（`filters.map { it.targetAreas() }.flatten().toSet()`），对每个目标区域**只 `walk()` 一遍**（`onFilter` 内联全局跳过与排除规则），条目再经 `flatMapMerge` 喂给全部 filter 匹配——"一次遍历，多方消费"，避免每个 filter 各自遍历文件系统。
  - 采纳：把"每个垃圾根/扫描目录各孵化一次 `find`"改为"全部根作为一次 `find` 的多个路径参数"（shell 版的单次遍历多方消费）；不采纳其 Kotlin Flow/Hilt 框架与并发遍历参数（当前纯 shell 保序与错误传播更可验证）。
- **BasicCleaner**（commit `190ad0e`）：读 `service.sh:138-139`：`for dir in \`find /data/data -type d -iname "*cache*"\`; do find "$dir" -type f -delete; done`——N+1 循环 `find` + 反引号替换不引号（路径含空格即碎）的反面教材。
  - 采纳为反例：确认本轮方向（合并批量调用、避免逐项孵化）；未复制任何代码。
- **toybox**（`landley/toybox`，本次新克隆，为语义验证而读源码）：
  - `toys/posix/find.c:719-722`：多路径 `for (i...) dirtree_flagread(ss[i], ...)` 逐路径独立遍历；缺失路径走 STATLESS 分支（`find.c:223-229`）仅 `perror_msg`（stderr）后 `return 0` 继续——**合并多根后某根缺失不阻断其余根**，与旧逐根 `[ -e ]` 守卫等价（错误已被 `2>/dev/null` 丢弃）。
  - `find.c:447-459`：`-mindepth`/`-maxdepth` 用 parent 链计数，**深度相对每个路径根独立计算**，多根合并不影响深度语义。
  - `find.c:220-229` + `lib/dirtree.c:40-46`：默认 `-P` 不跟随根 symlink，文件根自身参与 `-type f` 判定（`find.c:410-422`）。
  - `toys/posix/xargs.c:31,199`：无 `-r` 时空输入仍执行一次命令（`if (pid || FLAG(r)) break`）——因此批处理包装必须用 `sh -c '[ $# -gt 0 ] && ...' sh` 守卫而非依赖空输入不执行（`-r` 非 POSIX，未采用）。
  - `toys/posix/du.c:72-75,147,160`：`du -sk` 输出 `KB\t路径`（单 TAB），多参数每参数一行，`-s` 只报顶层——支持把逐目录 `du` 合并为一次多参数 `du` 且保持下游 `awk -F'\t'` 口径。
  - 采纳以上全部语义作为合并改动的依据；仅阅读源码，未复制代码。

### 本轮改动

改动文件：`app/src/com/adgod/app/Cleaner.java`、`tools/test_cleanup_perf.py`、`OPTIMIZE-LOG.md`

1. **合并重复遍历（同一批根从 N 次 `find`/`du` 孵化合并为 1 次）**
   - `trash1` 文件阶段：11 个非 glob 根 + glob 根逐根 `find`（每根 1-2 次）→ 一次 `find <全部根> -type f -print0`；glob 根不加引号由 shell 展开（未匹配时字面量传入仅产生被抑制的错误）。目录根被遍历、文件根自身匹配 `-type f`（等价旧 `-maxdepth 0` 回退）、symlink 根不跟随，均与旧行为一致。
   - `trash1` 空目录阶段：逐根 `find -depth -mindepth 1 -type d -empty` + 逐根 `adgod_rmdir_list`（约 22 次孵化）→ 1 次 `find` + 1 次 `rmdir_list`；roots 全部被白名单移除时整段跳过（旧循环体不执行，等价）；glob 根仍不参与空目录清理（与旧一致）。
   - `trash1` Android/data 外部 cache 阶段：2 次循环 `find` → 1 次 `find` 两个 glob 路径。
   - `scan`：7 个 COMMON 目录逐个 `find -maxdepth 4` → 1 次 `find` 多路径（`-mindepth 1 -maxdepth 4`）。
   - `empty` 文件阶段：7 次 → 1 次；空目录阶段：7 次 `find` + 7 次 `rmdir_list` → 1 + 1。
   - `logcat`：3 个崩溃目录 3 次 → 1 次（LOG_FIND/TMP_LOG_FIND 谓词不同，保持独立）。
   - `system`：5 个目录 5 次 → 1 次。
   - `app`：每包 2 次 `find`（数百包 × 2 base ≈ 数百次孵化）→ 累积 `adgod_dirs`（新增 `case "$p" in *[!A-Za-z0-9_.]*)` 字符集守卫，保证无引号展开按词切分安全）后每 base 1 次 `find`。
   - `wx`/`qq`：每包 2 外部 + 4 内部共 6 次（qq 12 次）→ 1 次 `find`（静态外部路径 + `$bases` 运行期拼接内部路径，均无 IFS 字符）；`dy`：20 次 → 1 次。
   - `thumbclean`：3 个静态目录 3 次 → 1 次；`image_manager_disk_cache` 二级发现从 `| while read -r d; do find "$d"`（按行读取，目录名含换行会错，且每目录孵化一次）改为 `-print0 | xargs -0 -n 64 sh -c '[ $# -gt 0 ] && find "$@" ...' sh`（NUL 安全 + 批量）。
   - `cachetop`：逐目录 `du -sk`（数百次孵化）→ `find -mindepth 2 -maxdepth 2 -type d \( -name cache -o -name code_cache \) -print0 | xargs -0 -n 256 sh -c '... du -sk "$@" ...'`，每 base 1 次 `du`；`>1024` 过滤移入 `awk -F'\t' '$1 ~ /^[0-9]+$/ && $1+0 > 1024'`，仍在 `sort`/`head` 之前（口径不变）。
2. **子代理审查发现并修复的真实回归（均有回归锁定）**
   - 合并 `find` 丢失旧 `[ -d ]` 守卫：若根位置是**普通文件**（如包目录下名为 `cache` 的文件），`find <文件> -type f` 会把它自身匹配并删除。修复：app/scan/empty/logcat/system/wx/qq/dy/thumbclean 静态段与 trash1 的 Android/data 段统一加 `-mindepth 1`（文件根深度 0 被排除，目录根子项深度 ≥1 不受影响）；**trash1 主根 find 不加**——旧设计本就删除文件型垃圾根（`-maxdepth 0 -type f`）。
   - `cachetop` 新口径差异（记录不修复）：`find` 会包含旧 glob 不匹配的隐藏目录 `.pkg/cache`（设备包名不可能以 `.` 开头，实际无差异）；目录名含 TAB/换行时 TOP30 显示列仍会错位（旧实现同样错位，只报告任务）。
   - `app` 的 `ls -1` 回退 + 字符集守卫：含空格等非法字符的非包目录从"加引号仍扫描"变为"跳过"（设备上包名由 PM 约束不可能含空格；宁可漏扫不越界）。
3. **不采纳项与理由**
   - 不把 `trash1` 的 Android/data 两个 glob 并入主根 `find`：主根需匹配文件型垃圾根（无 `-mindepth 1`），并进去会让名为 `cache` 的普通文件被误删，需拆开各自保语义。
   - 不给批处理 `xargs` 用 `-r`（toybox 支持但非 POSIX，仓库一贯按 POSIX 子集写）：用 `sh -c '[ $# -gt 0 ] && ...'` 守卫（toybox `xargs.c` 证实空输入会执行一次，守卫必要）。
   - 不动 `dupscan` 的逐候选 `sha256sum`（仅在等大小组内执行，候选量小；`sha256sum` 对特殊文件名的转义输出格式在 toybox 与 GNU 间不可证一致，收益/风险比不划算）；不动 `corpse`/`storageScan` 的逐项 `du`+timeout（失败归因是有意设计）；不动 `appTopScan`（已是 2 次 `du`，合并会破坏内/外分节 TOP20）。
   - 未改 Kotlin 源码；预估（`ADGOD_EST=1`）与实际口径不受影响（合并只改变收集方式，`rm_list`/`rmdir_list` 的 est 分支逐条计数逻辑不变；重叠 blacklist 根的重复条目与旧逐根遍历同样存在，实际删除由 rmdir 失败天然去重）。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**15 项通过，退出码 0**（新增 10 项，约 17s）。
  - 新增锁定：`trash1` 合并后 glob 根匹配目录（文件删、目录留下）与普通文件、blacklist 文件根删除、`find` 调用数=3；白名单清空全部内置根后跳过空目录阶段（`find` 调用数=2）；`app` 每 base 1 次 `find`（调用数=2）、`ls -1` 回退、字符集守卫跳过空格包名、自身包跳过、名为 `code_cache` 的普通文件不删；`dy` 全部 4 个候选根（SD ext cache/files-cache、user0、user_de）一次 `find` 收齐（调用数=1）；`qq` 两包 12 路径 1 次 `find`、`wx` 合并 `find`+MicroMsg 专项 `find`（调用数=2）、`keep/chat.db` 不删；`system`/`logcat` 各 3 次 `find`（含合并崩溃目录）与 STAT=5|200、STAT=4|150（旧文件 mtime 两天前触发 `-mtime +0`）；`scan` 2 次 `find` 且 `SD/cache` 位置的普通文件不动；`cachetop` 每 base 1 次 `du`（调用数=2）、>1024KB 过滤与 TOP30 格式；`thumbclean` 3 次 `find`、文件型 `image_manager_disk_cache` 与 `Pictures/.thumbnails` 位置的普通文件不动。
- 既有回归全部通过：`tools/test_core_logic.py` 20 项（含第 9 轮 empty/trash1/emptydir 的 STAT 与保护契约）、`tools/test_security_safety.py` 9 项、`tools/test_trash_legacy_warnings.py` 12 项、`tools/test_code_quality.py` 6 项（含全部 Java 带 stub 编译与 28 项脚本 `sh -n`）、`tools/test_ui_details.py` 8 项、`tools/test_size_startup.py` 3 项、`tools/test_battery_background.py` 9 项、`tools/test_glass_render.py` ALL PASS。合计 81 项 unittest + glass 脚本全部通过。
- `javac --release 17` 单独检查 `Cleaner.java`：28 个错误全部为缺 `android.*`/`RootShell`/`RootEnv` 符号（cannot find symbol / package does not exist），无语法错误；带 stub 全量编译在测试套件内通过。
- `git diff --check`：通过。本轮未改 Kotlin 源码；未构建 APK、未在真机运行（合并 find 的多根/缺失根/文件根语义已由 toybox 源码验证 + 沙盒真实脚本执行双重覆盖，设备端 find/du 行为仍以真机为准）。

### 下一轮建议

- 按轮换进入 **主题 B：玻璃 GPU 渲染（更深标准）**（基线 avg 10.9ms / p95 21.2ms）：`FrameMetricsRecorder` 已有 22 列导出契约，可先审查 `MainActivity` 渲染路径与 LiquidDock 底栏的重组热点（`derivedStateOf`/`remember` 粒度、`graphicsLayer` 参数稳定性），对照 mochi-compose/Haze 的采样与弹簧参数再动手；改动需逐行自查 Kotlin 语法。
- 主题 A 后续可继续深入（留待再次轮到 A）：
  - `dupscan`：评估把逐候选 `sha256sum` 改为 `xargs -n 8 sha256sum` 批量哈希——先在沙盒验证 toybox `sha256sum` 对含反斜杠/引号文件名的输出转义与 GNU 一致后再改，否则不改。
  - `empty`/`emptydir` 深层空目录链（>3 层）与 `trash1` 多轮 `rmdir` 的单次化方案（SD Maid `EmptyDirectoryFilter` 递归空树判定思路）。
  - `oldFile` 的 xargs 报告与 `apkClean` 已是单 `find`，无需再动；`memtrim`/`f2fs`/`dex2`/`dbvacuum` 非遍历型任务本轮未涉及。
  - 真机验证项：合并 `find` 在真机 toybox 上的错误抑制与多根行为、`cachetop` TOP30 输出、`app` 任务在大包量设备上的耗时对比（预期从数百次孵化降到 2-4 次）。
- 其他轮次遗留：`MainActivity.loadRecentLogLines` 窗口起始边界修复（见第 9 轮建议）仍未处理，适合并入 D 或 E 轮；`FrameMetricsRecorder` 真机复测待 B 轮。

## 第 11 轮（2026-12-17）— 主题 B：玻璃 GPU 渲染（更深标准：每帧分配与原生对象重建）

### 调研（/tmp/research，未进仓库）

- **kyant BackDrop 2.0.1**（本次新拉取；GitHub `git clone` 网络不可达，改用 `curl` 从 Maven Central 拉 `io.github.kyant0:backdrop:2.0.1` 的 sources jar 解压到 `/tmp/research/kyant-backdrop-src`，Apache-2.0）：
  - 读 `commonMain/.../DrawBackdropModifier.kt:244-388`：`DrawBackdropNode` 是 `ObserverModifierNode`，`onObservedReadsChanged → invalidateDrawCache → observeReads { updateEffects() }`；`updateEffects()`（:362-368）重跑 effects lambda 后整体重建 `graphicsLayer.renderEffect`，`draw()`（:316-335）每次绘制都 `recordLayer`（尺寸 = `size + 2*padding`，:285-304）。因此 effects lambda 内读到的每个动画状态变化都会触发一次完整的 effects 重跑 + 源层重录 + 重绘。
  - 读 `effects/Blur.kt:9-29`、`effects/RenderEffect.kt:19-34`、`BackdropEffectScope.kt:59-63`、`RuntimeShaderCache.kt:14-16`：`apply()` 先 `renderEffect = null` 再执行 effects，`blur()`/`runtimeShaderEffect()` 每次调用都新建 `BlurEffect`/`RuntimeShaderEffect` 包装（仅 `RuntimeShader` 实例按 key 缓存，uniform 通过缓存实例原地 set）。即底栏动画期间每帧 3 处（base/折射 lens/标签 lens）effects 链重建是库 API 设计使然，消费方无法复用链对象（uniform 生效只能靠重建链 + 重新赋值）。
  - 结论：这是本轮最大的每帧成本项，但只能在 fork 库或上游改造（Haze ADR-0003 式 RenderEffect 融合/缓存）后消除，本轮不动，记录为后续候选。
- **mochi-compose**（`018fe69`，Apache-2.0）：
  - 读 `basic/ButtonCore.kt:364-365,406-415,513-517,607-647`：形变 scale/shift 为 `mutableFloatStateOf`，只在 layer/draw lambda 读取，静止时不挂硬件图层；`engine/GlassBody.kt:140-158,339-358`：全部逐帧参数为 `() -> Float` lambda 经 `rememberUpdatedState` 在节点 draw 内消费。
  - 读 `engine/GlassFlex.kt:96-104`、`LiquidPress.kt:28-32`、`anim/MochiMotionTokens.kt:68-69`：弹簧参数（ω26/ζ0.5 等）与统一 `visibilityThreshold = 0.0005f` 提前停帧；`engine/LiquidNode.kt:609-616,703`、`GlassMotion.kt:107,148-162`：滚动/运动降质 BackScale 0.5/0.25、SettleMs=150。
  - 采纳：对消费方做"动画值读取位置审计"（见改动 0）；不采纳运动降质参数（无真机帧数据支持，风险大于收益）。
- **Haze**（`e580f84`，Apache-2.0）：
  - 读 `HazeEffect.kt:124-132`、`HazeEffectNode.kt:252-254,1440-1473`：不可变 style 值经 `ModifierNodeElement.equals` 比较，参数变化只触发 invalidateDraw；自维护 `DirtyFields` 位集（`shouldAutoInvalidate = false`）按脏位重绘。
  - 读 `haze-blur/.../BlurVisualEffect.kt:58-59`：`renderEffectCache = LruCache(50)`；ADR-0003（docs/adr/0003）：宽 blur 融合进单一 RenderEffect DAG，Pixel 6 剖析瓶颈是 "repeated layer traversal, flush layers, Vulkan finish frame"；`HazeInputSharing.kt:6-22`：一次录制多方消费；`GlassRuntimeShaderResources.kt:223-246`：动态 rim 滚动期直绘、settle 后录制复放。
  - 采纳：作为库级"缓存/融合"对照设计写入本轮结论（消费方侧无可落地项）；未复制任何代码。
- **LiquidDock 上游**（`90770d0`）：逐文件对比确认上游自 vendored 基线（同 commit）无 drift；sample 推荐 4 tab 校准、`DockBottomGap = 12dp`、blur `0.090*H`（本仓库已收紧为 0.085）。
- **compose-samples**（`924e1b5`）：`JetLagged/app/.../JetLaggedDrawer.kt:136`（Animatable 值在 `graphicsLayer {}` 内读取）、`Jetchat/.../AnimatingFabContent.kt:93-116`（注释 "Deferring reads using lambdas instead of Floats here can improve performance, preventing recompositions"）：官方动画读取位置模式，用作审计对照。
- 许可证核对：kyant BackDrop/mochi/Haze/LiquidDock/compose-samples 均 Apache-2.0；本轮只借鉴思路与参数，未复制上游代码。

### 读取位置审计（本轮先于改动完成，含库源码证据）

- 底栏动画值的读取位置：`LiquidBottomTabs.kt` 的 `sx()/sy()/panelX()/centerX()/lensWidthPx()/mix()` 等派生函数被 `graphicsLayer {}`（:411-415,:510-514）、`drawBehind`（:395-403,:478-480）、`drawWithContent`（:440-469,:492-501）与 effects lambda（:419-429,:534,:541-545）消费，均为 draw/layer 相（正确）；透镜子树 `lensFrameModifier()`（:343-350）在 layout 相读取动画值是透镜形变固有需要（尺寸/位移驱动布局），mochi 用 shader uniform 变尺寸的方案需整链重构，本轮不动。
- `DampedDragAnimation.frame` 为单一 `mutableStateOf`（:344），读者已全部收敛到 draw/layer 相；`DockMotion.step` 每帧分配 `DockMotionFrame` + 若干 `SpringState`（:304），mochi 用零分配缓冲（`LiquidFrame` 原地 reset），可作为后续 A/B 深化候选（当前动画期才有分配，量小）。
- effects 链每帧重建与源层每帧重录为 kyant API 固有（见调研），未改。

### 本轮改动

改动文件：
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt`
- `liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidButton.kt`
- `app/src/com/adgod/app/FrameMetricsRecorder.kt`
- `tools/test_glass_render.py`
- `tools/test_core_logic.py`（FrameMetricsRecorder 契约断言同步为新实现；该文件第 8 轮创建后一直未入库，本轮首次提交，内容含第 8/9 轮回归与本轮断言同步）

1. **阴影模糊核半径量化（LiquidBottomTabs.kt `BlurShadowLayer.prepare`）**
   - 原逻辑 `abs(targetBlurPx - blurPx) > 0.05f`：动画期胶囊 h 每帧连续变化，3 个阴影层（ambient/mid/contact）几乎每帧各重建一个原生 `BlurMaskFilter`（JNI 分配 + native filter 对象）。
   - 新增 `ShadowBlurQuantumPx = 0.5f`：先量化 `fastRoundToInt()` 再比较，量化值不变不重建；alpha 更新保持逐帧独立。核半径误差上界 0.25px，阴影软度对亚像素半径变化不敏感；静止时 h 恒定，量化值不变，行为不变（每层恰好一次构建）。
2. **LiquidButton 变换共享（`ButtonTransformCache`）**
   - `computeButtonTransform`（tanh/atan2/三角）原来被 `layerBlock` 与 `drawBehind` 每帧各调用一次；现经 `remember { ButtonTransformCache() }` 按 `(size, pressProgress, offset)` 守卫共享单次结果。`4.dp` 的 maxDragScale 在节点生命周期内恒定，密度变化必伴随像素尺寸变化，故不纳入守卫（注释已说明）。
3. **FrameMetricsRecorder.dominantStage 无分配化**
   - 原 9 项 `arrayOf("x" to v, ...)` + `maxByOrNull`：记录开启时后台线程每帧分配 9 个 `Pair`（含 Long 装箱）+ 数组。改为严格 `>` 的 if 链：先到者优先保持与 `maxByOrNull` 一致的平局语义，阶段顺序不变，全零输入仍返回 `"unknown"`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_glass_render.py`：**6 项 ALL PASS，退出码 0**（新增 3 项）。
  - 阴影量化数值模拟：release 轨迹（rest 186px→hold 233px，48 帧）重建 106→29（-73%）；抖动轨迹 66→45；静止轨迹 3→3（每层恰好一次）；量化误差上界 ≤0.25px；静态断言旧 `> 0.05f` 阈值与 `BlurMaskFilter(targetBlurPx` 已移除、alpha 更新逻辑保留。
  - dominantStage：从源码解析 `if (\w+ > bestNanos)` 链并断言阶段顺序与参数顺序一致；3000 组随机 + 平局（相邻/不相邻/全等）+ 全零用例与独立的 maxByOrNull 语义参考模型完全一致；全文件无 `maxByOrNull`/`arrayOf(`。
  - 按钮缓存：静态断言守卫覆盖三输入、`computeButtonTransform` 仅 1 处调用、两个消费点走共享入口；守卫行为模型验证同输入复用、任一输入变化重算。
  - 既有 3 项（lens padding 数值模拟、RecordOnce 接线、勾选重组范围）不受影响。
- 全部既有回归通过：`test_cleanup_perf` 5 项、`test_security_safety` 9 项、`test_trash_legacy_warnings` 12 项、`test_code_quality` 6 项（含全部 8 个 Java 源文件带 stub `javac --release 17` 编译；其中 LiquidButton 断言与新结构兼容）、`test_ui_details` 8 项、`test_size_startup` 3 项、`test_battery_background` 9 项、`test_core_logic` 20 项（FrameMetricsRecorder 契约断言同步为无分配链，阶段顺序与 tie-breaking 断言保留）。合计 72 项 unittest + glass 脚本全部通过。
- `git diff --check`：通过。
- Kotlin 改动逐行自查（无 kotlinc/Android SDK）：`Float.fastRoundToInt()→Int`、`Int * Float→Float`、`Size`/`Offset` 值类相等、尾随 lambda 匹配 `compute: () -> ButtonTransform`、`remember {}` 内类初始化、Long 比较与字符串字面量均核对；本轮无 Java 改动（FrameMetricsRecorder 为 Kotlin），无需 javac。
- 未构建 APK、未在真机/模拟器运行：重建次数降低与语义保持为源码 + 数值模型证据，帧时间收益待真机复测（基线 avg 10.9ms / p95 21.2ms）。

### 下一轮建议

- 按轮换进入 **主题 D：UI 细节与动效（更深标准）**：优先处理两处遗留——`loadRecentLogLines` 窗口起始边界（`start > 0` 时 `substringAfter('\n', "")` 会丢第一条完整行，第 9/10 轮遗留）；`LogCard` 流式日志期间每条日志全量 `joinToString`（≤400 行）+ `annotatedLog` 正则扫描都在主线程 composition（本轮审查发现，可评估增量注解或移出主线程）。其余：弹窗关闭动画截断路径、图标/空状态、配置编辑状态恢复等。
- 主题 B 后续深挖候选（留待再次轮到 B，最好先有真机帧数据）：
  - kyant 库级每帧成本（effects 链重建 ×3/帧 + 源层重录，本轮已用库源码确认不可从消费方侧修复）：评估 fork `backdrop` 2.0.1 引入 Haze 式 RenderEffect 缓存/脏位集，或向上游提 issue；需 Android 构建环境。
  - `LiquidDock.kt` 的 `BoxWithConstraints` 子组合（约束变化即 subcompose），可评估自定义 layout 替代（约束不变时零成本，当前低频，优先级低）。
  - `LiquidBottomTabs.kt` semantics 配置块（:371-379）逐帧读取 `animation.frame`：两个审查代理对"语义配置是否逐帧重算"结论不一致（未确认），动它之前需 Compose 源码或真机确认。
  - `DampedDragAnimation`/`DockMotion.step` 每帧 `DockMotionFrame` 分配可评估原地复用（mochi `LiquidFrame` 模式）；透镜目标层每帧 resize+重录为形变固有，如真机显示 GPU 仍是瓶颈再评估运动期尺寸量化实验。
  - 真机复测基线 avg 10.9ms / p95 21.2ms，对比本轮三项改动（阴影核重建、按钮变换共享、dominantStage 分配）。

## 第 12 轮（2026-12-17）— 主题 C：安全与正确性（批量任务失败状态回传 + 显示路径清洗回归）

### 调研（~/workspace/adgod-codex-loop/research-repo-wb，硬盘，未进仓库）

- **Magisk**（`topjohnwu/Magisk`，`8f7824a`，GPL-3.0）：
  - 读 `scripts/util_functions.sh:75-81` 的 `abort()`：`ui_print "$1"` 后清理临时目录并立刻 `exit 1`（fail-fast）。本仓库批量清理必须在单个任务失败后继续执行其余已勾选任务（否则用户要人工拆批重跑），不采纳 fail-fast；但采纳"失败必须回传非零退出码"这一契约本身。
  - 读 `scripts/util_functions.sh` / `scripts/boot_patch.sh`：`ui_print` 直接 `echo "$1"` 原文输出、无控制字符清洗——其输出只面向人眼；本仓库输出会被 `parseStats` 机器解析 `STAT=n|bytes`，因此不能照搬，必须保留显示层截断。
  - 读 `scripts/module_installer.sh:10-16`：错误提示用 `exit 1` 终止并输出明确原因，作为"错误信息带任务名 + 退出码"的参照。
- **termux-packages**（`termux/termux-packages`，`dd93619`，脚本/补丁随各包许可证，build 脚本为 GPL 兼容开源）：
  - 读 `scripts/build/termux_error_exit.sh`：`termux_error_exit()` 把 `ERROR: %s` 与 stdin 内容统一输出到 **stderr** 并 `exit 1`。采纳"诊断走 stderr、成功/统计走 stdout"的分流（本仓库此前把失败也只在 stderr 无退出码，或会破坏 stdout 的 STAT 行解析）；未复制任何脚本片段。
- **toybox / POSIX sh 语义**（沿用第 10 轮对 `toys/posix/xargs.c` 等的精读结论）：子 shell `( ... )` 内 `exit 7` 不影响外层脚本继续执行，外层 `$?` 可捕获子 shell 末尾退出状态；这是本轮 `adgod_batch_status=$?` 方案的基础。
- 许可证核对：Magisk 为 GPL-3.0、termux-packages 为脚本随包许可；本轮只借鉴约定与思路，未复制上游代码。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/Cleaner.java`
- `tools/test_core_logic.py`
- `tools/test_security_safety.py`
- `tools/test_trash_legacy_warnings.py`
- 删除误入仓库的 `mid.err`（已确认不属于交付物）

1. **批量脚本回传子任务失败（Cleaner.java）**
   - 把 `runAll` 中的脚本拼装抽成 `runAllScript(...)` 便于回归调用；每个任务子 shell 结束后立即 `adgod_batch_status=$?`，非零则累计 `adgod_batch_failed=1`，向 stderr `printf '任务失败：%s（退出码 %s）\n'`（任务 id 用 `RootShell.quote` 转义，避免注入），并继续执行后续任务。
   - 全部任务跑完后：有失败则输出 `批量清理结束，但有任务失败` 并 `exit 1`（不再打印 `===== 全部完成 =====`）；无失败保持原输出与退出码 0。逐任务隔离语义、stdout 的 `STAT=n|b` 统计格式不变。
2. **回归锁定（tools/test_core_logic.py）**
   - 新增 `test_run_all_reports_child_failures_and_continues`：3 项中第 2 项 `exit 7`，断言第 1、3 项仍执行、stderr 含失败任务 id 与退出码、stdout 有失败总结且无「全部完成」、脚本退出码 1；成功批次退出码 0 且无失败提示。
   - 显示路径清洗两项（`test_delete_output_sanitizes_stat_forging_names`、`test_trash_restore_output_sanitizes_stat_forging_names`）此前未通过，根因与修复见下条：改为经 `device_path()` 生成真实设备路径以通过 `selectionRoot` 校验，并断言伪造的 `STAT=7|7`/`STAT=3|3`/`STAT=6|6` 不出现在输出行、`parseStats` 只统计真实数量与字节、恢复路径输出同样截断且不含伪造统计行；新增 `device_path()` 辅助与恢复断言。
   - **测试夹具字节模式**：`java()`（原 `text=True`）受 Python universal newlines 影响会把脚本内的 `\r` 文件名改写成 `\n`，导致 `f=<路径>` 与 `e=<base64 路径>` 不一致、安全守卫把候选按"不再匹配或越界"跳过；改为 `capture_output` + 显式 UTF-8 解码（与 `run_script` 的字节模式一致）。
3. **回归夹具修复（tools/test_security_safety.py、tools/test_trash_legacy_warnings.py）**
   - 两个套件从 `Cleaner.java` 正则提取 `trashShellFunctions()` 单独编译，但该函数现在复用 `displayShFunction()`（第 7 轮起），提取代码缺依赖导致 `javac` 报 `cannot find symbol`、整套 0 项 error。现同时提取并编译 `displayShFunction()`，套件恢复 9 项 / 12 项。

### 验证结果

- 串行执行全部 `tools/*.py`（`PYTHONDONTWRITEBYTECODE=1`，逐个 `timeout 1200`）：
  - `test_battery_background.py` 9 项 OK
  - `test_cleanup_perf.py` 15 项 OK
  - `test_code_quality.py` 6 项 OK（含 Java 带 stub 编译、脚本 `sh -n`）
  - `test_core_logic.py` 24 项 OK（含新增批量失败回传 + 两项显示清洗）
  - `test_glass_render.py` ALL PASS
  - `test_module_installer.py` 通过（--check 全过，未写 ZIP/目录）
  - `test_security_safety.py` 9 项 OK
  - `test_size_startup.py` 3 项 OK
  - `test_trash_legacy_warnings.py` 12 项 OK
  - `test_ui_details.py` 8 项 OK
  - 合计 85+ 项 unittest + glass 脚本全部退出码 0。
- `git diff --check` 通过；未 push、未改版本号、未构建 APK。批量失败回传与显示清洗由真实脚本执行覆盖；真机 toybox `find`/`rm` 行为仍以真机为准。

### 下一轮建议

- 按轮换进入 **主题 D：UI 细节与动效（更深标准）**：
  - 修复 `MainActivity.loadRecentLogLines` 窗口起始边界（`start > 0` 时 `substringAfter('\n', "")` 丢第一条完整行，第 9/10 轮遗留）；
  - 评估 `LogCard` 流式日志期间主线程全量 `joinToString`（≤400 行）+ `annotatedLog` 正则扫描，改为增量注解或移出主线程；
  - 其余：弹窗关闭动画截断路径、图标/空状态、配置编辑状态恢复。
- 主题 C 后续候选：`Cleaner` 各 `isSelectionPathAllowed`/`selectionRoot` 与 `deleteSelectedScript` 的路径校验边界补一轮系统化回归；Magisk/termux 风格的 stderr 错误前缀可用于 UI 错误聚合展示。

## 第 13 轮（2026-12-17）— 主题 D：UI 细节与动效（日志窗口边界 / 增量注解 / 完整日志后台加载）

### 调研（~/workspace/adgod-codex-loop/research-repo-wb，硬盘保持，未进仓库）

- **coreutils**（`coreutils/coreutils`，`a817979`，GPL-3.0）：读 `src/tail.c:547-645` `file_lines()`——从文件尾读取时先把最后一个不完整行计入行数，倒扫换行找到边界后只输出 `nl+1` 之后的内容；读到 `start_pos` 时输出全部剩余，**不会无条件丢掉起点处的完整一行**。本轮窗口边界修复与之同原则（先判断起点前一字节是否为换行，行中起点才丢弃半行）。
- **toybox**（`landley/toybox`，`887dc65`，0BSD）：读 `toys/posix/tail.c:80-130` `try_lseek()`——从尾部按块倒扫换行，命中边界后 `offset++; list->data += offset; list->len -= offset` 从换行后开始输出；块边界与行首边界分开处理。
- **multiplatform-markdown-renderer**（`mikepenz/multiplatform-markdown-renderer`，`bfbd6f4`，Apache-2.0）：读 `multiplatform-markdown-renderer-code/.../MarkdownHighlightedCode.kt:143-161`——`produceState(initialValue = AnnotatedString(text = code), key1 = code)` + `launch(Dispatchers.Default)` + `awaitDispose { job.cancel() }`，先把纯文本立即显示、后台算好带样式的 `AnnotatedString` 再替换；采纳"先占位、后台注解、可取消/防过期回写"的思路（本仓库用 `Thread` + 请求序号 + 弹窗标题双守卫，与 AppState 现有后台线程风格一致）。
- **mochi-compose**（`feice11/mochi-compose`，`018fe69`，Apache-2.0）：读示例 `CatalogGrid.kt:110/136`、`CatalogSearch.kt:227-231`、`DemoWidgets.kt:339`：以输入为 key 的 `remember(key)`/`derivedStateOf` 收敛重复计算；作为 LogCard `remember(lines)` 与 AppState 级缓存的模式对照。未复制代码。
- **docs_lookup（androidx.compose.ui.text.AnnotatedString.Builder）**：确认 `append(text: AnnotatedString)` 会复制 spans/annotations 并按当前游标偏移；`append(text: CharSequence?)` 可追加 `"\n"`；用于逐行拼接缓存结果。
- 本轮按新指令尝试并行派 `codex exec` 子代理（5 个只读切片：D 审查、D 调研、D 测试设计、E 预备、A 预备，均 `model_reasoning_effort=max`），但上游 provider 全部不可用（openminds 余额不足、gpt-6.3-astra 暂停、xingchi/keyruo 客户端限制 403、omniai 503、jarvisai Astra 当日额度用尽/余额不足；claude 网关同样失败，记录在 `~/workspace/adgod-codex-loop/subagents/2026-12-17-round13-dispatch.txt`）。本轮调研、审查与测试设计由主代理完成。

### 本轮改动

改动文件：
- `app/src/com/adgod/app/MainActivity.kt`
- `tools/test_core_logic.py`
- `tools/test_ui_details.py`

1. **`loadRecentLogLines` 64KB 窗口起始边界修复**
   - 原实现 `if (start > 0L) text = text.substringAfter('\n', "")`：窗口起点恰为行首（`start-1` 是 `\n`）时会丢掉第一条完整行；窗口内无换行且起点为行首时 `missingDelimiterValue=""` 会把整条完整行也丢掉。
   - 现改为：`start > 0` 时多读 `start-1` 一个字节（`offset = start - 1`），若该字节为 `\n` 则窗口起点就是行首，`from = 1` 全保留；否则从 `from = 1` 扫到首个 `\n` 并 `from = i + 1`，无换行则 `from = bytes.size`（整窗为不完整行，返回空）；只对保留下来的字节切片按 UTF-8 解码，落在被丢弃半行里的多字节截断不会产生替换字符。64KB 上限、`lineSequence` 去空行、`takeLast(400)` 保持不变。
2. **LogCard 逐行注解缓存（`LogAnnotationCache`）**
   - 原先每次 `logLines` 变化都在主线程重新 `joinToString("\n")` 并对整段 body 跑 `logPath` 正则 + 构建 `AnnotatedString`。
   - 新增 `internal class LogAnnotationCache(limit = 1024)`：`LinkedHashMap<String, AnnotatedString>(128, 0.75f, true)` 访问序 LRU，按行缓存 `annotatedLog(line)`，拼接时 `append("\n")` + `append(item)`（保留每行 span/annotation 并自动偏移），超过上限淘汰最久未用条目；实例放在 `AppState.logAnnotationCache`，跨 Tab 切换保留缓存，追加日志时只对新增行跑正则。
   - `LogText` 签名改为接收 `AnnotatedString`（不再在 composition 内调用 `annotatedLog`）；`LogCard` 以 `remember(lines)` 键控生成注解文本，`LogAnnotationCache` 为 `internal` 以满足 `internal val` 属性可见性。
3. **完整日志对话框移出主线程**
   - 原 `onClick` 在主线程执行 `fullLogText()`（读最多 2MB 文件）并在 composition 内对最多 200k 字符跑 `annotatedLog`。
   - 新增 `FULL_LOG_TITLE` 常量与 `AppState.openFullLog()`：先设标题与"正在读取日志…"占位 `AnnotatedString`，后台线程 `adgod-full-log` 执行 `annotatedLog(fullLogText())`，回写前校验 `seq == fullLogSeq && textDialogTitle == FULL_LOG_TITLE`（请求序号 + 弹窗标题双守卫，关闭或重开时旧结果不覆盖）；`textDialogBody: String` 替换为 `textDialogAnnotated: AnnotatedString`，设置页入口改为 `state.openFullLog()`。
4. **回归测试**
   - `tools/test_ui_details.py` 新增 `test_log_window_boundary_keeps_complete_first_line`：静态锁定新窗口算法 token 且旧 `substringAfter` 已移除；Python 精确复刻算法验证 11 组用例（小文件、行中起点、行首起点保留首行、行首无换行窗口、行中无换行窗口、恰好 64KB、单行、空文件、CRLF、450 行截断、中文多字节边界不产生 `\ufffd`）。
   - 新增 `test_annotated_log_per_line_equivalence_and_background_full_log`：从 MainActivity.kt 提取真实 `logPath`/`dfPaths`/`duplicateSize` 正则字面量，在 8 类代表日志行上比较"逐行注解拼接"与"整段 body 注解"的绝对偏移 span 完全一致；静态锁定 `LogAnnotationCache` LRU/拼接、`LogText` 新签名、`LogCard` 不再调用 `annotatedLog`/`joinToString`、完整日志后台线程/双守卫/占位与 `textDialogBody` 已移除。
   - `tools/test_core_logic.py`：把 `test_main_activity_regexes_and_contracts` 中旧 `substringAfter`/`raf.seek(start)` 断言同步为新窗口算法 token。

### 验证结果

- 串行执行全部 `tools/*.py`（`PYTHONDONTWRITEBYTECODE=1`，逐个 `timeout 1200`）：
  - `test_battery_background.py` 9 项 OK
  - `test_cleanup_perf.py` 15 项 OK
  - `test_code_quality.py` 6 项 OK（含 Java 带 stub 编译、脚本 `sh -n`）
  - `test_core_logic.py` 24 项 OK
  - `test_glass_render.py` ALL PASS
  - `test_module_installer.py` 通过（--check 全过）
  - `test_security_safety.py` 9 项 OK
  - `test_size_startup.py` 3 项 OK
  - `test_trash_legacy_warnings.py` 12 项 OK
  - `test_ui_details.py` 10 项 OK（新增 2 项）
  - 合计 88 项 unittest + glass 脚本全部退出码 0。
- `git diff --check` 通过；未 push、未改版本号、未构建 APK。
- Kotlin 无本机编译器，逐行自查：`AnnotatedString.Builder.append(AnnotatedString)` 经 docs_lookup 确认；`LinkedHashMap(128, 0.75f, true)` 的 Kotlin 三参构造、`MutableIterator.remove()`、`'\n'.code.toByte()`、`String(bytes, from, size, Charsets.UTF_8)`、`internal class` 被 `internal val` 引用、`Thread({}, name)` 与 `activity.runOnUiThread` 均按标准 Kotlin/JVM 用法核对；未在真机/模拟器运行，UI 行为收益待真机确认。

### 下一轮建议

- 按轮换进入 **主题 E：代码质量**（并行预备审查已完成思路梳理，见下）：
  - `tools/*.py` 中 `java()`/`javac`/`sandbox()` 夹具在 test_core_logic、test_cleanup_perf、test_security_safety、test_trash_legacy_warnings 多处重复，可评估抽到 `tools/test_common.py`（不改断言语义）。
  - `MainActivity.kt` 中 `fullLogText`/`exportLog` 日志读取与 `RootEnv`/`Cleaner` 长函数重复片段；审查长函数抽取时不改变 shell 输出。
  - `test_ui_details.py` 刚新增静态 token 后，主题 E 重构 Kotlin 时需同步这些 token。
- 主题 D 后续候选：`LogText` 点击命中只检查 `caret`/`caret-1` 两个偏移（窄字符/折行边界行为可再验证）；配置编辑/规则说明书展开状态在进程重建后未跨 Bundle 恢复；`ruleDocOpen` 关闭后不清空（重开保留上次展开项，确认是否有意）。
- 并行子代理路由需等 provider 余额/额度恢复；恢复后可按 `~/workspace/adgod-codex-loop/subagents/2026-12-17-round13-dispatch.txt` 记录的有效 rota 重派未跑切片（D 审查、E 预备、A 预备）。

## 第 14 轮（2026-12-17）— 主题 E：代码质量（测试夹具单一来源 + 生成 shell 去重）

### 调研（~/workspace/adgod-codex-loop/research-repo-wb，硬盘保持，未进仓库）

- **pytest**（`pytest-dev/pytest`，`40d0459c6248051c3a76e9e9760b88bf466caf1e`，MIT）：
  - 读 `testing/conftest.py:1-80,94-251`：autouse fixture 与共享 fixture 集中在 conftest，测试模块只消费不重复声明；读 `testing/test_collection.py:1-23` 等：各测试模块从共享 helper 模块（`_pytest.*`、conftest）导入，避免每个文件复制同一夹具逻辑。
  - 采纳：把 6 个套件里逐字重复的 Android/RootEnv stub、`javac` 编译、垃圾桶 shell 提取、Kotlin 源码提取与设备路径沙盒集中到 `tools/test_common.py`（对应 conftest+共享 helper 的单一来源思路），断言与测试语义不变。
  - 不采纳：pytest 的 `pytester`/插件式夹具注入（本仓库是纯 `unittest` + `python3 tools/test_x.py` 直跑，无 pytest 依赖）。
- **SD Maid SE**（`d4rken-org/sdmaid-se`，`48f4871556f426bf804e201e5931c1e16fe9ec6f`，GPL-3.0）：
  - 读 `app-common-test/build.gradle.kts` 与 `app-common-test/src/main/java/testhelpers/`（`BaseTest.kt`、`TestDispatcherProvider.kt`、`saf/SafTestHarness.kt` 等）：专门的测试夹具模块，各工具模块共享同一套测试 harness，不各自维护 stub。
  - 采纳：共享夹具模块的边界划分（Cleaner 编译夹具/垃圾桶 shell 夹具/纯辅助函数三层）；只借鉴组织方式，未复制任何 GPL 源码。
- 许可证核对：pytest 为 MIT、sdmaid-se 为 GPL-3.0；本轮只借鉴结构思路，所有 Python 代码为本仓库自写。

### 本轮改动

改动文件：
- `tools/test_common.py`（新增）
- `tools/test_cleanup_perf.py`、`tools/test_security_safety.py`、`tools/test_trash_legacy_warnings.py`
- `tools/test_core_logic.py`、`tools/test_ui_details.py`、`tools/test_battery_background.py`、`tools/test_size_startup.py`、`tools/test_glass_render.py`
- `tools/test_code_quality.py`
- `app/src/com/adgod/app/Cleaner.java`

1. **新增 `tools/test_common.py`（共享夹具单一来源）**
   - 常量与纯辅助：`REPO`/`APP_SRC`/`CLEANER`/`MAIN`/`SHELL`、`b64`/`unb64`/`esc`/`record`、`extract_kotlin_block`/`extract_fun_body`/`kotlin_string_literal_to_python`。
   - `CLEANER_STUBS` + `compile_cleaner(workdir)`：合并 `test_cleanup_perf` 与 `test_security_safety` 两份逐字相同的 Android/RootEnv/RootShell stub 与 `Export` harness（取两者并集，`script/estimate/scanlist/delete` 四模式）。
   - `trash_shell_helper()`：合并 `test_security_safety` 与 `test_trash_legacy_warnings` 两份相同的 `trashShellFunctions`+`displayShFunction` 提取+javac+运行代码，临时目录自清理。
   - `CleanerSandboxTest(unittest.TestCase)` 基类：`setUpClass` 编译、`setUp` 建立设备路径镜像与默认配置、`write_cfg`/`export`/`sandbox`/`wrappers`/`run_script`/`age_file`/`parse_scan_items`；子类用 `MAP_ROOT_CACHE`（根 `/cache` 映射）与 `DATE_VALUE`（受控日期戳）、`RUN_TMP_PREFIX` 保留原差异：`CleanupPerfTest` 全部默认（不映射 `/cache`、date 透传），`SecuritySafetyTest` 开启 `/cache` 映射与固定日期 `20260102030405`。
2. **测试套件改为消费共享夹具**
   - `test_cleanup_perf.py`：删除本地 stub/编译/`setUp`/`write_cfg`/`export`/`sandbox`/`wrappers`/`run_script`/`parse_scan_items`（约 190 行），继承 `CleanerSandboxTest`；清理未用 import。
   - `test_security_safety.py`：删除本地 stub/编译/沙盒/`age_file` 与内联垃圾桶编译，继承基类并复用 `trash_shell_helper()`；测试内嵌套 `record()` 改为共享 `record`；清理未用 import。
   - `test_trash_legacy_warnings.py`：删除本地 `record` 与内联垃圾桶编译，改用共享实现。
   - `test_core_logic.py`、`test_ui_details.py`、`test_battery_background.py`、`test_size_startup.py`、`test_glass_render.py`：删除各自重复的 `extract_fun_body`/`kotlin_string_literal_to_python`（4 份）与 `b64/unb64/esc/record`，统一从 `test_common` 导入；`test_glass_render` 的 `extract_fun_body` 改为调用共享 `extract_kotlin_block` 的 1 行包装（保留 `private fun` 语义）。
3. **Cleaner.java：包缓存目录累积与 dex2 循环片段去重（生成脚本逐字节不变）**
   - 提取 `appendPackageCacheDirs(StringBuilder sb, String[] pkgs, boolean codeCache)`：`imScript`（微信/QQ/TIM，含 `code_cache`）与 `videoScript`（短视频，不含）共用外部 SD 与 `$bases` 运行期拼接逻辑；删除两处重复循环。
   - `dex2Script` 提取 `pmListLoop`（`pm list packages -3` 循环头）与 `selfSkip`（跳过 `com.adgod.app`）两个局部常量，替换 EST/实际两段重复拼接。
4. **回归锁定（tools/test_code_quality.py，6 → 7 项）**
   - 新增 `test_shared_test_fixtures_single_source_of_truth`：锁定 `test_common.py` 共享 API、8 个依赖套件均 `from test_common import` 且不再重复定义共享 helper/`Export` stub（`Export.java` 仅 test_common 持有）、花括号块提取与 Kotlin 转义/`record`/`esc` 行为、用共享 stub 真实编译并导出 `trash1` 脚本、共享垃圾桶 helper 含 `adgod_lock_index()`/`adgod_disp()`。
   - `test_cleaner_dead_code_removed_and_dedup_contract` 增加本轮去重断言：`StringBuilder dirs` 仅 1 处、`appendPackageCacheDirs` 定义+2 调用、`pmListLoop`/`selfSkip` 各定义 1 次且各被 `append` 2 次。
   - `test_rule_doc_and_assets_are_consistent` 增加 RuleDoc `INTERNAL`/`DISPLAY` 与 `RootEnv.CONF` 7 对映射一致性断言（RuleDoc 为保持 Android-free 单文件可编译有意保留副本，现锁定不可漂移）。

### 验证结果

- 生成脚本逐字节对比：修改前后用 `QualityHarness dump` 导出 28 项任务脚本 + 7 项勾选脚本 + estimate（387172 字节），`cmp` 完全一致（`logs/round14-scripts-before.txt` / `round14-scripts-after.txt`，工作区日志未进仓库）。
- 串行执行全部 `tools/test_*.py`（`PYTHONDONTWRITEBYTECODE=1`，逐个 `timeout 1200`；本机 PATH 无 `javac`，使用工作区内便携 Temurin JDK 17 `~/workspace/adgod-codex-loop/jdk/jdk-17.0.21.1+2`，未进仓库）：
  - `test_battery_background.py` 9 项 OK
  - `test_cleanup_perf.py` 15 项 OK
  - `test_code_quality.py` 7 项 OK（新增 1 项）
  - `test_core_logic.py` 24 项 OK
  - `test_glass_render.py` ALL PASS
  - `test_module_installer.py` 7 项 OK（--check 全过）
  - `test_security_safety.py` 9 项 OK
  - `test_size_startup.py` 3 项 OK
  - `test_trash_legacy_warnings.py` 12 项 OK
  - `test_ui_details.py` 10 项 OK
  - 合计 96 项 unittest + glass 脚本全部退出码 0。
- `git diff --check` 通过；未 push、未改版本号、未构建 APK。
- 子代理派发：本轮再次并行探测 openminds / jarvisai / jarvisai2 / keyruo / xingchi / omniai 与 claude 网关，全部 403/429/503 不可用，记录在 `~/workspace/adgod-codex-loop/subagents/2026-12-17-round14-dispatch.txt`；本轮调研/审查/测试设计由主代理完成。

### 下一轮建议

- 老大新指令（2026-12-17）：无限循环优化，UI（液态玻璃质感、动效、细节）占比加重；每轮先调研（含 https://leibox.pantoria.cn/ 动效收藏站与 GitHub UI 仓库浅克隆精读），串行回归全过才 commit。
- 第 15 轮起以 **主题 B/D（液态玻璃 + UI 动效细节）** 为主，按需穿插 A/C/E/G/H：优先把 leibox 的胶囊滑动、弹性入场、共享元素展开、磁吸/数字滚动、按压回弹、光晕边框等手法映射成 Compose 等价实现（不硬抄 Web 代码），并继续在每轮开始重试子代理 rota。

## 第 15 轮（2026-12-17）— 主题 D：UI 动效与液态玻璃细节

### 调研（全部只读，克隆放硬盘 `~/workspace/adgod-codex-loop/research-repo-wb`，未进仓库）

- **LeiBox 动效收藏**（https://leibox.pantoria.cn/，本地克隆 `leibox/`，站点自述"许可以每条目的来源与许可说明为准"，故只提取数值参数，Compose 代码全部自写）：
  - `motion/elastic-panel-resize.html`（其脚本自带弹簧积分）：`velocity += ((target-position)*400 - velocity*26)*step` → 刚度 400 / 阻尼 26，阻尼比 ζ = 26 / (2·√400) = **0.65**；另用 `1-exp(-32*dt)` 的指数跟随（时间常数 ≈31ms）做揭示/粗细渐变；橡皮筋 `15*(1-exp(-excess/35))`。
  - `motion/nav-bouncy-bar.html`：CSS 变量 `--out: cubic-bezier(.21,.83,.23,1)`、`--smooth: cubic-bezier(.72,0,.16,1)`、`--snap: cubic-bezier(.18,.95,.25,1.08)`（**过冲 8%**），指示条 `width .39s / height .38s`。二阶欠阻尼过冲公式 `e^{-πζ/√(1-ζ²)}`：8% 过冲对应 ζ≈0.62，与上面的 400/26 一致，故本仓库统一取 **0.65/400**。
  - `motion/liquid-glass-tabs.html`、`liquid-glass-date-reel.html`、`liquid-glass-button.html`：`rise-in 1s`、`glass-in .38s cubic-bezier(.2,.8,.2,1)`、玻璃态切换 .16–.22s、按压 scale .18s；数字滚动是"每位一列遮罩位移"的 Web 手法。
  - `motion/border-beam.html`：光晕为 12s hue-shift + spin 的持续动画（每帧重绘 + 滤镜）。结论：Compose 侧不做旋转光带与实时模糊，改为**静态渐变描边 + 图层透明度呼吸**。
- **mochi-compose 0.3.0 源码**（Apache-2.0，`mochi-compose/`）：
  - `basic/MochiIndicators.kt:56-62`：无期限动画先用 `mochiReduceMotion()` 判定，减少动效时根本不建 `rememberInfiniteTransition`；`basic/MochiMorphBox.kt:131-141`：`animateColorAsState(targetValue, animationSpec, label)` 的用法与命名。
  - 采纳"无期限动画必须先过 `mochiReduceMotion()`"这条硬约束（否则系统关动效时无限动画会空转）。
- **android/compose-samples**（Apache-2.0，浅克隆 `cs15/` 202MB）：
  - `Jetchat/.../conversation/UserInput.kt:222-245`：先 `animateTo(1.03f, tween(120, FastOutSlowInEasing))` 快进，再 `spring(DampingRatioMediumBouncy, StiffnessMediumLow)` 回弹到 1 —— 双段式按压手感。
  - `Jetsnack/.../ui/home/Home.kt:320`：`animateFloatAsState(if (selected) 1f else 0f, animSpec, label = ...)` 驱动底栏选中进度。
  - 采纳"快进 + 弹簧回落"与"用 0..1 进度驱动单值而不是多套 if 分支"。
- 许可证核对：compose-samples Apache-2.0、mochi-compose Apache-2.0、liquid-dock Apache-2.0；LeiBox 为动效收藏站（逐条目来源/许可不同）→ 仅借鉴参数与手法，未复制任何 Web 代码或大段上游代码。
- 子代理：`jarvisai2 / gpt-6.1-sol`（reasoning max）本轮可用，第一次派发（LeiBox 参数精读）跑到 50k tokens 被 900s 外层超时打断，未产出报告；改派"只读 Compose API 审查"切片（写入 `subagents/round15/review-api.md`）。其余 provider（openminds gpt-6.3-astra 暂停、jarvisai Astra 额度用尽、keyruo/xingchi 403 客户端限制、omniai 503/超时）仍不可用，记录在 `subagents/2026-12-17-round15-dispatch.txt`。

### 本轮改动

改动文件：`app/src/com/adgod/app/MainActivity.kt`（+243/−20）、`tools/test_ui_details.py`（+128）

1. **动效参数单一来源**
   - 顶层 4 个 `AnimationSpec<Float>`：`PressIn`（tween 90ms FastOutSlowInEasing）、`PressOut`（spring 0.55/480）、`EntrySpring`（spring 0.65/400）、`RollSpring`（spring 0.82/240），注释写明来自 LeiBox 实测帧的换算。
2. **按压回弹（press rebound）**
   - `pressProgress(source)`：`collectIsPressedAsState` → 0..1 进度，按下走 90ms tween、松手走欠阻尼弹簧；`pressRebound(source, depth)` 只做 `graphicsLayer` 缩放。
   - `FlatButton`：按下缩到 0.94（图层），底色由 `drawBehind` 读进度插值 `0.14→0.32`，**不再因为底色变化重组，也不改尺寸**；交互源只创建一次（`pressProgress(source)` 仅 1 次调用）。
   - `StaticRow`：可点击行只缩 1.5%，改用显式 `interactionSource + LocalIndication.current`，保留原 ripple。
   - `TopBar` ROOT 胶囊：按压缩 4%。
3. **弹性入场（staggered entry）**
   - `Modifier.enterRise(order, animate)`：14dp 上浮 + 0.98→1 缩放 + 渐显，`order.coerceIn(0,6)*45ms` 错峰（最多 270ms）；只写 `graphicsLayer`，不参与测量。
   - `AppState.claimIntro(key)`（`HashSet`）保证**每个页面只播一次**，切回已看过的 Tab 不重放弹簧；Hero(0)/StatsRow(1)/任务行(index+1) 接入。
4. **数字滚动（number roll）**
   - `rollingCount(target)`：只对数值本身做 `animateFloatAsState(RollSpring)`，再交给原格式化函数，避免逐位排版；Hero「累计处理 / 释放」与 StatsRow「已释放」使用，删掉 `state.totalItems.toString()` / `AppState.human(state.totalBytes)` 直读。
5. **液态玻璃沿边高光（glass rim）**
   - `Modifier.glassRim(live)`：`drawWithCache` 按尺寸缓存两支 brush（金→青→紫 1.2dp 描边 + 顶部 42% 高度白色高光），`onDrawBehind` 里读 alpha，只重绘不重组；**只在 `state.running` 时**用 `rememberInfiniteTransition` 让透明度 0.35↔0.9 呼吸，且 `mochiReduceMotion()` 为真时直接停在静态 0.55；全文件无 `BlurMaskFilter` / `Modifier.blur`。
   - `StaticCard(modifier, rim, rimLive, content)` 接受 modifier 与 rim 开关，Hero 卡片应用（`rim = true, rimLive = state.running`）。
6. **弹窗与日志细节**
   - `Modifier.popIn()`：弹窗内容 0.94→1 + 渐显，`FormDialog` / `StaticListDialog` 接入（共享元素展开的轻量等价）。
   - `LogCard` 展开高度改 `animateDpAsState(spring 0.9/320)` 取代 110↔340dp 硬跳。
7. **顶栏 ROOT 状态点**
   - `animateColorAsState(tween 240)` 平滑换色，检测结束用 spring(0.5/520) 从 0.7 弹到 1。

### 回归锁定（tools/test_ui_details.py，10 → 11 项）

- 新增 `test_motion_layer_press_roll_entry_and_glass_rim`：锁定 4 个 spec 常量、按压进度双段 spec、FlatButton 的 `graphicsLayer→clickable→drawBehind` 顺序与"不得再出现 background(/Modifier.size"、StaticRow 的 1.5% 与显式 indication、enterRise 的 `coerceIn(0,6)*45` 与图层属性、`claimIntro` 去重、rollingCount 接线、glassRim 的 drawWithCache/无模糊/`mochiReduceMotion` 闸门、popIn、LogCard 动画高度、TopBar 状态点。
- 用 Python 复算错峰延迟序列：`[0,45,90,135,180,225,270]`、单调不降、封顶 270ms。

### 验证结果

- 串行执行全部 `tools/*.py`（`PYTHONDONTWRITEBYTECODE=1`，逐个 `timeout 1200`，PATH 前置工作区便携 Temurin JDK 17 `~/workspace/adgod-codex-loop/jdk/jdk-17.0.21.1+2`）：
  - `test_battery_background.py` 9 项 OK
  - `test_cleanup_perf.py` 15 项 OK
  - `test_code_quality.py` 7 项 OK
  - `test_core_logic.py` 24 项 OK
  - `test_glass_render.py` ALL PASS
  - `test_module_installer.py` 7 项 OK（--check 通过）
  - `test_security_safety.py` 9 项 OK
  - `test_size_startup.py` 3 项 OK
  - `test_trash_legacy_warnings.py` 12 项 OK
  - `test_ui_details.py` 11 项 OK（新增 1 项）
  - 合计 97 项 unittest + glass 脚本全部退出码 0。
- 首次整轮跑 `test_battery_background.py` 时出现 1 failure + 5 error（`java ... BatteryHarness` 30s 超时、`done=false`）：当时机器 load average ≈ 108（同机另一路 codex 循环并行跑），`javac/java` 夹具被拖超时；负载回落到 ≈9 后单独重跑 **9 项全 OK，14.7s**，与本轮 Kotlin 改动无关（本轮未改 ScheduleReceiver/Notifier/AdgodScheduler）。
- 本机无 Android SDK / Gradle 缓存，Kotlin 未编译：API 用法逐条对照 mochi-compose 0.3.0 源码（`LocalIndication`、`animateColorAsState`、`rememberInfiniteTransition` + `animateFloat`、`animateFloatAsState` 命名参数）核对；`graphicsLayer` 内 `Dp.toPx()`、`drawWithCache/onDrawBehind` 返回类型、`LocalIndication.current` 为已知标准用法。未在真机/模拟器运行，动效观感与帧时间收益待真机确认。
- `git diff --check` 通过；未 push、未改版本号、未构建 APK。

### 下一轮建议

- 下一轮 **主题 B（玻璃 GPU 渲染）** 接着做动效的成本侧：用 `FrameMetricsRecorder` 已有的 stage/掉帧探针，核对本轮 4 类动效在录制层（`backdropRecordOnce`）下是否会额外重放；重点看 `graphicsLayer` alpha 的 Hero 卡片与 LiquidDock 透镜采样是否产生 2× 录制。
- UI 候选（继续按 LeiBox 映射）：底栏胶囊换页的 label 淡入淡出错峰、扫描选择弹窗行勾选时的数字滚动（已勾选合计）、任务行执行中状态点的光晕呼吸（复用 `glassRim` 的 reduce-motion 闸门）。
- 清理引擎候选（A）：`dupScan` 选择流程串行 `sha256sum` 的受限并发评估（保序 + 错误传播）；`emptyDirScript` 每轮最多 3 次全存储 `find` 的合并。

## 第 16 轮（2026-12-17）— 主题 D/B：减少动效闸门、弹簧勾选、标题换页、状态点呼吸与玻璃沿边扩展

### 调研（只读；本地克隆沿用 `research-repo-wb`，未进仓库）

- **LeiBox 动效收藏**（本地 `leibox/motion/*.html`，逐条目许可不同，只取数值与手法，全部 Compose 自写）：
  - `liquid-glass-checkbox.html`：`transition: opacity .2s ease-out, scale .6s linear(...)` 的 scale 曲线峰值 1.094（约 **9.4% 过冲**）；`translate/scale/height .45s cubic-bezier(.22,1,.36,1)`，`opacity .25s ease-out`；`--glass-swap-time .38s cubic-bezier(.2,.8,.2,1)`，起始 `scale .92`。
  - `liquid-glass-dialog.html`：`data-[starting-style]` `scale .92 / opacity 0`，进入 `opacity .2s / scale .6s linear(...)`；离开 `scale .97 / opacity 0`，`.15s cubic-bezier(.23,1,.32,1)`；`motion-reduce:scale-100`，`active:scale-[0.97]` 且 reduce 下禁用。
  - `liquid-glass-toast.html`：进入 `translate/scale/height .45s cubic-bezier(.22,1,.36,1)`、`opacity .2s`；离开 `scale 1.03 / opacity .15s ease-out`；`prefers-reduced-motion:reduce` 下只保留 0.15s 淡入淡出。
  - `liquid-glass-date-reel.html`：滚轮弹簧 `omega 17.5 / zeta 1.04`，落位 `12.75/1.04`，滚轮 `52.5/1.18`；每行错峰 `stagger .07s`，揭示 `opacity .36s cubic-bezier(.22,1,.36,1)`（`turn .12`）；`this.reduced` 时直接落到目标。
  - `nav-bouncy-bar.html` / `elastic-panel-resize.html`：二阶弹簧用 omega/zeta 表示（`press {omega:16,zeta:.6}`、`slide {14,.75}`、`drag {40,.999}`），与第 15 轮 400/26 ≈ zeta 0.65 一致。
- **mochi-compose 0.3.0 源码**（Apache-2.0，`mochi-compose/`）：
  - `example/.../pages/ListPage.kt:378`：`MarkSpring = MochiMotions.responseSpring(0.3f, 0.6f)`（刚度 `(2π/0.3)² ≈ 439`，过冲 `e^{-π·0.6/√(1-0.36)} ≈ 9.478%`，与 LeiBox 复选框 9.4% 实测一致）；`MarkDot` 只在 `animateFloatAsState` 进度层做 scale/alpha。
  - `anim/MochiMotionTokens.kt`：位置/尺寸走弹簧、透明度走独立短时长（Fade 150ms / FadeOut 120ms）；`Settle` 0.28s 临界阻尼用于高度/勾选，`Pop` 0.36s/0.78、`Bounce` 0.34s/0.55。
  - `effect/content/MochiCounterText.kt`：逐位滚动新数字 `dampingRatio 0.58 / stiffness 380`、旧数字约 300ms；外层禁再加 `animateContentSize`。
  - `anim/MochiReduceMotion.kt`：先读 `LocalMochiReduceMotion` 覆盖，再跟随系统动画关闭；无期限动画在 reduce 下不创建，一次性动画直接到终态。
  - `navigation/MochiTitleBar.kt` 用 8dp 模糊交叉替换标题；结合本仓"不做实时模糊"的既有约束，改为**纯图层透明度 + 位移**换页。
- **android/compose-samples**（Apache-2.0，`cs15/`）：Jetchat `Conversation.kt:738-770` 用 `graphicsLayer` 做点赞缩放（只影响绘制，LazyColumn 不重排）；`UserInput.kt:221-245` 快进 + 弹簧回落；Jetsnack `QuantitySelector.kt:59` 用 `Crossfade` 做数量切换；`Home.kt:320` 单值进度驱动底栏选中。
- 许可证核对：mochi-compose Apache-2.0、compose-samples Apache-2.0、LiquidDock 既有 Apache-2.0；LeiBox 逐条目来源/许可不同 → 仅借鉴公开数值与手法，未复制 Web 代码或大段上游代码。
- 子代理：`jarvisai2/gpt-6.1-sol`（mochi 参数摘录）与 `omniai/gpt-6.1-sol`（测试设计）exit=0 并产出；`openminds/gpt-6-astra`（LeiBox 参数）与 `jarvisai/gpt-6.1-sol`（UI 审查）跑到 420s 超时（exit=124）留部分日志。记录在 `subagents/2026-12-17-round16-dispatch.txt`、日志在 `subagents/round16/`。

### 本轮改动

改动文件：`app/src/com/adgod/app/MainActivity.kt`（+126/−14）、`tools/test_ui_details.py`（+~140）

1. **动效参数与新 spec**
   - 新增 `CheckSpring = spring(0.6f, 439f)`（mochi MarkSpring 0.3s/0.6 换算，过冲约 9.48%）、`TabSwap = tween(220ms, FastOutSlowInEasing)`；保留第 15 轮 4 个 spec 单一来源。
2. **减少动效（mochiReduceMotion）全量闸门**
   - `pressProgress`：reduce 时 `snap()` 直接切换按下进度；`enterRise`、`popIn`：reduce 直接返回原 Modifier，不创建 `Animatable`/`LaunchedEffect` 动画。
   - `rollingCount`：reduce 在 `target.toFloat()` **之前**直接返回 `target`，保留 Long 精度。
   - `glassRim`、`statusPulse`、`tabSwap` 均先读取 `mochiReduceMotion()` 再做无期限/一次性动画；`CheckMark` reduce 用 `snap()`。
3. **弹簧勾选（CheckMark）**
   - `CheckRow` 的 trailing 从静态 `Box + Text(if (checked) "✓" else "")` 换成 `CheckMark(checked)`。
   - 填充/描边在 `drawBehind` 中按 0..1 进度插值（金底 alpha 0.08→0.26、金边 alpha 0.50→0.95），`✓` 用 `graphicsLayer` 从 0.55 弹到 1（保留 CheckSpring 过冲），透明度/绘制进度裁剪到 0..1；固定 24dp，不参与测量，语义仍由整行 `toggleable(role=Checkbox)` 提供。
4. **勾选摘要与回收站摘要数字滚动**
   - `SelectionSummary`：已勾选数量与总字节都走 `rollingCount`（保留 `checked.values.sumOf { it.bytes }` 订阅局部性）。
   - `TrashSummary`：新增已勾选数量统计 + 数量/字节滚动，仍按索引 `getOrElse(i){false}` 订阅。
5. **运行状态点呼吸（Hero）**
   - Hero 状态行改为状态点 + 文案；只有 `state.running` 时接入 `statusPulse()`（金色之外转青色）。`statusPulse`: 亮度 0.45↔1、缩放 0.94↔1.04、900ms Reverse（往返 1.8s），只在 `graphicsLayer` 内读取动画值；reduce 或未运行时不创建无限动画。
6. **顶栏标题换页（TopBar）**
   - 标题接入 `Modifier.tabSwap(state.tab)`：key 变化时 220ms 从 alpha 0.25 + 6dp 下方位移到终态，只写 `graphicsLayer`；首次组合用 `booleanArrayOf(true)` 跳过，避免首帧闪烁；reduce 直接终态。
7. **静态玻璃沿边高光扩展**
   - `StaticCard(rim = true)` 额外用于 `LogCard`、`TaskPage` 说明卡、设置页底部信息卡（与 Hero 同一 `drawWithCache` 缓存 brush，无模糊、无额外布局层级）；仅 Hero 仍在运行时呼吸。

### 回归锁定（tools/test_ui_details.py，11 → 12 项）

- 更新第 15 轮动效合约：press 双段 spec 新写法、enterRise/popIn/rollingCount 的 reduce 早退、rollingCount 早退在 `toFloat()` 之前。
- 新增 `test_round16_reduce_motion_check_mark_tab_swap_and_summary_roll`：
  - 校验 CheckSpring/TabSwap 常量；数值复算 `(2π/0.3)² ≈ 439`、过冲峰值 `1.09478022484`、缩放峰值 `1.04265110118`。
  - 校验 `rememberInfiniteTransition(label =` 仅 2 处（glassRim/statusPulse）且 7 个动效辅助函数均在创建动画前读 `mochiReduceMotion()`。
  - 校验 CheckRow→CheckMark、drawBehind 插值、图层 scale、删除静态 `✓` 条件渲染。
  - 校验 TopBar→tabSwap、首次组合/减少动效分支 `snapTo(1f)` 且无 `animateTo`，后续 `snapTo(0f)→animateTo(1f, TabSwap)`。
  - 校验 Hero 仅在 running 时接 `statusPulse`，亮度/缩放公式与注释一致（0.94↔1.04）。
  - 校验两个摘要各有且仅有 2 次 `rollingCount` 调用并真实展示 `$count`/`rolledTotal`。
  - 校验 LogCard/TaskPage 说明卡/Settings 信息卡 `StaticCard(rim = true)`；6 个动效辅助函数内禁 `animateContentSize/animateDpAsState/AnimatedContent/AnimatedVisibility/animateBounds`。

### 验证结果

- 串行执行全部 `tools/test_*.py`（`PYTHONDONTWRITEBYTECODE=1`，逐个 `timeout 1200`，PATH 前置工作区便携 Temurin JDK 17；因 `/tmp` 被外部 nllb 下载占满，本轮设 `TMPDIR=~/workspace/adgod-codex-loop/tmp-tests`，日志在 `logs/r16/`）：
  - `test_battery_background.py` 9 项 OK（10.5s）
  - `test_cleanup_perf.py` 15 项 OK（35.5s）
  - `test_code_quality.py` 7 项 OK（43.8s）
  - `test_common.py` 辅助模块 rc=0
  - `test_core_logic.py` 24 项 OK（67.3s）
  - `test_glass_render.py` ALL PASS
  - `test_module_installer.py` 7 项 + `--check` 全过
  - `test_security_safety.py` 9 项 OK（15.3s）
  - `test_size_startup.py` 3 项 OK（9.8s）
  - `test_trash_legacy_warnings.py` 12 项 OK（21.9s）
  - `test_ui_details.py` 12 项 OK（24.5s，新增 1 项）
  - 合计 98 项 unittest（含 `test_module_installer.py` 7 项）+ glass 脚本全部退出码 0。
- 本机仍无 Android SDK / Gradle 缓存，Kotlin 未编译；逐条核对 Compose 标准 API（`snap()`、`animateFloatAsState`、`booleanArrayOf`、`Animatable.snapTo`、`graphicsLayer` 状态读、`drawBehind`、`Color.copy(alpha=coerceIn)`）；未在真机/模拟器运行，动效观感与帧时间待真机确认。
- `git diff --check` 通过；未 push、未改版本号、未构建 APK。

### 下一轮建议

- 继续 **主题 B/D**：核对 `backdropRecordOnce` 录制层在本轮 `CheckMark/statusPulse/tabSwap` 下是否产生额外重放；可选 UI 候选：底栏胶囊换页时标签淡入淡出错峰（LiquidBottomTabs 内，需保持显式 API 与既有 Dock 测试）、设置页 LazyColumn 首项轻量入场、扫描选择按钮在勾选数量变化时的标签/图标状态过渡。
- 清理引擎候选（A）：工作区外部 `patches/round16-wip-sharded-dupscan.patch` 存有中断的 `dupScan` 4 分片 SHA256 草案，下一轮主题 A 可精修 awk 重定向歧义、保留失败协议与完整回归后纳入。

## 第 17 轮（2026-12-18）— 主题 D：补完勾选行高光、玻璃占比条与设置页入场

### 调研与审查

- 接续并逐段审查工作区遗留的 `MainActivity.kt` / `test_ui_details.py` 半成品，先跑 UI 基线：13 项通过，但源码审查发现零字节全选进度、无障碍/RTL、懒列表重新入场等测试盲区。
- 硬盘调研副本：`~/workspace/adgod-codex-loop/research-repo-wb`。读取 LeiBox `motion/elastic-panel-resize.html` 的边界 clamp、reduced-motion 与 `aria-valuenow` 处理；只借鉴手法，不引入 Web 代码或素材，其条目许可不统一。
- 读取 mochi-compose `MochiWavyProgress.kt`：定进度数值清洗、真实目标值上报 `ProgressBarRangeInfo`、绘制层读取进度与 RTL 方向；核对 `MochiListSection` 支持 modifier。读取 compose-samples `Jetcaster/tv/.../Loading.kt`：自绘进度仍需进度语义；两项目均 Apache-2.0（源码头标识），未复制实现。
- 现有副本无 Git 元数据，不伪造本轮 commit hash。GitHub CLI 无登录、WebSearch 无认证，在线扩展调研未成功，使用本地源码证据完成本轮。
- 子代理工具不能设置 reasoning=max，本轮不启动不满足约束的子代理，全部编码、审查、测试由总代理完成。

### 本轮改动

- 保留并补完半成品：CheckRow 勾选行底色/边线弹簧过渡，普通行静态绘制；扫描/回收站摘要金青渐变占比条，按尺寸缓存 brush、仅绘制阶段读取动画，减少动效走 snap；任务说明卡与设置分区错峰入场。
- 占比条新增真实目标值无障碍语义，拒绝非有限输入，RTL 从右侧填充；绘制裁剪 0..1，极窄填充圆角不超半宽。
- 总字节为零时改按勾选数量计算占比，零字节条目全选也能达到 100%；占比分子/分母使用 Double 汇总，避免 Long 求和溢出。扫描总量按 rows 缓存，回收站总量用 derivedStateOf 隔离勾选变化。
- 设置分区使用稳定 item key，并逐分区 claimIntro：LazyColumn 回收重建后不会因页面级 intro=true 再播一次。
- 补强 `test_round17_row_highlight_glass_progress_and_staggered_settings`，覆盖无字节/超大字节/RTL 几何、语义、缓存和逐 item 入场契约。几何模型与源码契约不冒充 Kotlin 运行测试。

### 验证结果

- 串行执行全部 12 个 `tools/*.py`：全部退出码 0。`make_icon.py` 在硬盘临时目录生成五档图标，避免覆盖仓库资源；`test_common.py` rc=0。
- unittest：battery 9、cleanup 15、quality 7、core 24、installer 7、security 9、startup 3、legacy 12、UI 13，共 **99 项通过**；glass 数值/接线测试 ALL PASS，installer --check 通过。
- 使用工作区便携 Temurin JDK 17，`PYTHONDONTWRITEBYTECODE=1`、TMPDIR 指向硬盘；`git diff --check` 通过。
- 无 Android SDK / Kotlin 编译链，未构建 APK、未做截图/真机帧时间验证；UI 渲染和观感仍需设备验收。不改版本、不发包、不 push。

### 后续轮次

- 继续 UI 动效成本与真实交互：CheckMark 在 composition 读取动画 alpha 导致逐帧重组；CheckRow toggleable 与 StaticRow 按压动画未共用 interactionSource，勾选行回弹没有实际按压信号。下一轮修复并补回归。

## 第 18 轮（2026-12-18）— 主题 D/B：勾选行真实按压反馈与零逐帧文本重组

### 调研

- 读取硬盘 compose-samples `Jetchat/.../components/AnimatingFabContent.kt:93-118`（Apache-2.0）：明确用 lambda 推迟动画读，并在 graphicsLayer 内设 alpha，避免 composition 订阅动画；对照 `Conversation.kt` 的 graphicsLayer 缩放保持 LazyColumn 布局不动。
- 对照 mochi-compose `MochiMorphBox.kt`（Apache-2.0）的外传 interactionSource 接入 clickable：行为层和视觉层必须共享交互信号。
- 读取 LeiBox `elastic-panel-resize.html:59-103`：动效稳定后停止帧循环，减少动效时立即落位、不继续 requestAnimationFrame。采纳只在交互必要时建立动画分支，不引入其 JS 实现；逐条目许可不统一，仅借鉴手法。
- 均使用仓库外现有硬盘源码副本，未引入依赖、素材或上游代码。

### 本轮改动

- CheckRow 显式创建一个 MutableInteractionSource，toggleable 与 StaticRow 的 pressRebound 共用，修复勾选行从未收到按压事件、1.5% 回弹名存实亡的问题。保留标准 Checkbox 角色、键盘/取消手势与独立的路径浏览链接，不增加第二套手势识别器。
- StaticRow 增加可选 interactionSource；普通按钮行仍保留本地 source，纯展示行不再建立 pressRebound 的动画/缩放图层。
- CheckMark 持有 State<Float>，只在 drawBehind / graphicsLayer 中读取 value；勾号颜色固定为 GoldLight，alpha 与弹簧缩放同在图层更新，去掉原 Text(color=...progress) 每帧触发 composition 的路径。绘制 alpha 裁剪，缩放保留既有 9.5% 弹簧过冲，reduce-motion 仍走 snap。
- UI 回归 13→14 项：锁定两层同源、复选框角色/单一 toggleable、浏览链接保留、静态行快路径、动画值只读两次且都在绘制/图层块内；同步旧动效断言，未削弱数值/语义检查。

### 验证结果

- `git diff --check` 通过。串行全部 12 个 `tools/*.py` 退出码均为 0（图标生成仍隔离在硬盘临时目录）。
- unittest：9+15+7+24+7+9+3+12+14 = **100 项通过**；glass ALL PASS，installer --check 通过，test_common rc=0。
- Kotlin/Android UI 无本机编译或设备运行条件：交互与重组收益为源码机制修复，未宣称实测帧率收益。未改版本、未打包、未 push。

### 后续轮次

- 继续 UI 的减少动效与准确显示：顶栏 ROOT 点和日志高度尚未遵循 reduce-motion；rollingCount 通过 Float 插值后终态会丢失较大 Long 的精度，应在落位返回真实目标值。

## 第 19 轮（2026-12-18）— 主题 D/C：减少动效完整性、标题 effect 正确性与数字落位精度

### 调研

- 已成功浅克隆 GitHub 官方 UI 组件 **primer/react** 到硬盘 `research-repo-wb/primer-react`（`5870e7f240471a389a96592f5f2acdb1a2c33668`，MIT，LICENSE 已读）。读取 `packages/react/src/ProgressBar/ProgressBar.module.css`：持续 shimmer 只在 prefers-reduced-motion:no-preference 下创建，并用 transform 交由合成器处理；采纳尊重动态效果开关与合成阶段更新，不引入 shimmer 或 Web 样式。
- 读取 mochi-compose `anim/MochiReduceMotion.kt:24-29`：`mochiReduceMotion()` 是 @Composable，会实时读策略；必须在组合阶段调用，不能放在 LaunchedEffect 的 suspend lambda 内。读取 `MochiCounterText.kt:45-62`：格式化源保留 Long，动画不应改变最终数据值（Apache-2.0）。
- 沿用上一轮已精读的 LeiBox elastic-panel-resize reduced 分支：关闭动效后直接终态，不排后续帧。仅借鉴机制，未复制实现。

### 本轮改动

- 修复第 16 轮遗留的 tabSwap 编译风险：从 LaunchedEffect 内移出 @Composable mochiReduceMotion 调用，组合阶段读 reduceMotion，effect 用 `(key, reduceMotion)` 键控，策略变化也可取消旧动画并 snap 到位。
- TopBar ROOT 点颜色/缩放和 LogCard 展开高度都加 reduceMotion→snap；ROOT 动画改持有 State，颜色只在 drawBehind、缩放只在 graphicsLayer 读取，不再每帧重组顶栏。
- rollingCount 在动画 Float 到达目标 Float 时返回原始 Long；修复超过 2^24 的奇数累计值/字节终态被舍入的问题，过渡阶段不显示负计数，reduce 分支继续直接返回 Long。
- 新增第 19 轮 UI 契约与 float32 边界模型，涵盖 2^24+1、10^12+12345、Long.MAX_VALUE；锁定 effect 内不再调用 mochiReduceMotion 与策略 key。

### 验证结果

- 串行全部 12 个 tools/*.py：退出码全部 0，**101 项 unittest 通过**（UI 15 项），glass ALL PASS，installer --check 通过，图标输出隔离、test_common rc=0。
- `git diff --check` 通过。未构建 Android/Kotlin，编译风险修复通过源码/API 声明核对，不能替代 Android 编译及设备验证。
- 未改版本、未发包、未 push。

### 后续轮次

- 继续列表操作 UI：候选筛选缺少一键清空入口，回收站无勾选时动作按钮仍可点击；梳理空状态与操作可用性，保持删除确认协议不变。

## 第 20 轮（2026-12-18）— 主题 D：可恢复的空状态与操作可用性

### 调研

- 精读新克隆的 GitHub Primer UI `Checkbox.tsx:54-125`（MIT，commit 同第 19 轮）：保留原生 checkbox 与 disabled，不以仅视觉颜色代替可用性。`ProgressBar.tsx` 将 aria-label 与实际值透传，继续遵循语义和外观分层。
- LeiBox `selection-flower.html` 对选择操作提供 Escape 清空、键盘说明与 sr 状态，但保留内容主体；借鉴“可恢复操作有明确入口”，不采用装饰花朵和额外帧循环。
- 读取本项目 RootDirectory 的 notice / 空目录 / 失败返回分支，空状态保留后端原始提示，不误将读取失败显示为成功的空目录。

### 本轮改动

- 扫描筛选非空时显示“清除筛选”，只清输入不清勾选；无匹配态明确说明已勾选项保留，继续沿用隐藏勾选提示及二次确认，不增加全选/批量删除捷径。
- 三个列表补统一轻量空态（图标、标题、说明）：候选无匹配、目录无可显示项目、回收站暂无文件；复用现有 GoldIcon / 字体 / 颜色 / 间距，无新依赖或无限动画。目录态展示 page.notice，区分原始读取失败说明。
- 回收站恢复/永久删除按钮提取到局部订阅的 TrashActionButton，derivedStateOf(any checked) 控制 enabled；无勾选或任务执行中禁用，不再点击后才 toast。父级 TrashDialog 不因 any 的变化重组整列表。
- 新增 UI 契约锁定清筛不清勾选、三个空态、按钮同源业务回调及局部状态隔离。

### 验证结果

- 串行全部 12 个 tools/*.py 退出码 0；**102 项 unittest 通过**（UI 16 项），glass ALL PASS，installer --check 通过，test_common rc=0；图标只写隔离临时目录。
- `git diff --check` 通过。UI 仍为源码契约验证，未做 Android 编译/设备截图或键盘实测。未改版本、不发包、不 push。

### 后续轮次

- 继续局部 UI 交互审查：路径点击的触摸目标、候选列表的筛选滚动恢复、弹窗输入法遮挡与配置编辑取消语义。

## 第 21 轮（2026-12-18）— 主题 D/C：规则编辑取消不再隐式提交

### 调研

- 扩展硬盘 Primer sparse checkout 的 Dialog / ConfirmationDialog（同一 MIT commit）。读取 ConfirmationDialog 测试中 onClose 与确认后 setText 分离的示例（52-65 行），以及 Dialog 对 dialog/alertdialog 与 footer 的测试；借鉴取消不执行确认副作用的边界。
- 读取 LeiBox elastic-panel-resize 的 `release(cancel)`（115-125 行）和 Escape/pointercancel（150-158 行）：取消恢复交互前状态。只借鉴交互契约，不复制 JS。

### 改动

- 原“编辑规则”输入框每次输入直接修改 ConfigLine.value，返回/点外侧也会将半成品留在父编辑器，之后保存可误带入未确认改动。
- 提取 ConfigRuleDialog，使用按 line 身份键控的本地 draft；取消/返回/外侧关闭仅关闭子弹窗，原规则保持不动；明确显示“取消/完成”双操作。
- 仅完成且非空时回写，保留 CR/LF 清洗；提交前检查编辑行仍属于当前编辑会话和 configLines，旧回调不能更新已删除/替换的行。
- 去掉 state.editLine!!；增加 UI 源码契约，确认回写只有一处且不在输入/取消路径。

### 验证

- 串行 12 个 tools/*.py 全部 rc=0；**103 项 unittest 通过**（UI 17），glass ALL PASS、installer --check 通过，图标隔离生成；git diff --check 通过。
- 无 Android 编译/设备验证条件，未宣称已验证键盘或实际触摸行为；未改版本、不发包、不 push。

### 后续

- 继续配置编辑的可用性：新增规则目前直接插入默认根路径，需改为用户确认完成后才加入，取消不产生无意条目；保留尾部注释位置与现有序列化语义。

## 第 22 轮（2026-12-18）— 主题 D/C：新增规则先编辑确认，再插入配置

### 调研

- 精读 Primer ConfirmationDialog.tsx（MIT，commit 同第 19 轮）的 onClose gesture 联合类型：confirm / cancel / escape / close-button 分离，危险操作默认取消焦点，借鉴“确认才生效”。LeiBox 的 release(cancel) 恢复起点继续作为取消契约对照，未复制实现。
- 审查本项目 addConfigRule 与配置尾部注释保留测试：原点击即插入 `/storage/emulated/0/`，用户尚未填写也能被保存，不宜将具有真实范围语义的路径作为新规则默认值。

### 改动

- addConfigRule 只创建空白编辑会话，不触碰 configLines、不预填根路径；没有配置编辑器或已有子编辑会话时不重复创建。
- ConfigRuleDialog 按 line 身份记住 adding 模式，新建显示“添加规则 / 路径”；取消/返回不产生新条目。
- 完成非空输入且会话仍有效后才插入，位置仍为最后一条结构化配置之后、尾部注释之前；编辑已有规则依旧检查行是否已删除，不能复活旧行。
- 同步 core/UI 旧契约并新增 4 组插入顺序模型，保留已有序列化/注释检查。

### 验证

- 串行全部 tools/*.py 12 个脚本 rc=0；**104 项 unittest 通过**（UI 18）、glass ALL PASS、installer --check 通过；git diff --check 通过，图标隔离。
- 未做 Android 编译/设备交互验证；不改版本、不发包、不 push。

### 后续

- 继续统计显示正确性：虽然玻璃占比使用 Double 防溢出，摘要文字与历史累计仍采用 Long 直接求和，极大输入可能显示负数，需统一饱和加法并保留确认页 BigInteger 精确值。

## 第 23 轮（2026-12-18）— 主题 C/D/H：统计摘要与历史累计不溢出

### 调研

- 阅读同类清理器 SD Maid SE `DashboardProgress.kt:113-151`（已有硬盘副本，GPL-3.0）：显示百分比区分 raw count 与动画 Float，明确讨论浮点舍入与 Long 上界；只借鉴显示层与精确数据分离、计算前确定上界的原则，不复制 GPL 源码。
- 对照本项目 Cleaner.parseStats 已有饱和加法，以及第 19 轮参考的 mochi Long 数据/动画分离；LeiBox 的 clamp 机制继续用于显示边界，确认页保留精确数字，不让动效或显示范围改变操作对象。

### 改动

- 提取同包可用的 Cleaner.saturatingAdd，解析统计、主页历史累计、扫描勾选摘要和回收站勾选摘要共用一套非负 Long 上界处理；不会溢出为负数。Java 与 Kotlin 同包使用，不增加公开库 API。
- 历史配置读取时将旧负累计夹到 0，阻止此前溢出值污染后续累计；回收站摘要用 fold 代替 filterIndexed 临时列表。
- 占比仍用 Double 非饱和汇总，两个删除确认仍用 BigInteger 精确字节值，显示封顶不改变实际确认范围或删除逻辑。
- 新增真实 javac/java harness 分支执行同一 saturatingAdd，9 组边界覆盖 0、精确 Long.MAX_VALUE、超过上界和两个最大值；锁定 UI 接线与 BigInteger 保留，同步 glass/UI 契约。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**105 项 unittest 通过**（core 25、UI 18），glass ALL PASS，installer --check 通过，git diff --check 通过。
- Java 统计代码已实际编译运行；Compose 接线仍未经过 Android 构建/真机验证。未改版本、不打包、不 push。

### 后续

- 回到 UI 动效可读性：无障碍树可能逐帧朗读计数中间值，需将目标值语义和动画视觉值分开；装饰勾号应避免重复朗读复选框状态。

## 第 24 轮（2026-12-17）— 主题 D/H：补完遗留语义改动，动画数值与读屏目标分离

### 调研与审查

- 实际 HEAD 为第 23 轮，工作区只遗留 MainActivity 的 targetText / DialogNote 参数草案；第 17 轮已完成，不重复落地。旧轮日志日期照留，本轮日期按当前会话环境记载。
- 精读硬盘 GitHub Primer Checkbox.tsx:87-125（MIT，副本 commit 同第 19 轮）：checkbox.checked 驱动 aria-checked，装饰不承载另一套状态。读取 mochi-compose MochiCounterText.kt:118（Apache-2.0）：外层 clearAndSetSemantics 上报目标文本，隐藏逐字动画内部语义。
- 阅读 LeiBox selection-flower.html:10-12：装饰 canvas aria-hidden，正文与键盘帮助独立保留。只借鉴表现与语义分离，不复制源码/素材。调研均使用仓库外硬盘副本，不使用 /tmp 克隆。
- 子代理接口无 reasoning=max 参数，未启动子代理；总代理独立编码、审查与测试。UI 基线 18 项通过。

### 改动

- 补完 targetText 草案：首页累计项数、释放空间、统计卡、扫描摘要和回收站摘要均上报真实目标值，视觉仍保留 rollingCount 弹簧。摘要空态保留原说明，静态 DialogNote 默认语义与文本一致。
- CheckMark 外层清空装饰语义，避免隐藏/动画中的勾号进入读屏文本；CheckRow 仍使用唯一 toggleable + Checkbox 角色，路径浏览链接不被整体清空。
- 新增 UI 契约覆盖全部动画计数接线、空态、目标数值、原生选择状态与独立浏览动作。旧断言限定到可见 Text，避免将 targetText 中的目标值误判为取消动效。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**106 项 unittest 通过**（UI 19），glass ALL PASS，installer --check 通过，test_common rc=0。图标生成在硬盘隔离目录，未覆盖资源。
- git diff --check 通过。仍无 Android/Kotlin 构建链，语义行为为源码接线契约，未冒充 TalkBack/截图/帧率实测。未改版本、不打包、不 push。

### 后续

- 继续 UI 可操作性：候选路径浏览文本触摸区域偏小，需扩大触摸目标但不吞整行勾选；弹窗表单的键盘遮挡与输入空间还可检查。

## 第 25 轮（2026-12-17）— 主题 D/H：候选路径的独立触摸目标

### 调研

- 在硬盘 Primer 副本扩展 Link / Button sparse checkout，未重新克隆。读取 Link.tsx:43-54（MIT，同第 19 轮 commit）：链接必须是原生 anchor/button，不能只有视觉样式；ButtonBase.module.css 的 min-height 保留内容撑高能力。
- 读取 mochi-compose basic/MochiButton.kt 的 minHeight/defaultMinSize 用法（Apache-2.0）：真实布局保留最低操作区域而不是依赖溢出命中。继续对照 LeiBox selection-flower 的下划线正文、独立键盘目标，不引入第三方代码。

### 改动

- 将 CheckRow 的浏览路径从仅字形大小的 clickable Text 改成整列宽、至少 48dp 高的独立 Box；内容垂直居中，8dp 内边距，圆角裁切原生 ripple，长路径仍可自然换行。
- 显式 Button 角色和“浏览所在目录”动作描述；不改变勾选框、行按压源、整行 toggleable 或路径转义。只有存在 onBrowse 才创建浏览动作；触摸区域处于真实布局中，不与勾号区重叠。
- 新增 UI 契约锁定 modifier 顺序、48dp 真实布局、独立动作、路径不截断及勾选保留；同步第 18 轮的 clickable 链断言，不削弱数量检查。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**107 项 unittest 通过**（UI 20），glass ALL PASS、installer --check 通过，图标硬盘隔离生成；git diff --check 通过。
- 无 Android/Kotlin 构建与设备，触摸/键盘/大字体观感仍待设备验证；未改版本、不打包、不 push。

### 后续

- 继续表单在小屏/横屏/输入法显示时的空间分配，审查固定高度列表弹窗与 FormDialog，避免内容或保存动作被挤出可见区域。

## 第 26 轮（2026-12-17）— 主题 D/H：表单可滚动正文与固定操作栏

### 调研与设计

- 精读 GitHub Primer Dialog.module.css:132-140、323-372（MIT，硬盘副本同第 19 轮 commit）：视口限制整体高度，正文 overflow:auto，header/footer 不收缩。采纳空间分工，不复制 CSS 或引入 Web 实现。
- 核对 mochi-compose MochiList.kt 的普通 Column 内容签名；SD Maid SE SdmAlertDialog.kt 将 confirmButton/dismissButton 与 text 分离（GPL-3.0，仅阅读）。LeiBox elastic-panel-resize 的 legal/clamp 继续作为布局约束对照，不增加尺寸动画。
- 本轮合同：表单保持内容高度，超出可用空间才滚正文；取消/完成/执行始终在正文滚动之外；配置文件选择列表允许滚动；不手算 screenHeight/键盘高度，不改 Dialog 默认窗口策略。

### 改动

- FormDialog 改用既有 StaticCard，最大 640dp、外侧 12dp 留白，仍受 Dialog 实际父约束收缩；标题明确 heading，原 popIn/reduce-motion 动效保留。
- 增加 RowScope actions 槽；正文 weight(fill=false) + verticalScroll，短表单不铺满屏，长表单可滚动，底部动作栏先获得正常测量空间。
- 命令与规则编辑接入独立 actions，原确认守卫/草稿/取消/命令回调语义不变。配置文件菜单换成 StaticListDialog + 稳定 key 的 LazyColumn，增加明确取消入口，避免七项菜单在窄高窗口尾项不可达。
- 新增 UI 契约验证正文/动作分离、两个表单迁移、菜单滚动与取消，保留第 21/22 轮取消不回写、新建先确认的全部检查。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**108 项 unittest 通过**（UI 21），glass ALL PASS，installer --check 通过，图标隔离；git diff --check 通过。
- 源码核对 RowScope/ColumnScope 接收者和标准 weight(fill=false)/verticalScroll API；没有 Android/Kotlin 编译与 IME/横屏实测，不能把父约束适配当作已验证所有键盘实现。未改版本、不打包、不 push。

### 后续

- 继续列表筛选交互：候选列表目前筛选/排序复用旧滚动锚点，用户可能停在结果中段；应在主动更改查询/排序时回到结果开头，勾选不触发滚动、关闭目录返回不清空筛选。

## 第 27 轮（2026-12-17）— 主题 D/H：筛选与排序在下一次测量回到结果开头

### 调研

- 扩展硬盘 Primer SelectPanel sparse checkout，阅读 useSelectPanel.test.tsx 的 query/selection 独立与提交不清查询契约（MIT，同第 19 轮 commit）。不把列表定位绑定到选择变化。
- 精读 mochi-compose example CatalogSearch.kt:223-241（Apache-2.0）：持有列表状态，主动 changeQuery 才回到第 0 项。读取 basic/MochiPullRefresh.kt 的 requestScrollToItem 用法；采用当前 Compose 支持的下一次测量定位，避免启动 suspend 协程或多余滚动动画。LeiBox 的稳定后不继续调帧机制保持不变，本轮不新增动效。

### 改动

- SelectionDialog 显式持有并传入 LazyListState；有效 trim 查询变化与排序切换调用 requestScrollToItem(0)，同次重测量覆盖 stable key 的旧锚点保留，避免新结果落在旧中段。
- 输入与清空共用 changeFilter；仅空白变化不重置滚动。勾选、浏览弹窗返回、摘要动画与扫描数据变化均不触发滚动；查询和已勾选条目继续相互独立。
- 新增源码契约验证两个唯一定位入口、列表 state 接线、无 effect/动画滚动、选择与浏览分支没有定位/清空查询副作用。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**109 项 unittest 通过**（UI 22），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 未构建 Android/Kotlin 或运行设备；下一次测量定位与键盘行为需要设备复测。未改版本、不打包、不 push。

### 后续

- 继续输入语义：当前筛选/规则/命令字段的 placeholder 不能充当永久标签，需核对 mochi 支持的 label API，保留用户输入与原生文本编辑语义。

## 第 28 轮（2026-12-17）— 主题 D/H：持久可见字段标签与就地规则错误

### 调研

- 阅读 GitHub Primer FormControl.tsx（MIT，同第 19 轮硬盘 commit）：强制独立 Label，caption 与 validation 分开，placeholder 不代替标签；核对 mochi-compose MochiTextField.kt:112-136 的 API，无 label 参数但有 supportingText/error，错误优先于说明展示。
- 仅借鉴标签与错误分层原则，保留原生编辑语义，不用第 24 轮的 clearAndSetSemantics 覆盖输入框。LeiBox selection-flower 保留正文说明、不以装饰代替提示的机制沿用，无额外动画。

### 改动

- 扫描筛选增加始终可见“筛选路径”；规则/命令表单分别显示“规则 / 路径”“ROOT 命令”，格式和权限说明迁入 supportingText。输入后字段用途仍可见，原 placeholder 保留作为示例。
- 规则编辑按 line 身份记录 attempted，只在尝试完成且草稿仍空白时向 MochiTextField 传 ruleError；错误显示在字段下方，纠正后自动恢复格式说明。保留原 toast 提示、非空守卫、草稿与取消语义，不因错误关闭或提交。
- 增加 UI 契约覆盖可见标签位置、error/supportingText、首次打开不报错、提交不清草稿、原生编辑语义不被替换。标签为独立可见文本，未声称已实现平台级 labelledBy 关联。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**110 项 unittest 通过**（UI 23），glass ALL PASS，installer --check 通过，图标隔离；git diff --check 通过。
- 没有 Android/Kotlin 编译与读屏设备，错误过渡、键盘和字体放大仍需设备验证；不改版本、不打包、不 push。

### 后续

- 审查表单取消后父配置的保存与重置流程、读取失败与运行中行为；继续优先修复能影响真实操作的 UI 问题，而不是新增装饰动效。

## 第 29 轮（2026-12-17）— 主题 D/C/H：编辑器载入默认不再提前写盘

### 调研与发现

- 精读 Primer SelectPanel/useSelectPanel.test.tsx:33-55 及受控值用例（MIT，硬盘同第 19 轮 commit）：编辑变化、显式提交与关闭互不等价，owner 提交后才更新已生效值。对照前几轮规则草稿隔离；LeiBox release(cancel) 恢复原状态的契约仍适用，不复制实现。
- 实际 resetConfig 原调用 RootEnv.reset 立即覆盖磁盘、重排定时，然后仍留在编辑器；之后按“取消”也无法取消默认恢复，与其余草稿行为冲突。

### 改动

- 新增同包 RootEnv.defaultForEdit：只读取已知配置的 assets 默认内容，复用 8MiB 上限/UTF-8 BOM 解码；缺失、空、未知名返回 null。不会调用 dir()/写文件/释放默认，不改变权威副本。
- resetConfig 只替换 configText/结构化草稿、关闭旧子编辑会话；失败保留整个草稿，不再写盘或重排。按钮改“载入默认”，提示“保存后生效”；原 saveConfig 仍为显式落盘/重排入口。设置页“恢复全部默认”的现有确认和立即执行合同不变。
- 增加真实 javac/java harness 用例：读取默认不创建私有目录，已有文件内容/mtime/文件名集合不变，中文名/简写、BOM、缺失/空资产、未知名边界；UI 源码契约锁定错误分支先于草稿赋值，reset 无磁盘/排程副作用，save 保持落盘。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**111 项 unittest 通过**（core 26、UI 23），glass ALL PASS、installer --check 通过；图标隔离，git diff --check 通过。
- 新 Java 默认读取逻辑已真实编译执行；Kotlin 编辑器交互仍未经过 Android 构建/设备验证。不改版本、不发包、不 push。

### 后续

- 继续 ROOT 状态 UI：手动重新检测可连续启动多个 su 检查线程，旧结果可能覆盖新请求；应去重在途检查，失败恢复状态，避免重复弹授权并补回归。

## 第 30 轮（2026-12-17）— 主题 D/G/H：ROOT 检测在途去重与可恢复状态

### 调研

- 精读 Primer Button/ButtonBase.tsx 的 loading 分支（MIT，同第 19 轮硬盘 commit）：保持同一控件节点避免焦点丢失，loading 时移除回调/上报 aria-disabled，保留文案。采纳在途禁用而不是替换节点或增加自定义手势。
- 对照既有 exportBusy 原子去重与 mochi 按压交互源，保留原顶栏 graphicsLayer/draw 动效。LeiBox reduced-motion 与稳定后停帧规则不变，不新增循环动画。

### 改动

- checkRoot 使用独立 AtomicBoolean CAS 去重，只有获得在途槽才置检测中和创建 su 检查线程；持有槽直到 UI 结果落地，避免旧回调覆盖下一轮结果。正常失败/异常返回 false，线程启动 RuntimeException 时恢复失败状态并提示重试。
- 顶栏检测中 clickable.enabled=false，描述改为“请稍候”，结束后恢复“点击重新检测”；仍保留同一 Row/source/颜色与回弹动画。设置页/requireRoot 共享同一状态入口，重复操作不排队创建线程。
- 新增源码契约锁定 CAS 先于线程/状态修改、UI 落地后释放、异常恢复、唯一 hasRoot 以及禁用与文案，未用 Python 模型冒充线程行为测试。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**112 项 unittest 通过**（UI 24），glass ALL PASS，installer --check 通过，图标隔离；git diff --check 通过。
- 未构建 Android/Kotlin，真实 su 授权弹窗、线程时序与生命周期仍待设备验证；不改版本、不发包、不 push。

### 后续

- 自定义命令 runCmd 在任务繁忙时先关闭弹窗，再被 runAsync 拒绝，用户草稿虽保留但操作上下文丢失；应在关闭前检查繁忙，并让按钮明确表达可用性。

## 第 31 轮（2026-12-17）— 主题 D/H：繁忙时保留命令编辑上下文

### 调研

- 再读 Primer ButtonBase.tsx:109-135（MIT，同第 19 轮硬盘 commit）：loading 同时处理禁用语义与 onClick，不只改变颜色。对照原生 mochi enabled 参数与既有 guardIdle，采用 UI 可用性 + 业务入口守卫双层保护。
- 不新增 spinner/动画/自动排队，遵循 LeiBox 的非必要不排帧原则；命令草稿、说明和取消入口继续存在。

### 改动

- runCmd 入口先 guardIdle，再做非空和 root 校验，全部通过才关闭弹窗并执行；任务繁忙时不会把用户送回页面，不清命令草稿。
- 执行按钮仅在空闲且命令非空白时可用；繁忙时显示就地“草稿保留，任务结束后可执行”说明，仍可编辑或取消，不自动续跑命令。
- 新增源码契约覆盖三个守卫均先于关闭、草稿不变、执行按钮可用性与取消入口、无 effect/隐式续跑，保留 root/超时/不计清理统计的原行为。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**113 项 unittest 通过**（UI 25），glass ALL PASS，installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建或实际命令交互验证，不把源码契约当设备测试。未改版本、不发包、不 push。

### 后续

- 继续 UI 动效与导航的基础审查：查看 LiquidDock 的标签/徽标与选中语义、键盘和小屏下长标签布局，优先落地有真实差异的修复。

## 第 32 轮（2026-12-17）— 主题 D/H：扫描等待态与诚实的关闭行为

### 调研与审查

- 先审查 LiquidDock 录制链：标签只组合一次、透镜回放不会复制无障碍节点；现有原生 Tab 角色/selected/selectableGroup 已接线，本轮不为凑改动重写已正确逻辑。
- 精读 GitHub Primer Spinner.tsx:25-30、58-98（MIT，硬盘同第 19 轮 commit）：加载必须有文本，已有文本时避免装饰重复；mochi-compose MochiProgressRing 的未知进度使用 ProgressBarRangeInfo.Indeterminate，减少动效不创建旋转动画。LeiBox 的 reduced-motion 和独立正文机制继续适用。
- 实际扫描时列表整块留白，仅摘要写“正在扫描”；关闭只是 selection=null，并不终止 root 扫描，因此“取消”在等待期间易被理解为取消后台任务。

### 改动

- 候选未返回时显示独立稳定 key 的等待项：扫描说明、只生成候选不删除、关闭窗口不会中断扫描且放弃本次勾选结果；不虚构百分比。
- 复用既有 statusPulse 的 12dp 青色状态点，只在等待项存在时组合，减少动效直接静态；增加不确定进度语义，不新增模糊或动画实现。
- 等待期间按钮明确为“关闭窗口”，结果就绪后仍为“取消”；finishScan 的 active 身份守卫保持，关闭后结果不会重新弹回。
- 新增 UI 契约锁定未知进度、动效策略、真实关闭行为与过期结果守卫；原勾选/删除确认协议不变。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**114 项 unittest 通过**（UI 26），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建或设备验证，未宣称已实测加载可访问性/视觉动效。未改版本、不发包、不 push。

### 后续

- 继续目录浏览的读取/大小计算状态：进度提示、错误刷新和返回锚点应区分，检查背景异常是否导致永久“正在读取”或错误被当空目录。

## 第 33 轮（2026-12-17）— 主题 D/H：目录显示转义与稳定列表身份

### 调研与发现

- 读取 Primer SelectPanel/useSelectPanel.test.tsx:10-29（MIT，同第 19 轮硬盘 commit）：重建对象仍用稳定原始 id，而不是显示字符串；mochi CatalogSearch.kt:283 使用 route 作为列表 key（Apache-2.0）。只借鉴身份与表现分离。
- 目录协议已经保留 TAB/换行文件名，但 FolderDialog 直接显示 directory.path/entry.name，与候选和回收站使用 displayCandidatePath 不一致，目录名可能撑出伪造的多行内容。LeiBox 装饰与真实正文分离原则沿用，不增加无关动效。

### 改动

- 目录路径栏和每条名称仅在显示时使用既有 displayCandidatePath，控制字符显示为可读转义，不改 RootDirectory 协议、原始文件名或 File 导航。
- 目录条目按原始 name 设置稳定 key、type 作为 contentType，重新测量/目录大小回填不再仅依赖位置身份；不以转义后的字符串作为 key，避免不同原始文件名的视觉相似影响身份。
- 新增 UI 契约覆盖显示转义、真实路径导航、大小缓存/focus 原始名称以及返回滚动锚点。既有 core 特殊文件名 shell 测试继续执行。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**115 项 unittest 通过**（UI 27），glass ALL PASS，installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建/设备，未声称已验证所有控制字符的字体表现或读屏。未改版本、不发包、不 push。

### 后续

- 目录大小从 KB 转字节目前直接 times(1024L)，超大/负数结果可能回绕成错误显示；应约束解析范围，保留“大小未知”的诚实回退并补边界回归。

## 第 34 轮（2026-12-17）— 主题 C/D/H：目录大小拒绝负数与乘法溢出

### 调研

- 阅读 SD Maid SE SizeInputDialog.kt:50-79（GPL-3.0，仅阅读）：单位转换前明确最小/最大范围、无效值独立错误，不让数值回绕后参与显示。对照本项目 Cleaner.saturatingAdd 的边界与 Primer FormControl 无效输入不当作有效数据的原则。
- 目录扫描是外部 root 进程协议边界，虽然正常磁盘不会达到 Long 极限，负数/损坏输出不应被转换成看似正常的空间数字；本轮不将模型计算宣称为 Kotlin 生产执行。

### 改动

- RootDirectory.read 拒绝负 bytes，沿用“不完整”提示和继续读取其他合法项目。
- sizes 只接受 0..Long.MAX_VALUE/1024 的 KB，校验发生在乘 1024 前；超范围或负数保持 null，由既有 UI 显示“大小未知”，不虚构封顶数值。
- 新增 Kotlin 源码边界契约与独立算术模型（负/零/1KB/最大安全/首个溢出/Long 上界），保留真实 shell 模板执行与大小未知接线检查。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**116 项 unittest 通过**（core 27、UI 27），glass ALL PASS、installer --check 通过；图标隔离，git diff --check 通过。
- 未构建 Android/Kotlin，新增 Kotlin 条件是源码/模型覆盖而非生产代码运行测试；不改版本、不发包、不 push。

### 后续

- 规则/路径/命令是字面量输入，不应由软键盘自动纠错或自动大写；检查 KeyboardOptions，保留 Unicode 路径与多行命令，不把回车绑定到自动执行。

## 第 35 轮（2026-12-17）— 主题 D/H：字面量输入不自动纠错或大写

### 调研

- 核对 mochi-compose MochiTextField.kt:125 和 picker/MochiColorPicker.kt 的 autoCorrectEnabled=false：组件透传标准 KeyboardOptions，字面量值可独立关闭自动纠错；保留标准文本键盘而非强迫 ASCII/数字键盘（Apache-2.0）。
- 搜索 Primer TextInput 未发现自动纠错专项实现，不伪造参考；继续遵循其 FormControl 数据与显示语义分离。仅采用已核对的 Compose 参数，不引入依赖。

### 改动

- 增加共享不可变 LiteralInputOptions，显式 None capitalization、autoCorrectEnabled=false，五处 MochiTextField（路径筛选、配置原文、参数、ROOT 命令、规则草稿）统一接入。
- 不更改 Unicode 输入、回车、多行配置/命令、CR/LF 规则清洗或执行按钮；不绑定 IME Go/Done 到 root 执行，不把字段伪装成密码。
- 新增 UI 契约核对五处完整接线、参数复用、无 ASCII/数字限制、命令保持多行且只由显式按钮执行。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**117 项 unittest 通过**（UI 28），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建/输入法实测，KeyboardOptions 为输入法请求而非保证所有第三方键盘都遵守；未改版本、不发包、不 push。

### 后续

- 浏览目录的文件名/选择提示转义已覆盖；继续无障碍标题、ROOT 顶栏与正文排版，检查字号放大时是否出现不可读的固定字体或动作挤压。

## 第 36 轮（2026-12-17）— 主题 D/H：运行时禁用重复清理动作

### 调研

- 阅读 SD Maid SE SqueezerSetupScreen.kt:475-489（GPL-3.0，仅参考）：同一按钮 enabled=!isLoadingExample，加载文案/指示与原动作分层；对照 Primer loading 时去除 onClick 与不替换节点的策略（MIT，同第 19 轮硬盘 commit）。
- 原按钮全部视觉可点击，点击才被 guardIdle 拒绝；任务长耗时期间容易反复点击、只收到 toast。用现有 enabled 支持改善，不新增动效或忙碌队列。

### 改动

- 主页一键清理与任务页选择/处理/分析/清理按钮统一依 state.running 禁用，保留原有动态“执行中”文案、原按钮节点和视觉风格。
- confirmAll/runTask/runAsync 的 guardIdle 全部保留，UI 禁用不代替业务授权；日志查看/复制和选择窗口关闭等非重复执行操作不受影响。
- 增加 UI 契约锁定全部任务动作、原回调和业务守卫，确保没有顺带禁用日志操作。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**118 项 unittest 通过**（UI 29），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建与触摸/读屏设备验证；未改版本、不发包、不 push。

### 后续

- 目录读取 effect 的异常处理尚未覆盖：读目录异常应成为可刷新的错误页，尺寸查询异常应变为未知而不是终止所有可见目录的计算；必须保留 coroutine cancellation。

## 第 37 轮（2026-12-17）— 主题 D/C/H：目录异常恢复且不吞协程取消

### 调研

- 精读 Magisk ui/component/Dialog.kt:612-620：后台读取先单独捕获 CancellationException 并重抛，再将普通异常转换为可见错误；仅参考模式，不复制实现。对照 Primer SelectPanelMessage 的 error/empty 独立文本测试（MIT）和既有目录 notice 合同。
- 目录读取与尺寸查询都是外部进程/IO 边界；原 LaunchedEffect 没有异常边界，一次异常可让页面停留读取状态或终止后续可见目录大小查询。

### 改动

- 目录 read 普通异常映射为带原 target 与明确刷新提示的 DirectoryListing，发布到既有错误/空内容区域；刷新按钮因此可重试，不假装成功空目录。
- 单批尺寸查询异常只将该批缓存为 null（大小未知），后续批次和可见项订阅继续；离开/返回或快速滚动产生的 CancellationException 明确重抛，不被错误回退吞掉。
- 新增 UI 契约锁定两个取消分支、普通异常范围、发布顺序、未知大小缓存与刷新入口，不将源码测试冒充协程运行测试。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**119 项 unittest 通过**（UI 30），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译或协程设备故障注入；不改版本、不发包、不 push。

### 后续

- 空目录/错误页复用“没有可显示的项目”但错误语义仍可更清楚；结合 DirectoryListing.notice 区分正常空目录、失败和不完整结果，避免用户误读。

## 第 38 轮（2026-12-17）— 主题 D/H：目录错误不是成功空目录

### 调研

- 精读 Primer SelectPanelMessage.test.tsx:45-77、93-108（MIT，同第 19 轮硬盘 commit）：empty/warning/error 共享结构但保留明确状态、原始说明和 Retry 操作。对照 Magisk 后台错误分支与取消区分（GPL-3.0，LICENSE 已核对，只借鉴模式）。
- 不通过中文 notice contains/startsWith 猜业务状态，防止文案调整改变错误分类；不新增通用状态框架。

### 改动

- DirectoryListing 增加默认 false 的 failed；RootDirectory 明确读取失败与 UI effect 普通异常标 true，正常空目录、原路径已移除、部分可读清单继续保留原 notice 合同。
- 空列表失败页使用警示图标与“无法读取目录”，正常空列表保持文件夹图标与原标题；原始失败原因和刷新按钮保留。不将不完整但可用条目全部藏起来。
- 新增 UI/模型接线契约锁定失败标记来源、正常返回默认状态、无文案猜测、刷新和部分条目保留。

### 验证

- 串行全部 12 个 tools/*.py rc=0；**120 项 unittest 通过**（UI 31），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建或设备故障注入，错误显示仍为源码契约；不改版本、不发包、不 push。

### 后续

- 顶栏 ROOT 胶囊实际高度仍可能小于 48dp，补真实布局触摸目标并保持状态文字清晰；长标题/字体放大需要继续对照组件能力。

## 第 39 轮（2026-12-17）— 主题 D/H：补完遗留顶栏触摸与读屏语义

### 接续与调研

- 工单指向的第 17 轮已在历史完成；当前 HEAD 是第 38 轮 d5c78a1，实际遗留为 MainActivity 顶栏与第 39 轮测试草稿，保留并审查补完，不回退现有轮次。
- 精读硬盘 primer-react ButtonBase.tsx:98-135（MIT）：加载时保持控件身份、禁用动作并保留可访问名称；核对 mochi-compose MochiButton.kt 的 defaultMinSize 最小布局（Apache-2.0）。LeiBox selection-flower.html:10-12 的装饰层与正文独立，仅借鉴机制，不复制代码或素材；无 /tmp 克隆。

### 改动

- 保留并确认未提交草稿：ROOT 胶囊真实布局最小高度 48dp，标题与胶囊间隔 12dp，页面标题标记 heading，状态文字由父按钮统一播报，避免重复朗读。
- 补全 clickable 的动作标签“重新检测 ROOT 权限”，保留检测中禁用、原回调和共享按压交互源；不固定最大高度，不改变已有颜色/回弹动画。
- 补齐第 39 轮源码契约，锁定布局修饰顺序、唯一点击入口、禁用状态和动作标签。本轮未启用子代理（工具未提供 reasoning_effort=max 参数，不虚报已设置）。

### 验证

- 串行执行全部 12 个 tools/*.py：全部 rc=0，121 项 unittest（UI 32），glass ALL PASS、installer --check 通过；图标生成隔离输出，git diff --check 通过。
- 无 Android SDK/kotlinc，未构建 APK 或验证实际触摸/读屏；源码契约不等于设备测试。未改版本、不发包、不 push。

### 后续

- 优先检查统计/日志/目录/规则编辑的真实大字体布局与状态反馈，避免只补静态断言；继续以现有组件和 reduced-motion 策略落地可见 UI 改进。

## 第 40 轮（2026-12-17）— 主题 D/H：统计卡按实际宽度与字号重排

### 调研

- 精读硬盘 mochi-compose 018fe69 ThemePalette.kt:130-148（Apache-2.0）：以实际内容宽度及 fontScale 推导列数，不依赖整个屏幕的宽度。核对 SD Maid SE DashboardHeroCard.kt:161-175、211-214（GPL-3.0，仅阅读）：避免额外按钮内边距侵占文字空间，大字体内容允许增高。
- 对照 Primer 5870e7f 的可访问名称与可见内容分离，保留原准确统计语义；LeiBox 的稳定后停帧/reduced-motion 规则不变，仅借鉴思路，未复制上游代码。

### 改动

- StatsRow 改为 BoxWithConstraints + FlowRow：可用宽度满足三张卡的字体缩放预算时保留原三列，否则三张全宽纵排，间距仍为 10dp；依据局部约束，不是 screenWidthDp，所以分屏/窄窗同样可响应。
- 仍使用同一三张 StatCell、精确语义值和外层首次入场动画；不缩字号、不单行截断、不固定卡高、不为重排新增尺寸动画或后台帧。
- 新增源码接线契约与 6 组独立布局策略算术边界，明确不是实际 Compose 测量测试。

### 验证

- 串行全部 12 个 tools/*.py rc=0：122 项 unittest（UI 33），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建与大字体截图，布局预算属于保守规则，真实字体/设备仍待验证。未改版本、不发包、不 push。

### 后续

- 顶栏标题与 ROOT 状态、任务行 trailing 动作仍可能在大字体挤压正文；继续按局部宽度重排，保留控件身份与交互源，不通过缩字或隐藏动作规避。

## 第 41 轮（2026-12-17）— 主题 D/H：大字体顶栏纵向重排

### 调研

- 精读 SD Maid SE DashboardHeroCard.kt 的两处 FlowRow：正文、操作与信息 chip 允许按约束换行（GPL-3.0，仅参考）。沿用 mochi ThemePalette.kt 的局部宽度/fontScale 预算，及 Primer ButtonBase 保持 loading 控件身份（Apache-2.0/MIT）。
- 再读 LeiBox elastic-panel-resize.html:59-103：reduced 时直接终态，稳定后停帧。本轮不引入重排动画，也不复制上述项目实现。

### 改动

- 顶栏用 BoxWithConstraints + FlowRow，内容宽度不足 320dp×fontScale 时标题与 ROOT 胶囊分两行，宽窗口保留水平并排、居中对齐。48dp 胶囊触摸高度及完整正文保持，不靠缩字号或省略状态。
- 同一组合位置仅一份标题/状态按钮，单一 pill 交互源、checkRoot 回调、状态点颜色/缩放动画与减少动效分支全部保留；没有横竖布局各复制一套按钮。
- 新增接线契约和六组策略算术边界；第 39 轮标签断言改成忽略排版缩进的正则，没有移除语义要求。

### 验证

- 串行全部 12 个 tools/*.py rc=0：123 项 unittest（UI 34），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译与大字截图/设备焦点验证，不把策略模型当实际测量。未改版本、不发包、不 push。

### 后续

- 改善目录/日志和勾选窗口的就地状态反馈，继续检查运行中动作可用性和路径浏览错误恢复。

## 第 42 轮（2026-12-17）— 主题 D/H：仅当前筛选范围的批量勾选

### 调研

- 精读 Primer SelectPanel.test.tsx:1736-1813（MIT，5870e7f）：全选/取消全选是显式操作，初始不勾选，必须反映真实 selected。阅读 SD Maid SE SdmSelectionActions.kt:47-59 及 SelectionState.kt:13-27、55-68（GPL-3.0，仅阅读）：选择动作与删除分开，derivedStateOf 限制单项勾选的重组范围。
- 保留本项目隐藏已勾选项的既有合同，不照搬全局 clear；LeiBox 表现与正文独立、减少动效规则继续适用，无新增动效或源码复制。

### 改动

- 扫描候选增加“全选当前 / 取消当前”，只遍历当前筛选结果的原始 rowId，筛选隐藏的勾选一律保留；无匹配时禁用。部分已选时补齐当前范围，全部已选时只取消当前范围。
- 按钮独立组合并用 remember(batch, visibleRows)+derivedStateOf 订阅汇总；点击时重新计算真实勾选状态，以同一 Snapshot 批量发布，拒绝过期批次和任务繁忙期间回调。无自动勾选或删除。
- 计数与动作拆成两层，动作使用 FlowRow 支持窄窗/大字体换行；增加可见范围说明。原删除前清单、隐藏计数、精确字节数与二次确认完全保留。
- 新增契约与六组独立集合模型，覆盖隐藏保留、全选反转、部分选择、空结果、排序变化和同路径不同身份；不是 Kotlin/Compose 执行测试。

### 验证

- 串行全部 12 个 tools/*.py rc=0：124 项 unittest（UI 35），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建、触控/屏幕阅读器或批量 Snapshot 性能实测。未改版本、不发包、不 push。

### 后续

- 目录加载目前只有文字、列表留白；可加入未知进度与真实只读说明，确保加载项不会偏移后续目录大小查询的索引。

## 第 43 轮（2026-12-17）— 主题 D/H：目录读取不再整页留白

### 调研

- 精读 Primer SelectPanelLoading.tsx:11-27（MIT，5870e7f）：未知进度使用独立 loading 容器和正文说明，装饰 spinner 不额外重复文本。对照现有扫描等待项、LeiBox 动效稳定/减少动效的规则，复用当前状态点，不另造旋转器。
- 调研使用既有硬盘副本，仅参考表现机制，未引入第三方代码、素材或依赖。

### 改动

- FolderDialog 在 listing 尚未返回时显示独立 loading 项：青色状态点、未知进度语义、“正在读取目录”和只读说明，返回/关闭仍可用，不宣称百分比或后台取消保证。
- 等待项严格只在 page==null 时存在；返回条目后不插入额外头部，page.entries.getOrNull(item.index) 的目录大小查询仍为零偏移，保留原滚动锚点、错误/空状态和刷新策略。
- statusPulse 仅等待项存在时组合，减少动效立即静态；新增接线契约检查未知进度、无写操作、索引合同与关闭入口。

### 验证

- 串行全部 12 个 tools/*.py rc=0：125 项 unittest（UI 36），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译、设备进度播报或慢 IO 截图测试，不把源码契约当设备验证。未改版本、不发包、不 push。

### 后续

- 勾选窗口增加了范围批量操作后，应检查头部占用与小屏底部动作；回收站仍可加明确的选择操作，但删除安全确认与隐藏选择合同不得弱化。

## 第 44 轮（2026-12-17）— 主题 D/H：重复动作与开关有明确上下文

### 调研与审查

- 精读 Primer FormControlLabel.tsx:39-81（MIT，5870e7f）：可见标签需与真实控件建立关联，而非仅作为旁边文字。核对 mochi MochiSwitch.kt:101-124 的 modifier 透传及原生 Role.Switch/toggleableState/onClick，追加 semantics 不应替换组件状态/动作。
- 实读 MochiTextField.kt:186-261 发现 modifier 作用于外层 Column，内层 BasicTextField 单独创建 modifier。本轮不把父节点 contentDescription 冒充编辑字段标签，避免宣称无证据的字段关联。仅借鉴 API 使用原则，未复制源码；LeiBox 装饰与真实语义分离策略不变。

### 改动

- 任务行“选择/处理/清理/分析”按钮增加具体任务名与只分析不删除的描述，屏幕阅读器逐控件导航不再只有重复动作词；原可见短文案、回调与繁忙禁用保持。
- 性能记录开关增加对应名称，结构化配置开关增加 line.key；逐条规则删除按钮描述包含转义后的完整规则，避免多个“删除”无法区分。
- 所有新增均为追加 semantics，没有 clearAndSetSemantics，不移除原生编辑/切换/点击语义或伪造开关状态。既有删除只是草稿修改，仍需“保存”才落盘。
- 新增契约覆盖上下文与原回调/禁用、未清除语义。输入框内层标签关联留待可构建/可验证方案，不贸然改依赖或复制整个输入组件。

### 验证

- 串行全部 12 个 tools/*.py rc=0：126 项 unittest（UI 37），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 构建与 TalkBack 实测；不宣称控件已通过读屏验收。未改版本、不发包、不 push。

### 后续

- 核查回收站恢复的确认/过期快照保护，以及勾选和配置窗口在小屏大字下的操作区；优先修真实行为，不无依据增加动画。

## 第 45 轮（2026-12-17）— 主题 D/C/H：回收站先看清单再恢复或删除

### 调研

- 精读 Primer ConfirmationDialog.tsx:9-14、54-59、95-100（MIT，5870e7f）：confirm/cancel/escape 是不同结果，危险动作有明确确认与取消；对照本项目 confirmRevision 单次授权合同与扫描确认清单机制。
- 结合 LeiBox release(cancel) 恢复前态的已有审查，只借鉴取消不提交的交互原则；本轮不复制实现、不增加重复弹窗组件或新的动画机制。

### 改动

- 回收站恢复与永久删除统一复用现有清单确认：完整原路径、每项字节数、BigInteger 精确合计、冲突/失败保留说明、不可恢复警告，以及“返回检查”入口。恢复不再一触即执行，永久删除确认不再只见计数。
- 确认回调重新核对 showTrash 与当前选择的完整 Triple 清单（大小/私有路径/原路径），不一致就提示重新确认；通过后再次 requireRoot，随后才关闭回收站并执行已有脚本。
- 原 confirmRevision 消耗授权与 guardIdle 保持；取消不改勾选、不执行任务。清单条目仅为展示 ScanItem，实际脚本仍使用原始路径对，不以显示转义结果执行。
- 新增契约和五组独立快照模型，覆盖关闭窗口、取消部分勾选、换序及同原路径但私有路径不同；不是生产 Kotlin 执行测试。

### 验证

- 专项 UI 与安全测试通过，再串行全部 12 个 tools/*.py rc=0：127 项 unittest（UI 38），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译与真实回收站恢复/读屏验收，既有 shell 隔离恢复/失败保留回归仍通过。未改版本、不发包、不 push。

### 后续

- 继续检查确认标题/操作名称、头部大字占用及任务繁忙反馈，避免通用“确认处理”掩盖恢复与永久删除的不同含义。

## 第 46 轮（2026-12-17）— 主题 D/H：确认按钮明确说出将执行什么

### 调研

- 精读 mochi MochiConfirmationDialog.kt:78-89（Apache-2.0）：动作携带 label 和 role，显示标签不应从弹窗标题推测。对照 Primer ConfirmationDialog 的 confirmButtonContent/cancelButtonContent 独立配置（MIT，5870e7f）与现有代次授权机制。
- 只借鉴动作标签与标题分离的设计，继续保持 LeiBox 非必要不加动画，不引入上游源码或新依赖。

### 改动

- confirm 显式接受 actionLabel，默认“确认执行”，每次开窗先发布标签再显示标题；列表确认与普通 mochi 确认均读取同一标签，不用 contains/startsWith 解析中文标题。
- 一键清理第一阶段“继续检查”、最后阶段“开始清理”；扫描候选“删除勾选项”；回收站按恢复/删除显示“恢复勾选项/永久删除”。整站恢复/清空、默认覆盖、日志清空分别显示“恢复全部/永久清空/覆盖配置/清空日志”。
- 原取消、返回检查、授权代次、二次确认与失效快照检查不变；无提前执行、无把危险动作改为单击直达。
- 新增接线契约确认标签发布顺序、两类弹窗共用、各实际调用点和不猜标题；第 45 轮测试以真实回调边界取片段，适应新增参数而不放松安全检查。

### 验证

- 串行全部 12 个 tools/*.py rc=0：128 项 unittest（UI 39），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 未构建 Android/Kotlin 或实测对话框尺寸/读屏。未改版本、不发包、不 push。

### 后续

- 当前配置编辑器底栏三个等宽按钮文字较长，大字体时可能被单行组件截断；应在小屏给动作足够空间且保持取消/保存独立，不把保存藏入滚动正文。

## 第 47 轮（2026-12-17）— 主题 D/H：配置保存独立全宽，次要动作自适应

### 调研

- 精读 mochi ButtonRowLayout.kt:40-69、122-124（Apache-2.0）：单行按钮在宽度不足时会压缩/省略文字，弹性内边距只是推迟截断，不会增加空间；核对 MochiButton 的 LocalMochiSingleLineButtonText。沿用已核实的局部宽度/fontScale 方案，而非缩字或强制固定高度。
- 对照 Primer 确认/取消各自独立的动作合同，不引入隐式保存；LeiBox 减少动效策略不变，不给底栏尺寸附加弹簧。

### 改动

- 配置编辑底部由三个等宽按钮改为两层：载入默认/取消为次要动作，保存单独全宽。次要动作在局部宽度不足 240dp×fontScale 时各自全宽纵排，正常宽度仍并排。
- 原草稿重置、取消不保存、显式保存回调原样保持，底栏仍独立于原文输入框/结构化 LazyColumn，不滚入正文、不丢保存入口。
- 新增接线契约与四组独立宽度策略模型；没有移除已有表单动作在滚动正文外的契约。

### 验证

- 串行全部 12 个 tools/*.py rc=0：129 项 unittest（UI 40），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译、键盘弹起或小屏截图验收；极端小高度场景需设备检验。未改版本、不发包、不 push。

### 后续

- 优先核查新布局在低高度窗口的列表可用空间，动作区更高后需避免非滚动头部占满弹窗；调研成熟项目的滚动 header/保留 footer 策略再落地。

## 第 48 轮（2026-12-17）— 主题 D/H：候选筛选区随列表滚动

### 调研

- 阅读 Primer SelectPanelOverlay.tsx:24-30、68-73（MIT，5870e7f）：窄窗口按视口约束调整面板；读取 SD Maid SdmAlertDialog.kt:32-69（GPL-3.0，仅阅读），正文与 confirm/dismiss 独立。结合当前候选窗口发现筛选/计数/操作/说明都在非滚动头部，大字低高度可挤空列表。
- 仅参考空间分配与固定最终动作原则，不搬入 Web/Material 实现；现有 LeiBox reduced-motion 规则和入场动画保持，不新增布局动画。

### 改动

- 将筛选输入、当前范围计数、全选/排序/清除与说明合成稳定 key=filters、contentType=controls 的列表项，纳入已有唯一 LazyColumn。筛选区可滚走，低高度时不再全部强占正文空间。
- 总勾选摘要及底部取消/删除仍固定在列表外；filter/largestFirst/listState 继续在弹窗组合持有，不随头部离屏丢失。改筛选/排序显式回到索引 0，现在正好回到筛选头部。
- 候选 rowId、勾选状态、范围批量操作、隐藏保留和二次确认不变。没有嵌套垂直滚动列表，也不改目录大小索引（仅扫描候选受影响）。
- 新增源码契约覆盖滚动范围、固定动作、稳定 key、状态持有及原两处显式回顶。

### 验证

- 串行全部 12 个 tools/*.py rc=0：130 项 unittest（UI 41），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译、小高度/键盘截图或真实焦点验收；不将源码契约当实际布局测试。未改版本、不发包、不 push。

### 后续

- 同样审查确认窗口长警告文字是否挤空清单；操作标签加长后底部宽度也需保障，不能靠缩字或省略危险动作名称。

## 第 49 轮（2026-12-17）— 主题 D/H：确认说明可滚动，最终动作可换行

### 调研

- 精读 Primer Dialog.module.css 的 .Body（overflow:auto、flex-grow）与 .Footer（wrap、flex-shrink:0），核对 ConfirmationDialog.tsx:118-153 的独立取消/确认 footerButtons（MIT，5870e7f）。借鉴正文可滚动、最终动作不挤入正文，不引入 Web 样式。
- 对照现有列表弹窗与第 48 轮低高度处理，保留 LeiBox 非必要不排帧原则，不新增动画或模糊。

### 改动

- 扫描/回收站清单确认的说明移到同一 LazyColumn 第一个 warning 项，长警告不会作为固定头部挤空全部清单；逐项完整路径与精确字节信息原样保留，说明不隐藏、不截断。
- 底部返回检查/明确动作保持正文外；按局部宽度和系统字号判断两列或全宽纵排，260dp×fontScale 预算给较长动作标签留空间。确认回调仍绑定同一 confirmRevision，不重建双份动作。
- 新增契约覆盖说明唯一性、先说明后条目、滚动正文不含执行按钮、独立动作区与原授权回调。

### 验证

- 串行全部 12 个 tools/*.py rc=0：131 项 unittest（UI 42），glass ALL PASS、installer --check 通过，图标隔离；git diff --check 通过。
- 无 Android/Kotlin 编译或实际低高度/读屏验收；布局预算与源码合同不是设备测试。未改版本、不发包、不 push。

### 后续

- 继续回收站和候选工具栏的可用性，核查长列表批量勾选后的响应；可在不复制列表/绕过确认的前提下补回收站选择能力和明确操作范围。

## 第 50 轮（2026-12-17）— 主题 D/H：回收站显式清单范围选择

### 调研

- 精读 Primer SelectPanel.test.tsx:1819-1859（MIT，5870e7f）：部分选择不能假装全选，手动逐项全部选中后总控标签要同步。继续参考 SD Maid SelectionState 的派生汇总与逐行身份隔离（GPL-3.0，仅阅读），不复制实现。
- 沿用 LeiBox 表现/正文分离与既有只在交互时排帧原则，无额外动画；调研仍在硬盘副本。

### 改动

- 回收站增加“全选清单 / 取消全选”，明确只作用于本次清单、不执行任务；控制区为稳定 key 的可滚动列表项，避免挤占固定摘要和底部操作。
- 独立按钮 derivedStateOf 汇总真实所有项；部分选择时补齐，全部已选时取消，空清单/繁忙禁用，关闭后的回调拒绝。批量写入包在单次 Snapshot，不触发逐条提交。
- 回收站条目增加下标 key 与 trash contentType，固定清单里同原路径不同记录仍保留独立下标身份；初始所有项依旧 false，不自动全选。恢复/永久删除继续经过第 45/46 轮清单确认和精确快照检查。
- 新增接线契约与空/单项/部分/全部五组独立列表模型；不声称实际 Kotlin/Snapshot 性能测试。

### 验证

- 接续审查：HEAD 实际已到第 49 轮；本轮为工作区第 50 轮半成品，未按旧工单退回第 17 轮。重新实读 Primer 选择测试并核对 openTrash 的等长勾选数组、单线程回调及 trashSelected 的确认快照保护，保留现有实现。
- 接续后重新串行执行全部 12 个 tools/*.py，均 rc=0：132 项 unittest（UI 43），glass ALL PASS、installer --check 通过；make_icon 在硬盘临时沙盒写入，无仓库图标变动。git diff --check 通过。
- 无 Android/Kotlin 编译、真实大清单性能或读屏验收。未改版本、不发包、不 push。

### 后续

- 回收站底部三动作在大字/窄屏仍有拥挤；分离次要取消与两个有语义区分的主操作，保持危险动作明确并留足宽度。

## 第 51 轮（2026-12-17）— 主题 D/H：回收站最终动作自适应宽度

### 调研

- 实读硬盘 Primer（MIT，5870e7f）Dialog.module.css:359-379：正文可滚动，footer 不收缩且允许换行；ConfirmationDialog.tsx:118-140 将取消和确认绑定为独立回调，不从外观推导授权。
- 实读 mochi（Apache-2.0，018fe69）ButtonRowLayout.kt:40-69、122-124：单行按钮内文超宽时会压缩/省略，减小内边距不能替代合理的动作区域宽度。只借鉴布局原则，不复制代码。
- 沿用 LeiBox 交互触发、静止停帧的已有动效合同，不对 footer 增加尺寸弹簧或额外玻璃采样。

### 改动

- 回收站恢复/永久删除独立组成两动作 FlowRow，按实际局部宽度与系统 fontScale 选择两列或单列；不再和取消一起三等分。
- 取消始终独立全宽，仍只关闭清单。恢复与永久删除仍使用同一 TrashActionButton、繁忙/无选择禁用及第 45/46 轮逐项确认，不引入直达执行路径。
- 整个动作区域保持在唯一 LazyColumn 之外，不随长清单滚走；不缩字、不省略危险动作标签、不使用全屏宽度猜测弹窗宽度。
- 新增源码接线契约和六组独立宽度预算模型；模型不冒充 Compose 测量或真实大字体验收。

### 验证

- 本轮串行全部 12 个 tools/*.py 均 rc=0：133 项 unittest（UI 44），glass ALL PASS、installer --check 通过；图标生成写入硬盘独立沙盒。git diff --check 通过。
- 未构建 Android/Kotlin，未实测极端低高度/大字体布局或读屏；未改版本、不发包、不 push。

### 后续

- 继续审查选择摘要的逐帧组合开销：数值滚动应只更新展示，不能每帧重跑整个清单的计数/字节汇总。

## 第 52 轮（2026-12-17）— 主题 D/B/H：摘要滚动不逐帧遍历勾选清单

### 调研与接续审查

- 当前 HEAD 为第 51 轮（61d0d68），工作区实际是本轮摘要缓存半成品，未按旧工单退回第 17 轮。
- 实读硬盘 SD Maid SE SelectionState.kt:13-27、45-58（GPL-3.0，48f4871，仅阅读）：派生状态按真实选择变化失效，显示层不重复展开全量集合；实读 GitHub Primer SelectPanel.tsx:473-484、715-728（MIT，5870e7f）的依赖缓存集合。
- 重读 LeiBox elastic-panel-resize.html:59-103：数值与形态稳定后停帧、reduced 直接终态。本轮借鉴动画展示与真实状态分离，不复制上游代码或新增依赖。

### 改动

- 接续并审查 SelectionSummary 的饱和字节合计、选中字节占比，以及 TrashSummary 的合计/计数/选中字节派生缓存；滚动数值仍只负责展示，语义和进度条使用真实目标。
- 确认扫描列表为批次内不可变 List，缓存带 batch/rows 键；回收站为同一 AppState 的 SnapshotStateList，内容/勾选变更可使派生缓存失效，不以普通 remember 固定计算结果。
- 补充专门源码契约，覆盖全部集合遍历被派生状态包裹、饱和加法、零字节按项数回退及真实语义；未改选择、确认授权和执行路径。

### 验证

- 专项 UI 45 项通过；随后串行全部 12 个 tools/*.py 均 rc=0：134 项 unittest（UI 45），glass ALL PASS、installer --check 通过；图标在硬盘沙盒生成，git diff --check 通过。
- 无 Android/Kotlin 编译与设备重组/帧耗实测，源码缓存契约不是性能基准。未改版本、不发包、不 push。

### 后续

- 扫描候选底部仍是两等分固定 Row，长“删除勾选项”在窄屏/大字体易被迫挤成多行；按真实局部宽度自适应，并保留独立取消和逐项确认。

## 第 53 轮（2026-12-17）— 主题 D/H：候选清单最终动作按局部宽度重排

### 调研

- 实读 GitHub Primer Dialog.module.css:359-379（MIT，5870e7f）：正文弹性滚动，footer 不收缩且可换行；阅读 mochi ButtonRowLayout.kt:40-69、122-124（Apache-2.0）的宽度预算与压缩行为。复核本地 FlatButton 实际为可换行 Text，而非 mochi 的单行按钮，未把单行省略机制误套到本地实现。
- 沿用 LeiBox 静止不排帧/减少动效合同，不为纯布局重排增加尺寸动画或玻璃采样；只借鉴原则，无上游代码复制。

### 改动

- 候选清单底部从固定两等分 Row 改为以局部 maxWidth 和系统字号控制的 FlowRow，260dp×fontScale 不足时取消与删除各占一行，宽窗口仍两列。
- 唯一取消/关闭回调和唯一 SelectionDeleteButton 保留；页脚仍在 LazyColumn 外，勾选、筛选隐藏、二次确认和过期批次保护均未改动。
- 增加真实接线契约与六组独立宽度预算断言；先验证测试因缺少自适应 footer 失败，再实现并转绿。

### 验证

- 串行全部 12 个 tools/*.py rc=0：135 项 unittest（UI 46）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译或设备布局验收；未改版本、不发包、不 push。

### 后续

- 全选/取消全选遇到任务繁忙时已禁用，但单行勾选仍可改动；核查是否应一致冻结交互，并避免直接读 running 让动画或单项选择重组整页。

## 第 54 轮（2026-12-17）— 主题 D/C/H：繁忙清单与失效回调保持一致

### 调研

- 实读 GitHub Primer Checkbox.tsx:18-28、87-100（MIT，5870e7f）：禁用状态透传到原生 input，不仅换颜色。阅读 mochi MochiCheckbox.kt:71-120（Apache-2.0）：保留选中状态和 Role.Checkbox，禁用时移除操作并标记 disabled。
- 复核本地 toggleable API 与既有单行 Snapshot 派生状态；沿用 LeiBox 装饰动效与真实可操作状态分离，不因禁用增加动画或清空勾选。只参考机制，没有复制源码。

### 改动

- CheckRow 新增 enabled 参数透传到唯一原生 toggleable，扫描/回收站行在任务繁忙时禁用，保持选择状态和复选框语义；只读目录浏览入口及取消/关闭保持可用。
- 单行回调执行前复核当前扫描批次/繁忙状态；回收站复核窗口仍开、任务空闲及下标对应的完整原始 Triple 未变，拒绝窗口关闭后的旧回调和清单替换后的错项写入。
- 扫描删除按钮与既有回收站/全选按钮一致，繁忙时禁用；真正执行前的授权代次、guardIdle 和精确清单快照检查不变。
- 新增接线契约先失败再转绿，覆盖原生禁用、回调守卫、唯一勾选动作和保留取消/确认。

### 验证

- 串行全部 12 个 tools/*.py rc=0：136 项 unittest（UI 47）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译、TalkBack 或时序设备测试，源码检查不代表真机验收。未改版本、不发包、不 push。

### 后续

- 继续核查日志导出和完整日志读取的等待反馈，避免后台已有单飞保护而界面仍显示可重复执行的相同动作。

## 第 55 轮（2026-12-17）— 主题 D/C/H：日志导出有就地等待、结果与重试

### 调研

- 实读 GitHub Primer ButtonBase.tsx:98-135、200-204（MIT，5870e7f）：loading 维持控件身份，抑制重复动作，提供独立加载描述；核对 mochi MochiListRow.kt:108-129 的 enabled/modifier 透传及既有列表用法（Apache-2.0）。
- 保留 LeiBox 非必要不排帧原则：用真实未知进度语义与文字反馈，不增加持续 spinner/新依赖或把未知复制进度伪造成百分比。只参考原则，未复制上游实现。

### 改动

- 增加只读 exportInProgress/exportStatus Compose 状态。设置中保留同一条导出动作，处理中显示“正在导出，请稍候…”并禁用重复点击，附未知进度语义；结束后就地显示成功或可重试失败结果，不再只有短暂 toast。
- 原 AtomicBoolean 单飞、性能快照、独立私有临时文件、路径引用和后台 ROOT 复制保持；临时文件清理后统一在主线程释放显示状态与单飞锁，避免旧完成回调清掉新请求的状态。
- 线程启动失败也释放状态并显示重试；普通复制失败和异常均有持久正文反馈。未把日志导出挂在清理 running 上，不阻止独立只读日志操作。
- 新增生命周期接线契约先失败再通过，覆盖请求准入、开始/成功/异常/收尾/启动失败、保留行身份和未知进度。

### 验证

- UI 专项 48 项通过；串行全部 12 个 tools/*.py rc=0：137 项 unittest、glass ALL PASS、installer --check 通过，图标硬盘沙盒隔离；git diff --check 通过。
- 无 Android/Kotlin 编译、线程时序和 ROOT 导出真机验证；不把源码合同当设备测试。未改版本、不发包、不 push。

### 后续

- 完整日志读取的异常分支仍静默吞错，可能一直停在“正在读取日志”；需保留请求序号/关闭保护并提供明确错误与刷新入口。

## 第 56 轮（2026-12-17）— 主题 D/C/H：完整日志等待可见、失败可刷新

### 调研

- 实读 GitHub Primer SelectPanelMessage.test.tsx:36-79、93-107（MIT，5870e7f）：错误信息与真实 Retry 动作独立，重试回调可验证；结合现有目录未知进度和上一轮 loading 控件身份原则。
- 复核 LeiBox 减少动效立即终态、仅存在等待状态时排帧的策略，复用当前 statusPulse，不引入第三方 spinner 或额外模糊。

### 改动

- 完整日志增加 fullLogLoading 与未知进度等待内容，说明只读、不修改或清空日志；读取完毕销毁等待点，不在已加载正文后继续排帧。
- 修复注解/读取包装异常被静默吞掉而永久显示等待的问题：后台转换失败返回纯文本错误，线程启动失败也就地显示重试说明。
- 固定底部增加“刷新”，只在空闲时可用；关闭随时可用。重复读取同一已开等待窗口直接拒绝；原请求序号与标题双守卫保留，关闭后的回调不重开窗口，旧请求不能覆盖新请求。
- 新增契约先失败再实现；原“后台注解”断言适应 try 表达式但保留真实调用检查。首次全回归发现测试取块误取到 onDismiss lambda，修正测试边界后重新串行跑完全部工具，没有跳过失败项。

### 验证

- 串行全部 12 个 tools/*.py rc=0：138 项 unittest（UI 49）、glass ALL PASS、installer --check 通过，图标硬盘沙盒隔离；git diff --check 通过。
- 无 Android/Kotlin 编译、慢磁盘/异常时序和实际读屏验证，不把请求模型当生产执行。未改版本、不发包、不 push。

### 后续

- 完整日志预览目前仍先读整个文件再截末 200000 字符，且标题/设置宣称“全部”；应分清有限预览与完整导出，防止用户误以为预览覆盖全量。

## 第 57 轮（2026-12-17）— 主题 D/H：有限预览不冒充全部日志

### 调研与审查

- 实读 GitHub Primer SelectPanel.examples.stories.tsx:291-311（MIT，5870e7f）：长字符串截断是显式选择，示例还明确标记未做无障碍审查，不能把示例当验收结论；继续对照上一轮错误/正文独立表达原则。
- 核查本地 fullLogText 确实仅 takeLast(200000)，而 exportLog 使用全部现存本地文件。以真实数据范围决定文案，无新增动效或上游源码复制，LeiBox 动效策略不变。

### 改动

- 设置入口改为“查看日志预览”，副标题明确“最近 20 万字符；全部本地记录可导出”；窗口标题改为“日志预览（本地保存）”。
- 正文在可滚动内容首部显示范围说明及导出入口名称，不新增占用正文高度的固定 header。帧时间记录仍按原开关附加。
- 原 200000 字符预览上限、后台读取、过期请求保护和全部本地文件导出保持；新增契约明确导出不得复用有限预览或 takeLast。

### 验证

- 先验证新增范围声明测试失败；实现后串行全部 12 个 tools/*.py rc=0：139 项 unittest（UI 50）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译或设备文本布局测试。未改版本、不发包、不 push。

### 后续

- 单纯文案不解决先全量读再截断的内存成本；后续应实现有界 UTF-8 尾部读取，覆盖字符边界、超长行及空文件，导出保持全量。

## 第 58 轮（2026-12-17）— 主题 D/F/H：日志预览只读有界 UTF-8 尾部

### 调研

- 实读 coreutils tail.c:2011-2024（GPL-3.0-or-later，a817979，仅阅读）：已知结尾时直接 seek 到有界尾部，不从头遍历。结合第 13 轮最近日志按字节边界处理的已有机制，不复制 C 源码。
- 预览继续遵守 GitHub Primer 已审查的显式范围表达；LeiBox 动效不变，无新增加载或常驻动效。

### 改动

- fullLogText 不再 readText 全量解码：按文件实际结尾 seek，最多读取 800004 字节，为 200000 UTF-16 单元预留足够 UTF-8 预算；读取与已有日志写入/清空使用同一监视器，避免本进程截断与 readFully 竞态。
- 偏移落在 UTF-8 多字节中间时跳过连续字节，解码后仍限 200000 字符单元；若截断产生孤立低代理开头则去掉该单元，避免补充平面字符被切半。超长单行不整行丢弃，空白/缺失文件保持“暂无日志”。
- 整体仍在后台，预览范围、失败反馈和请求代次不变；完整导出仍读取全量本地日志，不复用此窗口。
- 新增源码契约和七组独立 Unicode/UTF-16 模型覆盖 ASCII、大段中文、补充平面字符边界、混合尾部、空文件与小文本，显式核对 800004 字节上限；模型不冒充生产 Kotlin 执行。

### 验证

- 初次回归发现测试提取 try 正文不含随后 catch，修正错误断言的来源范围后，重新串行全部 12 个 tools/*.py 均 rc=0：140 项 unittest（UI 51）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译与真机内存/锁等待测量，不声称实测性能数字。未改版本、不发包、不 push。

### 后续

- 审查清空日志与已显示/正在加载的预览是否同步失效，防止清空后旧读取仍返回已删除的内容；确认日志导出状态也不会误留旧成功提示。

## 第 59 轮（2026-12-17）— 主题 D/C/H：清空成功才更新界面，旧预览不可回写

### 调研与审查

- 实读 GitHub Primer SelectPanelOverlay.tsx:121-149（MIT，5870e7f）：结束旧交互时显式终止其余回调影响，不能让旧手势操作后续界面。结合本项目既有 logGeneration/fullLogSeq，采用失效代次而非照搬 Web AbortController。
- 复核 clearLog 与第 58 轮尾部读取使用同一监视器，后台注解回写在主线程；显示清空结果仍为静态正文，LeiBox 动效原则不变。

### 改动

- 修复 clearLog 忽略写盘失败却提示成功：先清空文件，发生异常就提示失败并返回，保留现有预览/统计内容，不发布虚假清空结果。
- 清空成功后同时递增最近日志代次与完整预览请求序号，终止等待状态；当前若正显示预览，正文立即换成“日志已清空”，旧后台读取不能重新展示清空前数据。
- 不主动开关任何窗口，不改规则说明正文；刷新仍可读取之后新增记录。导出的独立文件仍存在，故不抹掉真实导出结果，也不强行干预进行中的导出锁。
- 补充源码契约先失败再实现；全回归中修正“禁止赋值”的测试误把 == 当 =，随后重新串行全部工具，没有绕过失败项。

### 验证

- 串行全部 12 个 tools/*.py rc=0：141 项 unittest（UI 52）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译、磁盘失败注入与设备时序验收；不宣称已执行生产 Kotlin。未改版本、不发包、不 push。

### 后续

- 核查首页“复制”实际只复制最近行，却缺少范围说明；应区别首页最近记录、有限大预览和全部本地导出，避免三个入口文案混淆。

## 第 60 轮（2026-12-17）— 主题 D/H：最近日志卡片动作与范围一致

### 调研

- 再读 GitHub Primer Dialog.module.css:359-379（MIT，5870e7f），动作区域允许按内容换行而非强制等分；对照既有有限预览/完整导出合同。
- 复查 LeiBox reduced 分支与稳定后停帧，保留日志展开高度弹簧的 snap 分支，不给新动作区增加入场或尺寸动画，无上游源码复制。

### 改动

- 日志卡片计数改为“最近 N 行”，复制动作改为“复制最近”，成功 toast 同样报告实际行数；增加清楚说明最近显示/复制与清空全部本地日志的范围差异。
- 卡片就地增加“日志预览”入口，不必跳到设置；“清空全部”仍走既有确认，不直接调用 clearLog。三个动作采用无权重 FlowRow，按文字自然宽度换行，不硬挤三列。
- 日志阅读和复制不随清理 running 禁用，原注解缓存、路径浏览、展开状态和减少动效分支保留。新增契约先失败再实现，原复制测试只更新真实新标签。

### 验证

- 串行全部 12 个 tools/*.py rc=0：142 项 unittest（UI 53）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 未构建 Android/Kotlin 或实测窄屏/大字日志卡片，不把源码合同当布局验收。未改版本、不发包、不 push。

### 后续

- 任务行仍将完整标题/说明和最多两个动作挤在同一横排，窄屏大字可能只剩极窄正文；应保持唯一动作回调与繁忙禁用，按局部宽度重排而不是缩字。

## 第 61 轮（2026-12-17）— 主题 D/H：任务卡片给正文和操作独立空间

### 调研

- 实读 SD Maid SE DashboardHeroCard.kt:106-109、161-177、211-217（GPL-3.0，48f4871，仅阅读）：正文与操作分区、自然高度，额外 padding 不应侵占长标题的权重份额；不照搬其单行省略或 Material 样式。
- 继续参考 GitHub Primer footer 内容换行及 LeiBox 不为非交互布局重排附加弹簧的既有原则，不复制上游源码。

### 改动

- TaskRow 从 StaticRow 的固定 trailing 区改为静态圆角底板内的自适应 FlowRow：正文与动作共用局部宽度预算，400dp×fontScale 不足时动作移到下一行，正文保留完整可换行标题/说明与任务图标。
- 宽窗口仍并排，动作自身也可自然换行；只有一份选择/分析/清理按钮，原任务分类、上下文语义、繁忙禁用、runTask 的确认与只分析不删除语义全部保持。
- 不新增列表、阴影、模糊或布局动画，不修改全局 StaticRow/复选行；原逐行入场 modifier 仍应用到整体卡片，避免全局扩大改动范围。
- 新增接线契约先失败再实现，覆盖局部宽度/字号预算、正文不省略、唯一回调与六组独立布局策略模型。

### 验证

- 串行全部 12 个 tools/*.py rc=0：143 项 unittest（UI 54）、glass ALL PASS、installer --check 通过，图标硬盘沙盒隔离；git diff --check 通过。
- 无 Android/Kotlin 构建、实际 FlowRow 测量与小屏大字验收，不把模型当截图测试。未改版本、不发包、不 push。

### 后续

- 规则编辑器原文/结构化切换、添加规则等顶栏仍固定横排；需优先保证长说明不挤掉可用动作，且不重置未保存草稿。

## 第 62 轮（2026-12-17）— 主题 D/H：模式切换工具栏自适应且不丢草稿

### 调研

- 实读 mochi ButtonRowLayout.kt:122-124（Apache-2.0）：弹性内边距只能推迟截断，不能替代动作足够的宽度；沿用已核对的 GitHub Primer footer 独立动作与局部宽度/fontScale 原则。
- 保持 LeiBox 减少动效/稳定后停帧合同，不给工具栏重排增加动画；只借鉴宽度预算，无源码复制或新依赖。

### 改动

- 配置工具栏由长说明与短按钮固定 Row 改为局部宽度自适应 FlowRow；320dp×fontScale 不足时说明与切换动作各占一行，正常宽度保留两列。
- 单一按钮明确显示“切换到原文 / 切换到结构化”，触摸最小高度从 36dp 提至 48dp；不靠缩字/省略挤空间。
- 原文转结构化仍 parseConfig，反向仍 serializeConfig，只切换草稿表现；没有隐式保存/重置、没有关闭草稿。正文和固定保存底栏保持独立。
- 新增契约先失败再实现，检查唯一按钮、完整草稿转换路径、无保存副作用和四组宽度边界。

### 验证

- 串行全部 12 个 tools/*.py rc=0：144 项 unittest（UI 55）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 构建及键盘/极低高度实测，新增头部高度仍需设备检查。未改版本、不发包、不 push。

### 后续

- 参数项输入框仍被限定在单行尾部的 30% 宽度，路径/长数值与大字体可读性不足；优先让参数名称、说明与输入区纵向分层，保持 literal 输入和草稿保存语义。

## 第 63 轮（2026-12-17）— 主题 D/H：配置参数输入不再挤在尾栏

### 调研

- 实读 GitHub Primer FormControl.tsx:83-109、126-130（MIT，5870e7f）：标签、说明与真实输入共同组成字段，而不是把输入当窄小的尾部装饰。再次核对 mochi MochiTextField.kt:186-257（Apache-2.0）：modifier 位于外层 Column，BasicTextField 独立 modifier，因此本轮不把父层说明冒充原生编辑标签。
- 沿用静态分层与 LeiBox 非必要不排帧原则，不复制组件实现，不引入新依赖。

### 改动

- 参数项从 StaticRow 的 30% 宽尾栏输入改为独立静态圆角块，名称、非空说明和全宽输入依次排布，文本保留自然高度，不缩字或省略。
- 每项仍在原稳定 rowId/contentType 的 LazyColumn 中，只有一份输入控件；保留 LiteralInputOptions 和 line.value 的原样草稿回写，不加数字键盘、trim、即时写盘或隐藏默认值。
- 原规则/开关项、配置保存底栏与取消语义不变。新增契约先失败再实现，核对输入完整宽度、正文先于输入及无保存副作用。

### 验证

- 串行全部 12 个 tools/*.py rc=0：145 项 unittest（UI 56）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译、键盘弹起/读屏或参数字段实际焦点测试，不宣称原生标签关联已经解决。未改版本、不发包、不 push。

### 后续

- 卡片分层后检查规则行删除按钮旁的完整规则路径是否被挤窄，并明确“删除规则”仅修改草稿；防止误以为立即删除磁盘文件。

## 第 64 轮（2026-12-17）— 主题 D/H：完整规则展示与草稿操作分离

### 调研

- 实读 GitHub Primer ConfirmationDialog.tsx:118-140（MIT，5870e7f）：独立有语义的动作映射到独立回调，不通过外观猜执行范围；结合上一轮 FormControl 明确数据与操作区域的原则。
- 沿用已核对 SD Maid 的正文/动作自然高度分区与 LeiBox 稳定后不排帧；本轮没有复制源码、增加模糊或弹簧。

### 改动

- 规则/路径项改为静态纵向卡片，标题和完整规则各占完整宽度，移除尾栏按钮挤窄路径的结构。显示路径转义控制字符，原 line.value 仍原样用于编辑/保存，不把显示转义写回数据。
- 显式“编辑规则 / 移除规则”动作使用自然宽度 FlowRow，可换行；触摸最小高度均 48dp，每个动作读屏描述含对应完整规则，取消整卡隐式编辑点击。
- 清楚说明“仅修改草稿，保存后生效；不会删除磁盘文件”；移除仍只是 configLines.remove，编辑仍走既有草稿弹窗，保存与取消不变，不新增危险执行路径。
- 新增契约先失败再实现；第 44 轮上下文断言改为新的准确移除语义，保留原回调和不清除原生语义的检查。

### 验证

- 串行全部 12 个 tools/*.py rc=0：146 项 unittest（UI 57）、glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译或实际键盘/读屏验收；源码断言不替代设备测量。未改版本、不发包、不 push。

### 后续

- 导出读取失败仍被包装成文本文件再报成功，界面可能误报“已导出”；应让真实读取失败进入失败/重试状态，不能覆盖已有成功导出。

## 第 65 轮（2026-12-17）— 主题 C/D/H：读取失败不再生成假成功导出

### 调研

- 实读 SD Maid SE AppExporter.kt:87-122（GPL-3.0，48f4871，仅阅读）：导出前先验证源数据并读取必要元数据，错误应在创建目标文件前报告，不能留下伪成功空文件。
- 对照本项目第 55 轮导出就地状态和 GitHub Primer loading/结果分离原则，不增加新动画，LeiBox 策略不变。

### 改动

- 删除 logSnapshot 的内部吞错字符串回退，读取真实文件失败时直接进入已有导出失败/重试回调，不再把“日志读取失败”当文件正文写出去并显示成功。
- 文件读取与性能记录快照均在私有临时文件和 ROOT 复制前完成；本轮读取失败不会触碰 Download 中已有导出。不存在日志仍合法导出空日志/可用性能记录，语义未变。
- 原单飞状态、独立临时文件、主线程结果发布和 finally 清理保持；新增源码契约先失败再实现，锁定准备顺序及失败不得调用 ROOT 或发布成功。

### 验证

- 串行全部 12 个 tools/*.py rc=0：147 项 unittest（UI 58）、glass ALL PASS、installer --check 通过，图标硬盘沙盒隔离；git diff --check 通过。
- 无 Android/Kotlin 构建或文件读取失败注入，本轮契约仅覆盖源码顺序；复制阶段写入失败的目标原子性另待验证。未改版本、不发包、不 push。

### 后续

- 优先补强生产 Kotlin 可执行验证，避免继续只堆静态源码断言；核查现有构建环境及依赖可用性，不把 Python 模型冒充设备测试。

## 第 66 轮（2026-12-18）— 主题 H/F：日志预览执行真实生产读取器

### 接续与调研

- 实际 HEAD 为第 65 轮 addb9da，工作区干净；旧工单所述第 17 轮已在历史完成，不重复应用旧补丁。
- 核查硬盘已有 JDK 17 可执行；无 PATH Kotlin/Java 编译器、无 SDKMAN 与 Gradle 依赖缓存，已有 Gradle zip 无有效中央目录。没有下载/新增工具链来冒充已完成 Android 验证。
- 实读硬盘 SD Maid SE BackupEnvelopeTest.kt:27-44（GPL-3.0，48f4871，仅阅读）：测试调用真实生产类型的往返操作，而不是重写一份同名模型。将现有 JVM harness 扩到日志预览真实读取器，无新增测试依赖。
- 重读 LeiBox elastic-panel-resize.html:59-103 的稳定后停帧/减少动效终态；本轮只改读取边界，不改变动效或加入等待动画。

### 改动

- 将纯 JVM 的有界 UTF-8 尾读移到独立 LogTail.java，Kotlin 预览直接调用；仍持有原写入/清空监视器，保持 800004 字节预算、200000 UTF-16 单元上限和补充字符边界修正。
- 空白占位继续由 Kotlin ifBlank 处理，读取器保留真实空白；缺失日志 UI 仍为暂无日志，实际打开失败继续进入原错误反馈，完整导出不受限。
- 原 Python Unicode 模型替换为 javac 编译真实生产类并执行八组 Unicode/长行/空白用例；增加真实缺失/目录读取失败与 3GiB 稀疏日志在 32MiB JVM 堆内成功读取尾部测试。不是复制算法做自证。
- 新测试先因缺少生产类失败，再实现转绿；全回归发现一处旧 takeLast 源码断言，改为检查真实接线，随后重新全跑。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：150 项 unittest（核心 30、UI 58），glass ALL PASS、installer --check 通过；图标和全部临时测试放硬盘沙盒，git diff --check 通过。
- 生产 LogTail.java 已实际编译/执行；MainActivity/Compose 仍未 Android/Kotlin 编译，无设备 UI/帧时间实测。未改版本、不发包、不 push。

### 后续

- 返回 UI：通用表单页脚和日志预览页脚仍固定两列，小屏/大字时应改为内容自然重排；保留单份回调、固定底栏与未保存草稿。

## 第 67 轮（2026-12-18）— 主题 D/H：通用表单与日志页脚响应局部宽度

### 调研

- 实读 GitHub Primer Dialog.module.css:359-379（MIT，5870e7f）：正文滚动、footer 不收缩且允许换行；ConfirmationDialog.tsx:118-140 将取消/确认绑定独立事件，不因布局调整重造回调。
- 对照现有 FlowRow 权重用法，保持 LeiBox elastic-panel-resize 稳定后停帧与 reduced 立即终态，本轮纯布局不加尺寸动画/玻璃采样。没有复制上游实现。

### 改动

- FormDialog 动作插槽改为 FlowRowScope，按钮仍由原规则编辑/命令调用方唯一提供；局部内容宽度小于 260dp×fontScale 时上下排列，否则两列。正文仍唯一滚动，固定页脚不随内容滚走。
- 日志预览刷新/关闭使用相同局部宽度预算；读取时只禁用刷新，关闭始终可用，未改请求序号与清空失效语义。
- 不重建草稿、不修改配置/命令执行逻辑、不缩字/省略按钮文字。新契约先失败再实现；首次回归发现测试误将无尾随 lambda 的 FlowRow 当花括号块提取，改用真实父块范围后全跑。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：151 项 unittest（UI 59），glass ALL PASS、installer --check 通过；图标在硬盘沙盒，git diff --check 通过。
- 未 Android/Kotlin 编译或真机窄屏/大字/键盘布局验收；源码接线不替代实际 FlowRow 测量。未改版本、不发包、不 push。

### 后续

- 日志卡片标题、最近行数与展开动作仍挤在固定 Row；应给标题完整宽度，保持单个展开控件与原减少动效高度弹簧。

## 第 68 轮（2026-12-18）— 主题 D/H：日志标题层级与真实展开状态

### 调研

- 实读硬盘 SD Maid SE DashboardHeroCard.kt:106-109、161-177（GPL-3.0，48f4871，仅阅读）：正文自然高度、不要让操作与内边距吞掉长标题宽度。
- 实读 GitHub Primer SelectPanelParts.tsx:64-82（MIT，5870e7f）：展开状态直接来自真实 open，不能从装饰动画或文字推断。对应到本地 stateDescription，不照搬 Web aria 属性。
- 对照 LeiBox elastic-panel-resize.html:153-166 的键盘状态更新与尺寸变化保留原状态；保留既有减少动效 snap 与高度弹簧，不复制源码。

### 改动

- 日志卡片顶栏按实际局部宽度与 fontScale 分区：窄于 360dp×fontScale 时标题独占首行，计数和展开动作在第二行；宽窗口保留并排。
- 标题保留 heading 和完整换行；唯一展开按钮增加对应卡片上下文与已展开/已收起 stateDescription，原 Button 语义与点击仍保留，不新增整卡点击。
- 保持唯一日志正文、注解缓存、110/340dp 高度与 reduceMotion snap/弹簧路径；更新既有底部动作测试定位，避免新增顶栏 FlowRow 后误取到标题。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：152 项 unittest（UI 60），glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译、实际文本测量与 TalkBack 验收；不将宽度预算模型当真机布局证据。未改版本、不发包、不 push。

### 后续

- 设置页“重新检测 ROOT”仍始终可点且仅提示刷新顶部状态，与顶栏的等待禁用合同不一致；应就地提供等待/结果，并避免重复执行。

## 第 69 轮（2026-12-18）— 主题 D/H：ROOT 检测入口就地等待与结果

### 调研

- 实读 GitHub Primer ButtonBase.tsx:98-135（MIT，5870e7f）：loading 保持控件身份与名称，等待时抑制操作；核对 mochi MochiListRow.kt:108-129 的 enabled/modifier 真实透传（Apache-2.0，018fe69）。
- 沿用 LeiBox 非必要不排帧原则，不加持续 spinner，不虚构检测百分比；只参考交互状态，没有复制源码。

### 改动

- 设置中同一条 ROOT 重检入口显示真实 rootOk 三态：授权、失败可重试、正在检测；等待时原生禁用，结束自动恢复，结果无需返回顶部才可见。
- 设置入口与顶栏均只在 rootOk 为 null 时提供未知进度语义，已完成后自然移除；保留原文案、图标、按钮身份和后台 AtomicBoolean 单飞。
- 不把权限检测绑到清理 running、不改变 ROOT 授权/执行流程、不创建额外状态机或动画。新增源码接线契约先失败再实现。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：153 项 unittest（UI 61），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 未 Android/Kotlin 编译与 TalkBack/ROOT 授权弹窗真机验证；静态语义检查不是读屏验收。未改版本、不发包、不 push。

### 后续

- 目录浏览底部上一级/刷新/关闭仍三等分固定横排，尤其大字时拥挤；保留访问栈/旧回调保护，将关闭从导航动作中分离。

## 第 70 轮（2026-12-18）— 主题 D/H：目录导航与关闭独立排布

### 调研

- 重读硬盘 GitHub Primer Dialog.module.css:359-379（MIT，5870e7f）：滚动正文和不收缩 footer 分离，操作按实际可用宽度换行；结合第 67 轮已经落地的本地 FlowRow 权重合同。
- 沿用 LeiBox 尺寸变化保留真实交互状态、稳定不排帧原则；本轮只改变布局，未引入 Web 样式、上游代码或新动画。

### 改动

- 目录上一级/刷新组成两动作 FlowRow，局部宽度不足 260dp×fontScale 时各占一行；关闭独立全宽，不再同三项争用窄列。
- 动作仍位于唯一 LazyColumn 外，加载时刷新禁用、关闭可用；原上级路径判断、访问栈回退、刷新代次和旧 visit 回调检查原样保留。
- 不重置目录/滚动位置/大小缓存，不把导航变为文件修改动作；新增契约先失败再实现，现有关闭布局断言调整到实际全宽控件。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：154 项 unittest（UI 62），glass ALL PASS、installer --check 通过；图标硬盘隔离，git diff --check 通过。
- 无 Android/Kotlin 编译与窄屏大字/低高度设备验收；更高 footer 的正文剩余高度需真机检查。未改版本、不发包、不 push。

### 后续

- 返回导出正确性：当前 cp 直接覆盖既有 Download/adgod.log，复制/权限设置失败可能破坏上次成功导出；应保留完整文件或显式失败，增加真实 shell 故障注入。

## 第 71 轮（2026-12-18）— 主题 C/D/H：日志导出验证后再发布

### 调研

- 实读 SD Maid SE DebugLogZipper.kt:25-45（GPL-3.0，48f4871，仅阅读）：先构造临时完整产物，再同目录 move 替换，finally 清理，不能让失败中间产物冒充上次成功结果。本地不用其固定临时名和非原子回退。
- 实读 toybox cp.c:19、379-382（BSD-2-Clause，887dc65）：mv -T 将目的当文件并拒绝目录；避免目标名已是目录时 mv 悄悄把临时文件搬进去却返回成功。
- 保持既有 GitHub Primer 结果/重试分离和 LeiBox 静态反馈原则，不增加 UI spinner 或依赖，没有复制上游代码。

### 改动

- 外部日志先在 Download 同目录 mktemp 独立文件，复制、逐字节 cmp 和权限设置均成功才 mv -fT 发布；任何准备失败保留旧 adgod.log，返回已有失败/重试 UI。
- EXIT 与可捕捉终止清理临时文件；保留原私有源快照、单飞锁、主线程状态、30 秒超时与全量导出范围。没有删除旧目标再复制的回退。
- 新测试直接提取真实 Kotlin shell 模板，只替换路径插值后执行；覆盖完整二进制/中文内容、包含空格/引号/美元/分号的路径，注入部分复制失败、静默损坏、chmod/mv/mkdir/mktemp 失败和目标目录。均核查退出码、旧内容与无暂存残留。

### 验证

- 新测试先因缺少模板失败，再实现转绿；串行全部 12 个 tools/*.py 均 rc=0：155 项 unittest（核心 31、UI 62），glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 执行的是主机 sh/命令下真实生产模板，并非 Android Kotlin 或设备 toybox 执行；无 fsync/断电持久性承诺，SIGKILL 无法保证 trap 清理，实际外部存储行为待设备验收。未改版本、不发包、不 push。

### 后续

- UI 候选扫描窗口在 rows 为空时只以“正在扫描”表示状态，需复核无结果与扫描中是否已由底层明确区分，避免完成的空结果仍显示持续等待。

## 第 72 轮（2026-12-18）— 主题 D/H：删除入口显式危险色而非全金色

### 调研与审查

- 复核 finishScan：有效空结果/失败会关闭当前批次窗口并记录日志、toast，不会保留空 rows 的持续等待；没有按未经证实的假设改动扫描状态机。
- 实读 GitHub Primer ButtonBase.module.css:454-493（MIT，5870e7f）：危险按钮的交互/禁用使用独立语义色；核对 mochi MochiList.kt:171-185（Apache-2.0，018fe69）把 destructive 映射到主题 error。
- 保留 LeiBox 按压回弹与减少动效原则，只有现存 draw 阶段颜色变化，不增加持续动画或第三方代码。

### 改动

- FlatButton 增加显式 destructive 参数，默认原金色；真实扫描删除、回收站永久删除与日志清空入口使用主题 error 文字/底色，恢复仍金色，避免所有操作看起来同等安全。
- 危险按钮保留完整删除/清空文字，不只靠颜色传达含义；禁用透明度、最小触摸区域、Button 语义与原按压动画保留。
- 所有入口仍调用既有确认路径，无直接 ROOT/删除、无按标签猜危险性；未把仅移除配置草稿的规则按钮染成磁盘删除。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：156 项 unittest（UI 63），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 无 Android/Kotlin 编译或设备主题/对比度与色觉验收；主题 error 复用不等同于已测全部对比度。未改版本、不发包、不 push。

### 后续

- 确认页目前所有确认动作仍同样主色；需要显式危险角色从请求传递到最终确认，而不是通过标题包含“删除”来猜。

## 第 73 轮（2026-12-18）— 主题 D/H：最终确认继承显式危险角色

### 调研

- 实读 GitHub Primer ConfirmationDialog.tsx:118-140（MIT，5870e7f）：危险类型由 confirmButtonType 传递，取消/确认回调独立，不从标题猜测；本轮不声称实现其键盘默认取消焦点策略。
- 实读 mochi MochiDialog.kt:750-765（Apache-2.0，018fe69）：Destructive 映射对话框语义色且不走主色填充。沿用上一轮 FlatButton 显式危险色和 LeiBox 稳定不排帧原则，无上游代码复制。

### 改动

- confirm 请求增加默认 false 的 destructive，发布标题前同时设置只读 confirmDestructive；普通确认和第一阶段“继续检查”每次重置，不继承前次危险状态。
- 扫描删除、永久删除/清空、覆盖配置、清空日志和最终清理请求显式传 true，恢复勾选传 !restore；列清单确认与 MochiConfirmationDialog 同时使用角色，取消保持原样。
- 仅改变表现，不参与权限判定；acceptConfirm 仍先消费当前授权代次、再 guardIdle/执行原闭包，布局与独立回调不变。新增接线契约先失败再实现。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：157 项 unittest（UI 64），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 未 Android/Kotlin 编译或真实对话框焦点/读屏验收；危险角色本身不提供额外授权保证。未改版本、不发包、不 push。

### 后续

- 通用 FlatButton 的按压会缩整个触摸区域且禁用状态未取消未完成的按压视觉；审查状态切换时的交互反馈，不要让繁忙切换留下按住外观。

## 第 74 轮（2026-12-18）— 主题 D/H：按压只缩视觉，点击区与焦点稳定

### 调研

- 实读 GitHub Primer ButtonBase.module.css:36-38（MIT，5870e7f）：键盘 focus-visible 提供独立轮廓，不能只保留鼠标按压样式。
- 实读 Compose samples Jetcaster Seekbar.kt:48-79（Apache-2.0，本地 cs15）：从交互源收集 focused 并在 draw 阶段绘制提示；本地 clickable 已有原生焦点，不重复添加 focusable 或按键监听。
- 继续使用 LeiBox 对应的现有 90ms/欠阻尼按压手法，只移动视觉边界，不修改其弹簧参数或引入常驻帧循环。

### 改动

- FlatButton 外层保留最小 48dp、原生 Button 点击与稳定布局；按压缩放移到内部唯一视觉 Box，文字与底色仍一起回弹，触摸边缘不会跟着收缩。
- 显式 propagateMinConstraints 让已有权重/全宽按钮的内部底板继续铺满，未加 fillMaxWidth 导致自然宽度按钮错误占满行；内外 padding 总量保持。
- 同一交互源提供静态 2dp 焦点描边，无额外焦点节点；禁用立即回到未按住视觉，保留禁用文案颜色和点击抑制，底色和缩放只在 draw/layer 阶段读动画。

### 验证

- 新稳定命中范围契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：158 项 unittest（UI 65），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 未 Android/Kotlin 编译及真机边缘触摸/键盘导航/实际焦点验收；布局合同不代表已测命中区域。未改版本、不发包、不 push。

### 后续

- 用户可点日志路径仅实现 pointerInput，读屏/键盘无法发现和激活路径。应保留文本单节点显示/性能，同时给非触摸方式明确的只读浏览入口。

## 第 75 轮（2026-12-18）— 主题 D/H：日志路径提供可聚焦只读入口

### 调研

- 实读 GitHub Primer SelectPanelMessage.tsx:24-31（MIT，5870e7f）：正文之外的动作必须键盘可达，不能仅有触摸/装饰响应；结合已有原生 clickable 的 StaticRow，避免另造键盘事件与焦点节点。
- 复核本地 LogText 的单 BasicText 与 glyph 命中合同，保留原路径注解缓存；不把每条日志都换成永久可点击子布局。延续 LeiBox 按需交互而非常驻动效，无上游实现复制。

### 改动

- 最近日志与大预览均增加明确“浏览路径”按钮；大预览读取时禁用，不参与清理 running，普通键盘/读屏可通过原生按钮进入。
- 只在点击时提取当前展示 AnnotatedString 的 path 注解并去重，不重新正则/读取全日志、不访问磁盘；按打开时预览快照展示路径范围。
- 独立 LazyColumn 使用原始路径作唯一 key 与浏览参数，displayCandidatePath 只负责显示控制字符；无路径有静态空态，固定关闭可用。浏览仍经过原 ROOT/绝对路径守卫，目录对话框在路径清单上层。
- 切页与成功清空日志关闭路径清单；原触摸命中、日志单文本布局、确认与文件操作路径不变。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：159 项 unittest（UI 66），glass ALL PASS、installer --check 通过；图标硬盘隔离，git diff --check 通过。
- 无 Android/Kotlin 编译与实际 TalkBack/键盘/多层 Dialog 焦点验收；可达性为原生接线依据，不声称设备已验收。未改版本、不发包、不 push。

### 后续

- 大日志预览的错误反馈来自 fullLogText 文本，刷新与空态已存在；继续核查空内容和真实错误是否被复制/路径浏览误当有效结果，以及路径快照关闭后的旧行回调。

## 第 76 轮（2026-12-18）— 主题 D/H：日志路径字面量筛选与过期回调保护

### 调研

- 实读 GitHub Primer SelectPanel.tsx:420-460（MIT，5870e7f）：筛选值由用户事件更新，清除是显式操作；不把同步本地筛选伪装成远程加载或增加 spinner。
- 对照既有候选筛选在用户改变查询时 requestScrollToItem 的做法与 LeiBox 保留稳定状态/按需排帧原则，列表项不因浏览/大小回写主动跳顶。只参考机制，无上游复制。

### 改动

- 日志路径清单增加字面量路径筛选、显示/总量和清除操作，查询不 trim、不改写真实路径，按依赖缓存筛选；无匹配与无路径显示不同空态。
- 筛选控件与说明放在唯一 LazyColumn 的稳定 controls item 中，避免大字/低高度时固定头部抢走正文；唯一关闭仍在列表外，筛选改变才重置滚动。
- 路径行与关闭回调执行时检查当前原始清单引用，清空/切页/关闭后旧回调不能重新打开目录或关闭后来的清单。
- 新契约先失败再实现；首次全回归发现旧测试写死五个文本框，更新到六个并继续验证每个字段的 LiteralInputOptions，不跳过原输入检查。

### 验证

- 修正后重新串行全部 12 个 tools/*.py 均 rc=0：160 项 unittest（UI 67），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 无 Android/Kotlin 编译或输入法/大字/多层对话框设备测试，旧回调为源码守卫证据。未改版本、不发包、不 push。

### 后续

- 日志路径入口已经支持非触摸浏览，但目录项目本身仍只有类型和人类可读大小，需确认读屏是否可区分完整路径/文件夹进入动作，避免重复文件名失去所在目录上下文。

## 第 77 轮（2026-12-18）— 主题 D/C/H：回收站读取就地反馈与启动恢复

### 调研

- 实读 GitHub Primer SelectPanelMessage.test.tsx:36-79（MIT，5870e7f）：失败正文与可重试动作持久共存，动作身份与回调可以验证；结合已核对 mochi enabled/modifier 透传和现有 ROOT/导出等待合同。
- 复核 openTrash 的运行状态：原后台异常能释放，但 Thread.start 的 RuntimeException 直接漏出并留下 running=true；本轮补实际缺口，不增加全局状态架构。
- 延续 LeiBox 非必要不排帧，文字与未知进度语义即可表达读取，不用假百分比/持续 spinner。

### 改动

- 回收站设置入口保留同一行，读取中显示等待并禁用，失败显示点此重试；后台真正释放状态后才能重试。成功仍严格协议完整性验证后才换清单并打开窗口，空回收站仍正常显示空态。
- 新增只读 trashLoading/trashLoadError；成功、协议失败、读取异常与线程启动失败都释放等待与 running，避免启动失败导致后续清理永远繁忙。
- 准入先检查 running 再请求 ROOT，不因已知繁忙重复触发权限检测；没有改变 ROOT 执行、勾选或恢复/删除授权路径。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：161 项 unittest（UI 68），glass ALL PASS、installer --check 通过；图标硬盘隔离，git diff --check 通过。
- 无 Android/Kotlin 编译、线程启动失败注入与真实读取时序验收；本轮生命周期仅源码接线验证。未改版本、不发包、不 push。

### 后续

- 继续核查回收站读取返回后自动打开窗口是否可跨用户切页；慢读取不应在用户离开设置后突然覆盖当前页面。

## 第 78 轮（2026-12-18）— 主题 D/C/H：回收站慢读取不跨离页弹出

### 调研

- 实读 GitHub Primer SelectPanelOverlay.tsx:121-149（MIT，5870e7f）：交互结束后旧手势不得激活后面的页面；采用本地代次失效，不照搬浏览器 AbortController。
- 对照现有 fullLogSeq 与扫描批次身份检查，后台真正结束之前仍持有繁忙状态，不能把“不再弹出窗口”误实现为中止任务或提前允许下一次清理。LeiBox 静态结果反馈原则不变。

### 改动

- 每次回收站请求捕获 trashOpenRevision，真实切页与 Activity close 使旧请求失效；切同一页不误伤正在读取的结果。
- 返回主线程先释放 running/trashLoading，再检查代次；已失效结果不更换清单、不打开窗口、不弹旧错误 toast，正常当前请求仍按原协议显示和重试。
- 不在切页时释放执行锁，不取消 ROOT 进程或伪称读取取消；用户返回设置后能在旧任务结束后重新请求。独立失败状态、选择和授权不变。

### 验证

- 新回调顺序契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：162 项 unittest（UI 69），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 无 Android/Kotlin 编译或实际切页/进程回调时序测试；代次检查为源码合同，不是设备竞态覆盖。未改版本、不发包、不 push。

### 后续

- 目录列表本身的非触摸上下文仍待补强：完整当前目录已显示，但每行的文件夹进入动作与同名项目所在路径应有清晰可访问名称。

## 第 79 轮（2026-12-18）— 主题 D/H：只读目录行保留路径上下文与动作名称

### 调研

- 重读 GitHub Primer SelectPanelMessage.tsx:24-31（MIT，5870e7f）：动作应有可访问名称并支持键盘，而非仅依靠正文推断；复核本地 StaticRow 已有原生 clickable/Role.Button，无需另加焦点节点。
- 沿用 LeiBox 静态状态不排帧原则，语义补全不改变列表布局或引入动画，无上游实现复制。

### 改动

- StaticRow 增加默认空的 onClickLabel，透传唯一原生 clickable；只有真实可点目录提供“进入文件夹”，普通文件不伪装成可操作按钮。
- 目录行语义包含完整当前路径、类型与当前大小，原简洁可见名称/说明不变，避免相同文件名脱离目录上下文；控制字符只在语义/显示层转义。
- 日志路径清单提供“只读浏览路径或所在目录”动作名称，原始路径参数、访问栈、ROOT 守卫与过期清单回调检查保持。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：163 项 unittest（UI 70），glass ALL PASS、installer --check 通过；图标硬盘沙盒隔离，git diff --check 通过。
- 无 Android/Kotlin 编译或 TalkBack 实际朗读验收，完整路径语义可能偏长，需设备复核重复朗读与焦点体验。未改版本、不发包、不 push。

### 后续

- 优先实际 Android 编译和设备 UI 冒烟；现有主机测试不能证明 Compose 测量、焦点、多层对话框与主题对比度正确，不应继续以增加源码断言替代这部分验证。

## 第 80 轮（2026-12-18）— 主题 D/H：可操作列表行独立键盘焦点轮廓

### 接续核对与调研

- 接单时工作区干净，HEAD 为第 79 轮 cac36a2，并无第 17 轮未提交改动；检查硬盘 freepi-round17-partial.patch，勾选底板、玻璃进度和错峰入场均已在后续代码中落地，不重复应用历史补丁。
- 实读硬盘 GitHub Primer ButtonBase.module.css:36-38（MIT，5870e7f）：键盘焦点必须有独立可见轮廓；Compose samples Jetcaster TV Seekbar.kt:50-79（Apache-2.0）：从同一交互源观察焦点，在绘制阶段显示。只借鉴机制，不复制上游代码。
- 重读 LeiBox elastic-panel-resize.html:127-130、153-159：焦点和键盘反馈不应依赖鼠标悬停；本轮不新增动画或常驻帧。

### 改动

- StaticRow 的真实 clickable 或调用方传入的 toggleable 共用交互源，增加静态青色 2dp 内描边，目录、规则说明、日志路径与候选勾选行在键盘导航时有独立于选中金边的反馈。
- 普通只读文本行不收集焦点、不创建新 focusable 或按键拦截；保留原生 Button/Checkbox 语义、单一点击、减少动效和既有按压参数，不改业务与文件操作。
- 本轮契约先失败再实现。它只验证源码接线，不替代键盘/读屏设备验收。

### 验证与编译障碍

- 串行全部 12 个 tools/*.py 均 rc=0：164 项 unittest（UI 71），glass ALL PASS、安装器检查通过；图标输出硬盘独立沙盒，git diff --check 通过。
- 实际尝试 :app:compileDebugKotlin：系统 JDK 信任库为空；指定现有 JDK 证书库后 wrapper 下载超时。发现旧 Gradle zip 不完整，另行下载完整 9.5.0 到硬盘 tmp-tests 并 unzip -tq 通过，未改仓库 wrapper/依赖/版本。
- 直接运行完整 Gradle 后 daemon 多次停在握手；一次关闭本机 instrumentation agent 推进至生成 Gradle API jar，随后调用超时退出。未进入 Kotlin 编译，不能声称 Android 编译通过；未真机/UI 冒烟、不发包、不 push。

### 后续

- 规则说明行已有可点展开动作但缺少展开/收起状态与动作名称，应直接来自 ruleDocOpen，不从箭头动画推断。继续排查工具链握手，避免无限重复相同编译命令。

## 第 81 轮（2026-12-18）— 主题 D/H：规则说明展开状态与原生动作一致

### 调研

- 实读 GitHub Primer SelectPanelParts.tsx:64-82（MIT，5870e7f）：aria-expanded 来自真实 open，不能靠装饰箭头猜状态；借鉴为本地 stateDescription，不移植浏览器属性。
- 对照 LeiBox elastic-panel-resize.html:153-159 的键盘更新真实目标值，保持本地原生 clickable 与第 80 轮焦点轮廓；未增加动画、上游代码或依赖。

### 改动

- 七份规则说明标题行显示真实已展开/已收起状态，原生点击动作随状态标为展开/收起规则说明；可见标题、说明与箭头原样保留。
- 回调执行时读取当前 ruleDocOpen 再切换，避免快速重复触发沿用旧 expanded 值；仍是唯一原生按钮、唯一打开项，正文保留独立 lazy item 与稳定 key，不触发配置保存/磁盘操作。

### 验证

- 新契约先失败再实现；串行全部 12 个 tools/*.py 均 rc=0：165 项 unittest（UI 72），glass ALL PASS、安装器检查通过，图标在硬盘沙盒；git diff --check 通过。
- 工具链排查推进：完整 Gradle、现有 JDK17、显式客户端 IPv4 成功握手，完成 Kotlin DSL settings 与根项目配置；离线与有限网络超时的在线构建均明确失败于 AGP 9.3.3 插件解析，尚未进入 Kotlin 编译。curl 检查 Android Maven 对应 AGP POM 返回 200，故不把解析失败误判成版本不存在，不降级依赖。
- 没有 Android 编译通过或真机焦点/读屏验收，不改版本、不发包、不 push。

### 后续

- 首页累计处理仍用固定 Row 放超大数字与单位；Long 极值/大字/窄宽可能截断，应该保留完整累计值并按内容换行，而非缩字或显示省略号。

## 第 82 轮（2026-12-18）— 主题 D/H：首页累计值与单位共享自然换行

### 调研

- 实读 SD Maid SE DashboardHeroCard.kt:106-109、173-203（GPL-3.0，48f4871，仅阅读）：数字和小号单位可合为一个带 Span 的句子，卡片自然高度；不采用其 maxLines=1 与省略，因为本地累计值应完整保留。
- 核对 mochi Text.kt:40-68：公开 Text 仅接受 String，不能把 AnnotatedString 直接传入；本地改用已存在的 Compose BasicText，显式主题前景色，单位 Span 取原 body 样式。
- 对照 GitHub Primer Dialog.module.css:359-372 的自然正文高度原则，以及 LeiBox 稳定后停帧原则；不照搬样式、上游代码或另加动效。

### 改动

- 首页累计值与“项”不再是固定 Row 的两个独立 Text，改成唯一 BasicText、数字大号/单位小号 Span；在窄宽与大字时允许整个文本自然换行，不抢占单位剩余宽度。
- 保留 rollingCount、完整数字、原 unit 颜色与真实 totalItems 的单一读屏语义，不缩字、不截断、不改统计存储/一键清理确认逻辑。
- 更新原动画数字合同到真实 append 接线，本轮契约先失败再实现，额外核对依赖签名，避免静态测试通过却误调用不存在的 mochi 重载。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：166 项 unittest（UI 73），glass ALL PASS、安装器检查通过；图标硬盘隔离，git diff --check 通过。
- Android 构建继续定位到真实错误：使用当前代理配置、有限网络超时并过滤调试输出，AGP plugin marker 的 HTTPS GET 报 SocketTimeoutException: Read timed out；不是 Kotlin 源码编译错误，也没有依据降级版本或关闭证书校验。
- 未进入 Android Kotlin 编译，未做真实 Long 极值文本测量/窄屏大字设备验收；源码合同不等同布局验收。不改版本、不发包、不 push。

### 后续

- Settings 性能记录的开关行需复核键盘操作：不要让整行点击与独立 Switch 形成重复焦点或双重动作。

## 第 83 轮（2026-12-18）— 主题 D/H：开关行的名称与状态各说一次

### 调研

- 实读 GitHub Primer `Checkbox.tsx:55-118`（MIT）：可访问状态始终从真实 `checked`/`indeterminate` 推导并同步写回 `aria-checked`，名称来自 label 关联，不额外复制一份字符串。
- 用 python 正则抽取 LeiBox `liquid-glass-switch.html:379` 的开关实现：`role:"switch"` + `focus:"tab-stop"` + `aria-checked:String(a.checked)`，`aria-labelledby` 指向真实可见 label，`omega:16 / zeta:.6` 弹簧；`shift-slot` 细节不移植。核心机制是「名字来自可见文字、状态来自真实布尔、只有一个 tab 停靠点」，只借鉴机制，不复制上游代码。
- 并行子代理（max 推理）：test-design（omniai，exit=0）产出轮次断言设计，采用其「按 title 唯一定位目标行 → 取真实 MochiSwitch → 比对 stateDescription 条件与 checked 同源、行级操作数=0、额外焦点=0」的检查骨架，并据此收窄旧 Round 44 对 contentDescription 的逐字断言；primer-switch / ui-review / leibox-switch / mochi-row 三个切片超时或 503，未形成最终报告，参数与结论由主代理复核代码得出。

### 改动

- 设置页「帧时间记录与导出」与配置编辑器 switch 行的开关，不再用 contentDescription 重复一遍行标题，改为从真实布尔给出「已开启/已关闭」stateDescription；MochiListRow 本就合并子节点，名字仍由可见标题提供，一次朗读即可得知名称与状态。
- 配置编辑器 switch 行显式 `semantics(mergeDescendants = true) {}`，让「标题 + 说明 + 开关」成为一个可访问节点；只有一个开关、一个 onCheckedChange，行本身没有 onClick/clickable/toggleable，也没有新增 focusable。
- 视觉文字、副标题、单一原生控件与批次草稿写入路径（`line.value = if (it) "1" else "0"`）原样保留；不动持久化、导出与统计。

### 验证

- 新契约先在旧 HEAD 上复现失败（`contentDescription =` 仍存在），实现后通过；旧 Round 44 的逐字断言按新语义收窄，未删除其余检查。
- 串行全部 12 个 tools/*.py 均 rc=0：167 项 unittest（UI 74），glass ALL PASS、installer --check 通过；图标硬盘沙盒，git diff --check 通过。
- 无 Android/Kotlin 编译与真机 TalkBack 朗读验收：本轮是源码合同，不能证明合并后的朗读顺序与焦点顺序在设备上确实如此。未改版本、不发包、不 push。

### 后续

- 开关行已无重复名称，但「性能记录」被切换后没有任何就地确认或错误路径提示；应复核关闭记录时是否丢弃已采集数据、以及大字体下副标题两行截断是否会让用户看不到实际状态变化。

## 第 84 轮（2026-12-18）— 主题 D/H：弹窗高度跟随真实窗口而非固定 640dp

### 调研

- 实读 GitHub Primer `Dialog.module.css:139`（MIT，5870e7f）：`max-height: calc(100dvh - 64px)`，正文 `height: auto`；同文件 243 的 `@media (max-height: 280px)` 把上下边距压到 12px，251 的窄屏底贴变体仍保留 64px。核心机制是「上限由视口算、内容按自然高度、边距随窗口档位收放」，不照搬 px 数值。
- 复核 mochi 0.3.0 的 `MochiConfirmationDialog` 仍由库自己测量，本地只有 `FormDialog` / `StaticListDialog` 两个自绘壳需要接管上限。
- 沿用 LeiBox 稳定后停帧原则：本次只改尺寸上限与 `weight` 填充语义，不新增动画、不引入额外帧。

### 改动

- 新增 `dialogMaxHeight()`：从 `LocalConfiguration.current.screenHeightDp` 取真实窗口，`< 280dp` 走 12dp 边距、否则 64dp，上限 640dp；下限只兜底到 1dp，不再固定 120dp——自由窗口/分屏能压到 120dp 以下，固定下限会把卡片重新顶出窗口。
- `FormDialog` 与 `StaticListDialog` 都改用该上限；`StaticListDialog` 由 `height(640.dp)` 改为 `heightIn(max = ...)`，短清单不再撑出 640dp 空白。
- 对话框内 12 处滚动正文由 `weight(1f)` 改为 `weight(1f, fill = false)`：正文按内容测高，剩余空间交给底部动作条，矮窗口里标题与按钮不被裁掉。
- 未改任何清理、ROOT、文件操作与持久化路径。

### 验证

- 串行全部 12 个 tools/*.py 均 rc=0：168 项 unittest（UI 75），glass ALL PASS、installer --check 通过；图标在硬盘沙盒，`git diff --check` 通过。
- 新契约先失败再实现：断言 96/120/132dp 极小窗口下上限分别为 84/108/120dp，并断言全文件不再出现 `coerceAtLeast(120.dp)` 与 `.height(640.dp)`。
- 无 Android/Kotlin 编译与真机/分屏/横屏设备验收：本轮是源码合同，不能证明 Compose 实际测量结果。

### 后续

- 对话框标题与底部动作在超矮窗口里仍会与正文争夺高度，需确认标题是否也该在极矮档让位或改为吸顶滚动。

## 第 85 轮（2026-12-18）— 主题 D/H：弹窗按字号分级让位，动作条永不被挤掉

### 接续核对与调研

- 接单时工作区有第 85 轮半成品（`MainActivity.kt` 未提交）：`dialogMaxHeight()` 被改成 `dialogMetricsOf()` + `DialogFrame()`，但 `hideTitle` 已算出却从未使用、`DialogFrame` 用 `fillMaxSize` 铺满窗口、四条旧断言仍指向 `dialogMaxHeight`，测试红。
- 并行子代理（max 推理）：primer-dialog / mochi-dialog / sdmaid-dialog 三路返回，leibox-motion 因服务 503 未成，参数由主代理复核代码补足。
- Primer `Dialog.module.css:137-139` 上限公式、`242-245` 矮窗 12px 边距；`Dialog.tsx:283` `MIN_BODY_HEIGHT = 48`，`374-397` 实测正文高度不足 48 就降级动作条为单行横向滚动；Header `flex-shrink:0`(`330`) 且 `max-height:35vh` 自滚(`325-327`)，Footer `flex-shrink:0`(`372`)，只有 `.DialogOverflowWrapper`(`298-300`) 滚动。核心机制是「头尾不可压缩 + 正文唯一滚动区 + 正文过矮时降级动作条」。
- mochi 0.3.0：`basic/MochiDialog.kt:400-402` 卡片 `widthIn(max=320.dp)` 且无 `heightIn`，正文 `weight(1f, fill=false)` + `verticalScroll`(`:490`)，`DialogButtons` 挂在滚动体外(`:518`)；全库不发 `paneTitle`/`heading`/`liveRegion`，所以本地自绘壳补 `paneTitle` 是有意义的；开合是 `MochiMotionTokens.Pop`（response 0.36s / damping 0.78）。结论：应用不该再自写遮罩、缩放开合与按钮条布局，但高度上限和语义仍需自己做。
- SD Maid SE：`SdmConfirmDialog.kt:49-61` 正文与按钮槽分离；`SdmDialogButtonBar.kt:80-119` 放不下就纵向堆叠、`:130-134` 标签单行省略；`ComposeErrorDialog.kt:103-112` 失败留在框内 error 色文本而非 toast；全仓无 `liveRegion`。借鉴「按钮条常驻 + 窄屏堆叠」，不照搬代码（GPL-3.0 仅阅读）。

### 改动

- `DialogFrame` 不再 `fillMaxSize()`，改成 `BoxWithConstraints(Modifier.fillMaxWidth())`：铺满窗口会让整屏落进对话框窗口，系统判定不出「点在窗外」，点遮罩关闭会失效；现在仍能读到当帧 `maxHeight` 给指标用。
- `dialogMetricsOf()` 的标题让位阈值从 96dp 改为 48dp，对齐 Primer `MIN_BODY_HEIGHT`；`hideTitle` 真正接线：正文预算不足 48dp 时 `FormDialog` 与 `StaticListDialog` 都不再画标题行，`paneTitle` 仍在卡片上，读屏仍能听到标题。
- 实测高度非正时退回配置值，避免异常测量把卡片压成 1dp；仍取 `min(配置, 实测)`，分屏/IME 弹起时用当帧真实高度。
- 紧凑档动作条两列阈值从 `260.dp` 降到 `200.dp`（`val twoColumnAt`）：按钮尺寸不缩小，矮窗口里更需要并排而不是竖排堆高。
- 同步把 R84 契约改写到新函数名与 `DialogFrame`，新增 R85 契约（数值表覆盖 6 组窗口×字号、`hideTitle` 接线、`fillMaxSize` 禁止、两列阈值），并更新 R15/R26/R67 三条仍指向 `dialogMaxHeight()` 的旧断言。

### 验证

- 新契约先失败再实现：在 HEAD 源码副本上跑 R84/R85 均因 `dialogMetricsOf` 不存在而失败，实现后通过。
- 串行全部 12 个 `tools/*.py` 均 rc=0：169 项 unittest（UI 76），glass ALL PASS、installer `--check` 通过；`git diff --check` 通过。
- 无 Android/Kotlin 编译与真机/分屏/横屏/点遮罩关闭验收：本轮仍是源码合同，不能证明 Compose 实际测量与触摸窗外判定。未改版本、不发包、不 push。

### 后续

- `ListEmptyState` 已加 `liveRegion`，但「正在扫描」到「没有匹配」之间若同一节点直接换文案，部分 TalkBack 版本只在内容真正变化时才播报；需确认空态在列表中间被移除/重建时的播报行为。
- 回收站与确认框的破坏性动作仍只有金色/文字区分，SD Maid 的做法是错误色 + 默认焦点落取消，可作下一轮候选。

## 第 86 轮（2026-12-18）— 主题 A：清理引擎免逐文件 stat、重复哈希分片并行

### 接续核对与改动

接单时工作区已有半成品（`Cleaner.java`、`tools/test_cleanup_perf.py` 已改，`tools/bench_cleanup.py` 未跟踪）。审查后确认方向正确，补了一处小回归（失效链接勾选扫描丢失存储根 `[ -d ]` 保护）并补齐基准与记录。

1. **`find -printf` 能力探测（每个脚本最多一次 fork，结果缓存进 `ADGOD_PF`）**
   - 新增 `adgod_pf()`，只在真正需要内联大小/路径时探测；不支持 `-printf` 时所有路径都有 `stat` 回退，口径与原实现一致。
2. **分析扫描免逐文件 stat**
   - `dupScan` 与 `bigFiles` 改用 `collectSizes()`：支持 `-printf` 时一次 `find -printf '%s\t%p\n'` 直接产出 `大小<TAB>路径`，删掉逐文件 `stat` 子进程与 `xargs` 外壳。
3. **勾选扫描内联大小（NUL 记录，保持特殊文件名）**
   - `selectionFind` 在支持时输出 `S大小<TAB>路径\0`，`selectionWorker` 用 `adgod_rec` 解析出 `$sz`/`$f`；不支持时退回裸路径 + 逐文件 `stat`。换行/TAB/反斜杠路径回归一致。
   - `brokenlink` 勾选不走 `stat`（链接固定报 0），保留存储根存在性保护。
4. **同大小候选 4 路分片并行哈希**
   - 新增 `hashShards()`：4 个后台 worker 各读一遍候选表，只处理行号 `% 4 == k` 的行，`wait` 后按原顺序合并再 `sort`，输出分组顺序与串行版一致；逐 PID 检查退出码，解码/哈希/写入失败直接中止且不输出 `ADGOD_SCAN_DONE`。
   - 用 `ADGOD_TAB` 变量替代 `IFS=$(printf '\t')`，去掉每文件一次命令替换 fork；`sha256sum < "$f"` 省掉 `cut`。
5. **基准工具**
   - 新增 `tools/bench_cleanup.py`，用 `--baseline-ref HEAD` 对比提交版与工作区版的真实生成脚本；同一合成树、工具包装器计数、校验输出摘要一致。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**21 项通过**（新增 6 项覆盖内联大小、无 `-printf` 回退、哈希/分片写入失败、大文件回退一致）。
- 串行全部 `tools/test_*.py` 均 rc=0：168 项 unittest（UI 76），`test_glass_render.py` ALL PASS，`test_module_installer.py --check` 通过。
- `tools/bench_cleanup.py --baseline-ref HEAD --files 48 --repeat 5`（合成树 56 个 >1MB 文件）：
  - `dupscan:script`：median 920.6ms → 464.4ms，`stat` 56→0、`cut` 56→0，输出摘要一致。
  - `dupscan:scanlist`：median 1986.0ms → 1371.9ms，`stat` 56→0、`cut` 56→0，输出摘要一致。
  - `bigfiles:script`：median 259.5ms → 38.2ms，`stat` 56→0，输出摘要一致。
  - `brokenlink:scanlist`：median 322.7ms → 298.7ms，工具计数与输出一致。
  - 宿主 wall time 波动明显（同一无关任务两次运行可差数倍），`emptydir:estimate` 本轮无代码路径变化但两次分别出现快/慢两个方向，因此耗时只作参考；`stat`/`cut`/`xargs` 计数与输出摘要为确定性证据。
- `git diff --check` 通过。未做真机 Android toybox `find -printf '\0'` 兼容性验证。

### 后续

- 真机确认 toybox `find -printf` 对 `\0`/`%s`/`%p` 的实际行为；若 `\0` 不支持需换记录分隔方案。
- 可选继续：`hashShards` 分片数/并发度调参、回收站模式并行写索引的可行性。

## 第 87 轮（2026-12-18）— 主题 A：旧文件报告内联大小，去掉逐文件 stat

### 接续核对与改动

1. **`oldFile` 报告改用 `selectionFind` 内联大小**
   - 复用第 86 轮的 `find -printf 'S%s\t%p\0'` 记录与 `adgod_rec` 解析：支持 `-printf` 时一次 find 直接带出大小，不再为每个候选 fork `stat`；不支持时退回裸路径 + 逐文件 `stat`，输出口径一致。
   - `selectionFind` 增加 `strict` 重载：勾选候选仍 `|| exit 1`（失败必须中止），只读报告传 `false`，单个目录不可读时保留部分结果，不整份报告失败。
   - 记录仍用 NUL 分隔，文件名含 TAB/换行时记录边界不丢；报告展示格式与统计行保持原样。
2. **基准工具覆盖 `oldfile:script`**
   - 合成树加入 24 个 11MB 稀疏旧下载文件与 8 个旧截图；`scan.md` 增加旧文件/截图天数配置。
3. **回归测试**
   - 新增 `test_oldfile_report_inline_sizes_skip_stat_and_match_fallback`：含 TAB/换行截图名，断言 `STAT=2|11001234`、无 `stat` 调用、`ADGOD_PF=0` 回退输出逐字节一致。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**22 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：169 项 unittest（UI 76），`test_glass_render.py` ALL PASS，`test_module_installer.py --check` 通过。
- `python3 tools/bench_cleanup.py --baseline-ref HEAD --files 48 --repeat 5`：
  - `oldfile:script`：median 201.4ms → 70.3ms，`stat` 32→0，`find` 2→3（一次能力探测），输出摘要一致（`43debf19102d`）。
  - 其余任务输出摘要与基线一致；宿主 wall time 波动仍明显（`emptydir:estimate` 无代码路径变化但本轮偏慢），耗时只作参考。
- `git diff --check` 通过。未做真机 Android toybox `find -printf '\0'` 兼容性验证。

### 后续

- `apkClean` / `thumbClean` / `logFilesScript` 等走 `adgod_rm_list` 的任务仍在预估与删除时逐文件 `stat`，可评估把内联大小传入删除/统计路径。
- 回收站列表 `trashListScript` 每条记录两次 `base64` + 一次 `du`，可评估批量编码与并行测量。

## 第 88 轮（2026-12-18）— 主题 A：base64 编码免 tr、回收站列表/消费免 cut

### 接续核对与改动

1. **`base64 -w 0` 能力探测（`base64Functions()`）**
   - 新增共用片段：脚本内只探测一次 `base64 -w 0`，支持时直接输出无换行编码，不再为每次编码 fork `tr`；不支持时退回 `base64 | tr -d '\r\n'`，长路径换行仍被剥离。
   - `selectionProtocolFunctions()` 的 `adgod_emit_item` / `adgod_decode_item`、`trashShellFunctions()` 的 `adgod_b64`、`dupscan` 勾选路径编码全部改走 `adgod_b64`。
2. **回收站列表与消费去掉 `du | cut`**
   - `trashListScript` 与 `adgod_consume_index` 删除路径由 `du -sb | cut -f1` 改为一次 `du -sb` + shell 前缀截取，少一次 `cut` 子进程；非法值仍回落 0。
3. **测试与基准**
   - `test_common` 的 Export 桩新增 `trashlist` 模式；`trash_shell_helper()` 同步提取 `base64Functions()`。
   - `bench_cleanup.py` 合成树加入 120 条回收站索引与对象，新增 `trashlist:trashlist` 任务。
   - 新增 3 项回归：长路径无 `tr`、`base64 -w` 不支持时回退 `tr`、回收站列表无 `cut`/`tr` 且解码字段正确。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**25 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：172 项 unittest（UI 76），`test_glass_render.py` ALL PASS，`test_module_installer.py --check` 通过。
- `python3 tools/bench_cleanup.py --baseline-ref HEAD --files 48 --repeat 5`：
  - `trashlist:trashlist`：median 3466.0ms → 2146.2ms，`cut` 120→0，输出摘要一致（`8a6c9d582947`）。
  - `dupscan:scanlist`：median 1986.9ms → 880.9ms，输出摘要一致；其余任务输出摘要一致。
  - 宿主 wall time 波动仍明显，耗时只作参考；`cut`/`tr`/`stat` 计数与输出摘要为确定性证据。
- `git diff --check` 通过。未做真机 Android toybox `base64 -w 0` 兼容性验证（代码已带探测回退）。

### 后续

- `adgod_rm_list` 预估/删除仍逐文件 `stat`，可评估内联大小协议；回收站列表逐条 `du` 可评估并行测量。
- `trashListScript` 仍对每条记录做两次 `base64 -d` 与一次重编码校验，可评估批量校验方案。

## 第 89 轮（2026-12-18）— 主题 A：删除/预估路径内联大小，去掉逐文件 stat

### 接续核对与改动

接单时工作区已有半成品（`Cleaner.java`，未写测试/日志）：`adgod_find` 把 `find -printf 'S%s\t%p\0'` 内联大小接到 `adgod_rm_list` 及其调用者。审查发现三处必须修的缺陷后补齐：

1. **修正 `prelude` 的 `ADGOD_TAB` 定义**
   - 半成品写成 `ADGOD_TAB='\t'`（单引号内是字面反斜杠加 t，不是制表符），`adgod_rec` 无法按 TAB 拆分内联记录，所有 `adgod_rm_list` 预估/删除都得到 0 项。
   - 改为复用 `tabVar()`（`$(printf '\t')`），已有 `ADGOD_TAB` 时保持不变。
2. **修正预估分支 `sh -c` 单引号拼接**
   - `adgod_rm_list` 预估分支把含 `''|*[!0-9]*)` 的 `selectionRecordSplit()` 直接拼进单引号 `sh -c '...'`，内层单引号提前闭合，子 shell 报语法错误并吞掉结果；改用 `q()` 正确转义内层脚本。
3. **补齐 `logFilesScript` 内联大小与 `thumbClean` 探测保护**
   - `logFilesScript` 的 `Download`/`Android/data` 查找改用 `adgod_find`（仍保留原谓词与 `-maxdepth 6`），删除/预估不再逐文件 `stat`。
   - `thumbClean` 的图片磁盘缓存 `xargs` 子 shell 读取 `${ADGOD_PF:-0}`，避免未定义变量误判。
4. **回归测试与基准口径**
   - `find_calls()` 过滤一次性 `find / -maxdepth 0 -printf` 能力探测，旧 find 次数断言保持原语义；第 86 轮的内联大小测试改为 1 次真实 find + 1 次探测。
   - 新增 2 项回归：`apkclean` 报告与 `thumbclean` 删除（含 TAB/换行/中文文件名与 `image_manager_disk_cache`）内联大小正确、无 `stat`、`ADGOD_PF=0` 回退输出一致；`logfiles` 报告内联大小正确且无 `stat`。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**27 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 27、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `git diff --check` 通过。未做真机 Android toybox `find -printf '\0'` / `%s` 兼容性验证（代码保留无 `-printf` 回退）。

### 后续

- `trashListScript` 对每条记录做两次 `base64 -d`、一次重编码校验与一次 `du -sb`，可评估并行测量或批量校验。
- `adgod_rmdir_list` / 空目录阶段仍是两次全量 find；`corpseScan` 的 `du -sk | cut` 仍可去 `cut`。

## 第 90 轮（2026-12-18）— 主题 A：去除 dir/du 解析的 cut/awk 子进程，cachetop 复用 adgod_b64

### 改动

1. **`du` 输出改为 shell 参数展开解析**
   - `corpseScan`：`du -sk | awk` 改为 `kb=${usage%%[!0-9]*}`（去掉每个残留目录一次 awk）；`stat -c %y | cut -d' ' -f1` 改为 `mt=${mt%% *}`（去掉每目录一次 cut）。
   - 勾选 `corpse` 扫描、`cachetop` 扫描、`deleteSelectedScript` 的目录任务：`du -sk | cut -f1` 统一改为 `adgod_du=$(du -sk ...); sz=${adgod_du%%[!0-9]*}`，失败/非法值口径不变（按任务原有 0 或 continue 行为）。
2. **`cachetop` 勾选扫描编码改用 `adgod_b64`**
   - 原 `e=$(printf '%s' "$f" | base64 | tr -d '\r\n')` 每条路径两次 fork 且长路径换行依赖 tr；改用第 88 轮的 `adgod_b64`（`base64 -w 0` 能力探测，不支持时内部回退 tr），失败直接退出。
3. **回归测试**
   - 新增 2 项：`cachetop` 勾选扫描长目录大小正确且无 `cut`/`tr` 调用；`corpse` 报告（mock `pm`）大小与日期正确且无 `cut`/`awk` 调用。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**29 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 29、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `git diff --check` 通过。未做真机 Android toybox `du` 输出格式与 `find -printf` 兼容性验证。

### 后续

- `trashListScript` 对每条记录仍做 4 次 base64（2 解码 + 2 重编码校验）和 1 次 `du -sb`，可评估批量/并行处理。
- `appTopScan`/`cacheTopScan` 仍分别调用 `du` 两次（内部与外部数据），可评估合并进程或共享一次遍历。

## 第 91 轮（2026-12-18）— 主题 A：回收站列表复用已校验 Base64 字段

### 改动

1. **`adgod_parse_index_line` 保留原始 Base64 字段**
   - V2 记录解析时 `adgod_decode_path` 已用重编码校验确认输入是规范 Base64；新增 `ADGOD_PARSED_DEST_B64`/`ADGOD_PARSED_ORIG_B64` 在解码成功且 `adgod_pair_safe` 通过前保存原始字段。
   - 每次调用开头清空两个变量，旧格式（裸路径）记录仍为空，保持兼容。
2. **`trashListScript` 输出不再重复编码**
   - V2 记录直接输出解析时保存的 Base64 字段，省去每条记录 2 次 `base64` 子进程；旧格式记录仍按需调用 `adgod_b64`，编码失败跳过该行。
   - 解析与安全校验顺序不变：先验规范 Base64、再验路径配对，最后才取 `du -sb` 与输出。
3. **基准与回归**
   - `tools/bench_cleanup.py` 的 `TRACKED` 增加 `base64` 计数。
   - 新增回归：2 条 V2 + 1 条旧格式记录，输出路径往返正确，且 `base64` 调用数不超过 1 次探测 + 2×4 + 2 = 11（旧实现为 15）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**30 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 30、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `python3 tools/bench_cleanup.py --baseline-ref HEAD --files 24 --repeat 2`（120 条回收站记录）：`trashlist` 的 `base64` 调用 721→481，输出摘要一致（`76b973b62c5f`）；宿主 wall time 波动明显，耗时只作参考。
- `git diff --check` 通过。未做真机 Android toybox `base64` 兼容性验证。

### 后续

- 回收站每条记录仍解码 2 次路径并各重编码校验一次（4 次 base64）加 1 次 `du -sb`；可评估在保持规范校验下的并行/批量方案。

## 第 92 轮（2026-12-18）— 主题 A：回收站消费复用 Base64 字段并跳过非勾选键计算

### 改动

1. **`adgod_consume_index` 区分整批与勾选路径**
   - 整批操作（`adgod_all=1`，恢复全部 / 清空回收站）不再逐条构造 `adgod_selected` 用的 Base64 键，直接进入处理分支。
   - 勾选操作复用 `adgod_parse_index_line` 已校验保存的 `ADGOD_PARSED_DEST_B64`/`ADGOD_PARSED_ORIG_B64`，仅旧格式记录才调用 `adgod_b64`。
   - 索引写回、失败保留、`du -sb` 统计与加锁顺序不变。
2. **测试桩与回归**
   - `tools/test_common.py` 的导出桩增加 `trashempty`/`trashrestore` 模式。
   - 新增回归：5 条回收站记录清空后对象与索引清空、`STAT=5|总字节` 正确，`base64` 调用不超过 1 次探测 + 4×5（旧实现多 2×5 次键编码）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**31 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 31、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `git diff --check` 通过。未做真机 Android toybox `base64` 兼容性验证。

### 后续

- 空目录清理仍是两次全量 find（公共目录 + Android/data 缓存），可评估合并为单次查找。

## 第 93 轮（2026-12-18）— 主题 A：空文件任务目录阶段合并为单次 find

### 改动

1. **`emptyScript` 空目录阶段合并两次 `find`**
   - 原来先对 `COMMON_SCAN_DIRS` 做 `find -depth -mindepth 1 -type d -empty`，再对 `Android/data` 做带 `-path '*/cache/*'` 的第二次 `find`，各自 `adgod_rmdir_list`。
   - 改为一次 `find` 覆盖公共根与 `Android/data`，谓词 `\( ! -path '*/Android/data/*' -o -path '*/cache/*' \)`：公共根不在 Android/data 下，任意空目录照收；Android/data 下仍只收 `*/cache/*` 子树。删除/预估计数与保护语义不变。
2. **回归测试**
   - 新增：`empty` 预估计数正确且真实 `find` 次数为 3（文件阶段 2 次 + 目录阶段 1 次，原为 4 次）；实际删除公共空目录与缓存空目录，保留 `Android/data/com.app/files`。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**32 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 32、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `git diff --check` 通过。未做真机 Android toybox `find -path` 组合语义验证。

### 后续

- `corpseScan` 与勾选 `corpse` 仍对每个包目录 `printf | LC_ALL=C grep -Eq` 校验包名正则（每目录 2 次 fork），可用 shell case 模式等价替代。

## 第 94 轮（2026-12-18）— 主题 A：包名校验改 shell case，去除每目录 grep 正则进程

### 改动

1. **`corpseScan` 与勾选 `corpse` 的包名正则改为 shell `case`**
   - 原对每个一级目录执行 `printf '%s\n' "$pkg" | LC_ALL=C grep -Eq '^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$'`（每目录 2 次 fork）。
   - 复用已有字符集过滤，再用 `case` 检查至少一个点且无首/尾/连续点：`*.*) ;; *) skip;; esac` 与 `.*|*.|*..*) skip`；等价于原正则（仅允许 `[A-Za-z0-9_.]`、点分隔且各段非空）。`android`/`com.android.*`/`com.google.android.*` 系统目录与已安装匹配逻辑及顺序不变。
2. **回归测试**
   - 新增：mock `pm` 下创建已安装、候选、非法（`com..bad`、`nodot`、`com.good-app`）及系统目录，`corpse` 报告计数与候选体积正确；`corpse` 勾选扫描只返回 `com.foo.bar`；全程无 `grep -E` 调用。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**33 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 33、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer --check` 通过。
- `git diff --check` 通过。未做真机 Android mksh `case` 字符区间 locale 行为验证（代码沿用既有字符集过滤模式）。

### 后续

- 规则垃圾的显式黑名单根与 `Android/data/*/cache` 广扫范围重叠，预估模式可能重复计数同一文件；可在生成/扫描阶段去重。

## 第 95 轮（2026-12-18）— 主题 A：规则垃圾根去重（Android 缓存广扫与祖先根）

### 改动

1. **`trashScript` 过滤重复根**
   - 互为祖先/后代的非 glob 根只保留祖先，避免合并 `find` 时同一文件被多个根重复输出、预估模式重复计数；glob 根不参与去重，保持原有展开语义。
   - 已在 `Android/data/*/cache`、`Android/data/*/files/cache` 广扫范围覆盖的显式根不再加入文件扫描 `find`，避免与广扫重复计数。
   - 空目录阶段仍使用祖先去重后的完整根（含被广扫覆盖的显式缓存根），保持原有空目录清理范围；此前只清理文件不回退。
2. **回归测试**
   - 新增：显式黑名单 `Android/data/com.app/cache`、祖先/后代 `custom` 与 `custom/sub`，预估总项数与字节数只计一次；缓存根内空目录仍被空目录阶段计入清理。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**34 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 34、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android toybox `find` 多路径去重语义验证。

### 后续

- 清理引擎各脚本仍可继续合并子进程与重复扫描；回收站每条记录仍 1 次 `du -sb`，可评估批量统计。

## 第 96 轮（2026-12-18）— 主题 A：存储空间分析去除逐项 awk/tr 并改 shell 生成条形

### 改动

1. **`storageScan` 解析与编码优化**
   - `du -sb` 首行大小改用 shell `read` 解析，去掉每个一级项目一次 `awk`；无效大小校验不变。
   - 路径 Base64 编码复用 `base64Functions()` 的 `adgod_b64`（探测一次，按需回退 tr），去掉每项一次 `tr` 子进程。
2. **TOP30 条形改 shell 计算**
   - 相对最大项的 20 格条形改用整数算术与字符串拼接生成，去掉每行一次 `awk`；MB 保留一位小数格式不变。
3. **回归测试**
   - 新增：3 个一级目录分析输出大小、条形格数与总量正确，无 `tr` 调用，`awk` 调用不超过每项 2 次（MB + 显示转义，旧为 3 次）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**35 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 35、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android toybox `du -sb` 输出格式与 mksh 算术验证。

### 后续

- `storageScan` TOP30 每行仍有一次 `awk` 格式化 MB 与一次 `awk` 显示转义；可评估合并。
- 回收站每条记录仍 1 次 `du -sb`，可评估批量统计。

## 第 97 轮（2026-12-18）— 主题 A：清理共享计数去 tr、数据库 worker 批量、内存整理去 awk

### 改动

1. **`prelude` 计数与修剪去 `tr`**
   - `adgod_count` 去掉 `wc -c | tr -d ' '`，改用 shell 分词去空白。
   - `adgod_rmdir_list` / `adgod_mv_list` 的 `wc -l | tr -d ' '` 同样改为 shell 分词修剪；计数口径不变。
2. **`dbScript`（数据库优化）批量 worker**
   - `xargs -0 -n 1 sh -c` 改为 `xargs -0 -n 32 sh -c` 加循环，每个 worker 处理一批数据库，减少每库一次 shell 启动；每库仍先 `stat` 记录属主、成功后 `chown` 还原。
3. **`memTrimScript` 读取 MemAvailable 改 shell**
   - 两次 `awk '/MemAvailable/{print $2}' /proc/meminfo` 改为 shell `read` 循环匹配，无效值仍按 0 处理。
4. **回归测试**
   - 新增：3 个 mock 数据库下 `sjk` 输出与成功数正确，xargs 仅 1 次 shell，且无 `tr -d` 调用；`memtrim` 生成脚本不含 `awk` 并包含 `MemAvailable:`。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**37 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 37、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android mksh / toybox `xargs -n` 批量参数计数验证。

### 后续

- 回收站每条记录仍 1 次 `du -sb`；回收站写入路径每条记录仍重写整个索引文件，可评估批量提交。
- 下一轮可轮换到玻璃 GPU/UI/安全/体积启动/电池后台或补测试覆盖。

## 第 98 轮（2026-12-18）— 主题 C/A：勾选删除的允许清单校验改 shell 内存精确匹配

### 改动

1. **`deleteSelectedScript` 每勾选路径不再 `grep -Fxq`**
   - 扫描完成后一次性读取 `allowed` 清单到 shell 变量，首尾补换行；封装 `adgod_allowed` 用 `case *"$ADGOD_LF$key$ADGOD_LF"*` 做整行精确匹配（Base64 键不含换行/通配字符）。
   - 每勾选路径仍先校验是否在当前扫描允许清单中，再执行 `adgod_selection_safe` 根目录/真实路径检查；越界或不在当前候选的路径仍跳过，安全语义不变。
2. **回归测试**
   - 新增：删除 3 个候选 apk 并附带 1 个非候选 txt；仅删除 3 个、txt 保留并输出跳过提示；全程 `grep` 仅 1 次（扫描完成标记），旧实现为 1+4 次。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**38 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 38、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android mksh 大变量 `case` 性能与长度上限验证。

### 后续

- 下一轮可轮换玻璃 GPU/UI/体积启动/电池后台或补测试覆盖，之后再回清理引擎。

## 第 99 轮（2026-12-18）— 主题 A/C：已安装包名校验改 shell 内存匹配

### 改动

1. **`corpseScan` 与勾选 `corpse` 扫描去掉每目录 `grep -Fxq`**
   - `sort -u` 生成的已安装包名表一次性读入 shell 变量，首尾补换行；`adgod_is_installed` 用 `case *"$ADGOD_LF$pkg$ADGOD_LF"*` 做整行精确匹配（包名只含 `[A-Za-z0-9_.]`）。
   - 报告计数（已匹配/系统目录/非标准包名）与勾选候选过滤语义不变；仅保留一次 `grep -q '^package:'` 校验查询非空。
   - 勾选扫描脚本内联定义 `ADGOD_LF`，不依赖通用前奏。
2. **回归测试**
   - 加强残留扫描测试：报告与勾选扫描全程 `grep` 各仅 1 次，且无 `grep -E` / `grep -F` 调用。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**38 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 38、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android mksh 大变量 `case` 性能验证。

### 后续

- 可继续轮换玻璃 GPU/UI/体积启动/电池后台或补未覆盖脚本测试。

## 第 100 轮（2026-12-18）— 主题 H/E：补应用占用排行与失效链接扫描回归覆盖

### 改动

1. **`apptop` 回归**
   - 创建内部数据与外部 Android/data 两个包目录，验证两个区域都出现在排行榜、`du` 恰好 2 次、输出 `STAT=0|0`。
2. **`brokenlink` 回归**
   - 创建失效链接与有效链接，验证只报告失效链接、计数为 1、`STAT=1|0`，有效链接不出现在输出。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**40 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 40、`test_ui_details` 76、`test_core_logic` 31、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 9、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android 路径与工具兼容性验证。

### 后续

- 回到清理引擎性能（回收站列表/消费的 `du -sb` 与索引批写），并继续按需轮换玻璃 GPU/UI/安全/体积启动/电池后台。

## 第 101 轮（2026-12-18）— 主题 A：回收站写入索引改为锁内原地追加

### 改动

1. **`adgod_index_append_locked` 去掉全量复制重写**
   - 原实现每条回收站写入都 `mktemp` 新文件、`cat` 整份 `index.tsv`、追加记录后再 `mv -f` 原子替换，索引随条目数线性增长时每次写入代价为 O(索引大小)。
   - 改为在已持有内部 `flock` 排他锁的前提下直接 `adgod_write_record >> "$ADGOD_INDEX_FILE"` 原地追加；索引锁串行化所有写入者，解析器会跳过格式异常的半行，失败的移动仍由 `adgod_index_drop_record_locked` 重写掉刚追加的匹配记录。
2. **回归测试**
   - 新增 `test_trash_moves_append_index_without_full_rewrite`：5 个候选文件清理后 `STAT=6|0`、索引 5 条 V2 记录，全程无 `mktemp` / `cat` 调用（旧实现每文件各 1 次）。

## 第 102 轮（2026-12-18）— 主题 F：启动路径的统计清零配置读取移到后台线程

### 改动

1. **`AppState.init()` 不再在主线程读取/写回 `config.md`**
   - 原先 `init()` 在主线程调用 `RootEnv.read(activity, "config.md")`，与 `RootEnv.ensureAllAsync` 的后台释放并行争用；首次启动时还可能触发主线程 assets 读取、正则编译与原子写。
   - 把 `统计清零=1` 的判定、prefs/界面清零、配置写回移入 `initStartupLog()` 的后台线程，由 `resetStartupStatsIfRequested(statsRevisionAtStart)` 先执行，再做日志尾部读取与“就绪”日志。
   - 新增 `statsRevision`（AtomicLong）：后台清零回调回到主线程时，若期间已有清理任务写入新统计（`runAsync` 统计更新时递增），则不覆盖新数值；prefs 清零与配置写回仍在锁定/原子写路径下完成。
2. **回归测试**
   - `tools/test_size_startup.py` 新增断言：`init` 不含 `RootEnv.read`/`RootEnv.write`/`统计清零`；启动后台线程先调用 `resetStartupStatsIfRequested` 再读日志；清零 helper 含配置读取、条件判定、revision 校验与原子写；主代码包含 `statsRevision.incrementAndGet()`。

## 第 103 轮（2026-12-18）— 主题 G：定时清理执行期间持有部分唤醒锁

### 改动

1. **`ScheduleReceiver` 在 Doze 下保持 CPU 唤醒直到清理完成**
   - `goAsync()` 只延长广播接收生命周期，不持有 CPU 唤醒锁；RTC_WAKEUP 闹钟到点后设备可立即重新休眠，90–240 秒的 root 清理可能被挂起或中途丢失，进而触发多次闹钟唤醒与通知。
   - 后台执行线程先通过 `PowerManager.PARTIAL_WAKE_LOCK` 获取非引用计数唤醒锁（tag `adgod:schedule-<id>`，15 分钟超时兜底），无论成功、失败、异常都在 `finally` 中检查 `isHeld()` 后释放；获取失败只记录日志并继续执行，不阻断任务。
   - `AndroidManifest.xml` 增加 `android.permission.WAKE_LOCK`（无网络权限保持不变）。
2. **回归测试**
   - `tools/test_battery_background.py` 新增 `receiver_wakelock` 场景与 `test_receiver_holds_partial_wake_lock_and_releases_it`：验证定时执行创建 1 个锁、acquire/release 各 1 次、结束后不再持有、超时 ≥ 240s、tag 正确；静态断言权限与释放逻辑存在。
   - 更新 `test_code_quality.py` 的最小编译 stub（Context.POWER_SERVICE / PowerManager）。

## 第 104 轮（2026-12-18）— 主题 C：全进程级串行 root 执行锁

### 改动

1. **`RootShell.exec` 统一串行化所有 root 脚本**
   - 原先 UI 清理、`ScheduleReceiver` 定时任务、`BootReceiver` 重排恢复与 `hasRoot()` 可并发启动多个 root shell；回收站索引读写、文件移动/删除与高 I/O 清理会互相竞争，同一路径也可能被重复处理（OPTIMIZATION.md P2）。
   - 新增静态公平 `ReentrantLock EXEC_LOCK`，在选好 su 路径后的 `spawn()` 外层获取，`finally` 释放；同一时刻只有一个 root 子进程运行。等待发生在调用方后台线程，超时仍只约束进程实际运行时间；`suPath()` 只读缓存，不参与锁。
2. **回归测试**
   - `tools/test_core_logic.py` 新增 `rootshellserial` 场景与 `test_rootshell_serializes_concurrent_commands`：用假 `su` 脚本记录 S/E 标记并发执行两条命令，断言日志严格为 `S,E,S,E` 而非交错；同时验证两条命令均返回 0 与输出。

### 验证结果

- `python3 tools/test_core_logic.py`：**32 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 41、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3，`test_glass_render` ALL PASS，`test_module_installer` 校验通过。
- `git diff --check` 通过。未做真机 Android 并发 su 授权弹窗与锁等待验证。

## 第 105 轮（2026-12-18）— 主题 A：空文件夹深度清理单轮自底向上遍历

### 改动

1. **`emptyDirScript` 多轮全盘 `find` 合并为单次遍历**
   - 原实现执行阶段最多跑 3 次全存储 `find -depth -empty`，每轮只删除当前已空目录，嵌套空目录链需多轮重复遍历整棵存储树。
   - 改为执行模式单次 `find -depth -mindepth 2 -type d`（不加 `-empty`，保留全部保护路径排除），按 `find -depth` 先子后父输出顺序交给 `adgod_rmdir_list` 逐项 `rmdir`（非空失败即跳过），嵌套空目录在一轮内全部删除；预估模式仍只列当前空目录，统计口径与旧首轮一致。Android 子树、相册目录、回收站、`.stfolder` 与白名单保护不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_emptydir_single_bottom_up_find_pass`：5 层嵌套空目录执行后全部删除、`STAT=5|0`、`find` 仅 1 次；预估仍 `STAT=1|0` 且 1 次 `find`；Android 缓存与 `.stfolder` 保留。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**42 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 42、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3、`test_module_installer` 7，`test_glass_render` ALL PASS。
- `git diff --check` 通过。未做真机 Android toybox `find -depth` 输出顺序与大量非空目录 `rmdir` 失败开销验证。

### 后续

- 可继续评估回收站列表/永久删除的逐条 `du -sb` 批量化、`storageScan` TOP30 两次 awk 合并，或轮换玻璃 GPU/UI/安全/电池后台。

## 第 106 轮（2026-12-18）— 主题 A：存储空间分析 MB 改 shell 整数算术

### 改动

1. **`storageScan` TOP30 每行去掉一次 `awk`**
   - 原先每行用 `awk -v size=... 'BEGIN{printf "%.1f", size/1048576}'` 格式化 MB；改为 shell 整数四舍五入（`(sz*10+524288)/1048576`）再拼接整数位与十分位，显示为 `X.Y MB`。
   - 路径显示转义仍需每行一次 `awk`；`du` 解析、条形、Base64 不变。
2. **回归测试**
   - 加强 `test_storage_scan_parses_du_encodes_without_tr_and_builds_bar_in_shell`：3 项输出格式断言不变，`awk` 调用上限从每项 2 次收紧为每项 1 次（3 项 ≤ 3 次）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**42 项通过**。
- `git diff --check` 通过。未做真机 Android mksh 64 位算术与超大容量验证。

## 第 107 轮（2026-12-18）— 主题 A：回收站路径校验缓存与已存在目录跳过 `mkdir`

### 改动

1. **`adgod_parent_safe` 缓存根/父目录 `readlink -f` 结果**
   - 批量移入回收站时同一批次大量文件共享根目录与父目录；原实现对每个文件执行 2 次 `readlink -f`（根 + 父），加上白名单检查每文件 1 次。
   - 新增 shell 变量缓存 `ADGOD_SAFE_ROOT_KEY/REAL` 与 `ADGOD_SAFE_PARENT_KEY/REAL`：键为原始根/父路径，命中则复用已解析真实路径；`readlink` 失败或结果为空时不写缓存并返回失败，安全判定逻辑不变。
2. **`adgod_lock_index` 已存在目录不再 fork `mkdir`**
   - 原实现每次加索引锁都执行 `mkdir -p` 两个目录（每条回收站记录 1 次）；改为 `[ -d ... ] || mkdir -p ...`，预先创建后逐条移动不再 fork `mkdir`。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_parent_safety_caches_realpaths_and_skips_mkdir`：70 个同目录文件回收站清理，`readlink` ≤ 78 次（旧约 210 次），`mkdir` ≤ 3 次（旧约 71+ 次）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**43 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 43、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3、`test_module_installer` 7，`test_glass_render` ALL PASS。
- `git diff --check` 通过。未做真机 Android 并发/符号链接竞态验证。

### 后续

- 可继续评估回收站批量并行（需先验证设备 mksh 下 flock FD 9 跨外部命令互斥语义）、逐条 `du -sb` 批量化，或轮换玻璃 GPU/UI/安全/电池后台。

## 第 108 轮（2026-12-18）— 主题 A：数据库瘦身合并 WAL checkpoint 与 VACUUM 调用

### 改动

1. **`dbVacuum` 每库少起一次 `sqlite3`**
   - 原先每个数据库依次执行 `sqlite3 ... 'PRAGMA wal_checkpoint(TRUNCATE);'` 与 `sqlite3 ... 'VACUUM;'` 两次进程；改为一个 `sqlite3 "$db" 'PRAGMA wal_checkpoint(TRUNCATE); VACUUM;'` 调用，失败仍跳过该库并保留文件，integrity_check、属主还原、前后大小统计不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_dbvacuum_combines_checkpoint_and_vacuum_in_one_sqlite_call`：2 个库共 4 次 `sqlite3` 调用（旧 6 次），其中 2 次为合并的 checkpoint+VACUUM 语句，`VACUUM 2 个数据库` 输出正确。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**44 项通过**。
- 串行其余 `tools/test_*.py` 均 rc=0（详见下轮汇总）。
- `git diff --check` 通过。未在真机 SQLite 上验证 checkpoint 失败时 VACUUM 的执行差异。

## 第 109 轮（2026-12-18）— 主题 A：勾选删除缓存根目录真实路径

### 改动

1. **`adgod_selection_safe` 缓存根目录 `readlink -f`**
   - 原实现每条勾选路径都重新解析根目录真实路径（根 + 文件各一次 `readlink -f`）；批量删除同一根目录下文件时根目录不变。
   - 新增 `ADGOD_SEL_ROOT_KEY/REAL` 与 `adgod_selection_root_real`：键为原始根字符串，命中则复用已解析真实路径；失败或空结果不写缓存，后续文件真实路径比较与越界判定不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_delete_selected_caches_root_realpath`：同一目录 20 个 APK 勾选删除，`STAT=20|` 且全部删除，`readlink` ≤ 25 次（旧约 40 次）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**45 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 45、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3、`test_module_installer` 7，`test_glass_render` ALL PASS。
- `git diff --check` 通过。未做真机 Android 符号链接竞态验证。

### 后续

- 可继续轮换玻璃 GPU/UI/安全/电池后台，或回收站列表/永久删除的逐条 `du -sb` 批量化。

## 第 110 轮（2026-12-18）— 主题 A：缓存排行勾选扫描批量 `du`

### 改动

1. **`cachetop` 勾选候选扫描去掉每目录一次 `du -sk`**
   - 原实现对每个包目录的 `cache`/`code_cache` 逐个执行 `du -sk` 与 `base64`，候选多时 `du` 进程数随目录数线性增长。
   - 改为两个根一次 `find -print0` 流式输出缓存目录，经 `xargs -0 -n 256` 分批批量执行 `du -sk "$@"`；含 TAB/换行/CR 的异常路径整批退回逐项测量以保证解析正确；`>1024 KB` 过滤与 base64 协议输出不变。
   - 输出直接为 `ADGOD_ITEM_B64` 协议行，末尾用 `sort -k2,2nr | head -30` 取前 30，省掉原先的中间表与末尾 `awk` 二次格式化。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_cachetop_scanlist_batches_du_per_chunk`：9 个内部缓存目录 + 1 个外部缓存目录 + 1 个小目录，仅 11 项中的 10 项输出且大小与 `du -sk` 一致，全程 `du` 仅 1 次（旧 10 次），无 `cut`/`tr`。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**46 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 46、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3、`test_module_installer` 7，`test_glass_render` ALL PASS。
- `git diff --check` 通过。未做真机 Android toybox `sort -k2,2nr` 与 `du -sk` 多参数 TAB 分隔输出验证。

### 后续

- 可继续评估回收站列表/永久删除的逐条 `du -sb` 批量化，或轮换玻璃 GPU/UI/安全/电池后台。

## 第 111 轮（2026-12-19）— 主题 A：回收站列表批量 `du -sb`

### 改动

1. **`trashListScript` 去除逐条 `du -sb`**
   - 原实现对索引中每个回收站对象执行一次 `du -sb`，对象多时子进程数线性增长。
   - 改为两阶段：第一阶段解析/校验索引、复用已校验 Base64 字段，把常规路径写入临时清单；第二阶段按每批 256 个路径执行 `du -sb "$@"`，输出大小按原顺序经 FD 读回并保持协议行顺序。含 TAB/换行/CR 的路径仍逐项 `du -sb` 回退。
   - 批处理输出行数与安全路径数不一致（如并发删除导致缺项）时，自动逐项重测全部安全路径，保证 `size` 与对象对应及旧口径 `0` 兜底不变。临时目录用 `mktemp -d` 创建并在 EXIT trap 清理，索引锁与 `STAT=0|0` 输出不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_list_batches_du_and_cleans_temp_dir`：4 个常规对象 + 1 个换行对象，大小与顺序正确，`du` 仅 2 次（1 次批处理 + 1 次单对象），临时目录无残留。
   - 新增 `test_trash_list_batch_mismatch_falls_back_per_item`：模拟批处理少一行输出，验证逐项回退后 3 个对象大小仍正确。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**48 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_cleanup_perf` 48、`test_ui_details` 76、`test_core_logic` 32、`test_security_safety` 9、`test_trash_legacy_warnings` 12、`test_battery_background` 10、`test_code_quality` 7、`test_size_startup` 3、`test_module_installer` 7，`test_glass_render` ALL PASS。
- `git diff --check` 通过。未做真机 Android toybox `du -sb` 多参数输出顺序与大量对象验证。

## 第 112 轮（2026-12-19）— 主题 B/D：行底板与焦点描边改用 drawWithCache 缓存绘制对象

### 改动

1. **`rowSurface` 与 `StaticRow` 焦点描边从 `drawBehind` 改为 `drawWithCache`**
   - 原先每次重绘（包括勾选行 CheckSpring 动画的每一帧）都会重新创建 `CornerRadius`、`Stroke`、`Color.White.copy(...)` 等对象；静态行每次重绘也重复分配。
   - `rowSurface` 两个分支（普通行与勾选行）以及 `StaticRow` 的焦点描边改为 `drawWithCache { ... onDrawBehind { ... } }`：圆角、描边、基础填充色与聚焦描边参数在缓存阶段创建并复用，绘制阶段只读取状态（`progress.value`、`focused`）并调用 `drawRoundRect`；颜色、透明度、动画规格与绘制顺序不变。
   - 未改动布局、尺寸、语义或交互行为。
2. **回归测试**
   - 更新 `tools/test_ui_details.py` 第 17、80 轮静态断言以匹配缓存写法（仍校验颜色、透明度、`p > 0.001f`、CheckSpring、焦点 inset/颜色/描边）。
   - 新增 `test_round112_row_surfaces_cache_paint_objects_outside_draw`：断言 `rowSurface`/`StaticRow` 不再使用 `drawBehind`，缓存对象在 `onDrawBehind` 之前创建，`progress.value` 只在绘制阶段读取。

### 验证结果

- `python3 tools/test_ui_details.py`：**77 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 10、`test_cleanup_perf` 48、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12。
- `git diff --check` 通过。本环境需把宿主机 JDK 17 加入 PATH 才能运行 javac 相关测试。
- 未构建 APK、未在真机/模拟器查看渲染效果；本轮只做静态与数值/逻辑回归，不把静态检查当作真机性能提升证据。

### 后续

- 按轮换进入主题 B：玻璃 GPU 渲染，先审查底栏/页面 backdrop 录制层与 `recordingCanvasModifier` padding 是否有可验证的收紧空间。

## 第 113 轮（2026-12-19）— 主题 B：收紧底栏录制层纵向 padding

### 改动

1. **`recordingCanvasModifier` 的 `padY` 从 `opticalInset` 收紧为按底栏缩放上界计算**
   - 原先 padY 使用 `geometry.opticalInset`（`height * 0.145 + 9dp`，约 0.28H），远大于录制层实际内容：Layer 1 只有按 `baseExpansionY = 0.045` 缩放的基础胶囊，Layer 2 的标签与徽标（徽标顶部 0.1675H、底部 0.4185H，且 sp 由 px 换算，不受系统字体缩放影响）都留在底栏高度内。
   - 改为 `ceil(baseHeightPx * (baseExpansionY * 0.5f) + 3.dp)`：0.0225H 覆盖缩放，3dp 覆盖抗锯齿与取整。`padX`、录制内容、绘制顺序、镜头 shader 与层尺寸的横向范围不变。
   - 按 308~422dp 宽度 × 2~3.5x 密度估算，两个录制层（base/labels）纵向面积最多减少约 29%。
2. **回归测试**
   - `tools/test_glass_render.py` 新增 `test_recording_layer_padding_covers_content_and_shrinks_area`：静态断言 padY 不再使用 `opticalInset` 且使用新公式；数值检查缩放后胶囊半高与徽标上下界都落在新 padding 内，并验证各几何下录制层面积减少到旧值 80% 以下。

### 验证结果

- `python3 tools/test_glass_render.py`：**ALL PASS**（max area saving 29.3%）。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 10、`test_cleanup_perf` 48、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 77。
- `git diff --check` 通过。未构建 APK、未在真机/模拟器查看底栏镜头动画；本轮为静态/数值与模拟检查，不代表真机帧时间实测。

### 后续

- 按轮换进入主题 C：安全与正确性，优先检查 `openTrash`/`trashListScript` 坏索引行处理与删除输出中文件名伪造 `STAT=` 统计的问题。

## 第 114 轮（2026-12-19）— 主题 C：回收站清单完成标记与坏索引警告

### 改动

1. **`trashListScript` 增加完成标记 `ADGOD_TRASH_DONE` 与无效索引行警告**
   - 原先清单脚本末尾只输出 `STAT=0|0`，若脚本中途异常结束但退出码为 0（或输出被截断但未标记），UI 可能把部分清单当作完整结果。
   - 脚本结束时先输出 `ADGOD_TRASH_DONE` 再输出 `STAT=0|0`；解析索引时统计 `adgod_bad`，有坏行时向 stderr 输出“回收站索引有 N 条无效记录已跳过”。
2. **`openTrash` 要求完成标记**
   - 解析前检查 `ADGOD_TRASH_DONE`；标记缺失、输出截断、退出码非 0 或协议无效时统一显示“回收站清单读取失败或不完整，点此重试”，不覆盖现有清单、不打开弹窗。
3. **回归测试**
   - `tools/test_core_logic.py`：`trashlist` 场景新增完成标记顺序、`STAT=0|0` 结尾和坏索引 stderr 警告断言；更新静态契约 token。
   - `tools/test_ui_details.py` 新增 `test_round114_trash_open_requires_completion_marker`。

### 验证结果

- `python3 tools/test_core_logic.py`：**32 项通过**；`test_ui_details`：**78 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 10、`test_cleanup_perf` 48、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 与截断场景验证。

### 后续

- 按轮换进入主题 D：UI 细节与动效。

## 第 115 轮（2026-12-19）— 主题 D：定时排程结果按原因分类显示

### 改动

1. **`AdgodScheduler` 新增结构化排程结果 `RescheduleReport` / `rescheduleAllReport`**
   - 原先 `rescheduleAll` 只返回成功数量，把“总开关/任务关闭”“时间格式无效”“系统排程失败”都混为 0，设置页只能笼统提示。
   - 新增包内可见的 `RescheduleReport`：`configFailed / scheduled / disabled / invalidTime / failed`；`rescheduleAllReport` 逐项区分禁用、时间无效、排程成功与 `schedule()` 失败，禁用/无效任务仍取消旧闹钟，配置读取失败时仍保留现有闹钟。
   - `rescheduleAll` 保持原整数返回契约（配置失败 -1，否则已排程数），委托给新方法。
2. **UI 统一排程结果文案 `scheduleReportText`**
   - 保存配置和设置页“重新排程定时任务”都改用报告：显示已排程数量，以及分别的未开启、时间格式无效、排程失败数量；配置失败仍明确提示读取配置失败。
3. **回归测试**
   - `tools/test_battery_background.py` 新增 `reschedule_report` 场景与 `test_reschedule_report_separates_disabled_invalid_and_failed`：验证总开关关闭（12 项禁用）、时间无效（11 禁用 + 1 无效）、排程失败（11 禁用 + 1 失败）、正常（11 禁用 + 1 成功）；更新 UI 静态断言。
   - 更新 `tools/test_core_logic.py`、`tools/test_ui_details.py` 中对旧调用名的静态断言。

### 验证结果

- `python3 tools/test_battery_background.py`：**11 项通过**；其余脚本通过数见下。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 48、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android 排程 UI 交互验证。

### 后续

- 按轮换进入主题 F：体积与启动。

## 第 116 轮（2026-12-19）— 主题 F：偏好读取移到启动后台线程

### 改动

1. **`AppState.init` 不再在主线程读 SharedPreferences**
   - 原先 `init()` 在主线程同步读取 `total_items`、`total_bytes`、`performance_recording_enabled`（首次会触发 SharedPreferences XML 解析与磁盘 IO），再启动日志后台线程。
   - 改为 `init()` 只启动 `initStartupLog()`；三个偏好值在同一个后台线程读取，再通过 `runOnUiThread` 写回界面状态并设置 `frameMetricsRecorder`。
   - 统计写回带竞态保护：若读取期间已有任务完成（`statsRevision` 变化），将存储值与内存新增值饱和相加而非覆盖；用户已切换帧记录开关时（`performanceSettingTouched`）不覆盖用户选择。
2. **回归测试**
   - `tools/test_size_startup.py` 增强 `test_startup_work_off_main_thread`：断言 `init()` 不含 `prefs.` 与 `frameMetricsRecorder.setEnabled`，偏好读取位于后台线程且在 `runOnUiThread` 之前，包含 `statsRevision` 与 `performanceSettingTouched` 保护。

### 验证结果

- `python3 tools/test_size_startup.py`：**3 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 48、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未构建 APK、未在真机测试启动首帧与偏好加载时序。

### 后续

- 按轮换进入主题 G：电池与后台，再由子代理并行调研/审查。

## 第 117 轮（2026-12-19）— 主题 A：残留勾选扫描批量 `du -sk`

### 改动

1. **`scanListScript("corpse")` 去除逐包目录一次 `du -sk`**
   - 原实现对每个疑似残留包目录执行一次 `du -sk "$f"`；包目录多时 `du` 子进程数线性增长。
   - 改为先把通过包名校验且未安装的目录路径写入临时清单，再由 `xargs -n 256 du -sk` 分批测量；行数与候选数一致时逐个输出 `ADGOD_ITEM_B64`（KB×1024 口径不变），不一致时（不可读/竞态）逐项回退重测，输出协议与顺序保持。
   - 包名已限制为 `[A-Za-z0-9_.]`，路径不含空白/换行；`$T` 由既有 `selectionTmpInit` 清理。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_corpse_scanlist_batches_du_per_chunk`（9 个候选目录仅 1 次 `du`，大小与 `du -sk` 一致，已安装/系统目录不输出）与 `test_corpse_scanlist_falls_back_when_du_lines_short`（批处理缺行时逐项回退仍输出正确大小）。
   - 注：本环境子代理 CLI（codex/claude）模型配额已用尽（403），本轮无子代理调研/审查结果。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**50 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 50、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android toybox `du -sk` 多参数输出与大量目录验证。

### 后续

- 继续性能与清理引擎：检查残留报告/数据库瘦身/缓存排行等剩余逐项外部命令。

## 第 118 轮（2026-12-19）— 主题 A：回收站批量移动按 worker 批量持索引锁

### 改动

1. **拆分 `adgod_trash_move_locked` 与 `adgod_trash_move`，回收站批量移动只按批加锁**
   - 原先每个回收站移动文件都执行一次 `adgod_lock_index`（`flock`）和一次 `adgod_unlock_index`，70 个文件约 142 次 `flock` 调用。
   - `adgod_trash_move_locked` 在已持锁下完成安全检查、写前索引、`mv -n`、失败回滚；`adgod_trash_move` 保留原有单文件加锁语义（兼容恢复/清空/安全测试）。
   - `adgod_rm_list` 回收站分支每个 xargs worker（64 文件）只在循环外加锁一次并调用 locked 版本；`deleteSelectedScript` 回收站分支整批勾选只加锁一次。出错或进程退出时锁随进程释放，失败回滚与写前索引语义不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_moves_batch_index_lock_per_worker`：70 个文件 `STAT=71|0`、70 条索引记录，`flock` 调用 ≤6（旧约 142）。
   - 扩展现有勾选回收站删除测试：3 个 APK 的 `flock` 调用 ≤4（旧 8）。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**51 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 51、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未在真机 mksh 上验证跨外部命令持锁与并发场景。

### 后续

- 继续性能与清理引擎：检查数据库/归档/勾选扫描剩余子进程开销。

## 第 119 轮（2026-12-19）— 主题 A：数据库优化按批并发 worker

### 改动

1. **`dbScript` 的 sqlite3 worker 在支持 `xargs -P` 时使用 `-P 4`**
   - 原先全部数据库由一个串行 `xargs -n 32 sh -c` worker 顺序调用 `sqlite3`（每个库 1 次 sqlite3 + 1 次 stat）。
   - 脚本开头探测 `xargs -P` 能力，支持时给 worker 加 `-P 4`（最多 4 个并发，每个 worker 仍批量 32 个库）；不支持时自动退串行。`RootShell` 仍保证同时只有一个 root 脚本，独立应用的数据库互不共享锁；`STAT` 只统计成功数，顺序无关。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_sjk_batches_sqlite_workers_and_avoids_tr_trim` 增加 xargs 包装器与断言：实际 worker 调用包含 `xargs -0 -n 32 -P 4 sh -c`，仍只有 1 个 sh worker 处理 3 个库。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**51 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 51、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未在真机验证多 sqlite3 并发与存储 I/O 收益。

### 后续

- 继续性能与清理引擎。

## 第 120 轮（2026-12-19）— 主题 A：数据库瘦身合并前后 `stat`

### 改动

1. **`dbVacuum` 每库 VACUUM 前 `stat` 由两次合并为一次**
   - 原先每库先 `stat -c %s` 取大小、再 `stat -c %u:%g` 取属主（加失败后一次 `stat -c %s`），每个库 3 次 `stat`。
   - 改为一次 `stat -c '%s %u:%g'` 同时取大小与属主，用 POSIX 参数展开拆分；取不到属主时保持原“非 `*:*` 不 chown”语义；VACUUM 后仍单独取一次大小。每库 `stat` 由 3 次降为 2 次。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_dbvacuum_combines_checkpoint_and_vacuum_in_one_sqlite_call` 增加 `stat` 包装器：2 个库共 4 次 `stat`（旧 6 次），且 VACUUM 前的调用带 `%s %u:%g` 格式。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**51 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 51、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未在真机 Android toybox `stat -c` 上验证输出格式。

### 后续

- 继续性能与清理引擎。

## 第 121 轮（2026-12-19）— 主题 A：数据库瘦身去除逐库 `head` 管道

### 改动

1. **`dbVacuum` 的 `PRAGMA integrity_check` 不再接 `| head -n 1`**
   - 原先每个数据库 `ok=$(sqlite3 "$db" 'PRAGMA integrity_check;' | head -n 1)` 多起一个 `head` 进程；健康库输出只有一行 `ok`，损坏库的多行结果不会等于 `ok`，整体比较与原首行比较等价。
   - 改为直接比较完整输出，每库少一次子进程，校验失败仍跳过 VACUUM 并保留文件。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 dbvacuum 测试增加 `head` 包装器并断言没有 `head` 调用，原有 2 库 4 次 sqlite3、4 次 stat 断言保留。

### 验证结果

- `python3 tools/test_cleanup_perf.py`：**51 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 51、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android SQLite 损坏库输出验证。

### 后续

- 继续性能与清理引擎：可评估勾选删除输出 `adgod_disp` 子 shell、归档批量移动、或轮换安全/UI/电池。

## 第 122 轮（2026-12-19）— 主题 A：应用缓存列表去除 `sed`/`tr` 子进程

### 改动

1. **`appCacheScript` 不再用 `sed` + `tr` 过滤 `pm list packages -3`**
   - 原先 `pm list packages -3 | sed 's/^package://' | tr -d '\r' > "$PK"` 每次执行多起两个子进程。
   - 改为直接重定向到 `$PK`，在 `while read` 循环内用参数展开 `p=${p#package:}` 去掉前缀；若行尾为 `$ADGOD_CR`（`$ADGOD_CR` 已由公共 `displayShFunction` 定义）则用 `p=${p%?}` 去掉尾部回车；后续包名字符集校验与自身包跳过逻辑不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_app_cache_parses_pm_output_without_sed_or_tr`：`pm` 输出带 `package:` 前缀与 CRLF，仍能正确清理两个合法包缓存、跳过含空格包名，且全程无 `sed`/`tr` 调用。
   - `tools/test_common.py` 的 `export()` 改为按字节解码输出：原先 `text=True` 会把生成脚本里 `ADGOD_CR='<CR>'` 的 CR 转成 LF，导致测试无法覆盖回车处理。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**52 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 52、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `pm list packages` 输出验证。

## 第 123 轮（2026-12-19）— 主题 A：包名列表统一在 shell 内解析，去除 sed/tr/sort/cat

### 改动

1. **`dex2Script` 包列表改用 shell `read` 循环解析**
   - 原先 `for p in $(pm list packages -3 | sed 's/^package://' | tr -d '\r')` 额外启动 `sed` 与 `tr` 两个子进程，且依赖未加引号的命令替换分词。
   - 改为写入 `$T/pm` 后 `while IFS= read -r p; do ... done < "$PM"`，循环内用 `p=${p#package:}` 与 `$ADGOD_CR` 去尾回车；预估与执行两个分支共用解析逻辑，结束时 `rm -rf "$T"` 清理临时目录；过滤与自跳过语义不变。
2. **残留扫描报告与勾选扫描改用 `installedPackagesInit()`**
   - 原先两处都用 `sed 's/^package://' | tr -d '\r' | sort -u` 再 `cat` 拼成 `ADGOD_INSTALLED`。
   - 新 helper 直接在 shell 中逐行读 `$T/packages`、去掉 `package:` 前缀与尾部 CR、拼成换行包裹的已安装包名列表；成员查询仍是换行定界精确匹配，重复包名不影响结果。勾选扫描独立入口自行定义 `ADGOD_CR`，不依赖 prelude。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_dex2_pm_list_parses_without_sed_or_tr`：`pm` 输出带前缀与 CRLF，预估与执行模式均得到 `STAT=2|0` 且无 `sed`/`tr` 调用；扩展残留报告与勾选扫描测试包装 `sed`/`tr`/`sort` 并使用 CRLF `pm` 输出，断言无这些外部命令调用。
   - `tools/test_code_quality.py` 更新 `pmListLoop` 源码断言。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**53 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 53、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `pm list packages` 与 mksh 验证。

## 第 124 轮（2026-12-19）— 主题 A：显示路径清洗去掉每项命令替换子 shell

### 改动

1. **拆分 `adgod_sanitize` 变量清洗与 `adgod_disp` 输出**
   - 原先恢复/永久删除/勾选删除输出每个路径都用 `$(adgod_disp "$f")`，每个文件都会 fork 一个命令替换子 shell。
   - `displayShFunction()` 新增 `adgod_sanitize()`：把路径清洗到首个换行/回车前并写入 `ADGOD_DISP`；`adgod_disp()` 保留原输出接口（内部调用 `adgod_sanitize`）。
   - 回收站逐条消费（`adgod_consume_index`）与 `deleteSelectedScript` 改为先 `adgod_sanitize "$orig"`/`"$f"`，再在 `echo`/`printf` 中读 `"$ADGOD_DISP"`，不再产生命令替换子 shell；显示截断语义不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_display_sanitize_avoids_subshell_in_consume_and_delete`：生成的恢复/清空/回收站清理/勾选删除脚本均不含 `$(adgod_disp` 且包含 `adgod_sanitize`；原有换行/回车文件名显示回归继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**54 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 54、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 125 轮（2026-12-19）— 主题 A：缓存排行单次 find 跨两个根目录

### 改动

1. **`cacheTopScan` 与 `scanListScript("cachetop")` 合并两个根目录的 find**
   - 原先按 `/data/data` 与 `SD/Android/data` 循环，每个存在的根目录执行一次 `find`，分析报告因此每个根各起一次 `xargs`/`sh`/`du`。
   - 改为单次 `find /data/data 'SD/Android/data' -mindepth 2 -maxdepth 2 ... -print0` 接一个 `xargs -0 -n 256` 批次；缺失的根目录只向 stderr 报错并继续扫描另一个根，候选与 TOP 排序口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_cachetop_batched_du_and_size_filter` 改为断言 1 次 find + 1 次批量 du（原 2 次）；勾选缓存排行测试增加 find 次数断言。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**54 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 54、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `find` 多根目录行为验证。

## 第 126 轮（2026-12-19）— 主题 A：应用缓存清理跨 base 合并为一次 find 与一次批量删除

### 改动

1. **`appCacheScript` 合并 user0 / user_de 两个 base 的扫描与删除**
   - 原先在每个存在的 base 循环内各自 `adgod_find` 一次、`adgod_rm_list` 一次（两次 find、两组 xargs worker）。
   - 改为先在循环内累积所有 base 的 `cache`/`code_cache` 目录，再整个任务执行一次 `adgod_find` 与一次 `adgod_rm_list`；`pm` 为空时 `ls -1 "$base"` 回退与包名校验/自身包跳过逻辑保持不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_app_cache_single_find_per_base_and_guards` 断言两个 base 合计仅 1 次 find。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**54 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 54、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `find` 多路径验证。

## 第 127 轮（2026-12-19）— 主题 A：残留报告批量 du 并保留逐项回退

### 改动

1. **`corpseScan` 报告先收集候选目录，再按 256 个一批执行 `du -sk`**
   - 原先每个疑似残留目录都执行一次 `timeout 10 du -sk`，目录多时子进程线性增长。
   - 改为遍历时只写 `$T/corpse_dirs`，随后 `xargs -n 256 timeout 10 du -sk` 批量测量；输出行数与候选数一致时按顺序读出大小（`exec 3/4` 双文件读取），不一致（超时/不可读）时回退逐项 `timeout 10 du -sk`。归属统计、系统目录/非标准包名跳过、最后修改时间与报告文案、`STAT` 口径保持一致。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_corpse_report_batches_du_across_candidates`（3 个候选仅 1 次 du 且 `STAT=3|总字节` 正确）与 `test_corpse_report_falls_back_when_du_lines_short`（批量输出缺行时逐项回退仍输出正确非零大小）。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**56 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 56、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `timeout`/`xargs` 大目录验证。

## 第 128 轮（2026-12-19）— 主题 A：非回收站删除按批次合并为单次 rm

### 改动

1. **`adgod_rm_list` 非回收站分支每个 xargs 批次只调用一次 `rm -f`**
   - 原先 worker 对每个可删文件执行一次 `rm -f "$f"`，文件多时产生大量 rm 子进程。
   - 改为在 worker 内先按原有 `[ -f ]`/`SKIP_CASE` 筛选，把可删路径存入位置参数并累计数量与体积（大小用数字变量暂存），筛选结束后对整批路径执行一次 `rm -f "$@"`；成功时输出一行 `数量 字节` 供 `adgod_sum` 汇总。
   - 批量 `rm` 失败时（权限/删除竞态）逐项回退：已缺失的文件按已删除计入原大小，其余逐个 `rm -f` 并只统计成功的项，统计口径与逐文件删除一致。回收站分支保持原逻辑。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_rm_list_batches_non_trash_rm_per_worker`：3 个文件仅 1 次批量 `rm -f`，`STAT=3|66` 且文件全部删除。
   - 新增 `test_rm_list_batch_failure_falls_back_per_item`：批量命令被包装器判失败后逐项回退，只删除 2 个成功项，`STAT=2|32`，失败文件保留。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**58 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 58、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android mksh/toybox 验证。

## 第 129 轮（2026-12-19）— 主题 A：数据库优化合并两个数据目录的 find

### 改动

1. **`dbScript` 用一次 `find $bases` 扫描 user0 与 user_de**
   - 原先按 `$bases` 循环，每个存在目录各执行一次 `find`（正常两个 user 目录共两次）。
   - 改为单次 `find $bases -maxdepth 4 ... -print0`；`$bases` 仅来自固定常量，缺失目录只输出 stderr 并继续扫描其余目录。数据库候选集合与后续并行 sqlite 优化口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_sjk_batches_sqlite_workers_and_avoids_tr_trim` 增加 user_de 数据库，断言 `find` 仅 1 次且参数同时包含两个目录，共扫描优化 4 个库。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_sjk_batches_sqlite_workers_and_avoids_tr_trim`：通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 58、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `find` 多路径验证。

## 第 130 轮（2026-12-19）— 主题 A：残留扫描移除独立 grep 包名校验

### 改动

1. **`installedPackagesInit` 在解析循环内记录是否见到 `package:` 行**
   - 原先残留报告与勾选扫描都在 `pm list packages` 后额外执行一次 `grep -q '^package:'`，失败/空输出判断依赖外部 grep 进程。
   - 新增 `ADGOD_HAS_PKG` 标记：解析 `$T/packages` 时检测原始行前缀 `package:`；报告分支在解析后检查该标记，勾选扫描也改为检查该标记，均不再启动 grep。空结果或查询失败的提示、退出码与归属判断口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_corpse_package_validation_uses_shell_without_grep_regex` 改为断言报告/勾选扫描均零次 grep 调用，并增加 `pm` 空输出时两者均非零退出、报告输出失败提示的断言。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_corpse_package_validation_uses_shell_without_grep_regex`：通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 58、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android `pm` 输出验证。

## 第 131 轮（2026-12-19）— 主题 A：重复文件哈希分片直接多文件 sort

### 改动

1. **`hashShards` 去掉 4 次 `cat` 合并与中间 `$T/hashed` 文件**
   - 原先 4 个 worker 分片写完后依次 `cat "$T/hashed.$k" >> "$T/hashed"`，再对合并文件 `sort`。
   - 改为一次 `sort "$T/hashed.0" ... "$T/hashed.3" > "$T/hsorted"`；分片文件在 worker 启动前已全部创建并检查成功，失败仍 `exit 1`，哈希排序与分组口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_dupscan_selection_single_awk_pass_and_special_names` 额外包装 `cat`，断言没有 `cat` 调用，原有重复候选与特殊文件名断言继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_dupscan_selection_single_awk_pass_and_special_names CleanupPerfTest.test_dupscan_report_single_awk_pass`：2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 58、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android toybox 多文件 `sort` 验证。

## 第 132 轮（2026-12-19）— 主题 A：数据库瘦身多库并行

### 改动

1. **`dbVacuum` 执行分支改为 `xargs -P 4` 并行 worker**
   - 原先对 `/data/data/*/databases/*.db` 逐库串行执行 integrity_check、stat、VACUUM、chown、stat，库多时耗时线性累加。
   - 改为 `find /data/data -maxdepth 3 -type f -name '*.db' -print0` 收集候选，再 `xargs -0 -n 32 $adgod_db_par sh -c ...` 每批 32 个库并行（最多 4 个 worker，不支持 `-P` 时自动退串行）。
   - worker 内保持原有语义：跳过自身包、integrity_check 非 ok 跳过并输出原提示、VACUUM 前 stat 大小与属主、成功后 chown、VACUUM 后 stat；每个库输出 `1 释放字节`，最后用 `adgod_sum` 汇总 `STAT=n|b`。跳过提示仍按原有文案输出（并行下顺序不固定）。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_dbvacuum_combines_checkpoint_and_vacuum_in_one_sqlite_call` 包装 `xargs` 并断言请求 `-P 4`，stat 断言改为按数量/格式校验（并行下前后 stat 可能交错）。
   - 新增 `test_dbvacuum_worker_aggregates_released_bytes_and_skips_bad_db`：3 个库中 1 个校验失败，断言只 VACUUM 2 个、输出跳过提示、`VACUUM 2 个数据库，释放 600 字节`、`STAT=2|600`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_dbvacuum_combines_checkpoint_and_vacuum_in_one_sqlite_call CleanupPerfTest.test_dbvacuum_worker_aggregates_released_bytes_and_skips_bad_db`：2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 59、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android sqlite3/toybox xargs 并行验证。

## 第 133 轮（2026-12-19）— 主题 A：勾选删除去子进程与父目录 realpath 缓存

### 改动

1. **`deleteSelectedScript` 用 shell 参数展开替代 `awk` + `cat` 提取候选白名单**
   - 原先每轮先把 `current` 交给 `awk` 过滤 `ADGOD_ITEM_B64` 行写 `allowed`，再 `cat` 读回 shell；现改为一次 shell `while read` 循环，用参数展开拆字段并跳过含多余 TAB 的行，构造 `ADGOD_ALLOWED` 查找串。候选清单非空/空、3 字段校验口径等价。
2. **`selectionPathGuard` 增加父目录 realpath 缓存**
   - 原先每个勾选文件都执行一次 `readlink -f` 校验完整真实路径；调用方已用 `[ ! -L "$f" ]` 排除最终项是链接，因此非链接文件与链接项目都只校验父目录 realpath。
   - 新增 `adgod_selection_parent_real` 按父目录路径缓存结果（与 root realpath 缓存分开），同目录批量勾选只解析一次；缓存只在不成功时不写入，路径越界/链接父目录仍被拒绝。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_delete_selected_checks_allowed_in_shell_without_per_path_grep` 包装 `awk`/`cat` 并断言零调用；`test_delete_selected_caches_root_realpath` 断言 20 个同目录文件 readlink 调用 ≤5 次。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_delete_selected_checks_allowed_in_shell_without_per_path_grep CleanupPerfTest.test_delete_selected_caches_root_realpath`：2 项通过。
- `tools/test_security_safety.py` 9 项、`tools/test_core_logic.py` 32 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 59、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android readlink/shell 参数展开兼容性验证。

## 第 134 轮（2026-12-19）— 主题 A：残留报告批量 stat 修改时间

### 改动

1. **`corpseScan` 报告分支把逐目录 `stat -c %y` 合并为一次 `xargs -n 256` 批量调用**
   - 原先批量 du 后，报告循环仍对每个候选目录执行一次 `stat -c %y` 取最后修改日期。
   - 改为先 `xargs -n 256 stat -c '%y' 2>/dev/null < corpse_dirs > corpse_mtimes` 批量收集；当 du 行数与 stat 行数都与候选数一致时，用 FD 3/4/5 同步读取三个文件（目录/大小/时间）；任一不一致（超时/不可读）时继续走原逐项 du + 逐项 stat 回退，文案与统计口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_corpse_report_batches_du_across_candidates` 包装 `stat` 并断言 3 个候选只调用 1 次 stat；回退测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_corpse_report_batches_du_across_candidates CleanupPerfTest.test_corpse_report_falls_back_when_du_lines_short CleanupPerfTest.test_corpse_report_du_and_date_parsed_in_shell`：3 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 59、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android stat 多参数输出验证。

## 第 135 轮（2026-12-19）— 主题 A：勾选删除复用扫描大小，去除逐项 stat/du

### 改动

1. **`deleteSelectedScript` 复用候选复验阶段的大小**
   - 原先 `ADGOD_ALLOWED` 只保存候选 Base64 路径，删除循环对每个勾选文件执行一次 `stat -c %s`，对每个勾选目录（`corpse`/`cachetop`）再执行一次 `du -sk`；这些大小在 `scanListScript` 的 `ADGOD_ITEM_B64` 记录中已经算好。
   - 改为提取候选清单时同时保存 `路径<TAB>大小`，新增 `adgod_allowed_size` 在 shell 内存中完成成员校验并返回大小；删除分支直接使用该大小计入 `STAT`，不再逐项 stat/du。`brokenlink` 候选大小为 0，仍按原口径计 0 字节。
   - 候选列表缺失、重复项去重、越界/类型校验和失败返回语义不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_delete_selected_reuses_scan_sizes_without_stat_or_du`：勾选 3 个 APK 断言 `STAT=3|55` 且零次 `stat`；勾选 1 个大缓存目录断言删除成功、全程仅扫描阶段 1 次 `du`、零次 `stat`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_delete_selected_reuses_scan_sizes_without_stat_or_du CleanupPerfTest.test_delete_selected_checks_allowed_in_shell_without_per_path_grep CleanupPerfTest.test_delete_selected_caches_root_realpath CleanupPerfTest.test_delete_selected_trash_reuses_one_timestamp`：4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 60、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 136 轮（2026-12-19）— 主题 A：空目录删除按 xargs 批次合并 rmdir

### 改动

1. **`adgod_rmdir_list` 每个 xargs 批次只调用一次 `rmdir`**
   - 原先执行分支在 worker 内对每个目录逐个执行 `rmdir "$d"`，空目录多时会产生大量 rmdir 子进程。
   - 改为 worker 先用原有 `RMDIR_SKIP_CASE`/`WHITE_SKIP_CASE` 过滤，把可删目录累积到位置参数，再调用一次 `rmdir "$@"`；全部成功时输出批次数量。
   - 批量失败（含非空父目录/权限/竞态）时逐项回退：已不存在的目录按本批次已移除计数，其余逐个 `rmdir` 并只统计成功项。新增 `adgod_sum1` 汇总各 worker 的数量输出；预估分支保持只统计不删除。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_empty_script_batches_rmdir_per_xargs_chunk`：6 个空目录只产生 1 次 `rmdir` 调用（携带 6 个路径），输出 `STAT=6|0`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_empty_script_batches_rmdir_per_xargs_chunk`：通过。
- `tools/test_cleanup_perf.py` 空目录/回收站白名单/旧文件相关 4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 61、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android toybox 多参数 `rmdir` 行为验证。

## 第 137 轮（2026-12-19）— 主题 A：base64 快速路径去掉一层命令替换子 shell

### 改动

1. **`adgod_b64` 在支持 `-w 0` 时直接输出编码结果**
   - 原先即使探测到 `base64 -w 0` 可用，也先在函数内部 `$(...)` 捕获输出再 `printf`，调用方再 `$(adgod_b64 ...)` 又套一层子 shell；所有勾选扫描候选/回收站记录编码都多一次 shell fork。
   - 改为支持 `-w 0` 时直接执行 `printf | base64 $ADGOD_B64_OPT`，由调用方命令替换或重定向接收并保留 base64 退出码；不支持 `-w 0` 时保持旧捕获 + `tr -d '\r\n'` 回退与失败传播。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_selection_base64_fast_path_propagates_failure`：探测成功后注入 base64 编码失败，断言勾选扫描非零退出且不输出候选/完成标记；原有 `-w 0` 无 `tr`、无 `-w 0` 回退测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过（long path 无 tr、fallback tr、失败传播、trash list base64 字段、勾选删除复用大小）。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 62、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 138 轮（2026-12-19）— 主题 A：批量删除失败回退去掉逐项 eval

### 改动

1. **`adgod_rm_list` 非回收站分支用大小字符串代替 `eval`**
   - 原先 worker 用 `eval "adgod_s$adgod_n=\$sz"` 为每个文件保存大小，批量 `rm -f` 失败回退时再逐项 `eval` 取回，避免临时文件但每文件都有 shell 解析/赋值开销。
   - 改为把大小按顺序拼进 `adgod_szlist`（数字加空格，路径仍在位置参数中），回退时用参数展开逐个取出，保持批量成功/失败统计口径与删除结果不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_rm_list_batches_non_trash_rm_per_worker` 增加断言生成脚本不含 `eval "adgod_s`；批量成功与失败回退测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 3 项通过。
- `tools/test_code_quality.py` 7 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 62、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 139 轮（2026-12-19）— 主题 A：勾选/报告 worker 每批 256 条记录

### 改动

1. **`selectionWorker`、`oldFile` 报告 worker、`thumbClean` 内部 find 批次、`brokenLinkScan` worker 从 `-n 64` 提高到 `-n 256`**
   - 原先每 64 条候选就启动一个 sh worker 并重复定义协议 helper；大候选集（旧文件、缩略图、失效链接等）产生较多 shell 进程。
   - 改为每批 256 条，记录解析与输出协议不变，xargs 仍会在命令行长度上限前自动拆分。`adgod_rm_list`/`adgod_rmdir_list` 的批次在下一轮调整。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_selection_worker_batches_256_records_per_shell`：100 个候选只启动 1 个 worker shell，全部候选正确输出。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 63、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 140 轮（2026-12-19）— 主题 A：删除与空目录 worker 每批 256 条

### 改动

1. **`adgod_rm_list`、`adgod_rmdir_list`、`adgod_mv_list` 的 xargs 批次从 64/32 提高到 256**
   - 减少大批量删除/移动时的 sh worker 启动次数；回收站模式少启动 worker 也少执行批次内 `date` 时间戳与 flock 加解锁次数。跳过规则、统计口径、失败回退与串行回收站语义不变。
   - 更新 `tools/test_cleanup_perf.py` 对应断言：预估 xargs 使用 `-n 256 -P 4`；70 个回收站文件只启动 1 个 worker、只取 1 次时间戳。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：**63 项通过**。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 63、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android xargs 批次验证。

## 第 141 轮（2026-12-19）— 主题 A：白名单大小写归一化省去无大写路径的 tr 子进程

### 改动

1. **`WHITE_SKIP_CASE` 仅在路径含 ASCII 大写字母时调用 `tr`**
   - 原先每个候选文件/空目录都用 `printf | tr` 把词法路径和真实路径转小写，即使路径本身已全小写也会 fork 两次（`readlink -f` 之外的额外开销）；规则垃圾、空目录和勾选扫描都会走这段逻辑。
   - 改为先用 shell `case` 检查 `[ABCDEFGHIJKLMNOPQRSTUVWXYZ]`；不含大写时直接使用原路径，含大写或真实路径不同且含大写时才执行原 `tr` 归一化。白名单回退分支（`ADGOD_WHITE_NORM` 不可读时）的 `adgod_w`/`adgod_wc` 同样处理，匹配语义不变。
2. **`collectSizes` 回退分支 xargs 批次 64 → 256**
   - 与第 139/140 轮的 256 批次对齐，减少不支持 `find -printf` 设备上逐文件 `stat` 回退的 sh worker 数量。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_whitelist_skips_tr_for_lowercase_paths`：30 个小写候选路径只允许白名单预计算阶段少量 `tr` 调用（≤4 次），输出 `STAT=30|30`。原有大小写不敏感白名单保护测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 64、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android mksh `case` 字符类验证。

## 第 142 轮（2026-12-19）— 主题 A：白名单解析缓存父目录 realpath

### 改动

1. **`WHITE_SKIP_CASE` 同目录候选复用父目录 `readlink -f` 结果**
   - 原先每个候选文件/空目录都执行一次 `readlink -f "$f"` 解析完整路径；批量清理同一目录下的许多文件时，父目录 realpath 重复解析。
   - 改为先按词法父目录缓存 `readlink -f` 结果（`ADGOD_WF_KEY`/`ADGOD_WF_REAL`）：非符号链接条目直接拼父目录 realpath 与文件名；叶子是符号链接时仍执行原 `readlink -f "$f"`；父目录解析失败时退回原路径。大小写归一化、白名单前缀比较和原有删除前独立安全校验不变。
   - 处理根目录与相对路径边界：`/a` 父目录归为 `/`，无斜杠相对路径父目录归为 `.`。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_whitelist_caches_parent_realpath_for_same_directory`：同目录 30 个候选加白名单预计算总计 `readlink` 调用不超过 6 次，输出 `STAT=30|30`。原有白名单大小写、符号链接、根目录缓存和空目录保护测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 6 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 65、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android mksh 变量缓存与 `readlink -f` 行为验证。

## 第 143 轮（2026-12-19）— 主题 A：去掉 TAB/换行常量命令替换子 shell

### 改动

1. **`ADGOD_TAB` 与 `trashListScript` 的换行/回车常量改用字面量**
   - 原先 `trashShellFunctions` 和 `tabVar` 用 `$(printf '\t')` 获取制表符；trash 模式每个删除 worker 启动都会执行 `trashShellFunctions`，每次多 fork 一个子 shell。
   - 改为在生成脚本中直接以单引号字面量赋值 TAB；`tabVar` 仍优先复用已导出的 `ADGOD_TAB`，只在缺失时赋字面量。
   - `trashListScript` 原先用两次 `$(printf '\n.')`/`$(printf '\r.')` 子 shell 取换行与回车，改为复用 `displayShFunction` 已定义的 `ADGOD_LF`/`ADGOD_CR`。
   - 所有记录解析、路径边界判断和协议输出格式不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_shell_tab_and_newline_constants_avoid_printf_subshell`：检查生成脚本不再含这些 `$(printf ...)` 常量，且 `trashlist` 含字面量 TAB 赋值；回收站列表、批次大小回退、时间戳等原有测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 66、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android mksh 字面量换行/回车单引号验证。

## 第 144 轮（2026-12-19）— 主题 A：回收站路径解码用 shell 规范校验替代重编码 fork

### 改动

1. **`adgod_decode_path` 不再调用 `adgod_b64` 重编码验证**
   - 原先解码索引中的 Base64 路径后，还要再执行一次 `$(adgod_b64 "$ADGOD_DECODED")` 与原串比较；每条 V2 索引记录要解码两个路径，列表/恢复/清空时产生额外的 `printf | base64` 子 shell 与进程。
   - 改为纯 shell 检查：非空、只含标准 Base64 字符、长度为 4 的倍数、`=` 只在末尾且最多两个、去掉填充后的长度余数正确；再执行一次 `base64 -d` 并检查退出码与解码结果非空。保留末尾 `.` 哨兵以保住路径中的尾随换行，记录解析与安全校验不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 的 `test_trash_list_reuses_validated_base64_fields` 收紧 `base64` 调用上限（只保留探测 + 2 次解码/记录 + 旧记录输出编码）。
   - 新增 `test_trash_list_rejects_bad_base64_without_reencode`：错误长度与非法字符的 V2 记录被跳过，只对有效记录做两次解码。`test_trash_legacy_warnings.py` 12 项继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 4 项通过；`tools/test_trash_legacy_warnings.py` 12 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 67、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android mksh `${#var}` 算术与 `base64 -d` 退出码验证。

## 第 145 轮（2026-12-19）— 主题 A：勾选协议解码共用 shell Base64 校验

### 改动

1. **抽出 `adgod_b64_valid` 共用校验，`adgod_decode_item` 去掉重编码 fork**
   - 原先 `selectionProtocolFunctions` 的 `adgod_decode_item` 解码候选 Base64 路径后再次调用 `$(adgod_b64 "$ADGOD_DECODED")` 比较原串；`dupscan` 哈希分片对每个候选都要多跑一次 `printf | base64` 子 shell。
   - 把第 144 轮引入的纯 shell 规范 Base64 校验移到 `base64Functions()` 的 `adgod_b64_valid`，`adgod_decode_path` 与 `adgod_decode_item` 共用；`adgod_decode_item` 只做一次 `base64 -d` 并检查退出码与非空结果。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_selection_decode_item_avoids_reencode_fork`：生成脚本含 `adgod_b64_valid` 且不再含重编码比较；`test_dupscan_selection_single_awk_pass_and_special_names` 与 `tools/test_core_logic.py` 协议解码/非法 Base64 测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_core_logic.py CoreLogicTest.test_protocol_decode_item_and_trash_pair_guards` 通过；`tools/test_cleanup_perf.py` 相关 4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 68、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 146 轮（2026-12-19）— 主题 A：空白名单跳过逐候选 realpath/归一化

### 改动

1. **`WHITE_SKIP_CASE` 在白名单文件为空时直接跳过匹配**
   - 原先只要 `ADGOD_WHITE_LIST` 非空（规则垃圾脚本总是指向临时白名单文件），每个候选文件/空目录都会执行大小写检查和父目录 `readlink -f` 缓存解析，再循环读取空白名单文件。
   - 改为先检查可读性（保持不可读时跳过候选的安全语义），再用 `[ -s ]` 判断文件是否非空；为空时不做路径归一化与 realpath 解析。非空白名单的匹配逻辑、缓存与保护语义不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_empty_whitelist_skips_candidate_realpath_checks`：默认空 whitelist 下 20 个候选输出 `STAT=20|20` 且 `readlink` 调用为 0；原有非空白名单大小写/父目录缓存/符号链接/空目录保护测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 6 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 69、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell `[ -s ]` 行为验证。

## 第 147 轮（2026-12-19）— 主题 A：复用重名移动时间戳，白名单预计算跳过小写 tr

### 改动

1. **`adgod_unique_dest` 在每个进程内缓存时间戳**
   - 原先每次目标重名都执行一次 `date +%Y%m%d%H%M%S`；把一批同名文件归档到已有同名文件的目录时，每个文件都多 fork 一个 date。
   - 改为仅在 `adgod_mv_stamp` 为空时取一次时间，序号仍从 0 开始并逐项检查存在性，生成的名字与冲突处理不变。
2. **`trashScript` 白名单预计算仅对含 ASCII 大写的条目调用 `tr`**
   - 与第 141 轮候选路径归一化对齐：全小写白名单条目不执行 `printf | tr`，直接写入归一化文件；大小写混合条目保持原归一化。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_whitelist_precompute_skips_tr_for_lowercase_entries`（全小写白名单零 `tr` 调用）和 `test_mover_reuses_timestamp_for_multiple_collisions`（两条重名文件只调用一次 `date`，旧文件不被覆盖）。原有白名单与归档相关测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 71、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 148 轮（2026-12-19）— 主题 A：合并截图 find 与 cachetop 单次 awk

### 改动

1. **`oldfile` 报告与勾选扫描把两组截图根合并为一次 find**
   - 新增 `selectionFindPair`：两个根目录共用同一判定谓词时一次 `find` 传入两个路径；只要任一目录存在就执行，缺失根的错误被丢弃并继续扫描另一个根。
   - `oldFile` 报告与 `scanListScript("oldfile")` 的 `DCIM/Screenshots`、`Pictures/Screenshots` 改为调用该辅助函数，少启动一次 find 进程。
2. **`cacheTopScan` 过滤与格式化合并为一次 awk**
   - 原先 `du | awk 过滤 | sort | head | awk 格式化` 启动两次 awk；改为 `du | sort -rn | awk 过滤并按同一格式输出 | head -30`，输出字段、阈值（>1024KB）与排名顺序不变。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_oldfile_merges_screenshot_find_roots`：两个截图根只产生一条 find 调用并同时包含两个路径。
   - `test_cachetop_batched_du_and_size_filter` 增加 awk 包装计数，断言只调用一次 awk；原有过滤、排行与勾选测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 72、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android toybox find 多路径行为验证。

## 第 149 轮（2026-12-19）— 主题 A：空目录预估计数按 worker 聚合

### 改动

1. **`adgod_rmdir_list` 预估分支改为每个 xargs 批次输出一次计数**
   - 原先预估模式下 worker 对每个通过过滤的空目录 `echo 1`，管道输出 N 行再由 `wc -l` 统计；空目录很多时产生大量中间行与一次额外 `wc` 进程。
   - 改为 worker 内累计 `adgod_n`，批次结束输出一次计数，再用 shell 函数 `adgod_sum1` 汇总；跳过规则与统计口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_empty_estimate_counts_in_worker_without_wc`：6 个空目录输出 `STAT=6|0` 且不调用 `wc`。原有空目录删除批次测试、白名单预计算测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 4 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0：`test_battery_background` 11、`test_cleanup_perf` 73、`test_code_quality` 7、`test_core_logic` 32、`test_glass_render` ALL PASS、`test_module_installer` 校验通过、`test_security_safety` 9、`test_size_startup` 3、`test_trash_legacy_warnings` 12、`test_ui_details` 78。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 150 轮（2026-12-19）— 主题 A：勾选预估按 worker 聚合，索引记录单子 shell 编码

### 改动

1. **`adgod_rm_list` 预估分支每个 xargs 批次输出一次计数**
   - 原先预估模式 worker 对每个可删文件输出一行 `1 大小`，再由 `adgod_sum` 逐行累加；大目录产生与文件数相同的中间行。
   - 改为 worker 内累计 `adgod_n`/`adgod_b`，批次结束输出一次 `计数 字节数`，沿用 `adgod_sum` 汇总；跳过规则、白名单保护与统计口径不变。
2. **`adgod_write_record` 合并两次 Base64 调用为一次命令替换**
   - 原先分别对目标路径和原路径执行 `adgod_b64` 两次命令替换再拼接记录；改为在同一个 `$(adgod_b64 "$1" && printf TAB && adgod_b64 "$2")` 中完成，少一次子 shell。
   - 合并后校验分隔符存在、两段均非空，任一编码失败返回非零且不输出记录；失败时不会留下半行索引（`adgod_trash_move_locked` 回滚写前记录，文件不移动）。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_rm_list_estimate_aggregates_per_worker`（5 个文件 `STAT=5|15`，脚本只输出聚合计数）和 `test_trash_write_record_failure_leaves_no_partial_index_line`（第二次 Base64 失败时文件保留、索引无残留记录）。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 151 轮（2026-12-19）— 主题 A：数据库/归档/旧文件报告按 worker 聚合计数

### 改动

1. **`dbVacuum` worker 按批次聚合成功数与释放字节**
   - 原先每个成功 VACUUM 的数据库输出一行 `1 释放字节`，再由 `adgod_sum` 逐行读取；改为 worker 内累计 `adgod_n`/`adgod_b`，批次结束输出一次 `n b`，`adgod_sum` 口径不变。
2. **`sjk`（数据库优化）与 `adgod_mv_list`（归档移动）去掉 `wc -l` 逐行计数**
   - 两个 xargs worker 原先每处理成功一项就 `echo 1`，管道接 `wc -l`；改为 worker 内累计 `adgod_n` 并输出一次，外层用 prelude 的 `adgod_sum1` 汇总，少一次 `wc` 进程与大量中间行。
3. **`oldFile` 报告 worker 聚合统计写入**
   - 原先每个旧文件执行一次 `printf "1 大小" >> "$out"`；改为 worker 内累计数量/字节后追加一行到结果文件，`adgod_sum` 汇总口径不变，stdout 报告行保持原格式。
4. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_mover_batches_count_without_wc`（300 个文件跨多个 xargs 批次全部移动，`STAT=300|0`，不调用 `wc`）；`dbvacuum`/`sjk` 用例补充聚合脚本断言与禁止 `wc -l`；`oldfile` 用例补充聚合写入断言。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 152 轮（2026-12-19）— 主题 A：存储分析显示转义快路径与循环内 TAB 常量

### 改动

1. **`adgod_storage_show` 对普通可打印路径跳过 awk 转义**
   - 原先每个一级项目（排名 TOP30 与未完成项）都通过 `printf | awk` 逐字符转义反斜杠/TAB/CR/控制字符；常见路径没有这些字符，仍需每条启动一次 awk。
   - 改为先做 shell `case` 检查：不含反斜杠、TAB、换行、CR 且全部为可打印字符时直接 `printf` 输出；只有特殊路径才走原 awk 慢路径，转义结果不变。
2. **存储分析排名循环去掉 `$(printf '\t')` 命令替换**
   - `while IFS="$(printf '\t')" read ...` 在每轮循环条件中 fork 一次 printf；改为复用 prelude 已导出的 `$ADGOD_TAB` 字面量变量。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 的存储分析用例收紧为普通路径 0 次 awk，并断言脚本不含 `$(printf '\t')`；新增 `test_storage_scan_escapes_special_paths_via_slow_path` 覆盖含反斜杠/TAB/换行路径仍按原转义显示。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 153 轮（2026-12-19）— 主题 A：失效链接扫描跨批次累计计数并去掉 cat

### 改动

1. **`brokenLinkScan` worker 跨 xargs 批次累计**
   - 原先每个 xargs worker 从 0 开始计数并直接覆盖 `$T/n`；输入较多被 xargs 分多批时，最终只保留最后一批数量，且显示上限 50 变成每批各 50。
   - 改为 worker 启动时用 `read` 从计数文件继续累计，每批写回总数；展示上限按全局计数判断；外层最后读取计数文件也改用 `read`，去掉 `cat` 子进程。单批行为与输出格式不变。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过（含强制 `xargs -n 2` 的 55 条失效链接跨批累计、全局仅显示 50 条、有效链接排除）。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 154 轮（2026-12-19）— 主题 A：存储分析去掉每条路径的显示子 shell

### 改动

1. **排名输出与失败记录不再用 `$(adgod_storage_show ...)`**
   - 原先每条排名项和每条未完成路径都通过命令替换调用 `adgod_storage_show`，即使快路径直接 `printf` 也要多一次子 shell。
   - 排名行改为先输出前缀再直接调用 `adgod_storage_show`（函数自带换行）；失败记录改为 `{ printf 前缀 >> fail && adgod_storage_show >> fail; } || 报错`，保留写入失败检测与输出格式；转义慢路径不变。
2. **回归测试**
   - 存储分析用例补充断言：生成脚本不含 `$(adgod_storage_show`；普通路径与特殊路径转义用例继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 155 轮（2026-12-19）— 主题 A：应用占用排行在 shell 内格式化，去掉两处 awk

### 改动

1. **`appTopScan` 用 shell 整数运算格式化 MB**
   - 原先内部/外部两段排行各接一次 `awk`（`$1/1024` + `%8.1f`）；改为每个管道接一个 shell 循环，按与 `%.1f` 一致的舍入（非半数常规舍入、恰好 .5 取偶）计算十分位，再用 `%8s` 输出，宽度与格式不变。
   - `du`、`sort`、`head` 调用与两段输出标题不变，少启动两次 awk。
2. **回归测试**
   - 新增 `test_apptop_formats_in_shell_without_awk`：用固定 `du` 输出校验 `2048` KB 显示为 `   2.0 MB  /data/data/com.alpha.app`，并断言未调用 awk；原双根目录测试继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 156 轮（2026-12-19）— 主题 A：应用缓存排行复用 shell 格式化，去掉 awk

### 改动

1. **抽取 `sizeFormatPipe` 供应用占用排行与缓存排行共用**
   - 应用占用排行继续使用 shell 内 MB 格式化；缓存排行报告原先 `sort -rn | awk (过滤 >1024KB + 格式化) | head -30`，改为复用同一 shell 循环，附加 `-gt 1024` 过滤后再 `head -30`。
   - 输出格式、舍入（.5 取偶）和过滤阈值不变，缓存排行少启动一次 awk。
2. **回归测试**
   - 原 `test_cachetop_batched_du_and_size_filter` 断言改为不调用 awk。
   - 新增 `test_cachetop_report_formats_and_filters_in_shell_without_awk`：固定 du 输出校验 2048KB 显示为 `     2.0 MB`，1024KB 被过滤，且未调用 awk。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 3 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 157 轮（2026-12-19）— 主题 A：大文件 TOP100 在 shell 内分类和格式化，去掉 awk

### 改动

1. **`bigFiles` 去掉末尾 awk**
   - 排序后的 TOP100 表由 shell `while` 逐行读取：保留 `视频/安装包/压缩包/其他` 后缀分类与 `>100MB` 的星标高亮；MB 十分位按 `%.1f` 同样舍入（.5 取偶）；累计 `n`、`b` 并输出同一 `STAT` 行。
   - 新增 `tabVar()` 复用预置 TAB，不新增外部进程。
2. **回归测试**
   - `test_bigfiles_inline_metadata_matches_fallback` 改为同时监视 `stat` 和 `awk`，断言快速路径不启动两者，并校验 `1.1MB [其他]` 输出；快速/回退输出仍完全一致。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关用例通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 158 轮（2026-12-19）— 主题 A：空目录预估计数并行分片

### 改动

1. **`adgod_rmdir_list` 预估分支加入 `-P 4` 自动探测**
   - 与 `adgod_rm_list` 预估分支一致：先探测 `xargs -P 1` 是否可用，可用则 `-P 4` 并行统计过滤后的空目录数，再经 `adgod_sum1` 汇总；只读计数，不影响删除阶段（删除阶段保持串行以维持 `find -depth` 子目录先删语义）。
   - `xargs` 不支持 `-P` 时自动退回串行，输出与计数口径不变。
2. **回归测试**
   - `test_empty_estimate_counts_in_worker_without_wc` 增加生成的预估脚本包含 `xargs -0 -n 256 $adgod_p sh -c 'adgod_n=0; for d` 的断言；相关 3 项空目录/回收站预估用例通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 3 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 159 轮（2026-12-19）— 主题 A：重复文件分组与输出在 shell 内完成，去掉 dupscan 全部 awk

### 改动

1. **`groupSizesScript` 取代 `$T/sized.n` 的 awk 相邻分组**
   - 报告分支与勾选 `dupscan` 原先都对按大小排序后的候选表执行 `awk -F'\t'` 过滤出重复大小（保留整行）；改为共享 shell 函数：逐行 `IFS= read -r` 保留整行，取首个 TAB 前的字段作大小，相邻大小相同且首次重复时补印首行，写入 `$T/cand`。
   - 单独使用 `tabVar()` 导出 TAB 常量，不新增 `printf` 子进程；`adgod_cur` 保留原始整行，路径不被重新拼接。
2. **报告分组输出与勾选候选发射改 shell 循环**
   - 报告末尾 awk 改为 shell 循环：组首哈希前 12 位用参数展开截取，打印组首份与每个重复项，累计 `n`/`b` 后输出同一 `STAT` 行与格式（含 `…`、空格与“字节”后缀）。
   - 勾选分支末尾 awk 改为 shell 循环：相邻哈希相同（跳过每组首份）时输出原有 `ADGOD_ITEM_B64` 记录，解码/校验协议不变。
3. **回归测试**
   - `tools/test_cleanup_perf.py` 的 dupscan 勾选与报告用例收紧为 `awk` 调用数为 0（日志未生成时视为 0 次调用）；特殊文件名（空格/中文/TAB/换行）勾选与报告统计继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 160 轮（2026-12-19）— 主题 A：回收站模式删除按 worker 聚合计数

### 改动

1. **`adgod_rm_list` 回收站分支每个 xargs 批次只输出一次计数**
   - 原先每成功移入回收站一个文件就 `printf "1 0\n"`，再由外层 `adgod_sum` 逐行累加；大目录产生与文件数相同的中间行。
   - 改为 worker 内累计成功数 `adgod_n`，批次结束输出一次 `计数 0`；`adgod_sum` 汇总口径、`STAT`、索引记录与错误处理不变；空批次不输出记录。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 回收站批次测试补充脚本不含逐项 `printf "1 0` 且使用聚合输出的断言。
   - 新增 `test_trash_mode_aggregates_counts_across_workers`：300 个文件跨两个 256 条 worker，校验 `STAT=301|0`（含空目录）、300 个回收站对象与 300 条索引记录。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 161 轮（2026-12-19）— 主题 A：缓存/应用排行在格式化循环内截断，去掉 head 并跳过无效行

### 改动

1. **`sizeFormatPipe` 增加行数上限，匹配行直接计数截断**
   - 原先缓存排行（`sort -rn | shell 格式化 | head -30`）与应用占用排行（`sort -rn | head -20 | shell 格式化`）会为全部 du 条目做 shell 整数格式化，再由 `head` 截断；大缓存设备上多数格式化结果被丢弃。
   - 改为格式化循环内 `adgod_fmtn` 累计已输出条数，达到上限（缓存 30 / 应用 20）即 `break`，并去掉下游 `head` 进程；过滤阈值（>1024KB）、MB 舍入（.5 取偶）、宽度与输出格式不变。
2. **回归测试**
   - 新增 `test_cachetop_and_apptop_cap_rows_in_shell_without_head`：35 个固定 du 条目只输出 30 行，不调用 `head`，脚本不含 `head -30`/`head -20` 且包含 `-lt 30/20 ] || break`。
   - 原有缓存排行过滤、应用排行双根目录与 shell 格式化用例继续通过。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过。
- 串行全部 `tools/test_*.py` 均 rc=0（见本轮提交前回归）。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 162 轮（2026-12-19）— 主题 A：回收站模式预估恢复并行分片

### 改动

1. **`adgod_rm_list` 预估分支在回收站模式下也启用 `-P 4`**
   - 原先 `ADGOD_TRASH=1` 时整个 `adgod_rm_list` 都退为串行（目的是删除阶段避免多个 worker 并行写回收站索引）。但 `ADGOD_EST=1` 的预估分支只读、不写索引，也一起被迫串行。
   - 改为仅在“非回收站模式”或“预估模式”下探测并使用 `xargs -P 4`；回收站删除阶段仍保持串行，索引写入互斥语义不变。默认开启回收站时，一键清理前的预估由 4 个 worker 分片统计文件，输出与 `STAT` 口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_mode_estimate_parallel_while_delete_stays_serial`：300 个文件下，回收站预估使用 `xargs -0 -n 256 -P 4` 且 `STAT=300|300`；随后回收站实际删除仍为串行（无 `-P 4` 调用），`STAT=301|0`，300 个对象入回收站。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_trash_mode_estimate_parallel_while_delete_stays_serial CleanupPerfTest.test_trash_estimate_whitelist_precomputed_and_parallel`：2 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 163 轮（2026-12-19）— 主题 A：白名单预计算导出为 shell 变量，候选检查不再反复读文件

### 改动

1. **`trashScript` 把规范化白名单同时导出为 `ADGOD_WHITE_NORM_VAR`**
   - 原先 `WHITE_SKIP_CASE` 对每个候选文件都 `while read ... done < "$ADGOD_WHITE_NORM"`，重新打开并逐行读取白名单文件，候选多、白名单长时产生大量重复文件读取与 shell 循环开销。
   - 改为在脚本生成时用一条 shell 循环把 `white.lc` 拼成换行分隔的导出变量（超过 8192 字符则放弃导出，保留原文件循环退回，避免环境变量长度限制）。`WHITE_SKIP_CASE` 优先对导出变量做参数切片匹配，其次退回文件循环，最后保留只设置 `ADGOD_WHITE_LIST` 时的兼容分支。
   - `displayShFunction` 导出 `ADGOD_LF`/`ADGOD_CR`，确保 xargs worker 子 shell 内变量循环可用；循环同时处理无换行符的最后一行，避免死循环。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_whitelist_precomputed_exported_as_shell_var`：校验导出变量条件/赋值/导出与 8192 上限；大小写不敏感白名单仍保护 10 个文件、其余 10 个计入 `STAT=10|10`；超过上限的大白名单退回文件循环后仍正确保护。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 5 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 164 轮（2026-12-19）— 主题 A：结果汇总直接读入变量，去掉命令替换子 shell

### 改动

1. **新增 `adgod_read_sum`，所有任务结果汇总不再 `set -- $(adgod_sum ...)`**
   - `adgod_sum` 拆成只读文件的 `adgod_read_sum`（结果放入 `adgod_n`/`adgod_b`）与保持旧接口的 `adgod_sum` 包装。
   - `tailFiles`、`trashScript`、`emptyScript`、`logcatScript`、`imScript`、`oldFile` 报告、`dbVacuum` 共 7 处改为直接调用 `adgod_read_sum` 并读取变量，省去每个任务结束的一次命令替换子 shell 与临时输出解析；`STAT` 口径与显示文本不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_result_sum_reads_without_command_substitution`：校验 `empty`/`logcat`/`wx`/`trash1`/`dbvacuum` 脚本不再包含 `$(adgod_sum ...)`，改为 `adgod_read_sum`；并实际执行 `empty` 任务校验空文件与空目录仍为 `STAT=2|0`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_result_sum_reads_without_command_substitution`：通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 165 轮（2026-12-19）— 主题 A：大文件 TOP100 排序流直接流入格式化循环，去掉 head 与中间文件

### 改动

1. **`bigFiles` 合并 `sort | head > $T/top` 与后续读取循环**
   - 原先先 `sort -rn "$T/sized" | head -n 100 > "$T/top"`，再另开 `while` 循环读 `$T/top` 做分类/MB 格式化/统计；多一个 `head` 进程，且排序结果要写盘再读回。
   - 改为 `sort -rn "$T/sized" | { 循环直接读排序流 }`，循环内计数 `adgod_bn` 达到 100 条即 `break` 并输出同一 `STAT` 行；分类标注、>100MB ★ 标记、MB 四舍六入五取偶、行格式与统计口径不变；`$T/top` 中间文件不再生成。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_bigfiles_caps_rows_in_shell_without_head`：105 个稀疏 1.2MB 文件，校验输出恰好 100 行、`STAT=100|120000000`、脚本文本不含 `head -n 100` 且包含 `-lt 100 ] || break`、`head` 包装器调用数为 0。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py CleanupPerfTest.test_bigfiles_caps_rows_in_shell_without_head CleanupPerfTest.test_bigfiles_inline_metadata_matches_fallback`：2 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 166 轮（2026-12-19）— 主题 A：存储分析 TOP30 去掉 head 与中间文件，循环内按行截断

### 改动

1. **`storageScan` 的 `sort | head -n 30 > $T/top` 改为直接读取 `$T/sorted` 并在循环内截断**
   - 原先排序后先由 `head -n 30` 截断写入 `$T/top`，再单独循环读取；现改为 `sort -rn "$T/sizes" > "$T/sorted" || 失败退出` 后直接循环，`adgod_rows` 统计已读行数，超过 30 行即 `break`，与旧 `head -n 30` 的“只处理前 30 条原始行（含后续解码失败行）”口径一致。
   - 工具预检列表去掉 `head`（不再调用），保留 `timeout du base64 sort awk`。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_storage_scan_caps_top_rows_in_shell_without_head`：35 个一级目录，校验 `一级项目 35/35`、排行只输出 30 行、最小的 5 项不出现、`head` 包装器调用数为 0、脚本含 `-le 30 ] || break` 且工具预检不含 `head`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 存储分析相关 3 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 167 轮（2026-12-19）— 主题 A：残留扫描勾选候选批量 du 并行分片

### 改动

1. **`scanListScript` 的 `corpse` 分支批量 `du -sk` 启用 `-P 4` 自动探测**
   - 与 `adgod_rm_list`/`adgod_rmdir_list`/`dbScript` 一致：先 `printf 'x\n' | xargs -P 1 true` 探测 `-P` 支持，可用则 `xargs -n 256 -P 4 du -sk < corpse_dirs > corpse_sizes`。
   - `du -sk` 每行自带大小与路径，后续只按行数与候选数比对再逐行解析，不依赖行序；行数不足时仍退回逐项 `du`，回退路径与输出口径不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_corpse_scanlist_parallelizes_du_batches`：300 个残留目录跨两个 256 条批次，校验 300 条候选全部输出且 `xargs` 日志包含 `xargs -n 256 -P 4 du -sk`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 残留扫描相关 4 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 168 轮（2026-12-19）— 主题 A：白名单写入合并为一次 printf，减少逐条重定向

### 改动

1. **`trashScript` 白名单预写入由“每条目一行 `printf >> $T/white`”合并为单次 `printf '%s\n' a b ... >> $T/white`**
   - 原先白名单每条都是一条独立 shell 命令并各自打开/关闭 `$T/white`；条目多时启动阶段重定向开销线性增长。
   - 现在生成期收集所有合法（以 `/` 开头且无 NUL）条目作为一次 `printf` 的参数，只重定向一次；写入内容、顺序、过滤规则不变。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_trash_whitelist_prelude_uses_single_printf`：41 条白名单，校验脚本中 `>> "$T/white"` 仅出现 1 次且参数包含受保护路径，运行预估后受保护目录 10 个文件不计入、其余 10 个计入 `STAT=10|10`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 白名单相关 4 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 169 轮（2026-12-19）— 主题 A：缓存排行勾选扫描排序流在 shell 内截断前 30 行，去掉 head

### 改动

1. **`scanListScript` 的 `cachetop` 分支 `sort -k2,2nr "$T/top" | head -30` 改为 shell 循环截断**
   - 排序结果直接流入循环，每输出一行 `adgod_rows` 加 1，达到 30 行即 `break`；不再启动 `head` 进程，输出仍为按大小降序的前 30 条 `ADGOD_ITEM_B64` 记录。
2. **回归测试**
   - `tools/test_cleanup_perf.py` 新增 `test_cachetop_scanlist_caps_rows_in_shell_without_head`：35 个 >1MB 缓存目录，校验恰好输出 30 条候选与 `ADGOD_SCAN_DONE`、脚本不含 `head -30`、`head` 包装器调用数为 0。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 缓存排行勾选扫描相关 3 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 170 轮（2026-12-19）— 主题 A：勾选删除复验合并完成标记检查与候选解析，去掉 grep 与重复读文件

### 改动

1. **`deleteSelectedScript` 把 `grep -Fxq 'ADGOD_SCAN_DONE'` 合并进候选允许表循环**
   - 原先先 `grep -Fxq` 检查完成标记，再另起 `while read` 循环读取同一文件收集 `ADGOD_ALLOWED`，等于两次启动进程/两次读文件。
   - 改为单次 `while IFS= read -r` 循环：`case` 分支同时识别 `ADGOD_SCAN_DONE`（置 `ADGOD_SCAN_COMPLETE=1`）与 `ADGOD_ITEM_B64` 候选行；循环后校验 `[ "$ADGOD_SCAN_COMPLETE" = 1 ] || 报错退出`。完成标记不完整时仍拒绝整批且退出非零，语义不变。
2. **回归测试**
   - 更新 `test_delete_selected_checks_allowed_in_shell_without_per_path_grep`：断言脚本不含 `grep -Fxq`、含 `ADGOD_SCAN_COMPLETE=0`，且 `grep`/`awk`/`cat` 包装器调用数为 0。
   - 新增 `test_delete_selected_requires_complete_marker_in_merged_loop`：移除扫描完成标记输出后，删除脚本非零退出、报“候选复验不完整”，候选文件保留。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 相关 2 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 171 轮（2026-12-19）— 主题 A：存储分析特殊路径转义改为纯 shell 逐字符处理，彻底去掉 awk 依赖

### 改动

1. **`storageScan` 的 `adgod_storage_show` 慢路径由 `awk` 改为 shell 循环转义**
   - 原先异常路径（含反斜杠/TAB/换行/CR/控制字符）通过 `printf | awk` 逐字符转义；现改为纯 shell 循环：用 `${s%"${s#?}"}` 取首字符，依次把反斜杠写为 `\\`、TAB 为 `\t`、LF 为 `\n`、CR 为 `\r`、其余 `[[:cntrl:]]` 写为 `?`，普通可打印路径仍走快速路径直接输出。
   - 快速路径的非打印检测修正为 `*[[:cntrl:]]*`（`[![:print:]]` 在 dash 等部分 sh 上不能正确取反），因此仅含控制字符或连续反斜杠的路径也能正确进入慢路径转义。
   - 工具预检列表去掉 `awk`（`for adgod_tool in timeout du base64 sort`），存储分析不再要求设备存在 `awk`。
2. **回归测试**
   - 更新 `test_storage_scan_escapes_special_paths_via_slow_path`：覆盖单/双反斜杠、TAB、LF、控制字符 `\x01`，断言转义结果正确且 `awk` 调用数为 0、脚本不含 `awk` 与旧工具预检。
   - 更新 `test_storage_scan_caps_top_rows_in_shell_without_head` 的工具预检断言为 `timeout du base64 sort`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 存储分析相关 3 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 172 轮（2026-12-19）— 主题 A：缓存排行勾选扫描 du 批次 4 路并行，worker 输出按 PID 隔离后多文件排序

### 改动

1. **`scanListScript` 的 `cachetop` 分支 `xargs` 启用 `-P 4` 自动探测**
   - 先 `printf 'x\n' | xargs -P 1 true` 探测，可用则 `xargs -0 -n 256 -P 4 sh -c worker sh "$T"`，把每批 256 个缓存目录的 `du -sk` 分片并行执行。
   - worker 接收 `$T`（`tdir`）并把 `ADGOD_ITEM_B64` 行追加到各自 `$tdir/top.$$`；预建空 `top.base` 保证无缓存目录时 glob 仍有效，最终 `sort -k2,2nr "$T"/top.*` 多文件合并排序，既保持每行完整不被并行输出交错，也省去中间 cat；排序流仍按原逻辑截断前 30 行。
2. **回归测试**
   - 更新 `test_cachetop_scanlist_caps_rows_in_shell_without_head` 的排序断言为 `sort -k2,2nr "$T"/top.*`。
   - 新增 `test_cachetop_scanlist_parallelizes_du_batches`：校验脚本使用 `sh "$T"` 与 `>> "$tdir/top.$$"`、输出候选完整且 `xargs` 日志包含 `xargs -0 -n 256 -P 4 sh -c`。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py` 缓存排行勾选扫描相关 4 项通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 173 轮（2026-12-19）— 主题 F/E：一键清理批量脚本共享前奏只输出一次

### 改动

1. **`runAllScript` 提取所有任务共享的公共前奏，在父 shell 只定义一次**
   - 原先 `runAllOnce` 把每个任务的完整脚本（含 `prelude` 的全部公共函数、回收站初始化、白名单变量初始化）各自塞进 `( ... )` 子 shell；一键勾选多项时同一份数 KB shell 被重复解析 N 次。
   - 新增 `sharedBatchPrelude`：仅当所有脚本都以 `ADGOD_LF=` 开头、共享到 `ADGOD_EST=0; ADGOD_TAG=''; ` 前缀、且该前缀包含 `adgod_read_sum()`（确认是 Cleaner 公共前奏）时，把这段前缀提到父 shell 输出一次，各任务子 shell 只保留任务正文；逐任务子 shell 隔离、退出码回传与继续执行语义不变。测试用的普通脚本不满足条件，行为不变。
2. **回归测试**
   - `tools/test_core_logic.py` 新增 `test_run_all_hoists_shared_prelude_once`：用真实 `empty` 与 `system` 脚本生成批量脚本，校验 `adgod_read_sum()` 只出现 1 次、批量脚本比两份脚本拼接更短，并在沙盒执行验证两项任务都完成且空文件清理统计正确。

### 验证结果

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_core_logic.py CoreLogicTest.test_run_all_hoists_shared_prelude_once CoreLogicTest.test_run_all_reports_child_failures_and_continues`：通过，退出码 0。
- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 174 轮（2026-12-19）— 主题 A/F：脏块整理 sysfs dirty_segments 读取改 shell read

### 改动

1. **`fstrimScript` 的 dirty_segments 读取由 `cat` 命令替换改为 shell `read`**
   - 原 `dirty=$(cat "$f")` 每个 sysfs 文件起一个 cat 子进程；现用 `read -r dirty < "$f"` 直接读入，失败时置空，仅在非空时 break；语义与 toybox/GNU cat 一致，无效值仍按空处理并照常执行 GC。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。未做真机 Android shell 验证。

## 第 175 轮（2026-12-19）— 主题 E：safeGlobPath 正则预编译

### 改动

1. **`safeGlobPath` 的字符集校验改为复用预编译 `Pattern`**
   - 原每次调用 `p.matches(...)` 重新编译正则；新增 `SAFE_GLOB_PATTERN` 静态 final，调用改为 `SAFE_GLOB_PATTERN.matcher(p).matches()`，语义与原正则完全一致，仅减少重复编译开销。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 176 轮（2026-12-19）— 主题 E：parseStats 正则预编译

### 改动

1. **`parseStats` 的统计行正则改为静态预编译 `STATS_LINE_PATTERN`**
   - 原每次调用 `Pattern.compile(...)`；现复用静态 final Pattern，语义不变，减少重复编译。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 177 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 零分配扫描

### 改动

1. **`hasUnsafePathComponents` 改为单遍字符扫描**
   - 原 `s.split("/")` 为每个路径分配字符串数组；现直接扫描字符并识别 `.`/`..` 组件与 `//`，语义不变，减少分配与 GC 压力。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 178 轮（2026-12-19）— 主题 E：val 配置读取零 split

### 改动

1. **`val` 由 `replace+split` 改为按换行单遍扫描**
   - 原 `text.replace("\r","").split("\n")` 为整个配置分配字符串数组；现用 `indexOf('\n')` 循环切片，保留全角等号兼容与注释跳过语义，减少分配。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 179 轮（2026-12-19）— 主题 E：readList 配置读取零 split

### 改动

1. **`readList` 由 `replace+split` 改为按换行单遍扫描**
   - 保留开启/开关短路、`-` 前缀剥离与空行/注释/等号行跳过语义，减少配置解析分配。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 180 轮（2026-12-19）— 主题 E：norm 尾斜线剥离零 substring 循环

### 改动

1. **`norm` 改为计算尾斜线位置后单次 substring**
   - 原 `while endsWith("/")` 每轮创建新字符串；现从尾部扫描非斜线位置，单次切片，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 181 轮（2026-12-19）— 主题 E：isAnalysisTask 预计算集合

### 改动

1. **`isAnalysisTask` 改为查询静态 `ANALYSIS_TASK_IDS` 集合**
   - 原每次遍历 `TASKS`；新增 static 初始化块预计算分析任务 id 集合，查询 O(1)，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 182 轮（2026-12-19）— 主题 E：selectionRoot 组件扫描与正则预编译

### 改动

1. **`selectionRoot` 的路径组件校验改为单遍字符扫描**
   - 原 `path.split("/")` 分配数组；现直接扫描 `.`/`..`/`.adgod-trash` 组件，语义不变。

2. **corpse/cachetop 相对路径正则预编译为 `SELECTION_CORPSE_PATTERN`/`SELECTION_CACHETOP_PATTERN`**
   - 原每次 `.matches(...)` 重新编译；现复用静态 Pattern。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 183 轮（2026-12-19）— 主题 E：isSelectable 预计算集合

### 改动

1. **`isSelectable` 改为查询静态 `SELECTABLE_TASK_IDS` 集合**
   - 原七次字符串比较；新增静态 HashSet，查询 O(1)，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 184 轮（2026-12-19）— 主题 E：sortScript 规则解析零 split

### 改动

1. **`sortScript` 规则读取由 `split("\\n")` 改为按换行单遍扫描**
   - 保留空行/注释跳过、`|`/全角 `｜` 与空白分隔双格式、安全路径校验；空白拆分改为字符扫描，减少分配。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 185 轮（2026-12-19）— 主题 E：AdgodScheduler 配置解析与时间拆分零 split

### 改动

1. **`configValue` 由 `split("\\n")` 改为按换行单遍扫描**
   - 保留注释跳过与全角等号兼容。

2. **`nextTrigger` 的 `"H:mm"` 拆分由 `split(":")` 改为 `indexOf(':')`**
   - 避免为短字符串分配数组。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 186 轮（2026-12-19）— 主题 E：RootShell PATH 拆分零 split

### 改动

1. **`resolveExecutable` 的 `PATH` 拆分由 `split(":")` 改为 `indexOf(':')` 循环**
   - 避免为环境变量字符串分配数组。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 187 轮（2026-12-19）— 主题 E：escape 单遍扫描

### 改动

1. **`escape` 由 `String.replace` 改为单遍 `indexOf` + `StringBuilder`**
   - 仅在存在单引号时构建结果，减少无引号路径的分配。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 188 轮（2026-12-19）— 主题 E：timeoutFor 预计算集合

### 改动

1. **`timeoutFor` 改为查询静态 `TIMEOUT_240_TASK_IDS`/`TIMEOUT_180_TASK_IDS` 集合**
   - 原多组字符串比较；现 O(1) 查询，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 189 轮（2026-12-19）— 主题 E：AdgodScheduler nextTrigger 时间校验预编译

### 改动

1. **`nextTrigger` 的时间格式校验由 `String.matches` 改为预编译 `Pattern`**
   - 原每次调用重新编译正则 `[0-9]{1,2}:[0-9]{2}`；现为静态 `TIME_PATTERN`，查询复用。
2. **`nextTrigger` 的 `hhmm.trim()` 去重**
   - 原校验与解析各 trim 一次；现先 trim 一次再校验与解析。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 190 轮（2026-12-19）— 主题 E：Dex2oat 配置校验正则预编译

### 改动

1. **`dex2Script` 的编译应用配置校验由 `String.matches` 改为预编译 `DEX2_APPS_PATTERN`**
   - 避免每次生成脚本重新编译正则，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 191 轮（2026-12-19）— 主题 E：RootShell.quote 单遍扫描

### 改动

1. **`RootShell.quote` 由 `String.replace` 改为单遍 `indexOf` + `StringBuilder`**
   - 无单引号路径直接包装，避免整串扫描与中间字符串；语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 192 轮（2026-12-19）— 主题 E：isWhite 长度早退

### 改动

1. **`isWhite` 对白名单条目按长度早退**
   - 白名单条目长度大于候选路径时不可能前缀匹配或相等，直接跳过，减少无谓的 `toLowerCase`/`startsWith`。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 193 轮（2026-12-19）— 主题 E：BootReceiver handlesAction 预计算集合

### 改动

1. **`handlesAction` 改为查询静态 `HANDLED_ACTIONS` 集合**
   - 原四次字符串比较；现 O(1) 查询，语义不变（含 null 守卫）。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 194 轮（2026-12-19）— 主题 E：AdgodScheduler onAlarm 索引预计算

### 改动

1. **`onAlarm` 由线性扫描 SCHEDULE 改为查询静态 `SCHEDULE_INDEX` 映射**
   - 未知 id 早退；语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 195 轮（2026-12-19）— 主题 E：ScheduleReceiver titleOf 预计算映射

### 改动

1. **`titleOf` 改为查询静态 `TASK_TITLES` 映射**
   - 原线性扫描 Cleaner.TASKS；现 O(1) 查询，语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 196 轮（2026-12-19）— 主题 E：Cleaner 配置解析回车符单遍剥离

### 改动

1. **`sortScript` / `val` / `readList` 的 `replace("\\r", "")` 改为 `stripCr`**
   - 无回车时直接返回原串，避免整串扫描与中间字符串；语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 197 轮（2026-12-19）— 主题 E：AdgodScheduler configValue 回车符单遍剥离

### 改动

1. **`configValue` 的 `replace("\\r", "")` 改为 `stripCr`**
   - 无回车时直接返回原串，避免整串扫描与中间字符串；语义不变。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。
