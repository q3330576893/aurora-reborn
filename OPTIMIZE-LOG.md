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

## 第 86 轮（2026-12-18）— 主题 A/H：扫描内联大小与有界并行 SHA-256

### 调研

- 并行子代理（均开 max 推理）：`s3-tests`（openminds）返回 8 条断言设计（含 `sha256sum` 并发 2..4、换行/TAB/反斜杠路径、`find -printf` 回退逐字节一致、哈希失败不得输出完成标记、候选消失仍跳过）；`s1/s2/s4/s5` 因本地服务 429/403 超时或无有效返回，结论由主代理直接读源码核实。
- **fclones**（`~workspace/adgod-codex-loop/research-r86/fclones`，MIT，commit `a74f90d`）：`fclones/src/group.rs:1221-1250` 分阶段按「大小 → 路径/inode 去重 → 前缀采样 → 后缀采样 → 全文哈希」逐级缩小候选；`hasher.rs:246-286` 哈希前按 `FileMetadata` 快照做缓存键，文件不存在（NotFound）返回 None 跳过；`semaphore.rs` 用计数信号量限制同时打开的文件数；`build.rs/group.rs` 多线程排序与处理。借鉴「先按大小筛掉唯一项、再做有界 4 路并行哈希、单文件失败/消失不扩大结论」，不复制 Rust 实现，也不引入前缀/后缀额外读盘（Android 共享存储小文件场景收益未测）。
- **SD Maid SE**（`48f4871`，GPL-3.0 仅阅读）：`ChecksumSleuth.kt:66-128` 先按 size 分桶并只保留 size>=2 的桶，`flatMapMerge` 并发读取（`DEFAULT_CONCURRENCY`），单个文件读失败记录后跳过；`Hasher.kt:10-30` 8KB 缓冲流式 SHA-256。借鉴「只对同大小候选哈希、逐文件失败不影响整批语义、有界并发」，不移植协程/字节实现。
- **toybox 源码核对**（`research-repo-wb/toybox`，仅阅读）：`toys/posix/find.c:598-663` 支持 `-printf` 的 `%s`（`st_size`）、`%p`（路径）与 `unescape2` 的 `\0` 转义；`toys/other/stat.c:179-192` 逐参数输出；`toys/posix/xargs.c` 支持 `-0` 与 `-P`。因此内联大小改走 `find -printf 'S%s\t%p\0'`，不支持时保留 `-print0` + `stat` 回退；每脚本只探测一次并缓存，探测不依赖 find 退出码（不可读子目录也会非零）。

### 改动

- `Cleaner.java` 新增 `findPrintfProbeFunction()`、`tabVar()`、`collectSizes()`、`hashShards()`、`selectionRecordSplit()`；`find -printf` 能力按脚本缓存到 `ADGOD_PF`，不做环境导出；探测命令只 `-maxdepth 0` 读根目录，不支持 `-printf` 时所有路径回退旧 `stat` 口径。
- `scanListScript(apkclean/oldfile/logfiles/dupscan)` 的候选记录支持 `S%s\t%p\0` 内联大小，工作线程直接用 `$sz` 发协议，**不再为每个候选 fork 一次 `stat`**；回退路径仍逐文件 `stat`，输出与快路径一致。NUL 分隔保留 TAB/换行/反斜杠文件名，Base64 协议不变。
- `dupScan` 报告与勾选分支改为至多 4 路后台 shard 并行 `sha256sum < file`：候选表非空才启动 4 个 worker，各自处理 `行号 % 4 == k`，逐个 `wait` 检查退出码，合并后统一排序，分组与 `STAT` 与串行版逐字节一致；去掉逐行 `IFS=$(printf '\t')` fork 与 `cut -d' '` fork；`sha256sum` 对仍存在可读文件失败时整批非零退出（不回 `SCAN_DONE`/`STAT`），文件在扫描间隙消失仍按旧语义跳过；worker 子 shell 重置信号 trap，父 shell 中断时 `kill` 全部 worker，报告分支失败前清理临时目录。
- `bigFiles` 改用 `collectSizes` 内联大小后 `sort -rn | head`，省掉每文件 `stat`；输出与回退路径一致。
- `test_cleanup_perf.py` 新增 7 项契约：内联大小零 `stat`/探测一次、拒绝 `-printf` 回退与逐字节一致、三根共用一次探测、dupscan 快/回退一致且无 `stat`/`cut`、哈希失败失败关闭、分片写失败失败关闭、大文件内联/回退一致。

### 验证

- 串行全部 12 个 `tools/*.py` 均 rc=0：169 项 unittest（UI 76），glass ALL PASS、installer `--check` 通过；`git diff --check` 通过。
- 宿主机合成树（40 个 >1MB 文件，wrapper 计数，仅代表宿主调用次数与墙钟非手机性能）：
  - `dupscan scanlist`：baseline 739ms（`stat` 40、`cut` 40、`sha256sum` 40）→ current 605ms（`stat` 0、`cut` 0、`sha256sum` 40，4 路并行），输出逐字节一致。
  - `bigfiles script`：baseline 133ms（`stat` 40）→ current 20ms（`stat` 0），输出逐字节一致。
- 无 Android 编译与真机 toybox/超时/中断验收：本轮是脚本源码与宿主沙盒回归，不能证明 toybox `find -printf '\0'` 与真机并发 I/O 行为；未改版本、不发包、不 push。

### 后续

- `adgod_rm_list` 预估与删除仍逐文件 fork `stat`（文件清理主路径），可评估用 `find -printf` 内联大小或批量 `stat` 降到每批一次。
- `trashScript` 的 `Android/data/*/cache` 广扫与 blacklist 显式 cache 根重叠，预估模式会重复计数，真实删除第二次因文件已不存在而跳过；下一步应统一去重候选或跳过被广扫覆盖的显式根。

## 第 87 轮（2026-12-18）— 主题 A/H：清理清单按批统计大小，消除逐文件 stat

### 调研

- 接续第 86 轮对 fclones/MIT `group.rs`、SD Maid SE `ChecksumSleuth.kt` 的阅读，以及 toybox `toys/other/stat.c:179-192`（多文件参数逐行输出）与 `xargs.c` 的 `-0 -n 64 -P 4` 语义：清理主路径 `adgod_rm_list` 仍对每个候选 fork 一次 `stat`；toybox `stat -c %s -- FILE...` 支持一批文件输出逐个大小行，可用输出行数等于参数数做对齐守卫，失配时回退旧逐文件口径。
- 并行子代理（max 推理） `r87-review/r87-trash-dedupe/r87-next` 已启动，用于审查本轮批量 stat 与下一轮候选去重/空目录扫描；本轮实现与断言先由主代理根据既有沙盒工具完成。

### 改动

- `Cleaner.java` 新增 `rmListBatchBody(boolean estimate)`：每批 xargs 64 个文件先用一次 `stat -c %s -- "$@"` 写入临时文件 `$T/sz.$$`，用 `awk END{print NR}` 校验行数严格等于参数个数；对齐时逐行读取大小并与位置参数 `shift` 消费，失配（文件在扫描后消失、`stat` 不支持批量或选项、无输出）时回退原逐文件 `stat`/`wc -c` 口径。
- `adgod_rm_list` 预估分支与永久删除分支改用 `ADGOD_RM_TMP="$T" xargs ... rmListBatchBody(...)`；回收站分支保持原样（不调用 stat、每批一次 `date`、串行/现有的锁与索引写入路径不变），`SKIP_CASE`/白名单继续在大小输出/删除前执行，统计字节口径不变。
- 批量路径临时文件按 worker PID 隔离并在批结束时删除；`SKIP_CASE` 中 `continue` 仍位于 while/for 循环内，未引入函数内 continue 语义差异。
- `test_cleanup_perf.py` 新增 3 项契约：130 个文件预估只需 3 次 `stat`（ceil(130/64)）且 `STAT` 字节准确、130 个文件删除同样 3 次且结果与预估一致、批量 stat 失败时回退逐文件 1 次批量失败 + 3 次逐文件且统计仍正确。

### 验证

- 新契约先在 HEAD（第 86 轮）复现失败：旧实现 130 文件分别调用 130 次 `stat`，回退测试仅 3 次无批量尝试；实现后通过。
- `test_cleanup_perf.py`：25 项全部通过；待本轮结束前串行执行全部 12 个 `tools/*.py` 回归。
- 未做 Android/toybox 真机验收；批量 `stat` 的 `--` 支持与 `awk` 依赖与仓内现有脚本一致。未改版本、不发包、不 push。

### 后续

- `trashScript` 的广扫与显式黑名单/内置根重叠导致预估重复计数；下一轮做候选去重或覆盖根剪枝。
- `emptyDirScript` 最多 3 次全存储 `find`，可评估一次 `-depth -empty` 收集后循环删除或利用删除后目录状态减少遍历。

## 第 88 轮（2026-12-18）— 主题 C/A：规则垃圾候选去重，预估与删除口径一致

### 调研

- 并行子代理 `r87-trash-dedupe`（jarvisai2，max 推理，exit=0）确认重复来源：`trashScript` 的无条件 `Android/data/*/cache`、`*/files/cache` 广扫与黑名单显式 cache 根重叠；`blacklist.md` 中 `.thumbnails`/`.trash`/`LOST.DIR` 已由 Java 侧 `junk.contains(e)` 去重；建议「拆分扫描根」或 `LC_ALL=C sort -z -u`，两者都保留 `-print0`/`xargs -0`/白名单检查，不能用换行分隔的 `sort`/`awk`。另两路 `r87-review`/`r87-next` 因本地服务 429/403 未返回结论。
- 核对 toybox `toys/posix/sort.c:10,305,390`：支持 `-z` 零字节分隔与 `-u` 去重（`-z` 下输出仍用 NUL 终止），GNU 宿主亦支持；排序会打乱 `find -depth` 顺序，因此只对文件候选表 `$L` 去重，不碰空目录表 `$L2`。
- 去重并非无条件执行：Java 侧 `trashNeedsDedupe(junk)` 检测「显式 Android/data cache 子树根」「非通配父/子根」「通配根与其匹配前缀/多通配」三类重叠，无重叠配置（如空黑名单）不增加 `sort` 进程与临时文件。

### 改动

- `Cleaner.java` 新增 `isAndroidDataCacheRoot()`、`firstWildcard()`、`trashNeedsDedupe()`；`trashScript` 在两次 `find` 收集完文件候选后，仅当检测到可能重叠时执行 `LC_ALL=C sort -z -u "$L" > "$T/lst.u" && mv -f ... || rm -f`，失败时保留原列表（旧行为，实际删除仍先验 `[ -f ]`），成功则候选精确去重并保留 TAB/换行/反斜杠文件名。
- 空目录扫描、根列表、白名单过滤、`SKIP_CASE` 与回收站路径未变；显式 cache 根仍保留在 `roots` 参与空目录清理（新契约锁定）。
- `test_cleanup_perf.py` 新增 4 项契约：cache 显式根与广扫重叠时预估/实际均为 `STAT=4|32` 且内容保留标记；嵌套黑名单根预估/实际均为 `STAT=2|7`；无重叠配置脚本不包含 `sort -z -u`；显式 cache 根的空子目录仍被清理（`STAT=1|0`）。

### 验证

- 新契约先在 HEAD（第 87 轮）复现失败：重叠/嵌套测试找不到 `sort -z -u` 且旧预估会重复计数；实现后 29 项 `test_cleanup_perf.py` 全部通过。
- 待本轮提交前串行执行全部 `tools/*.py` 回归（完成后日志状态以提交前结果为准）。
- 无 Android/toybox 真机验收；`sort -z -u` 来自 toybox 源码确认，未在设备上验证大候选表排序内存/耗时。未改版本、不发包、不 push。

### 后续

- 空目录表 `$L2` 在嵌套黑名单根下仍可能重复计数（本轮未排序以保留 `find -depth` 深度优先顺序）；后续可在 Java 侧剪枝被父根覆盖的子根或改用深度稳定的去重方式。
- `oldFile` 报告仍逐文件 `stat` 并逐项打印，可接入第 86 轮内联大小/批量统计；`emptyDirScript` 三轮全存储 `find` 仍可优化。

## 第 89 轮（2026-12-18）— 主题 A/C/H：报告扫描内联大小与失效链接分批计数/防伪造

### 调研

- 接续第 86 轮 toybox `find.c:598-663` 的 `-printf %s/%p` 能力与第 87 轮批量统计，核对报告类扫描：`oldFile` 仍先 `find -print0` 再用 xargs 逐文件 `stat`；`brokenLinkScan` 用未限批的 `xargs` 且每批覆盖 `$T/n`（多批时只保留最后一批计数）、显示路径未清洗换行，可伪造 `STAT=n|b` 行影响 `parseStats`。
- 无新增外部依赖；本轮未启动成功的新调研子代理（上轮多路 429/403），由主代理直接核对现行脚本与测试夹具。

### 改动

- `collectSizes` 增加 `append` 重载：支持把多段 `find -printf` 或回退 `-print0 + stat` 结果追加到同一 `$T/sized`，不覆盖前一段。
- `oldFile` 报告改用 `collectSizes` 收集 Download 与两个截图目录，一次 `awk -F'\t'` 同时输出人类可读行与 `$R` 的 `1 <字节>` 计数，不再逐文件 `stat`；保留 `printf "%s 字节  %s\\n"` 输出合同，快/回退路径输出逐字节一致。
- `brokenLinkScan` 改为 `xargs -0 -n 64` 固定批次，每批把本批计数追加到 `$T/n`，最后用 `awk` 求和，修复多批计数被覆盖；显示上限 50 改为跨批次共享 `$T/shown` 计数；显示路径经 `adgod_disp` 清洗换行/回车，避免文件名伪造 `STAT=` 行；清理逻辑仍只报告不删除。
- `test_cleanup_perf.py` 新增 3 项契约：`oldFile` 零 `stat` 且快/回退输出一致、强制分 3 批的 7 个失效链接总计 `STAT=7|0` 且展示 7 行、60 个（含换行伪造名）只展示 50 行且仅产生一行 `STAT=60|0`。

### 验证

- 新契约先在 HEAD（第 88 轮）复现失败：`oldFile` 逐文件 `stat`、分批强制时 `STAT=1|0`、伪造名产生额外 `STAT=99|99` 行；实现后 `test_cleanup_perf.py` 32 项全部通过。
- 提交前串行执行全部 `tools/*.py` 回归并确认 rc=0。
- 无 Android/toybox 真机验收；未改版本、不发包、不 push。

### 后续

- `corpse` 扫描（报告与勾选列表）仍逐目录 fork `grep -Fxq`/`grep -Eq` 做已安装包匹配与包名校验，可改为一次构造内存查找表 + shell case 校验，减少数百次进程创建。
- `emptyDirScript` 最多 3 轮全存储 `find` 仍可优化，且嵌套黑名单根的 `$L2` 空目录计数待处理。

## 第 90 轮（2026-12-18）— 主题 A/C/H：残留扫描改用内存包名表与内建校验

### 调研

- 结合第 87/89 轮对清理引擎热点的排查：`corpseScan` 与 `scanListScript("corpse")` 对 Android/data、Android/obb、/data/data 的每个包目录分别 fork `grep -Eq` 校验包名与 `grep -Fxq` 查已安装表；目录多时进程开销明显；报告还需逐目录 `awk` 提取 `du` 字节与 `cut` 截断修改日期。
- 使用 POSIX `case` 模式（字符集、首尾点、连续点、至少一个点）与 `|pkg|` 分隔的 shell 变量查表替代逐目录外部分进程；与旧正则 `^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$` 等价。保持 `pm list packages` 失败时 fail-closed，不改变报告/勾选权限模型。

### 改动

- `corpseScan` 报告：安装包列表改为 `installed="|...|"` 内存字符串一次构造；包名校验改为 `case` 内建检查，已安装匹配改为 `case "$installed" in *"|$pkg|"*)`；删除逐目录 `grep -Eq`/`grep -Fxq`；`du -sk` 字节用 `${usage%%[!0-9]*}` 提取、`stat -c %y` 日期用 `${mt%% *}` 提取，去掉逐目录 `awk`/`cut` fork。
- `scanListScript("corpse")` 同样改为内建包名校验与 `installed` 内存匹配，`du -sk` 去掉 `cut`；仍输出当前真实候选并用 Base64 协议，不改变删除时的复验/根路径白名单。
- `test_cleanup_perf.py` 新增 2 项契约：报告在 12 个测试目录下仅调用 1 次 `grep`（初始 `^package:` 守卫）、匹配/系统/非标准/残留计数正确且不出现 `grep -Fxq`/`grep -Eq`；勾选列表仅保留有效未安装包且同样只 1 次 `grep`。

### 验证

- 新契约先在 HEAD（第 89 轮）复现失败（脚本含逐目录 grep 且 `grep` 调用超额）；实现后 `test_cleanup_perf.py` 34 项通过。
- 提交前串行执行全部 `tools/*.py` 回归 rc=0。
- 无 Android/toybox 真机验收；未改版本、不发包、不 push。

### 后续

- `emptyDirScript` 最多 3 轮全存储 `find`、嵌套根 `$L2` 去重仍待处理。
- `cachetop` 勾选列表仍逐目录 `du -sk | cut`，可同法去掉 `cut` 并把 `du` 批量合并。

## 第 91 轮（2026-12-18）— 主题 A/H：去掉 du 管道中的 cut 子进程

### 调研与改动

- 清理所有 `du -s... | cut -f1` 管道：`adgod_consume_index`、`trashListScript`、`scanListScript("cachetop")`、`deleteSelectedScript` 目录分支改用 `usage=$(du ...); sz=${usage%%[!0-9]*}` 的 shell 参数展开，省掉每个对象/目录一个 `cut` 进程；大小校验仍为纯数字否则归零或跳过，口径不变。
- 全仓不再存在 `| cut -f1` 管道；未改回收站索引/恢复与勾选删除授权。
- `test_cleanup_perf.py` 新增 1 项契约：cachetop 勾选列表与删除目录（含 Base64 授权）均不调用 `cut`，选中项与 `STAT=1|<字节>` 正确、目录删除成功。

### 验证

- 新契约先在 HEAD（第 90 轮）失败于源码仍含 `| cut -f1`；实现后 35 项 `test_cleanup_perf.py` 全部通过。
- 提交前串行运行全部 `tools/*.py` 确认 rc=0。
- 未改版本、不发包、不 push；无真机验收。

### 后续

- `adgod_b64`/`adgod_emit_item` 仍每次 `base64 | tr -d '\r\n'`；toybox 支持 `base64 -w 0`，可做能力探测后去掉 tr 子进程并回归换行长路径。
- `emptyDirScript` 多轮全存储 `find` 与嵌套根 `$L2` 计数仍待处理。

## 第 92 轮（2026-12-18）— 主题 A/H：base64 -w 0 快路径跳过 tr 子进程

### 调研与恢复

- 接手工作区未提交半成品（`Cleaner.java`、`tools/test_cleanup_perf.py`）：`ADGOD_B64W` 能力探测 + `adgod_b64`/`adgod_b64_enc` 改走 `base64 -w 0`，`tr` 仅在回退路径使用；`dupScan`/`cachetop` 已接入；`trashScript` 空白名单直接导出空变量、不再创建 `$T/white` 临时文件。先审查 diff 与既有 35 项契约，确认候选协议/索引格式/统计口径不变。
- toybox `base64` 支持 `-w 0`（无换行）；GNU 宿主同样支持。探测命令 `printf '%080d' 0 | base64 -w 0` 期望 108 字符（81 字节的 Base64），长度不符即判定不支持并回退 `base64 | tr -d '\r\n'`；探测结果 `ADGOD_B64W` 导出给 xargs 子壳，每个脚本只探测一次。
- 补完遗漏：`storageScan` 仍逐路径 `base64 | tr -d '\r\n'`；抽出 `base64Probe()` 让 `trashShellFunctions`、`selectionTmpInit`、`storageScan` 共用同一探测；`storageScan` 新增 `adgod_storage_b64()` 走快/回退路径。

### 改动

- `Cleaner.java` 新增 `base64Probe()`；`trashShellFunctions()`、`selectionTmpInit()` 改用它；`storageScan()` 加探针与 `adgod_storage_b64()`，顶层目录路径编码不再每项 fork `tr`。
- `trashScript` 空白名单跳过临时文件构建（沿用 prelude 已导出的空变量）。
- `tools/test_common.py` 的 `trash_shell_helper()` 同时抽取 `base64Probe()`（`trashShellFunctions` 现在引用它），保持共享夹具单源。
- `test_cleanup_perf.py` 新增 storage 快/回退 2 项契约；本轮共 5 项：selection 长路径/特殊名无 tr、base64 无 -w 回退可用、trash 长路径索引、storage 无 tr、storage 回退。

### 验证

- 在 HEAD（第 91 轮）副本上先跑 3 项 round 92 契约（selection/trash/storage）全部失败：旧源码仍含 `tr -d '\r\n'` 且调用 tr；实现后全部通过。
- 串行全部 12 个 `tools/*.py` rc=0：194 项 unittest（cleanup_perf 40、ui 76），glass ALL PASS、installer 通过；`git diff --check` 通过。
- 无 Android/toybox 真机验收：快路径依赖 toybox `base64 -w 0`，回退路径已由伪装不支持 `-w` 的 wrapper 覆盖；未改版本、不发包、不 push。

### 后续

- `emptyDirScript` 最多 3 轮全存储 `find`、嵌套黑名单根 `$L2` 去重仍待处理。
- `cachetop` 勾选列表仍逐目录 `du -sk`，可评估批量 `du` 或按大小门槛剪枝。

## 第 93 轮（2026-12-18）— 主题 A/C：空目录清理单次 find + 逐级上爬 rmdir

### 调研

- 接续第 91/92 轮后续项：`emptyDirScript` 原实现最多 3 轮全存储 `find`（`pass<3`），每轮 `adgod_rmdir_list` 独立 xargs/wc/tr；深度超过 3 层的空目录链会残留，且每轮重扫整棵 SD 树。
- `find -depth -empty` 只列出初始空叶子；删除叶子后父目录才变空。改为一次 find 收集初始空目录，删除 worker 在 `rmdir` 成功后把路径上移一级继续尝试，直到非空/受保护/到达深度 1/失败。兄弟目录中最后一个删除者自然上爬父目录（与旧多轮 rmdir 等价），不必重扫。
- 保护规则复用现有 `RMDIR_SKIP_CASE`/`WHITE_SKIP_CASE` 常量并在上爬时逐个祖先应用，同时镜像原 find 的排除模式（`.adgod-trash*`、Android、DCIM/Pictures/Movies/Music）；`mindepth 2` 通过 `"$ADGOD_EMPTY_ROOT"/*/*` 模式守住，深度 1 及 SD 根绝不删除。预估分支保持原 `adgod_rmdir_list` 口径（只统计初始空目录）。

### 改动

- `emptyDirScript` 单次 `find`；删除走 `xargs -0 -n 64 sh -c` worker：每个祖先先过排除模式和 `RMDIR_SKIP_CASE`/`WHITE_SKIP_CASE`，再 `rmdir`，成功 `echo 1` 并 `adgod_cur=${adgod_cur%/*}` 上爬；总数一次 `wc -l | tr -d ' '`。
- `ADGOD_EMPTY_ROOT` 由 Java 侧用 `q(SD)` 生成并导出给 worker；无新增外部依赖；未改预估口径与其他任务。
- `test_cleanup_perf.py` 新增 2 项契约：深层链 a→e + 兄弟 s1/s2 + 5 类保护路径（Movies/DCIM/Android/.stfolder/深度1），预估 `STAT=3|0`、删除 `STAT=7|0` 且只调用 1 次 find；兄弟目录删除后父目录被上爬删除 `STAT=3|0`。

### 验证

- HEAD（第 92 轮）副本上首条契约失败：旧实现 3 轮上限只删 5 个；实现后两条通过。
- 串行全部 12 个 `tools/*.py` rc=0：196 项 unittest（cleanup_perf 42、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；深层空目录链现在单轮全清（旧实现深度>3 会残留），属于清理完整性提升；未改版本、不发包、不 push。

### 后续

- `trashScript` 空目录表 `$L2` 在嵌套/重叠黑名单根下仍可能重复计数（预估口径），可评估去重或父根剪枝。
- `cachetop` 勾选列表/删除仍逐目录 `du -sk`，可评估批量 `du` 或目录剪枝。

## 第 94 轮（2026-12-18）— 主题 C/A：规则垃圾空目录表与文件表同口径去重

### 调研

- 接续第 88 轮遗留：第 88 轮只对文件候选表 `$L` 做 `LC_ALL=C sort -z -u` 去重，空目录表 `$L2` 在嵌套黑名单根/重叠根下仍会重复列出同一个空目录；预估经 `adgod_rmdir_list` 逐条计数会多算，实际删除时重复条目第二次 `rmdir` 失败，导致预估与删除 STAT 不一致。
- 嵌套根（如 `/custom` 与 `/custom/sub`）下 `find -depth -empty` 只列出初始空叶子，祖先与后代不可能同时为空，因此对 `$L2` 排序去重不改变删除语义；去重仍由 `trashNeedsDedupe` 门控，无重叠配置不增加排序进程。

### 改动

- `trashScript` 空目录收集去掉多余的 `: > "$L2"`；仅当 `needsDedupe` 时在 `adgod_rmdir_list` 前执行 `LC_ALL=C sort -z -u "$L2" > "$T/lst2.u"`，成功 `mv -f` 替换、失败 `rm -f` 保留旧表（与第 88 轮文件表同模式）。
- `test_cleanup_perf.py` 新增 1 项契约：`/custom` 与 `/custom/sub` 双根下嵌套空目录预估与删除均为 `STAT=1|0`，脚本含 2 处 `LC_ALL=C sort -z -u`。

### 验证

- HEAD（第 93 轮）副本上旧实现：脚本仅 1 处去重，预估 `STAT=2|0`（重复计数）；实现后预估/删除一致 `STAT=1|0`。
- 串行全部 12 个 `tools/*.py` rc=0：197 项 unittest（cleanup_perf 43、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `trashScript` 空目录清理仍只跑一轮 `adgod_rmdir_list`：嵌套空目录链（a/b 中 b 空）只删 b，父目录留到下次运行；可复用第 93 轮逐级上爬思路（停在各清理根、保护规则不变）。
- `cachetop` 勾选列表/删除仍逐目录 `du -sk`，可评估批量 `du` 或目录剪枝。

## 第 95 轮（2026-12-18）— 主题 C/A：规则垃圾空目录逐级上爬（停在各清理根与白名单）

### 调研

- 接续第 94 轮后续项：`trashScript` 空目录表 `$L2` 只跑一轮 `adgod_rmdir_list`，`find -depth -empty` 只列初始空叶子，`a/b/c` 链只能每轮删一层，父目录要等下次运行才清掉。
- 复用第 93 轮逐级上爬思路，但规则垃圾的边界是“各非 glob 清理根”而非 `SD` 深度：`trashDirClimbWorker(roots)` 在 `rmdir` 成功后把 `adgod_cur` 上移一级，遇到清理根（Java 侧生成 `case` 字面量列表）立即停止；初始候选本身仍可直接删除（保留旧行为：嵌套根的子根若被父根遍历列为空目录时依然会被删）。
- 保护规则继续复用 `RMDIR_SKIP_CASE` + `WHITE_SKIP_CASE`，预估仍走 `adgod_rmdir_list`（只统计初始空目录），新增 `[ -s "$L2" ]` 守卫避免空表时仍启动 xargs/wc/tr（第 92 轮“回收站模式无 tr”契约要求）。

### 改动

- `Cleaner.java` 新增 `trashDirClimbWorker(List<String> roots)`；`trashScript` 删除分支改用该 worker，预估分支不变；空目录表为空时跳过整段统计命令。
- `test_cleanup_perf.py` 新增 2 项契约：单根 `custom/a/b/c` 预估 `STAT=1|0`、删除 `STAT=3|0` 且根保留；嵌套根 + 白名单下预估 `STAT=2|0`、删除 `STAT=4|0`，清理根 `custom/sub` 与白名单子树 `custom/keep/inner` 保持不动。

### 验证

- HEAD（第 94 轮）副本上两条新契约均失败：旧实现只删初始空叶子（`STAT=1|0` / `STAT=2|0`）；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：199 项 unittest（cleanup_perf 45、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；规则垃圾目录的嵌套空链现在单次运行全清（旧实现逐轮残留）；未改版本、不发包、不 push。

### 后续

- `cachetop` 勾选列表与目录删除仍逐目录 `du -sk`（每个缓存目录一个 du 进程），可评估批量 du 或先按目录存在性剪枝。
- `corpseScan`/`cachetop` 报告与勾选列表对同一批目录重复扫描，可评估复用扫描结果或减少 `du` 调用。

## 第 96 轮（2026-12-18）— 主题 A/H：cachetop 勾选候选按批 du 统计

### 调研

- 接续第 91/95 轮后续项：`scanListScript("cachetop")` 仍对每个 `cache`/`code_cache` 目录单独 fork 一次 `du -sk`，目录多时进程数随候选线性增长；报告路径 `cacheTopScan` 已是按批 `du`，勾选路径却未改。
- 复用第 87 轮批量对齐守卫思路：每批最多 32 个目录一次 `du -sk "$@"` 写入临时文件，用 `awk 'END{print NR}'` 校验输出行数等于参数个数，再按位置参数对齐消费；行数不符（目录消失、路径含换行导致输出拆行）则回退逐目录 `du -sk`，大小口径与过滤阈值（>1024KB）不变。
- 候选枚举改用与报告一致的 `find <两基根> -mindepth 2 -maxdepth 2 -type d \( -name cache -o -name code_cache \) -print0`：一次 find 同时覆盖 /data/data 与 Android/data，保留 NUL 分隔处理特殊文件名；worker 通过 `xargs -0 -n 32 ... sh "$T"` 传入临时目录，并在 `sh -c` 内联 `selectionProtocolFunctions()` 以使用 `adgod_b64_enc`。

### 改动

- `Cleaner.java` 新增 `cacheTopBatchBody()`；`scanListScript("cachetop")` 改为一次 find 收集候选 + 批量 du + 逐目录回退，保持 `ADGOD_ITEM_B64` 协议与 `sort -rn | head -30 | awk` 输出。
- `test_cleanup_perf.py` 新增 2 项契约：6 个候选目录（4 大 2 小）只调用 1 次 du 且仅输出大目录；含换行包名目录导致批量行数失配时回退逐目录 du（≥3 次调用）且两个大目录都正确输出。

### 验证

- HEAD（第 95 轮）副本上两条契约均失败：旧实现 6 次逐目录 du、换行路径仅 2 次调用无回退；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：201 项 unittest（cleanup_perf 47、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；批量 du 依赖 du 输出行对齐守卫与回退，含换行/消失目录已由沙盒覆盖；未改版本、不发包、不 push。

### 后续

- `cacheTopScan` 报告仍分两个 base 各跑一次 find + 一次 du，并串了 `awk | sort | head | awk`，可合并为一次 find/du 与单次 awk。
- `corpseScan` 报告/勾选列表仍逐目录 `du -sk`（报告带 `timeout 10` 保护，需保留单目录超时语义）。

## 第 97 轮（2026-12-18）— 主题 A/H：缓存排行合并两基根扫描与单次 awk 输出

### 调研

- 接续第 96 轮后续项：`cacheTopScan` 报告仍对 `/data/data` 与 `Android/data` 分别执行 `[ -d ]` 判断 + `find` + `xargs du`，中间串了 `awk(过滤) | sort | head | awk(格式化)`，共 2 次 find、2 次 du（或按 256 分批）、2 次 awk 与 1 次 head。
- 两基根合并为一条 `find <两路径> -mindepth 2 -maxdepth 2 ... -print0`（缺失根只写 stderr 并继续），再走一次 `xargs du -sk`；过滤、取前 30 与格式化合并进 sort 后的单个 awk，`n>=30` 即提前 `exit`，输出格式与阈值（>1024KB）保持不变。

### 改动

- `Cleaner.java` 的 `cacheTopScan` 改为单次 find + 单批 du + 单次 awk；保留 `STAT=0|0` 与显示格式 `%8.1f MB  %s`。
- `test_cleanup_perf.py` 的 `test_cachetop_batched_du_and_size_filter` 更新为断言 1 次 du、1 次 find（原断言 2 次 du），其余输出/小目录过滤断言不变。

### 验证

- HEAD（第 96 轮）副本上旧实现为 2 次 du（每基根一批），断言失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：201 项 unittest（cleanup_perf 47、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `storageScan` 每项大小提取用 `awk 'NR==1{print $1}'`，展示 TOP30 每项还各 fork 两次 `awk` 计算条与 MB，可用 shell `read` 与一次 awk 合并。
- `corpseScan` 报告/勾选列表仍逐目录 `du -sk`（报告带 `timeout 10` 保护，需保留单目录超时语义）。

## 第 98 轮（2026-12-18）— 主题 A/H：存储分析去逐项 awk 进程

### 调研

- 接续第 97 轮后续项：`storageScan` 每个一级项目的 `du -sb` 输出大小用 `awk 'NR==1{print $1; exit}'` 读取；TOP30 展示循环里每项还各 fork 两次 `awk`（条形与 MB）。一级项目通常有限但 TOP30 固定上限，每项 3 次 awk 启动仍是可观常数开销。
- 大小提取改为 shell 内建 `read -r sz adgod_du_rest < "$T/du"`（默认 IFS 同时按 TAB/空格切分首行，与 awk NR==1 取第一字段一致）；条形与 MB 合并到一次 `awk` 输出 `"%.1f %s"`，用 `set --` 读入两个变量，展示格式与条长公式不变。

### 改动

- `Cleaner.java` 的 `storageScan` 去掉每项大小 awk 与两次展示 awk，合计每项 awk 从 4 次降为 2 次（1 次格式 + 1 次路径清洗）。
- `test_cleanup_perf.py` 新增 1 项契约：3 个一级目录的 TOP 列表仍是 3 行、路径与 `%8.1f MB` 格式不变，awk 调用不超过 6 次（旧实现为 12 次）。

### 验证

- HEAD（第 97 轮）副本上旧实现 awk 调用 12 次，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：202 项 unittest（cleanup_perf 48、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `dbScript` 的 `xargs -0 -n 1 sh -c` 为每个数据库启动一次 shell，可改为按批（如 -n 16）循环处理，sqlite3 仍逐库调用。
- `corpseScan` 勾选列表仍逐目录 `du -sk`，可接入批量 du + 行数对齐回退（报告端带 `timeout 10`，需另评估）。

## 第 99 轮（2026-12-19）— 主题 A/H：数据库优化按批复用 shell 进程

### 调研

- 接续第 98 轮后续项：`dbScript` 用 `xargs -0 -n 1 sh -c '... sqlite3 ...'`，每个数据库都要启动一次 `sh`，再各启动 `stat` 与 `sqlite3`；库多时 shell 进程数线性增长。
- 改为 `xargs -0 -n 16 sh -c 'sq=$1; shift; for db in "$@"; do ...; done' sh "$SQLITE"`：每 16 个库共用一个 shell，`[ -f ]` 保护、`stat` 记录属主、`sqlite3` 执行、失败保留属主、成功 `echo 1` 的逐库语义保持不变，成功数以原有 `wc -l | tr -d ' '` 统计。

### 改动

- `Cleaner.java` 的 `dbScript` xargs 批次由 `-n 1` 改为 `-n 16`，worker 内循环处理 `"$@"`；预估分支与 SQL 文本不变。
- `test_cleanup_perf.py` 新增 1 项契约：18 个 `.db` 文件下每个库各调用一次 `sqlite3`、`STAT=18|0`，且 `sh` 调用不超过 2 次（ceil(18/16)）。

### 验证

- HEAD（第 98 轮）副本上旧实现脚本为 `xargs -0 -n 1`，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：203 项 unittest（cleanup_perf 49、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `corpseScan` 勾选列表仍逐目录 `du -sk`，可接入批量 du + 行数对齐回退（报告端带 `timeout 10`，需保留单目录超时语义）。
- `corpseScan` 报告每个疑似残留目录仍各 fork 一次 `du` 与 `stat`，可评估在保留单目录超时的前提下减少 `stat` 或合并展示 awk。

## 第 100 轮（2026-12-19）— 主题 A/H：疑似残留勾选候选批量 du

### 调研

- 接续第 96/99 轮后续项：`scanListScript("corpse")` 对每个未匹配已安装包的残留目录逐次 fork `du -sk`；与 cachetop 同样可用批量 `du` 降低进程数。
- 残留候选目录经过既有包名校验（仅 `[A-Za-z0-9_.]`）后可安全按行写入 `$T/dirs`；每批 32 个目录一次 `du -sk "$@"`，`awk END{print NR}` 校验行数等于参数数后按位置对齐并 `adgod_emit_item`，失配（目录消失/du 失败）回退逐目录 `du`，失败目录仍按原语义报大小 0；协议与 `ADGOD_SCAN_DONE` 完成标记不变（worker 失败即 `exit 1`）。

### 改动

- `Cleaner.java` 新增 `corpseBatchBody()`；`scanListScript("corpse")` 先收集残留目录到 `$T/dirs`，再走 `xargs -n 32` 批量 worker（内联 `selectionProtocolFunctions()`），保留原包名/系统/已安装过滤与 `du` 字节换算 `kb*1024`。
- `test_cleanup_perf.py` 新增 2 项契约：3 个残留目录只调用 1 次 `du` 且候选集合正确；批量 `du` 被伪造拒绝（多参数即失败）时回退逐目录调用（≥4 次）且 3 项大小均 >0。

### 验证

- HEAD（第 99 轮）副本上旧实现为 3 次逐目录 du，两条契约均失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：205 项 unittest（cleanup_perf 51、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `corpseScan` 报告仍逐目录 `timeout 10 du -sk` 与 `stat -c %y`（需保留单目录超时语义），可批量 `stat` 或在保留超时的前提下减少重复 fork。
- `storageScan` 展示路径清洗仍每项一次 `awk`，可评估把路径转义并入 shell 或复用单次 awk。

## 第 101 轮（2026-12-19）— 主题 A/H：去掉 wc 计数后的 tr 子进程并合并空目录清理轮次

### 调研

- `adgod_count`、`adgod_rmdir_list`、`adgod_mv_list`、`trashScript`/`emptyDirScript` 的空目录计数、`dbScript` 成功计数都以 `... | wc -l | tr -d ' '` 取纯数字，每次计数多 fork 一个 `tr`；`wc` 输出仅前导空格，可用 shell 参数展开 `${c##* }` 在 shell 内完成裁剪。
- `emptyScript` 的空目录阶段分两次 `find` 各自调用 `adgod_rmdir_list`（每次独立 xargs/wc/tr）；两批候选都是初始空叶子且目录根互不重叠，可追加到同一 `$L2` 后只调用一次 rmdir 列表，总删除数与语义不变。

### 改动

- `Cleaner.java` 将全部 `wc -l/-c | tr -d ' '` 改为 `c=$(... | wc -l); c=${c##* }`（预定义 `adgod_count`/`adgod_rmdir_list`/`adgod_mv_list`、`trashScript` 空目录上爬计数、`emptyDirScript`、`dbScript`）。
- `emptyScript` 的 Android/data 空目录 `find` 改为 `>> "$L2"`，删除第二轮独立 `adgod_rmdir_list` 调用，统一一次 rmdir 统计。
- `test_cleanup_perf.py` 新增 1 项契约：`.cache/empty_sub` 与 `Android/data/.../cache/sub` 下预估/删除均为 `STAT=2|0`，无 `tr` 调用且预估+删除合计仅 2 次 xargs（旧实现为 4 次）；`dbScript` 契约补充无 `tr -d` 子进程断言。

### 验证

- HEAD（第 100 轮）副本上旧实现存在 `tr -d ' '` 且 `emptyScript` 单次运行两次调用 rmdir 列表，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：206 项 unittest（cleanup_perf 52、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`adgod_count` 内部仍保留 `tr -cd '\000'` 统计 NUL 记录（必要）；未改版本、不发包、不 push。

### 后续

- `corpseScan` 报告每个疑似残留目录仍各 fork `stat -c %y`（`du` 带 `timeout 10` 需保留单目录超时语义），可批量 `stat` 并保留失配回退。
- `storageScan` 路径清洗仍每项一次 `awk`（TOP30 上限 30 次），可评估合并转义。

## 第 102 轮（2026-12-19）— 主题 A/H：残留报告批量 stat 修改时间

### 调研

- 接续第 100/101 轮后续项：`corpseScan` 报告对每个疑似残留目录各 fork 一次 `stat -c %y`；`du -sk` 带 `timeout 10` 需要保留单目录超时语义，但 `stat` 可以像批量 `du` 一样先收集残留目录再一次批量读取。
- 残留候选名已通过 `[A-Za-z0-9_.]` 校验，可安全写入 `$T/found` 行列表；`xargs -n 32 stat -c %y --` 输出行数与目录数一致时按顺序从 FD 4 配对读取，不一致（目录消失/stat 失败）则回退逐目录 `stat`，修改时间显示口径（取日期部分，失败显示未知）与统计计数保持不变。

### 改动

- `Cleaner.java` 的 `corpseScan` 拆为两阶段：筛选阶段只累计 matched/system/skipped/bases 并写 `$T/found`；第二阶段批量 `stat`（失配回退）后逐目录保持原有 `timeout 10 du -sk`、大小未知/已知计数与报告文本，`exec 4<` 读取批量时间并在结束时关闭。
- `test_cleanup_perf.py` 新增 2 项契约：3 个疑似残留目录只调用 1 次 `stat` 且 3 行“最后修改”均非未知；批量 `stat` 被伪造拒绝时回退逐目录（≥4 次调用）且报告仍完整。

### 验证

- HEAD（第 101 轮）副本上旧实现为 3 次逐目录 `stat`，两条契约均失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：208 项 unittest（cleanup_perf 54、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`du` 的 `timeout 10` 单目录语义未改动；未改版本、不发包、不 push。

### 后续

- `storageScan` 展示循环每项仍一次 `awk` 做条形/MB 与一次 `adgod_storage_show` 转义，且 TOP 读取用 `IFS="$(printf '\t')"` 每次循环做命令替换；可合并为单次 awk 并缓存 TAB 变量。
- `brokenLinkScan` 批量 worker 每批仍 `cat`/写 `$T/shown` 文件，可在批次间以参数传递计数或减少文件读。

## 第 103 轮（2026-12-19）— 主题 A/H：存储分析合并展示 awk 并缓存 TAB

### 调研

- 接续第 98/102 轮后续项：`storageScan` 展示循环每项各 fork 一次 `awk` 算条形/MB、再 fork 一次 `adgod_storage_show`（`printf | awk`）转义路径；TOP 读取循环的 `IFS="$(printf '\t')"` 每轮还执行一次命令替换。
- 将路径转义与条形/MB 合并进单个 awk：路径经 `printf '%s\n'` 管道输入（避免 awk `-v` 对反斜杠转义），BEGIN 预生成条形、主规则逐字符转义（反斜杠、tab、CR、控制字符与换行，与 `adgod_storage_show` 输出逐字符一致），END 以 TAB 分隔输出 `MB<TAB>bar<TAB>escaped`；shell 用 `${var%%...}`/`${var#...}` 拆分。
- 脚本开头缓存 `ADGOD_TAB=$(printf '\t')`，TOP 循环改为 `IFS="$ADGOD_TAB" read`，避免每轮命令替换；失败路径列表仍保留原 `adgod_storage_show`。

### 改动

- `Cleaner.java` 的 `storageScan` 增加 `ADGOD_TAB` 缓存；展示循环合并为单次 awk 输出并直接打印转义后的 `$adgod_esc`，源 awk 从每项 2 次降为 1 次；TOP 读取不再循环内命令替换。
- `test_cleanup_perf.py` 更新存储契约断言：3 项排名 awk 不超过 3 次（第 98 轮为 6 次）；新增 1 项契约：含换行+TAB 的目录名被转义为 `A\nB\tC` 且 2 项排名只调用 2 次 awk（旧实现 4 次）。

### 验证

- HEAD（第 102 轮）副本上新契约 awk 调用 4 次 > 2，断言失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：209 项 unittest（cleanup_perf 55、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；转义输出格式由含换行/TAB 路径契约锁定；未改版本、不发包、不 push。

### 后续

- `brokenLinkScan` 批量 worker 每批仍 `cat`/写 `$T/shown` 文件，可评估在批次间以参数传递已展示计数或减少文件读写。
- 规则垃圾回收站模式的 `adgod_trash_move` 每文件都重新 `flock` 索引（安全设计），暂无批量合并计划；后续可评估索引写入批量缓冲但需保证中断可恢复语义。

## 第 104 轮（2026-12-19）— 主题 A/H：失效链接扫描去批次 cat/awk 与显示子壳

### 调研

- 接续第 103 轮后续项：`brokenLinkScan` 的 xargs 批次 worker 每批执行 `shown=$(cat "$shownf")` 取已展示计数、写回 `$shownf`，结束后再 `awk '{s+=$1} END{print s+0}' "$T/n"` 汇总总数；每个展示条目还以 `$(adgod_disp "$f")` 命令替换（子壳 fork）清洗换行/CR。
- 计数文件读取改为 shell 内建 `read -r ... < file`（不再 fork `cat`）；总数在批次间以 `read`/`printf >` 就地累加，收尾同样用 `read` 读总数，去掉 `awk`；展示清洗内联为参数展开（`${v%%"$ADGOD_LF"*}`、`${v%%"$ADGOD_CR"*}`）直接赋给 `$adgod_disp_v`，不再为每条展示开子壳。50 条展示上限、`-e` 判失效、`STAT=n|0` 与文案不变。

### 改动

- `Cleaner.java` 的 `brokenLinkScan` 去掉 `displayShFunction()` 包装（仅内联 `ADGOD_LF`/`ADGOD_CR`），批次 worker 用内建 `read` 读取 `$T/n`/`$T/shown` 并就地累加总数，收尾用 `read` 替代 `awk` 求和。
- `test_cleanup_perf.py` 新增 1 项契约：7 个失效链接强制按 3 条一批（xargs -n 3）时 `STAT=7|0`、7 行展示完整，调用日志中无 `cat`/`awk`，且脚本不再出现 `$(adgod_disp` 子壳。

### 验证

- HEAD（第 103 轮）副本上旧实现有 1 次 `cat` + 1 次 `awk` + 7 次显示子壳，新契约失败；实现后通过（期间发现并修正 `ADGOD_LF`/`ADGOD_CR` 需为真实换行/CR 字面量，与 `displayShFunction` 一致）。
- 串行全部 12 个 `tools/*.py` rc=0：210 项 unittest（cleanup_perf 56、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `corpseScan` 报告阶段仍每目录一次 `timeout 10 du -sk`（需保留单目录超时语义），可评估在超时包装不变的前提下减少重复 fork。
- `storageScan` 失败路径列表仍逐项调用 `adgod_storage_show`，可评估并入展示 awk 或复用同一转义展开。

## 第 105 轮（2026-12-19）— 主题 A/H：无 find -printf 回退路径批量 stat

### 调研

- 接续第 104 轮后续项：`collectSizes` 在 `adgod_pf` 为 0（设备 find 不支持 `-printf`）时走回退分支，`xargs -0 -n 64 sh -c 'for f in "$@"; do s=$(stat -c %s "$f")...'` 对每个文件各 fork 一次 `stat` 且每次包在命令替换子壳里；大文件/重复扫描候选多时进程数线性增长。
- 回退 worker 改为每批一次 `stat -c %s -- "$@"` 写入 `$T/sz.$$`，用 shell 内建 `read` 循环统计行数，行数等于参数个数时再按位置配对输出 `大小<TAB>路径`；行数失配（文件消失、批量 stat 不支持 `--`/多参数）回退原逐文件 `stat -c %s "$f"`，输出口径（非数字/取不到大小即跳过）与快速路径逐字节一致。

### 改动

- `Cleaner.java` 新增 `collectSizesBatchBody()`，`collectSizes` 回退分支改为批量 stat worker（传 `"$T"` 临时目录参数，逐批 `rm -f` 临时大小文件）。
- `test_cleanup_perf.py` 新增 2 项契约：3 个大文件在 `ADGOD_PF=0` 下只调用 1 次 `stat` 且 `STAT=3|3300000`、路径完整；伪造 `stat` 拒绝 `--` 批量调用时回退逐文件（≥4 次调用）且输出仍完整。

### 验证

- HEAD（第 104 轮）副本上旧回退实现为 3 次逐文件 stat，两条契约均失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：212 项 unittest（cleanup_perf 58、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `corpseScan` 报告阶段仍每目录一次 `timeout 10 du -sk`（需保留单目录超时语义），可评估在超时包装不变的前提下减少重复 fork。
- `storageScan` 失败路径列表仍逐项调用 `adgod_storage_show`，可评估并入展示 awk 或复用同一转义展开。

## 第 106 轮（2026-12-19）— 主题 G/A：定时排程一次解析配置并复用 HH:mm 正则

### 调研

- 从第 105 轮后进入轮换（上一轮 B/F/G 已隔多轮未触）：`AdgodScheduler.rescheduleAll` 对 12 个任务各调 `trigger(cfg, i)`，而 `trigger` 每次对整份 `config.md` 文本做 3 次 `configValue` 扫描（`定时任务` + 任务开关 + 任务时间），一次重排共 37 次 `text.split("\n")` 全量遍历；保存配置、开机、时区/时间变更、应用更新、每次触发续排都走这条路径（后台唤醒/电量相关）。
- `nextTrigger` 每次 `hhmm.trim().matches(...)` 都临时编译正则，`Calendar.getInstance()` 后还再取一次 `currentTimeMillis()`。
- 新增 `configValues(text)` 单次遍历成 `HashMap`，同名键保留首次出现（与 `configValue` 逐键扫描口径一致，含 `#` 注释跳过、`=`/全角 `＝`、trim）；`rescheduleAll` 与 `onAlarm` 改为一次解析后按 map 取值；`HHMM` 提为静态 `Pattern`，`nextTrigger` 只 trim 一次。

### 改动

- `AdgodScheduler.java` 新增 `configValues`，`trigger` 改收 `Map<String,String>`，`rescheduleAll`/`onAlarm` 各只解析一次配置，`nextTrigger` 复用静态 `HHMM` 且 `compare` 仍用 `currentTimeMillis()`（单次读取语义不变）。
- `test_battery_background.py` 新增 harness 模式 `config_parity` 与 1 项契约：7 个键（含缺失键、全角等号、重复键、注释键）单键与整表解析结果一致、重复键取首个 `03:15`、空文本返回空表；源码级断言 `rescheduleAll` 内仅 1 次 `configValues(cfg)` 且无逐键 `configValue(cfg,`，全文件 `configValue(` 仅剩方法定义 1 处。

### 验证

- HEAD（第 105 轮）副本上 harness 因无 `configValues` 编译失败，契约报错；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：213 项 unittest（battery 10、cleanup_perf 58、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`configValue` 单键语义保留（core_logic 断言通过）；未改版本、不发包、不 push。

### 后续

- `BootReceiver`/`ScheduleReceiver` 收到广播后的 `goAsync` 与通知路径可再审查唤醒次数与重复通知。
- 主题 B（玻璃 GPU）与主题 F（体积启动）自早期轮次后未再触，可安排轮换。

## 第 107 轮（2026-12-19）— 主题 F：启动时配置读取与统计清零移出主线程

### 调研

- 接续第 6 轮主题 F 后续项（第 350 行）：`AppState.init()` 在主线程同步执行 `RootEnv.read(activity, "config.md")`，首次启动还会与 `ensureAllAsync` 争抢/回退读取 assets，并运行正则替换与可能的 `RootEnv.write`（完整 fsync）；`initStartupLog` 已经把日志读写放到后台，配置读取却仍在首帧路径上。
- 新增 `resetStatsIfRequested()` 后台线程（`adgod-stats-reset`，daemon）只在 `统计清零=1` 时清零 prefs 并在 `runOnUiThread` 更新 `totalItems`/`totalBytes`，随后按原正则把 `1` 写回 `0` 并 `RootEnv.write`；无该开关时仅后台读一次配置，主线程不再做文件 IO；异常静默同原语义。

### 改动

- `MainActivity.kt` 的 `init()` 去掉同步 `RootEnv.read`/统计清零块，调用新 `resetStatsIfRequested()`（保留 `initStartupLog()` 调用与正则字面量形式）。
- `test_size_startup.py` 新增契约断言：`init` 内无 `RootEnv.read(activity, "config.md")` 且调用 `resetStatsIfRequested()`；helper 含 `Thread({`、`runOnUiThread`、`adgod-stats-reset` daemon 线程名与 `catch (_: Throwable)`。

### 验证

- HEAD（第 106 轮）副本上 `init` 仍同步读取配置，新契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：213 项 unittest（size_startup 3、ui 76），glass ALL PASS；`git diff --check` 通过；`test_ui_details` 的统计清零正则契约仍通过。
- 无真机验收；极端时序下（开启清零且首帧先于后台读完成）累计值可能先显示旧值再归零，prefs 与配置回写口径不变；未改版本、不发包、不 push。

### 后续

- 主题 B（玻璃 GPU）自第 20 轮后未再触，可安排轮换（优先低风险重组/绘制分配项，需真机的项留待有帧数据）。
- 旧版中文配置名迁移场景下 `init` 的后台读取仍可能与 `ensureAllAsync` 竞争首次回退 assets，可评估 `resetStatsIfRequested` 等待 `ensureDone`。

## 第 108 轮（2026-12-19）— 主题 A/H：批次行数校验改用 shell 内建 read，去掉 awk 计数

### 调研

- 接续第 104/105 轮去掉子进程的同向优化：`rmListBatchBody`、`corpseScan` 报告（`$T/found` 与 `$T/mt`）、`cacheTopBatchBody`、`corpseBatchBody` 共 5 处仍用 `awk 'END{print NR}'` 统计行数，每个批次/每次报告各 fork 一次 awk；行数校验本身只需逐行读计数。
- 全部替换为 shell 内建 `while IFS= read -r adgod_ln || [ -n "$adgod_ln" ]; do n=$((n+1)); done < file`（带 `|| [ -n ]` 以兼容无尾换行的最后一行），行数不符仍走原有逐项回退；删除条件、协议与输出口径不变。`corpse` 勾选列表的 `ADGOD_ITEM_B64` 输出 awk 保留（那是输出协议不是计数）。

### 改动

- `Cleaner.java` 5 处 `awk 'END{print NR}'` 行计数改为内建 `read` 循环（`rmListBatchBody`、`corpseScan` 的 `found`/`mt`、`cacheTopBatchBody`、`corpseBatchBody`）。
- `test_cleanup_perf.py` 新增 1 项契约：corpse 报告 + corpse/cachetop 勾选扫描全程 `awk` 仅剩 1 次（corpse 勾选输出协议），无 `END{print NR}` awk，三份导出脚本均不再出现 `END{print NR}`。

### 验证

- HEAD（第 107 轮）副本上 5 处计数 awk 仍存在，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（cleanup_perf 59、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；行数语义含无尾换行文件由 shell 循环 `|| [ -n ]` 兜底；未改版本、不发包、不 push。

### 后续

- `storageScan` 失败路径列表仍逐项调用 `adgod_storage_show`（`printf | awk` 子壳），可评估在失败路径较少时保持或在展示循环内复用转义函数。
- 第 107 轮后续：`resetStatsIfRequested` 可等待 `ensureAllAsync` 完成后再读配置，避免旧版中文迁移首读回退 assets。

## 第 109 轮（2026-12-19）— 主题 A/C：勾选删除候选匹配改 shell 集合查找（小批量去逐项 grep）

### 调研

- 接续第 108 轮后续清理引擎项：`deleteSelectedScript` 对每个勾选路径执行 `grep -Fxq "$e" "$ADGOD_SELECTION_DIR/allowed"`，勾选 N 项就 fork N 次 grep（大清单时明显）；`$e` 是 Base64（仅 `[A-Za-z0-9+/=]`，不含 `|`），`allowed` 文件每行一条 Base64。
- 小批量勾选（`paths.size() <= 256`）在脚本开头用 shell 内建 `read` 把 `allowed` 拼成 `|e1|e2|…|` 变量，逐项用 `case "$adgod_allowed" in *"|$e|"*)` 做精确匹配（与 `grep -Fxq` 同义）；大批量仍保留逐项 grep，避免长串 shell 模式逐项扫描的 O(n²) 开销。`ADGOD_SCAN_DONE` 复验的 grep、`adgod_selection_safe` 校验与删除/回收站流程不变。

### 改动

- `Cleaner.java` 的 `deleteSelectedScript` 新增 `setLookup` 分支：小批量先拼 `adgod_allowed='|'` + `$adgod_a|` 集合变量，逐项 `adgod_hit` 由 `case` 判定；大批量仍 `grep -Fxq`；后续条件改为 `[ "$adgod_hit" = 1 ] && adgod_selection_safe …`。
- `test_core_logic.py` 的 `test_delete_selected_scope_dedupe_and_special_names` 增加断言：小批量脚本含 `case "$adgod_allowed" in` 且无 `grep -Fxq "$e"`；带 grep wrapper 运行时仅 1 次 grep（`ADGOD_SCAN_DONE`），删除结果仍 `STAT=2|8`；300 个重复路径的大批量脚本回退 grep 且不含集合变量。

### 验证

- HEAD（第 108 轮）副本上小批量脚本无 `case "$adgod_allowed"`，契约失败；实现过程中发现集合拼接需前后都有 `|` 才能匹配最后一项，已修正并通过。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（core_logic 31、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；未改版本、不发包、不 push。

### 后续

- `deleteSelectedScript` 的 `adgod_selection_safe` 仍对每个路径 fork 两次 `readlink -f`（root 与文件），可在同批次缓存 root realpath（需保持防符号链接逃逸语义）。
- 主题 B/D/E 仍待轮换（第 108 轮后清理引擎连续多轮，下轮可优先 UI/玻璃侧可测项）。

## 第 110 轮（2026-12-19）— 主题 B/D：玻璃沿边高光复用 drawWithCache 元素

### 调研

- 按第 109 轮后续轮换回 UI/玻璃侧：`StaticCard(rim = true)` 的 `Modifier.glassRim(live)` 每次卡片重组都会重新调用 `drawWithCache { … }` 构建新的 `DrawWithCacheElement` 与 lambda；`LogCard` 等卡片在日志流式追加（`state.logLines` 变化）时随卡片重组，Compose 会因 element 变化使缓存失效并重建两个渐变 Brush、Stroke 与 CornerRadius。玻璃视觉、常开材质与 LazyColumn+glass rows 完全不变。
- 改为 `return remember(rimAlpha) { drawWithCache { … } }`：`rimAlpha` 本身由 `remember`/`rememberInfiniteTransition` 稳定持有，缓存元素在重组间复用，仅在首次组合/`rimAlpha` 对象变化时重建；呼吸动画仍只改绘制阶段 alpha。

### 改动

- `MainActivity.kt` 的 `Modifier.glassRim` 把 `drawWithCache` 包进 `remember(rimAlpha)`（缩进与内部绘制代码逐行不变）。
- `test_ui_details.py` 新增 2 项断言：`glassRim` 含 `return remember(rimAlpha) {` 且不再直接 `return drawWithCache {`（保留原有 `drawWithCache {`、零尺寸守卫、渐变/描边与呼吸开关断言）。

### 验证

- HEAD（第 109 轮）副本上 `glassRim` 仍直接返回 `drawWithCache`，新断言失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（ui 76），glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 同模式可评估 `GlassProgressBar`、`BackdropArt` 等 `drawWithCache` 调用点是否也会因宿主重组重建缓存。
- `StaticCard` 的 `RoundedCornerShape(20.dp)`/`Color.White.copy` 每次重组重新分配，可评估提升为文件级常量。

## 第 111 轮（2026-12-19）— 主题 B/D：玻璃进度条复用 drawWithCache 元素

### 调研

- 接续第 110 轮后续项：`GlassProgressBar` 直接 `Modifier.drawWithCache { … }`；勾选变化或进度更新触发 `SelectionSummary`/`TrashSummary` 重组时（`fraction` 变化 → 进度条参数变化），都会生成新的 DrawWithCacheElement 使缓存失效并重建 track/fill 渐变 Brush。进度条在勾选弹窗/回收站弹窗滚动区域外，常随勾选/统计刷新重组。
- 改为 `val bar = remember(progress) { Modifier.drawWithCache { … } }` 并 `.then(bar)`：`progress` 是 `animateFloatAsState` 返回的稳定 State，缓存元素在重组间复用，进度仍只写绘制阶段；`semantics` 块、`target`、RTL 偏移、圆角与渐变不变。

### 改动

- `MainActivity.kt` 的 `GlassProgressBar` 把 `drawWithCache` 抽到 `remember(progress)` 内的 `Modifier` 并在原 modifier 链上 `.then(bar)`。
- `test_ui_details.py` 新增断言：`GlassProgressBar` 含 `val bar = remember(progress) {`、`Modifier.drawWithCache {` 与 `}.then(bar),`，其余原有进度条契约保留。

### 验证

- HEAD（第 110 轮）副本上进度条仍直接 `drawWithCache`，新断言失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（ui 76），glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 同模式可评估 `BackdropArt`（当前在 `AdgodApp` 组合内且依赖尺寸，重组频率低）与 `liquid-dock` 内 `graphicsLayer` 块复用。
- `StaticCard` 的 `RoundedCornerShape(20.dp)`/`Color.White.copy` 每次重组重新分配，可提升为文件级常量或 remember。

## 第 112 轮（2026-12-19）— 主题 A/C：勾选删除批内缓存任务根 realpath

### 调研

- 接续第 109 轮后续项：`deleteSelectedScript` 的 `adgod_selection_safe` 对每个勾选路径都 fork 一次 `readlink -f "$adgod_root"` 再 fork 一次 `readlink -f "$adgod_f"`；同一任务的勾选路径根相同（apkclean 等只有一个根），root realpath 在整批删除期间不变（系统根，且候选已在同一脚本开头复扫确认）。
- 在生成脚本时按唯一根预解析一次：`adgod_selection_realpath <root> && adgod_root_real_N=$ADGOD_REAL || adgod_root_real_N=''`，`adgod_selection_safe` 改为接收预解析 root real（第四个参数为 link 标志），空值直接判失败；文件本身/父目录的 `readlink -f` 防符号链接逃逸校验保持原样。

### 改动

- `Cleaner.java` 的 `selectionPathGuard` 签名改为 `adgod_selection_safe f root root_real link`；`deleteSelectedScript` 先收集去重路径与唯一根、预解析各根 realpath 变量，再生成逐项处理代码（`"$adgod_root_real_N"` 传入）。
- `test_core_logic.py` 的删除契约补充：脚本含 `adgod_root_real_0=$ADGOD_REAL` 与 `"$adgod_root_real_0"`；带 grep+readlink wrapper 运行时 grep 仍 1 次（`ADGOD_SCAN_DONE`）、`readlink` 从每匹配项 2 次降为 3 次（1 次根预解析 + 2 个匹配文件）。

### 验证

- HEAD（第 111 轮）副本上脚本无根预解析，断言失败；实现后通过（首次断言按路径数预估 readlink=4，实测未入选中清单的路径不触发校验，修正为 3）。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（core_logic 31、security_safety 9、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；防逃逸语义由既有 security/`delete_selected` 用例覆盖（符号链接、`..`、越界路径均拒绝）；未改版本、不发包、不 push。

### 后续

- `deleteSelectedScript` 回收站模式下 `adgod_disp` 命令替换仍每项一个子壳，可评估直接内联清洗（同第 104 轮 brokenlink）。
- 主题 E（去重解析 helper）与 H（补测试）仍待轮换。

## 第 113 轮（2026-12-19）— 主题 A/H：勾选删除显示名内联展开，去每项子壳

### 调研

- 接续第 112 轮后续项：`deleteSelectedScript` 每条删除/移入回收站/跳过/失败提示都写 `\"$(adgod_disp \"$f\")\"`，命令替换为每个选中（及被跳过）路径 fork 一个子壳，只为执行内建 printf 的清洗函数。
- 改为在拿到 `f=` 后立即内联一次清洗：`adgod_name=$f; adgod_name=${adgod_name%%"$ADGOD_LF"*}; adgod_name=${adgod_name%%"$ADGOD_CR"*};`（`ADGOD_LF`/`ADGOD_CR` 已由 prelude 的 `displayShFunction()` 定义），各处 printf 直接引用 `$adgod_name`；显示截断口径（首个换行/回车之前）与原 `adgod_disp` 逐字符一致，真实删除/回收路径仍用原始 `$f`。

### 改动

- `Cleaner.java` 的 `deleteSelectedScript` 每个路径生成 `adgod_name` 内联清洗，替换原有 4 处 `$(adgod_disp "$f")` 命令替换。
- `test_core_logic.py` 的删除契约新增断言：脚本无 `$(adgod_disp "$f")`，并含两条 `adgod_name=${adgod_name%%…}` 清洗语句（原有 `STAT=2|8`、跳过/拒绝与 grep/readlink 计数断言不变）。

### 验证

- HEAD（第 112 轮）副本上脚本仍有 `$(adgod_disp "$f")`，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：214 项 unittest（core_logic 31、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；含 TAB/换行的特殊文件名在既有用例中显示为截断前内容且其余项计数/删除结果不变；未改版本、不发包、不 push。

### 后续

- `deleteSelectedScript` 非回收站模式每项仍一次 `stat -c %s`（或 `du -sk`）取大小，可在筛选后按批统计（需保持逐项跳过/失败语义）。
- 主题 E（协议解析 helper 去重）与 H（补测试）仍待轮换。

## 第 114 轮（2026-12-19）— 主题 A/C：回收站模式勾选删除跳过无用的大小探测

### 调研

- 接续第 113 轮后续项：`deleteSelectedScript` 在进入回收站/直接删除分支之前，总是先对每个勾选项执行 `sz=$(stat -c %s "$f")`（目录项 `du -sk`）；但回收站分支只累计项数 `n`，`b` 保持 0（输出 `STAT=n|0`），`sz` 从未被使用，等于每个勾选项白白 fork 一次 `stat`/`du`。
- 将大小探测移入非回收站分支（仍在 `rm` 之前计算，保证删除前取到大小）；回收站分支直接 `adgod_trash_move`。真实移动、索引写前记录、失败回滚与显示清洗均不变。

### 改动

- `Cleaner.java` 的 `deleteSelectedScript` 仅在 `trash == false` 时生成大小探测（`stat -c %s` / `du -sk`），回收站模式不生成任何大小探测语句。
- `test_core_logic.py` 新增 1 项契约：回收站=1 时 apkclean 勾选删除脚本不含 `sz=$(stat -c %s "$f")`，带 `stat`/`du` wrapper 运行时两者调用数均为 0，同时 `STAT=1|0` 且文件被移走。

### 验证

- HEAD（第 113 轮）副本上回收站模式仍生成大小探测，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：215 项 unittest（core_logic 32、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；回收站索引与恢复路径由既有回收站用例覆盖；未改版本、不发包、不 push。

### 后续

- 非回收站模式仍逐项 `stat` 取大小，可在不破坏逐项安全守卫的前提下评估批量预取。
- 主题 E（协议解析 helper 去重）/主题 H（补测试覆盖）仍待轮换。

## 第 115 轮（2026-12-19）— 主题 A/H：存储分析失败路径去命令替换子壳并补失败路径契约

### 调研

- 接续第 113 轮后续项：`storageScan` 失败路径用 `printf '%s：%s\n' "$adgod_reason" "$(adgod_storage_show "$d")" >> "$T/fail"`，命令替换 + 函数内 `printf | awk` 管道，每个失败路径约多出 2 个子壳 fork；且既有测试未覆盖存储分析的失败路径转义与部分结果文案。
- `adgod_storage_show` 改为读取文件参数（`LC_ALL=C awk '…' "$1"`，转义程序逐字符不变）；失败分支先用内建 `printf` 把原因前缀与路径写入 `$T/failpath`/`$T/fail`，再单次调用 awk 追加转义结果与换行，无命令替换与管道；所有写入失败仍走原“未完成路径记录写入失败：扫描未完成”`exit 1`。

### 改动

- `Cleaner.java` 的 `storageScan`：`adgod_storage_show` 改为文件入参单 awk；失败分支拆为四步内建/单 awk 写入（`$T/failpath` 临时路径文件），去掉 `$(adgod_storage_show …)`。
- `test_cleanup_perf.py` 新增 1 项契约：脚本无 `$(adgod_storage_show`、含 `adgod_storage_show "$T/failpath" >> "$T/fail"`；注入 du 对含 `Fail` 路径返回 1 时输出“部分结果”“未完成路径及原因”、转义后的 `Fail\nName\tX` 与“不可读或测量失败（du退出码 1）”。

### 验证

- HEAD（第 114 轮）副本上脚本仍有命令替换，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：216 项 unittest（cleanup_perf 60、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；失败原因分类、预算、TOP30 与 `STAT=0|0` 口径不变；未改版本、不发包、不 push。

### 后续

- `storageScan` 成功路径每项仍 `printf | base64` 编码（adgod_storage_b64），可评估在批量后统一编码或接受单项成本。
- 主题 E（协议解析 helper 去重）/主题 H（补测试覆盖）仍待轮换。

## 第 116 轮（2026-12-19）— 主题 A/H：存储分析路径编码改文件入参，去管道与命令替换

### 调研

- 接续第 115 轮后续项：`storageScan` 成功项用 `adgod_encoded=$(adgod_storage_b64 "$d")`，函数内部 `printf '%s' "$1" | base64`（无 `-w 0` 时再加 `| tr`），每个成功项多出命令替换子壳与管道左侧子壳。
- 改为：`printf '%s' "$d" > "$T/dpath"`（内建、无 fork）后 `adgod_storage_enc "$T/dpath" "$T/enc"`：支持 `-w 0` 时 `base64 -w 0 < dpath > enc`（单进程、无管道），回退路径 `base64 < dpath | tr -d '\r\n' > enc`；再用内建 `read -r` 取回 `$ADGOD_STORAGE_ENC`（无尾换行时仍赋值），编码失败/空值仍落到“路径编码失败”。字节口径仍是不含换行的原始路径字节。

### 改动

- `Cleaner.java` 的 `storageScan` 用 `adgod_storage_enc`（文件入参、结果变量）替换 `adgod_storage_b64` 命令替换，成功项写入改用 `$ADGOD_STORAGE_ENC`。
- `test_cleanup_perf.py` 新增 1 项契约：脚本不含 `adgod_storage_b64`、含 `adgod_storage_enc "$T/dpath" "$T/enc"`；含换行+TAB 目录名与普通目录两项时 `base64 -w 0` 恰 3 次（probe+2 编码）、`base64 -d` 2 次（TOP 解码）、无 `tr`，排名输出转义路径正确。

### 验证

- HEAD（第 115 轮）副本上脚本仍用 `adgod_storage_b64`，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：217 项 unittest（cleanup_perf 61、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`base64` 回退分支（无 `-w 0`）行为沿用既有 `base64_wrap_fallback` 用例；未改版本、不发包、不 push。

### 后续

- `storageScan` TOP 展示每条仍 `printf | base64 -d` 解码一次（含子壳），可评估复用文件入参解码并在非长效临时文件上读取。
- 主题 E（协议解析 helper 去重）/主题 H（补测试覆盖）仍待轮换。

## 第 117 轮（2026-12-19）— 主题 A/H：存储分析 TOP 解码与展示去管道子壳

### 调研

- 接续第 116 轮后续项：`storageScan` TOP30 展示循环每条仍 `adgod_path=$(printf '%s' "$adgod_encoded" | base64 -d && printf '.')`（管道左侧子壳）与 `adgod_fmt=$(printf '%s\n' "$adgod_path" | awk …)`（再一条管道与子壳），每条最多 2 次额外子壳。
- 改为：内建 `printf '%s' > "$T/b64"` 落盘后 `adgod_path=$(base64 -d < "$T/b64" … && printf '.')`；展示 awk 以 `LC_ALL=C awk -v size=… -v max=… '…' "$T/shown" > "$T/fmt"` 直接读临时路径文件，再用内建 `IFS="$ADGOD_TAB" read -r adgod_mb adgod_bar adgod_esc < "$T/fmt"` 取三字段（无尾换行时 `read` 仍赋值，故预先清空三变量）。写入/解码/格式化失败仍分别累加 `adgod_failed` 并继续，文案不变。

### 改动

- `Cleaner.java` 的 `storageScan` 展示循环改为临时文件入参解码与单 awk 输出，去掉 `printf | base64 -d` 与 `printf | awk` 两条管道命令替换。
- `test_cleanup_perf.py` 的存储契约新增断言：脚本无 `| base64 -d`、无 `| awk -v size`，含 `base64 -d < "$T/b64"` 与 `> "$T/fmt"`（原 `base64` 调用次数与转义路径断言保留并全部通过）。

### 验证

- HEAD（第 116 轮）副本上脚本仍含两条管道命令替换，契约失败；实现后通过。
- 串行全部 12 个 `tools/*.py` rc=0：217 项 unittest（cleanup_perf 61、ui 76），glass ALL PASS；`git diff --check` 通过。
- 无真机验收；TOP 展示格式、条形、`LC_ALL=C` 字节转义与部分结果计数不变；未改版本、不发包、不 push。

### 后续

- 存储分析 `/proc/uptime` 每项一次 `adgod_storage_now` 读取，可评估按需减少（需保留每项前预算判定语义）。
- 主题 E（协议解析 helper 去重）/主题 H（补测试覆盖）仍待轮换。

## 第 118 轮（2026-12-19）— 主题 C/A：回收站索引复用已校验 Base64，勾选键按需生成

### 调研

- `adgod_consume_index` 对每条索引记录都无条件执行 `adgod_key="$(adgod_b64 "$dest")$ADGOD_TAB$(adgod_b64 "$orig")"`：即使 `全部恢复/清空`（`adgod_all=1`）根本不使用键，也仍为每条记录多跑两次 `adgod_b64`（每次 printf|base64 两个子进程）；选择模式则重复编码刚刚在 `adgod_parse_index_line` 中校验过的 V2 字段。
- `adgod_parse_index_line` 已把 V2 的 Base64 字段解码并用重编码做规范校验，但未把已校验 token 暴露出来，导致 `adgod_consume_index` 和 `trashListScript` 再次命令替换编码。
- 同文件 `trashListScript` 每条输出也用 `$(adgod_b64 "$dest")`/`$(adgod_b64 "$orig")` 重新编码。

### 改动

- `Cleaner.java` 的 `trashShellFunctions`：`adgod_parse_index_line` 继续校验后保存 `ADGOD_PARSED_DEST_B64`/`ADGOD_PARSED_ORIG_B64`；新增 `adgod_index_key`（优先复用 token，仅旧式明文记录才编码回退）。
- `adgod_consume_index`：`adgod_all=1` 时跳过键生成直接处理；选择模式用 `adgod_index_key` 生成键后再查 `adgod_selected`。
- `trashListScript`：优先使用已校验 token，仅无 token 的旧记录才调用 `adgod_b64`。
- `test_core_logic.py` 新增 1 项契约/计数回归：8 条 V2 记录下恢复全部与列表输出的 `base64 -d` 均为 16 次、`base64 -w 0` 均为 17 次（2×N 校验编码 + 1 次探测）；旧实现额外多出 2×N 次键编码。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：core_logic 33、cleanup_perf 61、ui_details 76 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；旧式明文索引与特殊文件名（TAB/换行/中文）路径沿用既有回收站用例并通过；未改版本、不发包、不 push。

### 后续

- `adgod_decode_path` 每条 V2 字段仍做 1 次 `base64 -d` + 1 次重编码校验（4 次/记录），可评估在不降低规范校验强度的前提下合并/缓存；`adgod_consume_index` 永久删除仍逐项 `du -sb`。
- 主题 E（协议解析/转义 helper 去重）与 B/D/F/G 轮换仍待推进。

## 第 119 轮（2026-12-19）— 主题 A/H：回收站消费提示内联清洗显示名，去每项子壳

### 调研

- `adgod_consume_index` 在缺失对象、原位置冲突、恢复成功/失败、永久删除成功/失败的 6 条提示里都写 `$(adgod_disp "$orig")`；每条被处理（及跳过）的索引项都会为内建参数展开 fork 一次子壳。与第 113 轮 `deleteSelectedScript` 同类问题。
- 显示清洗口径固定为截断到首个换行/回车之前；同一记录的多条分支只输出其中一条，可在进入处理分支后一次性内联计算 `$adgod_name`。

### 改动

- `Cleaner.java` 的 `adgod_consume_index`：在确认选中后内联计算 `adgod_name=$orig` 并依次截断 `ADGOD_LF`/`ADGOD_CR`，6 处提示全部改用 `$adgod_name`，移除 `$(adgod_disp "$orig")` 命令替换；真实移动/删除路径仍用原始 `$orig`。
- `test_core_logic.py` 的回收站恢复伪造统计用例新增脚本契约：不含 `$(adgod_disp "$orig")`，包含两条内联截断语句（原有 `STAT=6|6` 防伪造断言保留）。

### 验证

- 串行全部 11 个 `tools/test_*.py` rc=0：core_logic 33、cleanup_perf 61、ui_details 76 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；含 `\r`/换行的回收站文件名恢复后内容与显示截断口径由既有用例覆盖并通过；未改版本、不发包、不 push。

### 后续

- `adgod_parse_index_line` 每条 V2 字段仍做 `base64 -d` + 重编码校验（4 次 base64/记录），可评估在锁内批量或在解析时复用解码结果。
- 主题 E（协议解析/转义 helper 去重）与 B/D/F/G 轮换仍待推进。

## 第 120 轮（2026-12-19）— 主题 B/D：勾选标记复用 drawWithCache 元素

### 调研

- 接续第 110/111 轮玻璃绘制缓存模式，轮换回玻璃/UI 侧：勾选弹窗每行右侧 `CheckMark` 的 `.drawBehind {}` 在每次 CheckSpring 动画帧都新建 `CornerRadius(6.dp.toPx())` 与 `Stroke(width = 1.dp.toPx())`；勾选弹窗滚动、筛选或勾选状态变化触发重组时也会重建 draw 元素。
- 勾选标记尺寸固定 24dp，圆角/描边半径只随 density（绘制环境）确定，可在 `drawWithCache` 中缓存，`onDrawBehind` 只读取 `progress.value` 插值颜色；不改变玻璃视觉、常开材质、LazyColumn+玻璃行结构。

### 改动

- `MainActivity.kt` 的 `CheckMark`：把 `.drawBehind` 改为 `val mark = remember(progress) { Modifier.drawWithCache { … } }`，在缓存块内创建 `radius` 与 `stroke`，`onDrawBehind` 只做颜色/alpha 插值；modifier 链改为 `.size(24.dp).clearAndSetSemantics { }.then(mark)`。
- `test_ui_details.py` 更新并加强勾选标记契约：断言 `val mark = remember(progress) {`、`Modifier.drawWithCache {`、`onDrawBehind {`、`val stroke = Stroke(width = 1.dp.toPx())` 与 `style = stroke`，保留 `progress.value` 仅绘制/图层两处读取及既有动画断言。

### 验证

- 串行全部 11 个 `tools/test_*.py` rc=0：ui_details 76、core_logic 33、cleanup_perf 61 等，glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- `rowSurface` 高亮分支每帧仍在 draw 内创建 `CornerRadius`/`Stroke`，可评估同样缓存；`StaticCard` 的 `RoundedCornerShape(20.dp)` 重组时重复创建，可提升为文件级常量。
- 主题 A 清理引擎后续：`adgod_decode_path` 每字段仍有 decode+重编码两次 base64，可评估文件入参减少管道子壳。

## 第 121 轮（2026-12-19）— 主题 B/D：玻璃行底板与卡片形状缓存，去每帧/重组分配

### 调研

- 接续第 120 轮后续项：`Modifier.rowSurface` 的普通行 `drawBehind` 与高亮行动画分支每帧都新建 `CornerRadius(14.dp.toPx())` 与 `Stroke(width = 1.dp.toPx())`；普通行每次重组也会重新创建 draw 元素，LazyColumn+玻璃行滚动/勾选刷新时持续分配。高亮分支的 `progress` 是稳定 State，可像第 110/111 轮一样在 `remember` 内复用 `drawWithCache` 元素，绘制阶段只读 `progress.value`。
- `StaticCard` 每次重组都新建 `RoundedCornerShape(20.dp)`；形状是静态常量，可提升为文件级 `CardShape` 复用，视觉与玻璃沿边高光不变。

### 改动

- `MainActivity.kt` 新增文件级 `CardShape = RoundedCornerShape(20.dp)`，`StaticCard` 的背景与描边改用它。
- `rowSurface`：普通行改为 `remember(density) { Modifier.drawWithCache { … } }` 缓存圆角/描边；高亮行改为 `remember(progress, density) { Modifier.drawWithCache { … } }`，`onDrawBehind` 只读 `progress.value` 插值金底/描边；保持普通行无 `animateFloatAsState`。
- `test_ui_details.py` 更新并加强行底板契约：断言 `return remember(density) {`、`val surface = remember(progress, density) {`、`Modifier.drawWithCache {`、两处 `onDrawBehind {`、`val stroke = Stroke(width = 1.dp.toPx())` 与两处 `style = stroke`，保留勾选渐变/弹簧断言。

### 验证

- 串行全部 11 个 `tools/test_*.py` rc=0：ui_details 76、core_logic 33、cleanup_perf 61 等，glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- `FlatButton`/`CheckMark` 焦点描边等 `drawBehind` 仍每帧创建 `Offset/Size/CornerRadius/Stroke`，可评估继续复用 `drawWithCache`。
- 主题 A 清理引擎：`adgod_b64`/`adgod_decode_path` 仍用 `printf | base64` 管道，可评估锁内文件入参减少子进程。

## 第 122 轮（2026-12-19）— 主题 A/C：回收站 Base64 编解码改锁内文件入参，去管道子壳

### 调研

- 接续第 120/121 轮后续项与第 118 轮计数基线：`trashShellFunctions` 的 `adgod_b64` 每次编码都执行 `$(printf '%s' "$1" | base64 …)`（多层命令替换 + 管道），`adgod_decode_path` 也执行 `$(printf '%s' "$1" | base64 -d …)`；每条 V2 索引记录解析要 2 次解码 + 2 次重编码校验，额外多出多个 printf/管道子进程。
- 回收站所有读写都在 `adgod_lock_index`（flock）内串行执行，index 私有目录已由锁创建且 `umask 077`。可把输入写入 `$ADGOD_INDEX_DIR/.work.$$.*`，由 `base64` 直接读文件、输出用 shell 内建 `read` 循环合并（同时替代 fallback 的 `tr`），并在 `adgod_unlock_index` 一次清理工作文件；`base64` 调用次数与规范校验口径不变。

### 改动

- `Cleaner.java` 的 `trashShellFunctions`：
  - `adgod_b64` 优先把参数写入 `.work.$$.in`，用 `base64 -w 0 < in > .work.$$.out`（无 `-w 0` 时 `base64 < in > out`），再用 `while IFS= read -r` 拼接输出行并去掉 `ADGOD_CR`；仅当锁目录写入失败才回退原管道实现。
  - `adgod_decode_path` 优先把 token 写入 `.work.$$.dec` 后 `base64 -d < file`，写入失败才回退管道。
  - `adgod_unlock_index` 解锁后清理 `.work.$$.in/.out/.dec`，避免遗留私有路径临时文件。
- `test_core_logic.py` 新增 1 项契约/运行回归：断言脚本包含文件入参三处主路径与 unlock 清理；特殊文件名（`-` 开头、换行、TAB、中文）恢复成功且 `.work.*` 已清理；base64 不支持 `-w` 时长中文路径仍通过文件入参 + read 拼接恢复，索引与工作文件无残留。

### 验证

- 串行全部 11 个 `tools/test_*.py` rc=0：core_logic 34、cleanup_perf 61、ui_details 76 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；第 118 轮 base64 调用计数断言保持通过（次数未变，仅管道/printf 子进程减少）；未改版本、不发包、不 push。

### 后续

- `adgod_trash_move` 每个文件仍单独 lock/index 重写一次（批量回收站清理 N 文件为 N 次整索引复制），可评估批内一次解锁或批量追加事务。
- `adgod_consume_index` 永久删除仍逐项 `du -sb`，可在保持失败保留索引语义下批量统计。

## 第 123 轮（2026-12-19）— 主题 A/E：勾选协议 Base64 编解码改私有临时文件入参

### 调研

- 接续第 122 轮回收站索引去管道改造：勾选链路 `selectionProtocolFunctions()` 的 `adgod_b64_enc`、`adgod_decode_item` 仍是 `printf '%s' "$1" | base64 …`（部分还经 `tr -d '\r\n'`）的管道子壳；`dupscan` 勾选对每个候选先编码、哈希阶段再解码并重编码校验，每条记录多次 fork 管道子进程。
- `scanListScript` 已在每个选择脚本私有 `mktemp -d` 目录 `$T` 内运行，并在 EXIT trap 清理；可直接把待编码/待解码内容写入该目录的 `.b64.*`/`.dec.*` 工作文件，用 `base64 < in > out` 与 shell 内建 `read` 循环合并输出，避免管道/tr 子壳，同时保持 Base64 调用次数与规范重编码校验口径。
- `hashShards` 的 4 个后台 worker 是同一 shell 的后台子壳（`$$` 相同），若共用 `$$` 工作文件名会并发互相覆盖；需为分片 worker 导出独立 `ADGOD_SEL_WORK=$k`。

### 改动

- `Cleaner.java`：
  - `selectionTmpInit` 创建私有临时目录后导出 `ADGOD_SEL_TMP="$T"`，随现有 EXIT trap 一并清理。
  - `selectionProtocolFunctions`：`adgod_b64_enc` 优先写入 `$ADGOD_SEL_TMP/.b64.$work.in` 并用 `base64 -w 0 < … > …`（无 `-w` 时 `base64 < … > …`）后由内建 `read` 循环去掉 `ADGOD_CR` 并拼接；写入失败才回退原管道实现。`adgod_decode_item` 优先写 `.dec.$work.in` 并用 `base64 -d < …`；工作标识取 `ADGOD_SEL_WORK` 或 `$$`。补 `ADGOD_CR='\r'` 初始化。
  - `hashShards` 每个后台分片子壳启动时设置并导出 `ADGOD_SEL_WORK=$k`，避免 4 路并行哈希复用同一工作文件。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_selection_base64_wrap_fallback_still_works`：改为带日志的 base64 wrapper 拒绝 `-w`，断言探测后文件入参回退可用、无 `tr` 子进程。
  - 新增 `test_selection_base64_file_backed_uses_private_tmp_and_cleans_up`：断言导出私有临时目录、文件入参编解码契约、并行分片工作标识、特殊文件名编码无 `tr` 且运行后 `.adgod-selection.*` 无残留。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 62、core_logic 34、ui_details 76 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；特殊文件名（空格/TAB/换行/中文）与 `dupscan` 多分片哈希回归通过；未改版本、不发包、不 push。

### 后续

- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `adgod_consume_index` 永久删除仍逐项 `du -sb`，可评估在失败保留索引语义下批量统计。
- `FlatButton`/`StaticRow` 焦点描边 `drawBehind` 仍每帧创建 `Offset/Size/CornerRadius/Stroke`，可评估继续复用 `drawWithCache`。

## 第 124 轮（2026-12-19）— 主题 B/D：按钮焦点/底色与交互行焦点复用 drawWithCache

### 调研

- 接续第 120/121 轮玻璃/勾选绘制缓存：`FlatButton` 焦点描边 `drawBehind` 与按下底色 `drawBehind` 在焦点/按压动画帧或重组时重复创建 `Offset/Size/CornerRadius/Stroke`；`StaticRow` 焦点描边也在每次绘制重建圆角与描边。焦点与按压状态是稳定的 `State`/布尔值，可按 density 与静态颜色在 `remember` 中缓存 `drawWithCache` 元素。
- 继续保持视觉、命中区域、图层缩放与原生语义不变；未聚焦时在 `drawWithCache` 缓存块直接返回空 `onDrawBehind`，避免绘制期做条件分支与形状分配。

### 改动

- `MainActivity.kt`：
  - `FlatButton` 新增 `val density = LocalDensity.current`，焦点描边改 `val focusRing = remember(enabled, focused, contentColor, density) { Modifier.drawWithCache { … } }`，圆角/内缩/描边在缓存块计算，`onDrawBehind` 只绘制；按下底色改 `val fill = remember(press, backgroundColor, enabled, density) { Modifier.drawWithCache { … } }`，圆角缓存，`onDrawBehind` 只读取 `press.value` 插值 alpha；modifier 链改为 `.then(focusRing)` / `.then(fill)`。
  - `StaticRow` 焦点描边改 `val focusRing = remember(focused, density) { Modifier.drawWithCache { … } }`，缓存 14dp 圆角与 2dp 描边，未聚焦返回空 `onDrawBehind`，链上改用 `.then(focusRing)`。
- `tools/test_ui_details.py`：
  - 更新 round74/round80 焦点与底色契约以匹配 `remember`/`drawWithCache` 结构，保留命中区域、语义与链上顺序断言。
  - 新增 `test_round124_focus_rings_and_button_fill_use_draw_with_cache`：断言两处焦点环与按钮底色的形状/描边声明位于 `onDrawBehind` 之前、未聚焦早退与 `press.value` 仅在绘制阶段读取。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：ui_details 77、core_logic 34、cleanup_perf 62 等，glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `adgod_consume_index` 永久删除仍逐项 `du -sb`，可评估在失败保留索引语义下批量统计。
- 其余零散 `drawBehind`（TopBar 状态点、其余图标/背景分支）可继续巡查是否每帧分配对象。

## 第 125 轮（2026-12-19）— 主题 A/C：回收站父路径安全校验缓存根目录 realpath 并前置存在性检查

### 调研

- 接续第 118-123 轮回收站清理性能：`adgod_parent_safe` 每次恢复/移入回收站都为 `ADGOD_PATH_ROOT` 执行一次 `readlink -f`；恢复 N 项同一根（例如 `/storage/emulated/0`）会重复 N 次（恢复路径还会调用两次父路径安全校验，合计 4 次 `readlink`/项）。根目录在一轮脚本内固定，可按根路径缓存其解析结果，同时保留不同根切换时的重新解析。
- `adgod_trash_move` 在加锁前先做 `adgod_parent_safe`（含 `readlink` 子进程），但若源已不存在或目标已存在最终也会失败；把纯路径存在性检查前置可省掉这些无效场景的 `readlink`/加锁，锁内原有复检与 write-ahead 语义不变。

### 改动

- `Cleaner.java`：
  - `adgod_parent_safe` 增加 `ADGOD_REAL_ROOT_KEY`/`ADGOD_REAL_ROOT_VAL` 缓存：同一 `ADGOD_PATH_ROOT` 命中缓存不再 fork `readlink -f`，根路径变化（不同允许根）时重新解析并校验非空。
  - `adgod_trash_move` 先做 `adgod_pair_safe` 与源存在/目标不存在预检，再做 `adgod_parent_safe` 与加锁；锁内仍重新检查源/目标存在性，保留竞态防护、索引 write-ahead 与失败回滚。
- `tools/test_core_logic.py` 新增 `test_trash_parent_safe_caches_root_realpath_per_root`：混合 4 个 SD 路径与 2 个 `/data/data` 路径恢复，统计 `readlink` 调用，断言每个允许根只解析一次根 realpath（共 2 次）、总 `readlink` 调用不超过 `2N+2`，且全部恢复成功。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：core_logic 35、security_safety 9、cleanup_perf 62、ui_details 77 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；跨根缓存键切换、恢复冲突保留索引与 `adgod_trash_move` 失败回滚回归通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除仍逐项 `du -sb`，可评估在失败保留索引语义下批量统计。
- `trashListScript` 每项仍逐次 `du -sb`，可评估在不改变条目顺序/特殊文件名语义下批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 126 轮（2026-12-19）— 主题 A/E：数据库瘦身合并元数据 stat，回收站前奏去重复函数定义

### 调研

- 接续第 125 轮清理引擎细节：`dbVacuum` 对每个数据库分别执行 `stat -c %s` 与 `stat -c %u:%g` 两次取元数据，随后 VACUUM 后再 `stat -c %s`；前两次可合并为一次 `stat -c '%s %u:%g'`（输出字段固定为 `大小 uid:gid`），保留 VACUUM 后大小统计与 chown 归属。
- `prelude(trash=true)` 先拼接 `displayShFunction()`，又拼接自带 `displayShFunction()` 的 `trashShellFunctions()`，导致回收站模式生成脚本重复定义 `ADGOD_LF/ADGOD_CR/adgod_disp`；回收站函数已自带显示清洗，可只在非回收站时前置定义。同时 `parseStats` 每次调用都重新编译固定正则，可提升为静态 Pattern。

### 改动

- `Cleaner.java`：
  - 新增静态 `STAT_PATTERN`，`parseStats` 复用。
  - `prelude` 在 `trash=true` 时不再额外前置 `displayShFunction()`，由 `trashShellFunctions()` 提供唯一顶层定义（xargs 回收站 worker 内嵌副本仍保留）。
  - `dbVacuum` 将 `before`/`own` 两次 stat 合并为一次 `stat -c '%s %u:%g'`，用参数展开拆出 `before` 与 `own`，保留 VACUUM 后 stat 与 chown。
- `tools/test_cleanup_perf.py` 新增 `test_dbvacuum_reads_metadata_once_and_runs_three_sqlite_steps`：用伪 sqlite3/stat 运行真实 dbVacuum 脚本，断言每个库 stat 仅 2 次（合并元数据 + VACUUM 后）、integrity_check/wal_checkpoint/VACUUM 各 1 次、`STAT=2|0`。
- `tools/test_core_logic.py` 回收站勾选删除用例新增顶层脚本函数计数断言（顶层 + xargs worker 共 2 处，旧版重复前奏为 3 处）。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 63、core_logic 35、ui_details 77 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`parseStats` 既有锚定/饱和用例通过；未改版本、不发包、不 push。

### 后续

- `dbVacuum` 的 `wal_checkpoint` 与 `VACUUM` 仍各起一次 sqlite3（需保持 checkpoint 失败仍尝试 VACUUM 语义，暂不合并）。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 127 轮（2026-12-19）— 主题 B/D：静态圆角与胶囊形状常量复用

### 调研

- 接续第 121 轮 `CardShape` 清理：`CheckRow` 每次重组仍新建 `RoundedCornerShape(8.dp)`，`StaticListDialog` 每次重组新建 `RoundedCornerShape(22.dp)`；两大热路径（勾选行浏览链接、列表弹窗）均可在文件级复用形状常量。
- `liquid-dock` 内 `LiquidBottomTabs` 已有 `private val DockLensShape = Capsule()` 但有两处仍调用 `Capsule()`；`LiquidButton` 三处 `Capsule()` 每次组合/重组重建。`Capsule()` 形状静态，可提升为文件级常量并全部复用，视觉与 `drawBackdrop`/`clip` 语义不变。

### 改动

- `MainActivity.kt` 新增 `RowLinkShape = RoundedCornerShape(8.dp)`、`DialogShape = RoundedCornerShape(22.dp)`；`CheckRow` 浏览器链接改用 `.clip(RowLinkShape)`，`StaticListDialog` 去掉局部 `val shape` 并用 `DialogShape` 于背景/描边。
- `LiquidBottomTabs.kt` 的 `drawBackdrop(shape = { ... })` 与无 backdrop 回退背景改用 `DockLensShape`。
- `LiquidButton.kt` 新增 `private val ButtonShape = Capsule()`，`drawBackdrop` 形状、回退背景与 `.clip(...)` 全部复用。
- `tools/test_ui_details.py` 更新两处形状契约，并新增 `test_round127_static_shapes_reused_across_compose_frames`：断言形状常量各只构造一次、弹窗不含局部形状构造、`Capsule()` 在 liquid-dock 两文件内各仅常量调用一次且引用统一。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：ui_details 78、cleanup_perf 63、core_logic 35 等，glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `LiquidButton` 阴影 `drawBehind` 与 `LiquidBottomTabs` 回退 `drawWithContent` 仍每帧计算变换/形状，可继续评估 `drawWithCache` 或复用缓存。

## 第 128 轮（2026-12-19）— 主题 A/E：Base64 编解码去命令替换子壳，结果走全局变量

### 调研

- 接续第 122/123 轮文件入参 Base64 改造：回收站 `adgod_b64` 与勾选协议 `adgod_b64_enc` 仍通过 `$(adgod_b64 ...)`/`$(adgod_b64_enc ...)` 调用，每编码一个字段或校验一项就 fork 一次命令替换子壳（外部 base64 次数已优化但 shell 子壳仍存在）。
- 改为 `adgod_b64_fill` / `adgod_b64_enc_fill` 在当前 shell 内计算并写入全局 `ADGOD_B64_RESULT`，原 `adgod_b64` / `adgod_b64_enc` 保留为薄输出包装；索引写入/键生成/解码校验/列表回退以及勾选项输出、dupscan 候选编码、cachetop 候选编码、哈希阶段校验全部改用 fill 版本，保持外部 base64 调用次数、文件入参、规范重编码校验与错误返回口径不变。

### 改动

- `Cleaner.java`：
  - `trashShellFunctions`：新增 `adgod_b64_fill`（原逻辑结果写入 `ADGOD_B64_RESULT`），`adgod_b64` 保留输出包装；`adgod_decode_path`、`adgod_index_key`、`adgod_write_record`、`trashListScript` 回退编码改用 fill。
  - `selectionProtocolFunctions`：新增 `adgod_b64_enc_fill`，`adgod_b64_enc` 保留输出包装；`adgod_emit_item`、`adgod_decode_item` 校验改用 fill；`cacheTopBatchBody` 两处与 `dupscan` 候选编码改用 fill。
- `tools/test_core_logic.py` 回收站索引复用用例新增断言：恢复脚本不含 `$(adgod_b64 "` 且包含 `ADGOD_B64_RESULT`。
- `tools/test_cleanup_perf.py` 勾选文件 Base64 契约用例新增断言：脚本含 `adgod_b64_enc_fill` 且不含 `$(adgod_b64_enc`。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：core_logic 35、cleanup_perf 63、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；Base64 调用次数回归断言（回收站 4 次/记录、勾选探测+编码计数）与特殊文件名/多分片哈希回归保持通过；未改版本、不发包、不 push。

### 后续

- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- `adgod_decode_path`/`adgod_decode_item` 解码变量捕获仍用命令替换子壳（`$(base64 -d < file; printf '.')`），可评估无子壳读取方案。

## 第 129 轮（2026-12-19）— 主题 A/E：Base64 解码改文件输出 + shell 内建读取，去命令替换子壳

### 调研

- 接续第 128 轮去命令替换子壳：`adgod_decode_path` 与 `adgod_decode_item` 仍用 `$(base64 -d < file; printf '.')` 捕获解码结果，每条 V2 索引字段（2 次/记录）与勾选哈希校验都要 fork 命令替换子壳。
- 可把 `base64 -d` 输出重定向到私有工作文件并追加 `.` 哨兵，再用 shell 内建 `while IFS= read -r` 逐行重建任意字节路径（保留中间/首尾换行与末尾点号），最后精确去掉一个哨兵 `.`；仅需一次 base64 外部进程与 shell 内建循环，不改变规范重编码校验与 base64 调用次数。

### 改动

- `Cleaner.java`：
  - `trashShellFunctions` 与 `selectionProtocolFunctions` 新增/复用 `adgod_read_var`（读文件到 `ADGOD_READ_RESULT`，行间补换行，保留空行与任意控制字符）。
  - `adgod_decode_path` 文件路径分支改为 `base64 -d < "$adgod_din" > "$adgod_dout"; printf '.' >> "$adgod_dout"; adgod_read_var ...; ADGOD_DECODED=${ADGOD_READ_RESULT%.}`；`adgod_unlock_index` 增加清理 `.work.$$.dec.out`。
  - `adgod_decode_item` 文件路径分支同样改为 `.dec.$work.out` + `adgod_read_var`；保留原管道回退分支。
- `tools/test_core_logic.py`：
  - 回收站 Base64 用例改用带首/尾换行与末尾点的文件名，断言脚本含 `base64 -d < "$adgod_din" > "$adgod_dout"`、`adgod_read_var`、`printf '.' >> "$adgod_dout"`，且 unlock 清理 `.work.$$.dec.out`。
  - 协议解码用例新增带私有临时目录的文件路径分支，断言含首/中/尾换行及末尾点的路径精确还原。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：core_logic 35、cleanup_perf 63、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`dupscan` 特殊文件名/多分片哈希、回收站索引/恢复/清空回归通过；未改版本、不发包、不 push。

### 后续

- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选协议 `adgod_b64_enc`/`adgod_b64` 薄包装目前仅测试/兼容路径使用，可评估是否还有未覆盖调用点。

## 第 130 轮（2026-12-19）— 主题 A/C：回收站解锁改 fd 关闭释放，工作文件清理移到 EXIT trap

### 调研

- 回收站 `adgod_trash_move` 每移入一个文件都要加锁/解锁一次；`adgod_unlock_index` 原先同时执行外部 `flock -u 1 >&9` 与 `rm -f .work.*`，每次解锁多启动 2 个外部进程（批量回收 N 个文件即多 2N 个进程）。
- Linux flock 锁属于打开文件描述；锁期间所有外部命令均同步执行并已退出，关闭持有锁的 FD 9 即可释放锁。工作文件（`.work.$$.in/.out/.dec/.dec.out`）都在应用私有 0700 索引目录内，可在脚本退出时由 EXIT trap 一次清理，不必每次解锁都 fork `rm`。

### 改动

- `Cleaner.java` 的 `trashShellFunctions`：
  - 新增 `adgod_cleanup_work` 与 `trap 'adgod_cleanup_work' EXIT`，统一清理本进程四个工作文件（xargs worker 各自 trap 清理自己的 PID 文件）。
  - `adgod_unlock_index` 简化为 `exec 9>&-`，通过关闭锁 FD 释放 flock；`adgod_lock_index` 的加锁与失败清理路径保持不变。
- `tools/test_core_logic.py` 更新工作文件契约断言：检查 trap/cleanup 函数及解锁形式，保留运行后无 `.work.*` 残留断言。
- `tools/test_security_safety.py` 新增 `test_trash_unlock_releases_flock_and_exit_trap_cleans_work_files`：在真实 helper 中加锁、写工作文件、解锁后用 `flock -n` 验证锁已释放，进程退出后断言无 `.work.*` 残留。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：security_safety 10、core_logic 35、cleanup_perf 63、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`adgod_trash_move` 失败回滚、索引迁移与恢复/清空回归通过；未改版本、不发包、不 push。

### 后续

- `adgod_trash_move` 每个文件仍做一次 flock 加锁与整索引原子重写（安全语义保留），可评估批内缓冲且不破坏中断可恢复性。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 131 轮（2026-12-19）— 主题 A/C：回收站批内单次加锁复用 locked 移入，并修复勾选删除工作文件清理

### 调研

- 接续第 130 轮回收站解锁优化：批量移入回收站时（规则垃圾 xargs 每批 64 个、勾选删除整批）仍对每个文件调用 `adgod_trash_move` 各加一次 flock，每批多 N-1 次加锁进程；锁内每个文件已同步完成，可在批内持锁复用。
- 拆分 `adgod_trash_move_locked`（不自行加解锁，保留路径/父路径安全、锁内存在性复检、write-ahead 追加、失败回滚）与 `adgod_trash_move`（预检、加锁、调用 locked、解锁）。批处理路径在批前加锁、循环调用 locked、批尾解锁；同时修正第 130 轮 EXIT trap 在 `deleteSelectedScript` 被选择目录清理 trap 覆盖的问题，使回收站模式同时执行 `adgod_cleanup_work`。

### 改动

- `Cleaner.java`：
  - 新增 `adgod_trash_move_locked`；`adgod_trash_move` 改为外层预检 + 加锁调用 locked + 解锁返回原状态码，保持直接调用与失败回滚语义。
  - `prelude` 的回收站 xargs worker 改为每批 `adgod_lock_index || exit 1` → 循环 `adgod_trash_move_locked` → `adgod_unlock_index`。
  - `deleteSelectedScript` 回收站分支在 entries 非空时整批加锁/解锁并调用 `adgod_trash_move_locked`；选择目录清理 EXIT trap 在回收站模式同时调用 `adgod_cleanup_work`，确保 `.work.*` 无残留。
- `tools/test_cleanup_perf.py`：
  - 70 文件回收站清理用例增加 flock 计数断言（外层 init 1 次 + 2 个 xargs 批各 1 次 = 3 次，不再逐文件加锁）。
  - 勾选回收站删除用例增加 flock 计数（prelude init + 整批 1 次 = 2 次）与 `.work.*` 无残留断言。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 63、core_logic 35、security_safety 10、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；`adgod_trash_move` 直接调用失败回滚、UNLOCK FD 释放、回收站索引迁移/恢复回归通过；未改版本、不发包、不 push。

### 后续

- 回收站索引 `adgod_index_append_locked` 仍每个文件一次 mktemp + cat 整索引 + mv（O(N²) 复制），可评估批内一次索引重写且保持 write-ahead/回滚语义。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 132 轮（2026-12-19）— 主题 A/E：包列表解析改 shell 内建，去 sed/tr 管道

### 调研

- `appCacheScript` 每次用 `pm list packages -3 | sed 's/^package://' | tr -d '\r'` 生成包名文件，`corpseScan` 与勾选 `corpse` 扫描也用 `sed | tr | tr` 构造已安装包名索引；每次任务额外起 3 个外部进程与管道子壳。
- 改为 shell 内建 `adgod_pkg_lines`/`adgod_pkg_index` 按行 `read`，参数展开去 `package:` 前缀与行尾 CR（用 `adgod_pcr=$(printf '\r')` 生成 CR，避免依赖脚本中可能被文本通道转换的字面 CR）。app 缓存直接写原始 `pm` 输出到临时文件再由内建循环规范化；残留报告与勾选扫描复用同一解析片段。

### 改动

- `Cleaner.java` 新增 `packageParseSh()`（`adgod_pkg_lines`、`adgod_pkg_index`）。
- `appCacheScript`：`pm list packages -3 > "$T/pkgs.raw"` 后由 `adgod_pkg_lines` 写入 `$T/pkgs`，去掉 sed/tr 管道。
- `corpseScan` 与 `scanListScript("corpse")`：改用 `adgod_pkg_index "$T/packages"` 生成 `ADGOD_PKGS` 再赋给 `installed`，保留原有 grep 包前缀存在性检查与空结果失败语义。
- `tools/test_cleanup_perf.py` 新增 `test_corpse_package_list_parsing_uses_shell_without_sed_tr` 与 `test_app_package_list_parsing_uses_shell_without_sed_tr`：分别覆盖残留报告/勾选扫描与 app 缓存（含带 CRLF 的 `pm` 输出），断言结果正确且无 sed/tr 调用。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 65、core_logic 35、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；包名查询失败/空结果与 `pm` 缺失回退 `ls -1` 既有回归通过；未改版本、不发包、不 push。

### 后续

- `dex2Script` 仍用 `$(pm list packages -3 | sed | tr)` 循环应用列表，可评估复用现有包列表解析片段。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 133 轮（2026-12-19）— 主题 A/E：Dex2oat 包列表复用 shell 解析，去 sed/tr 命令替换

### 调研

- `dex2Script` 预估与实际编译两处循环仍用 `for p in $(pm list packages -3 2>/dev/null | sed … | tr …)`：每次任务起命令替换子壳与 sed/tr 管道，且预估/实际分支重复一份列表解析代码。
- 第 132 轮已有 `packageParseSh()`（`adgod_pkg_lines` 去 `package:` 前缀与行尾 CR）。可让 dex2 初始化临时目录后把 `pm` 原始输出写入 `$T/pmraw`、`adgod_pkg_lines` 规范化到 `$T/pkgs`，再在分支内用 `while IFS= read -r p` 在当前 shell 读取，保证 `c`/`n` 计数在当前 shell 累积；各分支末尾清理 `$T`，invalid 配置仍提前 fail-closed 不生成脚本片段。

### 改动

- `Cleaner.java` 的 `dex2Script`：`head + tmpInit + packageParseSh`，预估与实际分支分别将 `pm list packages -3` 落到 `$T/pmraw` 并由 `adgod_pkg_lines` 生成 `$T/pkgs`，`for` 循环改为 `while IFS= read -r p; do … done < "$T/pkgs"`；`cmd` 缺失、预估、实际结束均 `rm -rf "$T"`。模式匹配、自跳过、加速/回退参数与 STAT 口径不变。
- `tools/test_core_logic.py` 的 Dex2oat 实际过滤用例新增脚本契约（无 `| sed`/`| tr`、含 `adgod_pkg_lines`）与运行后 `/data/local/tmp` 无 `.adgod.*` 残留断言。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：core_logic 35、cleanup_perf 65、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；Dex2oat 加速/强制参数、通配过滤、自跳过、预估口径与非法配置 fail-closed 回归通过；未改版本、不发包、不 push。

### 后续

- `dbScript` 的 `total=$(adgod_count "$L")` 仍用 `tr|wc` 统计 NUL 列表，可评估 shell 内建计数或复用。
- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。

## 第 134 轮（2026-12-19）— 主题 A/H：白名单大小写归一化按需调用 tr，小写路径跳过子进程

### 调研

- 规则垃圾清理的 `WHITE_SKIP_CASE`（候选逐文件）与白名单预计算 `white.lc` 对每个路径无条件执行 `printf | tr [:upper:] [:lower:]`；绝大多数路径/白名单条目全小写（或仅中文/数字），tr 结果与原串相同，仍为每候选起一次外部 tr + 命令替换子壳。
- 可用 POSIX `case "$p" in *[[:upper:]]*)` 先判断是否存在当前 locale 下的可大写字符：无大写时直接复用原串（与 tr 恒等语义一致），有大写才执行原 tr 逻辑（保留尾部点哨兵处理换行）。xargs worker/空目录 climb 内联此判断，不依赖额外 shell 函数。

### 改动

- `Cleaner.java`：
  - `WHITE_SKIP_CASE` 对 `$f` 与解析链接后的 `adgod_fc` 改为先 `case *[[:upper:]]*` 再决定是否调用 tr；回退白名单循环同样按需 tr。
  - `trashScript` 的 `white.lc` 预计算对白名单词法路径与 realpath 同样按需 tr。
- `tools/test_cleanup_perf.py` 新增 `test_trash_lowercase_paths_skip_tr_and_uppercase_fallback_matches`：小写白名单路径与全小写候选不调用 tr，含大写目录的候选仍经 tr 归一后匹配保护；断言运行后仅大写候选触发 1 次 tr。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 66、core_logic 35、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；白名单大小写/符号链接/空目录 climb 既有回归通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `WHITE_SKIP_CASE` 每候选仍执行一次 `readlink -f` 解析链接路径，可评估仅白名单存在链接风险时或按目录缓存。

## 第 135 轮（2026-12-19）— 主题 A/H：白名单候选路径 realpath 按父目录缓存

### 调研

- 接续第 134 轮白名单路径优化：`WHITE_SKIP_CASE` 对每个候选仍执行一次 `readlink -f "$f"` 解析完整路径，规则垃圾/空目录 climb 在同目录批量文件上重复解析相同父目录。
- 候选文件/目录本身非符号链接（find 默认 `-type f`/`-type d` 不跟随链接）时，`readlink -f "$f"` 等价于 `readlink -f "${f%/*}"` + `/` + 文件名；可按父目录缓存解析结果，目录变化时重算，符号链接候选仍走完整 `readlink -f "$f"` 回退。缓存变量位于 xargs worker/当前 shell 内，不跨进程共享。

### 改动

- `Cleaner.java` 的 `WHITE_SKIP_CASE`：新增 `adgod_fdir`、`ADGOD_WDIR`/`ADGOD_WDIR_REAL` 缓存；非符号链接候选先用缓存/新建的父目录 realpath 拼出自身真实路径，父目录解析失败或候选为链接时回退原 `readlink -f "$f"`；修正直接拼出的路径不参与 `%./?` 去尾处理。
- `tools/test_cleanup_perf.py` 新增 `test_trash_whitelist_caches_parent_realpath_per_directory`：40 个同目录候选 + 1 个受保护目录，断言 readlink 调用不超过 5 次（一条白名单条目 + 各候选父目录）且预估统计与保护结果正确。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：cleanup_perf 67、core_logic 35、ui_details 78 等，glass ALL PASS；`git diff --check` 通过。
- 无真机验收；空白名单/大小写/符号链接白名单/空目录 climb/嵌套白名单既有回归通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- 主题 B/D 可继续巡查 `LiquidButton` 阴影绘制与 `LiquidBottomTabs` 回退路径的每帧分配。

## 第 136 轮（2026-12-19）— 主题 D/B：统计清零正则常量化，底栏回退描边预缓存

### 调研

- `AppState.resetStatsIfRequested` 每次启动检测清零时重新编译固定正则；可像日志解析正则一样提升为文件级 `statsResetPattern`。
- `LiquidBottomTabs` 在 API < 33 或无 backdrop 的回退绘制 `drawWithContent` 中每次按下动画帧创建 `Stroke(width = 1.dp.toPx())`；描边宽度只依赖 density，可在组合层 `remember(density)` 预建并复用。

### 改动

- `MainActivity.kt` 新增文件级 `statsResetPattern`，`resetStatsIfRequested` 复用该 Pattern，替换行为不变。
- `LiquidBottomTabs.kt` 在组合层新增 `val reviewStroke = remember(density) { Stroke(width = with(density) { 1.dp.toPx() }) }`，回退选中胶囊高亮改用 `style = reviewStroke`。
- `tools/test_ui_details.py`：原统计清零正则行为测试改为读取文件级常量并验证 `statsResetPattern.replace(cfg)`；新增 `test_round136_static_stats_regex_and_review_stroke_reused` 断言正则不再在函数内编译、底栏描边只构造一次。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）rc=0：ui_details 79、core_logic 35、cleanup_perf 67 等，glass ALL PASS；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；统计清零正则空白/全角变体用例保持通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除与 `trashListScript` 仍逐项 `du -sb`，可评估保持失败/顺序语义的批量统计。
- 勾选 `deleteSelectedScript` 复验扫描仍整体重跑一次 `scanListScript`（含 dupscan 二次哈希），可评估在保持候选复验语义下缓存/缩小复验范围。
- `LiquidBottomTabs` 回退路径仍每帧计算 `Offset/Size/CornerRadius`（值类无堆分配）与 `pillHeight.toPx()`，可评估按 density 预计算高度/圆角。

## 第 137 轮（2026-12-19）— 主题 A：xargs 工作批聚合计数，移除输出行放大与 wc -l

### 调研

- `adgod_rm_list` 的 stat/删除批次 worker 每删一个文件输出一行 `1 <size>`，再由父进程 `adgod_sum` 逐行累加；大目录会放大 xargs 管道写入与 shell read 循环。
- `adgod_rmdir_list`、空目录清理、`trashScript` 空目录爬升、`adgod_mv_list` 与 `dbScript` 的 worker 均逐个输出 `echo 1` 后接 `| wc -l`，每个任务多起一个 `wc` 进程并让输出行数随条目线性放大。

### 改动

- `Cleaner.java` 前奏新增 `adgod_sum_count`（读取 `"<count> <ignored>"` 行并写入 `ADGOD_COUNT_SUM`，无命令替换子壳）。
- `rmListBatchBody` 与回收站移动批次 worker：在单个 xargs 批次内累加成功数量/字节，批次结束只输出一行 `"<count> <bytes>"`；`adgod_sum` 汇总口径不变。
- `adgod_rmdir_list`（预估/删除）、`adgod_mv_list`、`trashScript` 空目录爬升、`emptyScript` 空目录清理、`dbScript` 优化批次：worker 批次内累加，批次结束输出一行计数；父 shell 重定向到 `$T/cnt.$$` 后用 `adgod_sum_count` 直接求和，移除全部 `| wc -l`。
- `tools/test_cleanup_perf.py`：新增 `test_batch_workers_aggregate_counts_and_skip_wc` 覆盖回收站预估与文件整理移动；扩展 sjk/empty 测试用 `wc` wrapper 断言不再调用 `wc -l`。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；rm/rmdir/mv/db 计数由现有统计断言和新聚合测试共同覆盖；未改版本、不发包、不 push。

### 后续

- `adgod_rm_list` 的并行探测仍每次调用跑一次 `xargs -P 1 true`，可在 prelude 内缓存能力结果。
- `dex2Script` 结束仍创建/清理临时目录；`deleteSelectedScript` 复验扫描仍整体重跑 `scanListScript`。

## 第 138 轮（2026-12-19）— 主题 B：协议路径解码复用 Base64 正则与线程内 UTF-8 解码器

### 调研

- `ScanModels.decodeProtocolPath` 在每一条勾选协议记录解码时都执行 `Regex("[A-Za-z0-9+/]+={0,2}")`，为固定字符集重复编译正则。
- 同一函数每次调用还创建并配置一个 `CharsetDecoder`（三段链式配置），批量列表/删除勾选记录时会按条目重复分配；`CharsetDecoder` 非线程安全，可用 `ThreadLocal` 按线程复用并在每次使用前 `reset()`。

### 改动

- `ScanModels.kt` 提升 `protocolBase64Pattern` 为文件级常量，`decodeProtocolPath` 改用 `protocolBase64Pattern.matches(encoded)`。
- 新增 `protocolUtf8Decoder`（`ThreadLocal<CharsetDecoder>`，初始值保持 malformed/unmappable REPORT 配置）；解码前 `decoder.reset()`，异常处理与严格 UTF-8、canonical Base64 校验口径不变。
- `tools/test_core_logic.py`：协议解码契约测试改从文件级常量读取正则并校验不变量，新增断言函数体不再构造 `Regex`/`newDecoder()`、复用线程解码器并先 `reset()`。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；正则非法字符与格式契约由 `test_scanmodels_protocol_and_display_contract` 覆盖；未改版本、不发包、不 push。

### 后续

- 巡查其余主线程/高频协议解析路径，寻找 similar 每次调用分配（如 `displayCandidatePath` 之外的列表构建、扫描脚本拼接）。
- `adgod_rm_list` 的 `xargs -P 1` 能力探测可在同一 shell 内缓存，减少同一任务多次调用的外部进程。

## 第 139 轮（2026-12-19）— 主题 A：前奏汇总去命令替换，xargs 并行能力缓存

### 调研

- 多个任务收尾使用 `set -- $(adgod_sum "$R")`、数据库任务使用 `total=$(adgod_count "$L")`，每次汇总都起一个命令替换子壳并回显变量；汇总函数本身只需在当前 shell 写变量。
- `adgod_rm_list` 每次调用都执行一次 `printf 'x\n' | xargs -P 1 true` 探测并行能力；`appCacheScript` 按 base 循环调用 `adgod_rm_list`（典型 2 个 base）时重复探测。

### 改动

- `Cleaner.java` 前奏：
  - 拆出 `adgod_sumv`（写 `ADGOD_SUM_N/ADGOD_SUM_B`），`adgod_sum` 改为包装调用；拆出 `adgod_countv`（写 `ADGOD_COUNT`），`adgod_count` 改为包装调用。
  - 所有收尾汇总（tailFiles、empty、logcat、im、oldFile 等 6 处）改用 `adgod_sumv "$R"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B`；`dbScript` 改用 `adgod_countv "$L"; total=$ADGOD_COUNT`，取消对应命令替换子壳。
  - `adgod_rm_list` 将 `xargs -P 1` 探测结果缓存到 shell 变量 `ADGOD_XARGS_P`，同一任务多次调用只探测一次。
- `tools/test_cleanup_perf.py`：新增 `test_prelude_sum_and_count_helpers_avoid_command_substitution` 断言生成脚本改用变量汇总且不再含 `$(adgod_sum`/`$(adgod_count`；app 缓存测试加 `xargs` wrapper 断言两次 `adgod_rm_list` 只探测一次。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；旧文件报告、sjk、empty、trash、app 缓存等统计均通过回归；未改版本、不发包、不 push。

### 后续

- 巡查其余每脚本重复探测/固定外部命令（如 `date`、`base64` 能力探测）能否按 shell 缓存。
- `deleteSelectedScript` 仍对勾选项逐项 `stat/du/rm`，可评估在保持逐项安全校验下批量 stat。

## 第 140 轮（2026-12-19）— 主题 D：底栏回退绘制预计算胶囊高度/静止宽度

### 调研

- `LiquidBottomTabs` 无论是否处于 API 33+ 倒影路径，每次重组都会调用 `geometry.pillHeight.toPx()` 构造玻璃参数；在 API < 33 或无 backdrop 的回退 `drawWithContent` 中，每帧又重复 `geometry.pillHeight.toPx()` 与 `tabWidth * geometry.restWidthRatio`。
- `geometry`/`density`/`tabWidth` 变化频率远低于按压动画帧率，可在组合层用 `remember` 预计算像素高度与静止胶囊宽度。

### 改动

- `LiquidBottomTabs.kt` 新增 `pillHeightPx = remember(density, geometry) { with(density) { geometry.pillHeight.toPx() } }` 与 `restPillWidth = remember(tabWidth, geometry) { tabWidth * geometry.restWidthRatio }`；玻璃参数 `pillHalfSize` 与回退胶囊绘制改复用这两个值，绘制循环内不再做 Dp 转换或比例乘法。
- `tools/test_ui_details.py` 新增 `test_round140_dock_fallback_pill_metrics_precomputed` 断言两处预计算存在、绘制使用 `pillHeightPx`/`restPillWidth`，且 `geometry.pillHeight.toPx()` 全文件仅出现一次（预计算定义）。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；底栏绘制路径为静态契约校验；未改版本、不发包、不 push。

### 后续

- 巡查 `LiquidButton` 等组件的绘制/阴影路径是否仍有每帧重复 Dp 转换或临时对象分配。

## 第 141 轮（2026-12-19）— 主题 A：回收站索引追加从整文件复制改为锁内直接追加

### 调研

- `adgod_index_append_locked` 每次移入回收站都执行 `mktemp` + `cat index.tsv > tmp` + `mv tmp index.tsv`，把整个索引重写一遍；批量移入 N 项时总复制量 O(N²)，还额外起 3 个外部进程。
- 调用点均在已持有独占 flock 的锁内（兼容单文件 `adgod_trash_move` 与批量 `adgod_rm_list`/`deleteSelectedScript`）；写前记录仍必须在 `mv` 前落到索引中。

### 改动

- `Cleaner.java` 的 `adgod_index_append_locked` 改为在当前锁内完成两次 Base64 路径填充后，用一次 `printf ... >> "$ADGOD_INDEX_FILE"` 追加 V2 记录；取消每项 `mktemp`/`cat`/`mv` 与整索引复制。
- 保持写前顺序：追加失败直接返回 1 不移动文件；移动失败仍由现有 `adgod_index_drop_record_locked` 回滚索引。
- `tools/test_cleanup_perf.py` 在回收站批量测试中加 `mktemp` wrapper，断言 70 项批量移入只初始化索引时创建 1 次临时文件（旧实现为 71 次）。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；含 `test_trash_move_failure_rolls_back_write_ahead_record` 回滚测试与回收站恢复/列表测试；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- `adgod_index_drop_record_locked` 仅失败回滚时仍整文件重写，可接受；继续巡查其他按条目重复复制/重写临时文件的路径。

## 第 142 轮（2026-12-19）— 主题 D：按钮按压高亮缓存 ShaderBrush，预计算拖动缩放像素

### 调研

- `InteractiveHighlight` 的 `drawWithContent` 在每个按压动画帧执行 `ShaderBrush(shader.asComposeShader())`，重复构造 Compose ShaderBrush 与 shader 包装对象；底层 `RuntimeShader` 实例本身不变、只更新 uniform。
- `LiquidButton` 的 `layerBlock` 与 `drawBehind` 两个每帧路径都重复执行 `4f.dp.toPx()`，该值只依赖 `LocalDensity`。

### 改动

- `InteractiveHighlight.kt` 新增 `shaderBrush: ShaderBrush?`（实现 `createShader` 返回 `runtimeShader.asComposeShader()`），绘制时复用同一 brush，只在 uniform 更新后 `drawRect(brush, ...)`。
- `LiquidButton.kt` 在组合层读取 `LocalDensity` 并预计算 `maxDragScalePx = with(density) { 4f.dp.toPx() }`；`layerBlock` 与 `drawBehind` 共用该值。
- `tools/test_code_quality.py` 与 `tools/test_glass_render.py` 更新按钮变换契约，并新增断言：两个每帧消费点都使用 `maxDragScalePx`、不再出现 `buttonTransform(size, 4f.dp.toPx())`；`InteractiveHighlight` 缓存 `shaderBrush`、不再每帧 `ShaderBrush(shader.asComposeShader())`。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；`test_glass_render.py` ALL PASS、`test_code_quality.py` 7 项全过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 继续巡查 Compose 绘制路径中每帧构造的临时对象（如 shader wrapper、Brush、Path）与重复密度换算。

## 第 143 轮（2026-12-19）— 主题 A/D：列表计数改全局变量，入场/换页位移像素预计算

### 调研

- `adgod_rmdir_list` 与 `adgod_mv_list` 通过 stdout 回传计数，调用点（空目录预估/删除、回收站空目录预估、文件整理每规则）都用 `c=$(...)` 命令替换子壳；函数本身只在当前 shell 做统计，直接写变量可省子壳与 echo。
- `MainActivity.enterRise` 与 `tabSwap` 的 `graphicsLayer` lambda 每帧执行 `14.dp.toPx()` / `6.dp.toPx()`，位移像素只依赖 `LocalDensity`。

### 改动

- `Cleaner.java`：`adgod_rmdir_list`/`adgod_mv_list` 改为写入 `ADGOD_LIST_COUNT` 并保持 `return 0`/空列表归零语义；`adgod_mv_list` 预估分支改用 `adgod_countv` + `ADGOD_COUNT`，不再输出计数到 stdout。4 处调用点改为读取 `ADGOD_LIST_COUNT`，去掉命令替换子壳。
- `MainActivity.kt`：`enterRise`/`tabSwap` 在组合层按 `LocalDensity` 预计算 `risePx`（14dp）与 `swapPx`（6dp）并用于 `graphicsLayer`。
- `tools/test_cleanup_perf.py` 新增 `test_rmdir_and_mv_list_set_global_count_without_subshell` 校验生成脚本使用全局计数且无 `$(adgod_rmdir_list`/`$(adgod_mv_list`；`tools/test_ui_details.py` 新增 round143 测试校验两处位移预计算，并把 round 15/16 两条旧断言同步到预计算契约（`risePx`/`swapPx`）。

### 验证

- 串行全部 11 个 `tools/test_*.py`（含无测试的 test_common）通过；文件整理/清空空目录/回收站空目录回归均通过；`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 继续巡查列表/批次 worker 的 stdout 回传是否可以改为同 shell 全局变量（注意并行子进程不适用）。
- 巡查剩余组合层固定 Dp 换算与每帧 lambda 捕获。

## 第 144 轮（2026-12-19）— 主题 A：勾选删除复用父目录 realpath，重名归档复用时间戳

### 调研

- `deleteSelectedScript` 对每个勾选项先调 `adgod_selection_safe` → `adgod_selection_realpath` → `readlink -f`。同一目录下 N 个普通文件反复解析同一个父目录（安全判定只差 basename），每个勾选项多一次 fork+exec。
- `uniqueMvFunction` 每次重名冲突都执行 `date +%Y%m%d%H%M%S`；guilei 归档同名文件时，同一 xargs 批次（32 项）里每个冲突项都重复 fork date。
- 子代理调研本轮全部未产出（上游配额 403/429：jarvisai 今日配额用完、omniai 429 限流、openminds 403），记录在 `subagents/round144/`，本轮调研/编码/回归由主代理完成。

### 改动

- `Cleaner.java`：`selectionPathGuard` 中 `adgod_selection_safe` 保留符号链接项的逐项 `readlink -f`；普通文件（含目录）改为缓存父目录 realpath（`ADGOD_SDIR` / `ADGOD_SDIR_REAL` / `ADGOD_SDIR_OK`），同一目录只解析一次，判定改为 `父目录realpath/basename == expected`；父目录解析失败的结果也按目录缓存，避免重复 fork。
- `Cleaner.java`：`uniqueMvFunction` 用进程内 `ADGOD_MV_STAMP` 缓存时间戳，只在该 shell 首次重名时调用 `date`；仍逐候选探测重名并递增序号，命名格式不变。
- 新增回归：`tools/test_cleanup_perf.py` 增加 40 个 apk 勾选删除只做 2 次 readlink（根 + 共享父目录）与 guilei 3 个重名文件只做 1 次 date；`tools/test_core_logic.py` 的 readlink 断言从 3 改为 2 并断言两次只解析同一父目录。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 72、core_logic 35、ui_details 81 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 继续巡查勾选删除/回收站/归档路径中每项剩余的 fork（stat、rm、du、sha256sum）与可批量化的外部命令。
- 巡查 glass/dock 每帧路径与安全/正确性边界。

## 第 145 轮（2026-12-19）— 主题 A：回收站列表与残留报告 du 批量化

### 调研

- 子代理调研本轮全部未产出（上游配额 403/429：openminds/jarvisai2 今日 gpt-6.1-sol 配额用完、keyruo/xingchi 403、omniai 超时；探测日志在 `subagents/round145/`），本轮调研/编码/回归由主代理完成。
- 通读 `Cleaner.java` 剩余逐项 fork 点，确认两处纯读取路径仍按条目起 `du`：
  - `trashListScript` 每打开/刷新回收站弹窗，对索引里每个存在的回收对象执行一次 `du -sb`（N 项 = N 个 du 进程，且都是递归遍历回收目录树）。
  - `corpseScan` 残留报告对每个疑似残留目录执行 `timeout 10 du -sk`（N 项 = 2N 个进程：timeout + du）。
- 参考第 96/100 轮 cachetop/corpse 勾选候选已采用的“批内一次 du、行数对齐才按位置消费、否则逐项回退”模式，扩展到这两条只读展示路径，不改变输出文本、顺序与 STAT 语义。

### 改动

- `Cleaner.java`：
  - `trashListScript` 改为两阶段：先一次索引扫描（仍逐条 `adgod_parse_index_line` + 存在性检查 + 复用 V2 Base64 字段）把仍存在的回收对象路径 NUL 分隔写入 `$ADGOD_INDEX_DIR/.work.$$.tl.d`、编码字段写 `$adgod_tl.m`；随后 `xargs -0 -n 32` 每批一次 `du -sb "$@"`（批内行数 = 参数数才按位置取大小，否则回退逐项 `du -sb`），每项固定输出一行大小到 `$adgod_tl.s`；最后按 `tl.m` + `tl.s` 双文件锁步输出 `ADGOD_ITEM_B64`，fd 4 读完即关。
  - 新增 `corpseSizeWorker()`：残留报告每批 32 项一次 `timeout 30 du -sk "$@"`（行数对齐才按位置消费，否则回退逐项 `timeout 10 du -sk`），每项输出一行大小或 `?`（未知）；`corpseScan` 用 fd 5 锁步读取大小文件，`?`/非数字仍按原逻辑记为“大小未知”且不计入已知体积；worker 崩溃导致行数不等于目录数时退回主循环逐项 `timeout 10 du -sk`。
  - `adgod_cleanup_work` 增加 `tl.d`/`tl.m`/`tl.s`/`tl.b` 四个工作文件清理。
  - `tools/test_common.py` 的 Export stub 增加 `trashlist` 模式；新增 4 条回归（`tools/test_cleanup_perf.py`）：70 项回收站对象只做 3 次批量 du（32+32+6）且顺序/大小/Base64 字段完全一致；du 批失败时回退逐项仍输出正确 5 项；残留报告 3 个目录只做 1 次批量 du；批输出缺行时回退逐项且 3 处大小均已知。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 76、core_logic 35、ui_details 81 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；trashListScript 的 `.work.*` 工作文件清理与回收站恢复/清空/旧索引警告回归均通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除分支仍逐项 `du -sb`（清空/勾选删除 N 项 = N 个 du + N 个 rm），可评估在保持逐项失败语义下批量化大小统计。
- 继续巡查 `sortScript`/`logFilesScript`/`dex2Script` 等剩余逐项外部命令与 glass/dock 每帧路径。

## 第 146 轮（2026-12-19）— 主题 A/C：规范 Base64 改纯 shell 校验，恢复跳过已存在父目录 mkdir

### 调研

- 子代理仍不可用（上游 gpt-6.1-sol 配额 403/429，探测记录在 `subagents/round145/`），本轮由主代理调研/编码/回归。
- 审阅回收站与勾选协议的解码路径：`adgod_decode_path` 与 `adgod_decode_item` 在 `base64 -d` 解码后，还会再执行一次 `base64 -w 0` 重新编码并逐字符比对来验证规范 Base64。回收站每次解析一条 V2 记录做 2 次解码（dest/orig），因此每条记录固定多出 2 个 `base64 -w 0` 子进程（回收站列表/恢复/清空/勾选删除全部经过）；勾选协议的 `adgod_decode_item` 同样每项多 1 个编码进程。
- 规范化 Base64 的往返比对等价于：字符集 `[A-Za-z0-9+/=]`、长度为 4 的倍数、`=` 只允许最多 2 个且仅在尾部、带填充时最后一个数据字符的未使用低位必须为 0。该判定只需 shell 参数展开与算术，不需要 fork。
- `adgod_consume_index` 恢复分支每项都无条件执行 `mkdir -p "${orig%/*}"`，即使父目录已存在（恢复回原目录的常见场景）也起 1 个 mkdir 进程。

### 改动

- `Cleaner.java` 新增 `base64CanonFunction()`（`adgod_b64_canon`）：纯 shell 规范 Base64 校验；同时注入 `trashShellFunctions()` 与 `selectionProtocolFunctions()`。
- `adgod_decode_path` / `adgod_decode_item` 先做 `adgod_b64_canon` 校验，解码成功后直接返回，不再 `adgod_b64_fill` 往返比对；`adgod_emit_item`/`adgod_write_record`/`adgod_index_append_locked` 的真实编码路径不变。
- `adgod_consume_index` 恢复分支改为 `{ [ -d "${orig%/*}" ] || mkdir -p "${orig%/*}" 2>/dev/null; }`，父目录已存在时不再起 mkdir；`adgod_parent_safe` 复验与 `mv -n` 失败语义不变。
- 测试：`tools/test_common.py` 的 `trash_shell_helper()` 同步提取 `base64CanonFunction()`；`tools/test_core_logic.py` 更新 round 118 的编码调用计数（V2 行仅 2 次 decode、编码仅剩 1 次探针），新增 round146 两条回归：规范/非规范 Base64 用例矩阵与索引/勾选协议对非规范字段的拒绝、恢复 6 个已存在父目录文件 + 1 个缺失嵌套父目录只触发 1 次 mkdir（加锁目录初始化 1 次）。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 76、core_logic 37、ui_details 81、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；旧索引迁移警告、非规范 Base64 拒绝、恢复/清空/勾选删除行为保持；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除分支仍逐项 `du -sb` + `rm -rf`，可评估在块缓冲下批量 du（需保持逐项失败保留索引语义）。
- 继续巡查 glass/dock 每帧路径（`LiquidBottomTabs` 的 layout 阶段状态读取与语义块）以及安全/UI/启动相关项。

## 第 147 轮（2026-12-19）— 主题 A：回收站父路径 realpath 按目录缓存

### 调研

- 子代理仍受上游配额限制不可用，本轮由主代理调研/编码/回归。
- 审阅 `adgod_parent_safe`：它已按路径根缓存 `readlink -f "$ADGOD_PATH_ROOT"`（第 125 轮），但每次调用仍对最近存在的父目录执行一次 `readlink -f "$adgod_parent"`。
- 调用点：`adgod_trash_move_locked`（回收站模式下每个移入对象一次）与 `adgod_consume_index` 恢复分支（每项两次：mkdir 前后各一次安全复验）。同一批 xargs worker 处理的文件通常在同一目录（缓存目录批量移入、恢复回原目录），第 144 轮已为勾选删除缓存父目录 realpath、第 135 轮为白名单候选缓存父目录 realpath，这里同样可缓存。
- 缓存键用“攀爬后实际存在的父目录路径”（不是原始字符串），这样恢复时 mkdir 新建的目录会自然未命中并重新解析；失败路径不写缓存，仍按原语义返回失败。

### 改动

- `Cleaner.java` 的 `adgod_parent_safe` 增加父目录 realpath 缓存：命中 `ADGOD_REAL_PARENT_KEY == "$adgod_parent"` 时复用 `ADGOD_REAL_PARENT_VAL`，否则执行原 `readlink -f` 并写入缓存（解析失败仍直接 `return 1`，不写缓存）；根路径 realpath 缓存、`[ -d ]` 检查与根内包含判定不变。
- 测试：`tools/test_common.py` 的 Export stub 增加 `trashrestore` 模式；`tools/test_cleanup_perf.py` 新增 round147 两条回归：
  - `trash1` 回收站模式 40 个同目录文件：40 次移入只做 2 次 `readlink`（根 + 共享父目录），对象与索引完整；
  - 恢复 8 个同目录对象：只做 2 次 `readlink`（原先每项两次父目录解析），全部恢复到原目录。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 78、core_logic 37、ui_details 81、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；回收站回滚、旧索引迁移警告、恢复失败保留索引等既有回归均通过；未改版本、不发包、不 push。

### 后续

- 回收站移入每项仍有 2 次 `base64 -w 0`（dest/orig 各一次）与一次 `mv`，可评估在保持索引字段格式下能否合并编码进程或延迟批量写索引。
- 继续巡查 glass/dock 每帧路径与启动/电池相关项。

## 第 148 轮（2026-12-19）— 主题 A：清理引擎删除路径按批 rm（xargs 每 16 项一次）

### 调研

- 子代理仍受上游配额限制不可用，本轮由主代理调研/编码/回归。
- `adgod_rm_list` 的实际删除分支（trash1/scan/empty/logcat/system/app/wx/qq/dy/apkclean/thumbclean/logfiles 全部经过）在批内已用一次 `stat -c %s -- "$@"` 批量取大小，但随后仍逐文件执行 `rm -f "$f"`，每删一个文件 1 个 rm 进程。批量 64 文件 × 多 worker 时 fork 数随文件数线性增长，是清理引擎剩余最大的逐项进程来源。
- 删除语义需要保留：`[ -f ]` 检查、`SKIP_CASE` 保护（数据库/偏好设置/相册媒体/.nomedia/回收站）、逐文件成功计数与字节合计（删除失败不计入也不中断批）。

### 改动

- `Cleaner.java`：`rmListBatchBody` 拆为估算分支（保持原实现与输出口径不变）与新增 `rmListDeleteBody()`：
  - 批内 `stat` 行数对齐后，用 `for f in "$@"` + fd 3 锁步读大小，按原 `[ -f ]`/`SKIP_CASE` 过滤；合格路径写 NUL 清单 `rm.$$`、索引与大小写 `meta.$$`（索引为参数序号，纯数字安全）。
  - 用 `xargs -0 -n 16 rm -f --` 按 16 项一批删除（xargs 自身按参数上限再切分，避免超长参数表）；xargs 返回 0 时按 `meta.$$` 记账（与旧逐文件成功口径一致）。
  - 批内任一 rm 失败（xargs 非零）时回退：按原始参数序号遍历 `meta.$$`，已不存在的合格项直接计数，仍存在的逐项 `rm -f --` 重试后计数，失败项不计数；与旧逐文件实现语义一致。
  - 未对齐（stat 失败/文件消失）与临时文件创建失败仍回退旧逐文件分支；新增工作文件 `rm.$$`/`meta.$$` 在同批结束时清理。
- 测试：`tools/test_cleanup_perf.py` 新增 round148 三条回归：70 文件只做 5 次 `rm -f --`（64+6 两批 → 4+1）且字节合计精确；rm 包装器对特定文件失败时其余 20 个仍删除并正确合计、坏文件保留；`prefs.db`/`.nomedia`/含 TAB 换行的特殊文件名下只删 2 个可删文件且仅 1 次批量 rm。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 81、core_logic 37、ui_details 81、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；估算模式、回收站模式、空文件/空目录保护回归均通过；未改版本、不发包、不 push。

### 后续

- `adgod_consume_index` 永久删除分支的 `du -sb` + `rm -rf` 仍是逐项 fork，可参考本轮思路做块缓冲（需保持“删除失败保留索引记录”语义）。
- 继续巡查 glass/dock 每帧路径与安全/UI 细节。

## 第 149 轮（2026-12-19）— 主题 D：液态玻璃底栏重组缓存几何与文本样式

### 调研

- 子代理仍受上游配额限制不可用，本轮由主代理调研/编码/回归。
- `LiquidDock` 每次因 `selectedIndex` 变化（切 Tab）重组时，都会重新调用 `dockGeometry(maxWidth, hasAction)` 构造几何对象，并重建 `labelStyle`/`badgeStyle` 两个 `TextStyle`（4 次 Dp→Sp 换算、两次 `DockTextStyle.copy`、`Shadow`/`Offset` 对象）。这些值只依赖 `maxWidth`/`hasAction`/`density`/`geometry.height`/颜色，与选中项无关。
- 保留 `LazyColumn + 玻璃行` 与液态玻璃常开路径不变；`LiquidBottomTabs` 中的 `dimensions`/`pillHeightPx`/`restPillWidth` 已是 remember 缓存，底栏外层还缺几何与文本样式缓存。

### 改动

- `LiquidDock.kt`：
  - 导入 `androidx.compose.runtime.remember`；`val geometry = remember(maxWidth, hasAction) { dockGeometry(maxWidth, hasAction = hasAction) }`。
  - `labelStyle = remember(density, geometry.height, foreground) { ... }`、`badgeStyle = remember(density, geometry.height, colors.badgeContent) { ... }`，把字号/行高换算与 `DockTextStyle.copy` 移入缓存块，去掉每次重组的临时 `labelFontSize`/`badgeFontSize`/`badgeLineHeight` 等中间变量；样式内容与像素/Sp 值不变。
- `tools/test_ui_details.py` 新增 round149 测试：断言 `remember` 导入、几何与两个样式的 remember 键、`DockTextStyle.copy(` 全文件仅 2 处（均在缓存块内）、旧中间变量已移除。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 82、cleanup_perf 81、core_logic 37、security 10 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 继续巡查 `LiquidDock` 每槽位点击 lambda 与 `LiquidBottomTabs` 重组范围，以及清理引擎 `adgod_consume_index` 的逐项 `du`/`rm` 与死代码清理。

## 第 150 轮（2026-12-19）— 主题 A：回收站永久删除批量 du + 批量 rm -rf

### 调研

- 子代理仍受上游配额限制不可用，本轮由主代理调研/编码/回归。
- `adgod_consume_index` 删除分支（清空回收站 `trashEmptyScript` 与勾选永久删除 `trashSelectedScript`）对每个选中对象执行 1 次 `du -sb`（递归遍历对象树）+ 1 次 `rm -rf`，N 项 = 2N 个进程；是回收站路径最后剩下的逐项外部命令。
- 约束：不改变索引保留语义（删除失败的对象必须留在索引里可重试）；不改变 STAT 计数/字节口径与显示名清洗；保持加锁串行；`adgod_cleanup_work` 清理新增工作文件。

### 改动

- `Cleaner.java`：
  - 新增 `purgeSizeWorker()`：每批 32 项一次 `du -sb "$@"`，行数与参数数对齐才按位置消费，否则逐项 `du -sb` 回退；每项固定输出一行数字（失败为 0）。
  - `adgod_consume_index` 删除模式改为两阶段：主循环里把选中且存在的对象写入工作文件 `$ADGOD_INDEX_DIR/.work.$$.purge.{d,r,m}`（NUL 分隔目标路径、原始索引行、`destBase64<TAB>显示名`），暂不写回索引（`adgod_keep=0`）；V1 旧记录若缺 Base64 先补编码，编码失败/工作文件写失败则就地回退旧的逐项 du+rm。
  - 主循环结束后：批量 `du -sb`（xargs 每批 32）得到对齐大小；`xargs -0 -n 16 rm -rf --` 批量删除；xargs 返回 0 且大小行数对齐时逐条按序输出“已永久删除”并累加 n/b。
  - 批内 rm 失败或大小行数不对齐时进入逐项回退：按 meta 解码目标路径，已不存在视为成功，仍存在则逐项 `rm -rf` 重试；仍失败的对象打印“删除失败，索引已保留”并把原始索引行追加回新索引，`adgod_failure=1` 保持非零退出码；未选中/不存在对象仍按原顺序保留。
  - `adgod_cleanup_work` 增加 `.work.$$.purge.{d,r,m,s,b}` 清理。
- 测试：`tools/test_common.py` 的 `trash_shell_helper()` 同步提取 `purgeSizeWorker()`、`escape()`、`q()`；`tools/test_core_logic.py` 新增 round150 两条回归：40 个对象清空回收站只做 2 次批量 du（32+8）与 3 次批量 rm（16+16+8）、40 条“已永久删除”且字节合计精确、索引清空与工作文件清理；勾选永久删除中 1 个对象 `rm` 必失败时其余 6 个仍删除并正确统计（STAT=6|sum）、失败对象留在索引、未选中 2 条记录保留、批内失败后逐项重试生效。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 39、cleanup_perf 81、ui_details 82、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；旧索引迁移警告、恢复/列表/勾选删除代理、回滚语义回归均通过；未改版本、不发包、不 push。

### 后续

- 继续检查 `LiquidBottomTabs`/`MainActivity` 每帧重组范围与清理引擎其余逐项 fork（如恢复路径 `mv -n` 已有批量 mkdir 跳过）；可以进入 UI/玻璃或安全/测试主题轮换。

## 第 151 轮（2026-12-19）— 主题 D：底栏重组缓存 Modifier 工厂与选择回调

### 调研

- 子代理仍受上游配额限制不可用（round151 探测 openminds/jarvisai2 均返回 gpt-6.1-sol 当日配额 403，日志在 `subagents/round151/`），本轮由主代理调研/编码/回归。
- `LiquidBottomTabs` 中 `lensFrameModifier()` / `recordingCanvasModifier()` 是两个普通局部函数，每次重组（切 Tab 读 `latestIndex`、每次拖拽/点击松手 `releaseSequence` 递增）都会新建 Modifier.layout/offset 元素与 lambda，并触发这两条布局节点的 modifier 更新；参数只依赖 animation/density/dimensions/geometry/bodyWidth/tabWidth/isLtr。
- `LiquidDock` 的 `handleSelect` lambda 每次重组都会新建，并捕获 `onSelect`（MainActivity 传入的 lambda 每次重组也是新实例），导致底栏点击回调在下游（每个 `LiquidBottomTab` 的 onClick）跟着重绑。
- 保持 `LazyColumn + 玻璃行`、液态玻璃常开与底栏录制层语义不变。

### 改动

- `LiquidBottomTabs.kt`：把两个 Modifier 工厂改为 `remember(animation, density, dimensions, geometry, bodyWidth, tabWidth, isLtr) { ... }` 与 `remember(density, geometry, dimensions, bodyWidth) { ... }` 缓存值，四处调用点由 `lensFrameModifier()`/`recordingCanvasModifier()` 改为复用缓存的 Modifier。
- `LiquidDock.kt`：导入 `getValue`/`rememberUpdatedState`；`currentOnSelect by rememberUpdatedState(onSelect)`，`handleSelect = remember(haptic, hapticFeedbackEnabled) { ... currentOnSelect(index) }`，切 Tab 重组不再重建选择回调。
- `tools/test_ui_details.py` 新增 round151 静态回归：断言两个 remember 键、旧工厂函数与括号调用已消失、`recordingCanvasModifier` 两处复用、`rememberUpdatedState(onSelect)` 与缓存的 `handleSelect` 存在。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 83、core_logic 39、cleanup_perf 81、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 继续巡查 `LiquidBottomTabs` 每槽位点击 lambda / semantics 块与清理引擎剩余细节；下一轮转清理引擎或代码质量主题。

## 第 152 轮（2026-12-19）— 主题 A/E：空目录删除批量 rmdir，清理死 shell 助手

### 调研

- 子代理仍受上游配额限制不可用（round151 探测记录），本轮由主代理调研/编码/回归。
- `adgod_rmdir_list` 非估算分支持续逐目录执行 `rmdir "$d"`（空文件清理的目录阶段、规则垃圾空子目录阶段、空文件夹预估/实际阶段都经过），每个空目录 1 个 rmdir 进程；`find -depth` 的顺序保证子目录在父目录之前，单次 rmdir 多参数按序处理语义不变。
- 同时确认 prelude 里 `adgod_sum`、`adgod_count`、`adgod_b64` 三个 shell 辅助函数已无调用点（第 143/128 轮已把调用改为全局变量/文件入参），每段清理脚本仍携带其定义。

### 改动

- `Cleaner.java`：
  - `adgod_rmdir_list` 非估算分支改为传入 `q(worker)` 的批处理：先按原 `[ -d ]`、`RMDIR_SKIP_CASE`、`WHITE_SKIP_CASE` 过滤，合格目录写 NUL 清单 `$T/rd.$$` 与参数序号表 `$T/rdm.$$`（`$T` 从 worker 第 1 个参数传入），`xargs -0 -n 16 rmdir --` 按 16 项一批删除；随后按序号表用 `[ ! -d "$d" ]` 统计真正被删除的数量（非空、权限失败、符号链接、构建期消失都仍按旧口径不计）；工作文件清单/序号表创建失败时回退旧逐目录 `rmdir`，估算分支不变。
  - 删除 prelude 中无调用的 `adgod_sum()`、`adgod_count()`、`adgod_b64()` 定义（对应全局变量/文件入参版本保留）。
- 测试：`tools/test_cleanup_perf.py` 更新 round 101 空目录脚本的 xargs 计数（2 → 3，含一条嵌套 `xargs -0 -n 16 rmdir --`）；新增 round152 两条回归：40 个空目录只做 3 次批量 rmdir（16+16+8）且 STAT=40|0；`.trash-storage`、`.stfolder/inner` 受保护目录保留、两个可删目录删除且 STAT=2|0。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 83、core_logic 39、ui_details 83、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；空目录保护/白名单/上爬/估算回归均通过；未改版本、不发包、不 push。

### 后续

- 下一轮转 UI/玻璃或安全/测试主题；清理引擎可继续关注回收站移入每项两次 base64 与剩余逐项外部命令。

## 第 153 轮（2026-12-19）— 主题 D：日志预览手势协程常驻、等宽样式缓存

### 调研

- 本轮按老大要求多开 5 路子代理（openminds gpt-6.1-sol，reasoning max，调研/审查/测试/UI/电池切片，脚本 `subagents/round153/launch.sh`），但上游 gpt-6.1-sol 当日配额仍为 403（gpt-6.3-astra 余额也用尽、omniai 超时、xingchi 客户端 403），无有效子代理产出，本轮由主代理完成并记录探测日志。
- 审阅 `LogText`：日志运行期间每追加一行 `text` 就变化，`pointerInput(text)` 会取消并重启点击手势检测协程；`remember(text)` 每次都重建 `TextLayoutResult` 状态；`MochiTheme.textStyles.footnote.copy(...)` 每次重组新建等宽样式对象。

### 改动

- `MainActivity.kt`：
  - `LogText` 用 `rememberUpdatedState(text)` 保存最新文本，手势改为 `pointerInput(Unit)` 常驻，点击命中时读取 `latestText`，日志追加不再重启手势协程。
  - `layout` 状态改为 `remember { mutableStateOf<TextLayoutResult?>(null) }`，不再随 text 变化重建状态对象。
  - 缓存等宽日志样式：`val baseStyle = MochiTheme.textStyles.footnote`，`val logStyle = remember(baseStyle) { baseStyle.copy(fontFamily = Monospace, lineHeight = 17.sp, color = ...) }`；补 `rememberUpdatedState` 导入。
- `tools/test_ui_details.py` 新增 round153 回归：断言 `rememberUpdatedState(text)`、`pointerInput(Unit)`（无 `pointerInput(text)`）、布局状态无 text 键、等宽样式 remember 缓存与 `style = logStyle`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 84、core_logic 39、cleanup_perf 83、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续

- 第 154 轮转清理引擎/性能主题（关注回收站移入每项两次 base64、恢复路径每项 mv 等），之后继续 UI/安全轮换。

## 第 154 轮（2026-12-19）— 主题 H：批量化回退路径回归补强

### 调研

- 执行老大要求的 5 路并行子代理（`subagents/round153/launch.sh`：shell 性能调研、145-152 审查、测试缺口、UI/玻璃、电池/启动，全部 openminds gpt-6.1-sol + reasoning max）：5 路全部因上游当日配额 403 失败（`subagents/round153/p*.log`/`*.status`），无产出；主代理继续并记录。
- 回看第 148/150 轮引入的批量 rm / 批量 du+rm 代码：已有测试覆盖对齐成功路径与“rm 必失败”路径，但缺少“批量 stat 行数不对齐回退逐文件 stat + rm”与“回收站永久删除批量 du 行数不对齐回退逐项 du”两条回退路径的回归。

### 改动

- 仅测试补强，无生产代码改动：
  - `tools/test_cleanup_perf.py` 新增 `test_round154_rm_list_delete_falls_back_when_batch_stat_misaligns`：stat 包装器对批量调用（>4 参数）失败、单文件调用成功，断言 3 个文件仍被删除、字节合计精确（STAT=3|sum）、统计调用 = 1 次失败批量 + 3 次逐文件。
  - `tools/test_core_logic.py` 新增 `test_round154_trash_empty_size_batch_misalignment_falls_back_per_item`：du 包装器对批量调用（>2 参数）失败、单项调用成功，清空回收站 3 个对象仍正确统计（STAT=3|sum）、对象删除、索引清空、工作文件清理，du 调用 = 1 次失败批量 + 3 次逐项。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 84、core_logic 40、ui_details 84、security 10、trash_legacy 12 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（本机无 Android 工具链）；未改版本、不发包、不 push。

### 后续（下一批 155+ 计划）

- 155 主题 A：回收站移入路径（`adgod_index_append_locked` 每项两次 `base64 -w 0`）评估合并编码或批量写索引（写前落盘语义不能破坏）。
- 156 主题 B/D：检查 `LiquidBottomTabs` 每槽位点击 lambda、`InteractiveHighlight` 每帧变换与 `MainActivity` 列表行重组。
- 157 主题 C：安全/正确性复查（批量删除路径、索引竞态、`adgod_rmdir_list` 重复条目统计口径）。
- 158 主题 F/G：启动/体积/电池（配置读取、导出脚本、定时器唤醒路径）。
- 每轮继续尝试并行子代理（配额恢复即用，失败则记录）。

## 第 155 轮（2026-12-19）— 主题 A：回收站索引写入单次 base64 合并编码

### 调研

- 子代理探测（`subagents/round155/probe.log`）：openminds gpt-6.1-sol 仍 403 当日配额用尽，子代理不可用，主代理完成。
- `adgod_index_append_locked` 每条回收记录调用两次 `adgod_b64_fill`（dest、orig 各一次 `base64 -w 0` fork），回收站移入每个对象固定 2 次 base64 + 1 次 mv。dest 由应用生成且为纯 ASCII，长度已知。

### 改动

- `Cleaner.java` 新增共享函数 `adgod_pair_b64`，`adgod_index_append_locked` 与 `adgod_write_record` 改用它：
  - dest 字符集在 `[A-Za-z0-9_./-]` 内时走单次编码：按 dest 长度补 0~2 个 NUL 字节对齐 3 字节分组，把 `dest+NUL|orig` 写入私有工作文件，一次 `base64 -w 0`（无 `-w` 时回退换行编码并拼行）得到连续编码串；
  - 纯 shell 生成 `?` 掩码（二进制倍增，≤6 次循环）切出 `orig` 的规范 base64 尾段，并按 dest 长度 mod 3 把填充块改写成规范 `=` 填充，得到与分别编码逐字节一致的 dest base64；
  - dest 含空格/非 ASCII 或工作文件写入失败时回退原两次 `adgod_b64_fill` 路径；损坏/失败仍返回非 0，索引写入顺序与原子性（write-ahead）不变。
- 回收站移入每对象 base64 fork 2→1（6 文件：13 次 → 7 次含探针）。

### 验证

- 新增测试：`test_trash_legacy_warnings.py` round155 矩阵（dest 长度 mod 3 = 0/1/2、超长路径、orig 中文/空格/制表/换行、非 ASCII dest 回退，逐字节比对 Python base64 与临时文件清理）；`test_cleanup_perf.py` round155 集成测试（6 项移入恰 7 次 `base64 -w 0`，索引字段解码与原件集合一致）。
- 串行全部 11 个 `tools/test_*.py` 通过（trash_legacy 13、cleanup_perf 85、core_logic 40、ui_details 84 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 156 轮主题 B/D：底栏槽位 lambda 与 `InteractiveHighlight` 每帧路径。

## 第 156 轮（2026-12-19）— 主题 B/D：底栏槽位点击闭包缓存、InteractiveHighlight 拖动零协程

### 调研

- 子代理探测（`subagents/round156/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- `LiquidDock` 的 `tabs.forEachIndexed` 每次切换标签重组都会为每个槽位新建 `onClick = { if (safeSelectedIndex != index) ... }` 闭包并更新 clickable lambda（4 槽 = 4 个新闭包）。
- `InteractiveHighlight` 每个指针移动事件都 `positionJob?.cancel(); animationScope.launch { positionAnimation.snapTo(change.position) }`：60–120Hz 拖动下每个事件分配并调度一个协程/Job，只为做一次即时快照；`drawWithContent` 还直接读 `positionAnimation.value`。

### 改动

- `LiquidDock.kt`：新增 `latestSelectedIndex by rememberUpdatedState(safeSelectedIndex)`；槽位点击闭包改为 `remember(index, handleSelect) { { if (latestSelectedIndex != index) handleSelect(index) } }`，切页不再分配/替换每个槽位的 click lambda，行为与原先一致（点击时读最新选中项，选中同一槽不触发触感）。
- `InteractiveHighlight.kt`：
  - 新增 `private val dragPosition = mutableStateOf<Offset?>(null)`；`offset` 取 `(dragPosition.value ?: positionAnimation.value) - startPosition`，绘制读取 `position(size, offset)`。
  - 拖动开始/移动直接写 `dragPosition.value`，移除每事件 `cancel + launch + snapTo`；抬手/取消时单次启动协程：`positionAnimation.snapTo(from)` 后 `dragPosition.value = null` 再 `animateTo(startPosition)`，保证切换瞬间无跳变、回弹动画与原来一致。
  - 按下时的 `positionAnimation.snapTo(startPosition)` 也不再单独 launch。
- 测试：`tools/test_ui_details.py` 新增 round156 断言；更新旧断言引用新 `onSlotClick`；`tools/test_code_quality.py` 同步绘制表达式断言。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 85、code_quality 7、glass_render ALL PASS、cleanup_perf 85、core_logic 40 等），`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 157 轮主题 C：批量删除/`adgod_rmdir_list` 重复条目统计口径安全复查。

## 第 157 轮（2026-12-19）— 主题 C：批量 rmdir 统计口径安全复查（重复条目/被替换路径）

### 调研

- 子代理探测（`subagents/round157/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- 复查第 152 轮 `adgod_rmdir_list` 批量统计分支：批量 rmdir 后按 `[ ! -d "$d" ]` 计成功数，与旧逐项 `rmdir && count` 有两处口径偏差：
  1. 列表含同路径重复条目时，旧实现仅第一次 rmdir 成功计 1，批量实现两个条目都见目录已消失会重复计 2；
  2. 批内路径若被并发替换为普通文件（或其它非目录），`[ ! -d ]` 为真会误计成功，而 rmdir 实际失败，旧实现不计。
- 另复查第 155 轮单次编码：ASCII 守卫覆盖非 ASCII/空格/通配符 dest 回退，NUL 对齐与填充改写矩阵测试通过，写前落盘语义未变，无新问题。

### 改动

- `Cleaner.java` 的 `adgod_rmdir_list` 批量 worker 统计阶段：
  - 计数条件收紧为 `[ ! -e "$d" ] && [ ! -L "$d" ]`（仅路径彻底不存在才计成功，路径被替换为文件/链接不计）；
  - 同批已计路径用换行分隔集合 `adgod_seen` 去重（`case "$adgod_seen" in *"$adgod_nl$d$adgod_nl"*)`），重复条目只计一次，与旧逐项 `rmdir` 语义一致；`adgod_nl` 每批用一次 `printf '\nx'` 生成（不增加每项 fork）。
- 测试 `tools/test_cleanup_perf.py` 新增两条 round157：`find` 包装器重复输出空目录，断言 `STAT=2|0`（去重后 2 个）；`xargs` 包装器在批量 rmdir 前把目标目录替换成文件，断言 `STAT=1|0` 且该路径不计成功。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 87、core_logic 40、ui_details 85、security 10、trash_legacy 13 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 158 轮主题 F/G：启动/体积/电池路径（`RootEnv`、`AdgodScheduler`、`FrameMetricsRecorder`、`ScheduleReceiver`/`BootReceiver` 等）。

## 第 158 轮（2026-12-19）— 主题 F/G：启动预热去重、排程时钟复用、帧记录空转短路

### 调研

- 子代理探测（`subagents/round158/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- 启动：`MainActivity.onCreate` 每次创建都新起 `adgod-icon-warmup` 线程读图标数据表（Activity 重建/多实例重复读资源与 CPU）。
- 电池/定时：`AdgodScheduler.rescheduleAll` 对每个启用任务各建一个 `Calendar` 并各读一次 `System.currentTimeMillis()`（最多 12 份日历 + 12 次时钟调用，开机/时间变更/改配置每次重排都发生）。
- 电池/帧记录：`FrameMetricsRecorder.setEnabled(false)` 在默认关闭状态下仍进入主线程同步块（含加锁与通知），启动 `AppState.init` 必然调用一次无意义切换。

### 改动

- `MainActivity.kt`：`MainActivity` 增加 `private companion object { val iconWarmupStarted = AtomicBoolean(false) }`，图标预热用 `compareAndSet(false, true)` 守卫，每进程只起一次线程；`AtomicBoolean` 已导入。
- `AdgodScheduler.java`：`rescheduleAll` 共享单个 `Calendar` 与 `now`，`trigger`/`nextTrigger` 增加 `(cal, now)` 重载；复用前 `cal.setTimeInMillis(now)` 重置日期，避免前一任务跨天 +1 残留；保留 `nextTrigger(String)` 兼容入口和原格式/边界语义；`onAlarm` 同样走单次时钟参数。
- `FrameMetricsRecorder.kt`：`setEnabled` 首行改 `if (closed || enabled == value) return`，状态未变时不刷新周期、不进出主线程同步块。
- 测试：`tools/test_battery_background.py` 新增 `reschedule_calendar_reuse` 模式（3 个任务含 00:00/23:59/12:00，断言全部在未来 24h 内、无日期漂移）与 round158 用例（含 MainActivity 预热守卫、FrameMetrics 短路断言）。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（battery 11、cleanup_perf 87、core_logic 40、ui_details 85、trash_legacy 13 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 159 轮轮换主题：回到清理引擎性能（继续找剩余每项 fork 热点）或 UI/玻璃（底栏录制层/悬停路径）。

## 第 159 轮（2026-12-19）— 主题 A：数据库瘦身仅在属主变化时 chown

### 调研

- 子代理探测（`subagents/round159/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- 复查 `dbVacuum`（数据库瘦身）逐库外部命令：VACUUM 前 `stat -c '%s %u:%g'` 读大小与属主，VACUUM 后再 `stat -c %s` 读大小，并无条件 `chown "$own" "$db"`。三个 sqlite3 调用（integrity/wal_checkpoint/VACUUM）必须保留，但多数库 VACUUM 后属主并未改变，无谓 chown 是每库一次的 fork/exec。
- `dbScript`（sjk 数据库优化）每库仅一次 stat、一次 sqlite3、一次 chown，缺少 VACUUM 后那次 stat 可复用，保持原逻辑不改。

### 改动

- `Cleaner.java` 的 `dbVacuum`：
  - VACUUM 成功后的统计改为 `stat -c '%s %u:%g'` 一次同时取 after 大小与当前属主 `now_own`（stat 次数不变，仍为每库 2 次）；
  - 仅当 `[ "$own" != "$now_own" ]` 时才执行原有 `chown "$own" "$db"`（属主被 VACUUM 改掉时仍恢复原属主，安全性不回退）；属主未变时每库省 1 次 chown fork。
- 测试 `tools/test_cleanup_perf.py` 新增 round159：两个库中仅一个在 VACUUM 包装器里改属主为 4321:4321，断言脚本恰好只对该库执行 1 次 `chown 0:0` 恢复、stat 仍为 4 次、STAT=2|0。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 88、battery 11、core_logic 40、ui_details 85、trash_legacy 13 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 160 轮可继续清理引擎性能（剩余每项 fork：dbScript 属主处理、logfiles/scan 扫描提示、sortScript 等）或 UI/玻璃轮换。

## 第 160 轮（2026-12-19）— 主题 A：勾选扫描裸路径兜底批量 stat

### 调研

- 子代理探测（`subagents/round160/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- `selectionWorker` 按 64 条记录一批执行扫描 body；当设备 `find` 不支持 `-printf`（`adgod_pf` 失败）时，`selectionFind` 回退为裸路径 NUL 记录，而 `adgod_rec` 对每条裸路径单独 fork 一次 `stat -c %s`，上千候选即上千次 stat。
- `collectSizesBatchBody`/`rmListBatchBody` 已有“整批一次 stat + 行数对齐才按位置消费、否则逐项回退”的模式，这里可复用。

### 改动

- `Cleaner.java` 的 `selectionWorker`：
  - 每个 xargs 64 记录批次先收集批内裸路径到 NUL 文件，调用一次 `xargs -0 -n 64 stat -c %s -- < bare` 输出全部大小；
  - 输出行数等于裸记录数时打开 FD 3 顺序消费（每条裸记录仍配合 `[ -f ] && [ ! -L ]` 等原守卫与 `SKIP_CASE`），行数不对齐/临时文件不可写/stat 失败则回退原逐记录 `adgod_rec` 路径；
  - 带内嵌大小（`S大小<TAB>路径`）的记录继续直接解析，不额外 stat；结束清理临时文件并关闭 FD 3。
- 测试 `tools/test_cleanup_perf.py`：更新旧“无 find -printf 兜底”用例断言为整批 1 次 stat（并验证 70 个候选按 64/6 两批 = 2 次批量 stat、大小与路径完全一致）；新增 round160 用例模拟批量 stat 失败（>4 参数 exit 1）时回退逐记录 stat（1 次失败批量 + 3 次逐文件）且候选仍正确。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 89、battery 11、core_logic 40、ui_details 85、trash_legacy 13 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 161 轮主题 B/D：UI/玻璃每帧与重组路径复查。

## 第 161 轮（2026-12-19）— 主题 B/D：透镜 mix 每帧缓存、按钮图层闭包常驻、Hero 样式缓存

### 调研

- 子代理探测（`subagents/round161/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- `LiquidBottomTabs`：同一动画帧内 `mix()` 被语义/基础玻璃/阴影/折射/标签折射最多 5 处调用，每次都重复做 `fastRoundToInt`、中心/宽度/高度换算（值均为当前 `DockMotionFrame` 的纯函数）。
- `LiquidButton`：`layerBlock` 图形层 lambda 每次 dock/功能区重组都新建，传给 `graphicsLayer`/`drawBackdrop`，导致修饰节点拿到新 lambda 元素。
- `Hero`：累计数字滚动动画每帧重组时都会 `.copy` 生成 `displayMedium` TextStyle 与 `body.toSpanStyle()` SpanStyle。

### 改动

- `LiquidBottomTabs.kt`：新增 `private class LensMixCache { var frame: DockMotionFrame?; var value: Float }`，`mixCache = remember(animation, geometry, bodyWidth, baseHeightPx, dimensions, isLtr)`；`mix()` 以 `animation.frame` 引用为键，命中同帧直接返回值，动画帧变化才重算并写回，仍读取 `animation.frame` 状态保持原有失效链路。
- `LiquidButton.kt`：`layerBlock` 用 `remember(maxDragScalePx, interactiveHighlight, transformCache)` 缓存（内部仍调用 `buttonTransform(size, maxDragScalePx)` 共享 `ButtonTransformCache`），重组不再重建图形层 lambda。
- `MainActivity.kt` `Hero`：读取 `onSurfaceVariant`/`onSurface` 后用 `remember(onSurfaceVariant)`/`remember(onSurface)` 缓存 `unitStyle` 与 `countStyle`，滚动计数每帧重组不再复制 TextStyle/SpanStyle。
- 测试：`tools/test_ui_details.py` 新增 round161 断言并同步 Hero 旧断言（仍校验样式来源与 `style = countStyle,`）。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 86、code_quality 7、glass_render ALL PASS、cleanup_perf 89、battery 11 等），`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 162 轮主题 C：安全/正确性复查（第 155 单次编码边界、批量统计与协议）。

## 第 162 轮（2026-12-19）— 主题 C：单次编码属性矩阵与索引写入失败安全回归

### 调研

- 子代理探测（`subagents/round162/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成。
- 复查第 150/155/156/157/160/161 轮新增批量路径：第 155 轮 `adgod_pair_b64` 的 NUL 对齐与纯 shell 切片尚无覆盖 dest 长度 mod 3 全取值、空 orig、通配符 dest、失败路径的系统属性测试；第 160 轮裸路径批量 stat 已带行数对齐回退且临时文件随 `$T` 清理；第 157 轮 rmdir 去重/存在性收紧语义与旧逐项一致；第 161 轮 mix 缓存仍保留 `animation.frame` 状态读取链路。
- 发现需加固断言的点：`adgod_index_append_locked` 在索引文件不可写/为目录时必须非零返回且不遗留 `.work.*` 临时文件。

### 改动

- 仅测试补强，无生产代码改动：
  - `tools/test_security_safety.py` 新增 round162：对 `adgod_index_append_locked` 运行 30 组 dest 长度（0..24、30..32）矩阵，orig 覆盖空串、中文/空格、换行/制表、120 字节长路径、反斜杠、`$(id)`、glob 字符，外加非 ASCII/空格/`*` dest 回退路径；逐字节比对索引内容为 Python 规范 Base64 编码，断言无 `.work.*` 残留；再以目录充当 `ADGOD_INDEX_FILE`，断言追加返回非零且无残留临时文件。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（security_safety 11、cleanup_perf 89、ui_details 86、core_logic 40、battery 11、trash_legacy 13 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 163 轮主题 F/G：启动/体积/电池下一批候选。

## 第 163 轮（2026-12-19）— 主题 F/G：恢复广播合并、帧记录启动零大数组与上下文同值短路

### 调研

- 子代理探测（`subagents/round163/probe.log`）：openminds gpt-6.1-sol 仍 403 配额用尽，子代理不可用，主代理完成（注：本轮未单独探测时沿用同日 403 结论；探测日志已在 162 轮确认同日配额状态）。
- 启动：`FrameMetricsRecorder` 在默认关闭帧记录的每次 App 启动仍构造 `ArrayDeque<FrameSample>(capacity)`（capacity=1200），立即分配约 1200 槽引用数组；`updateUiContext` 每次 App 重组（SideEffect）都新建 `UiContext` 并做原子 CAS，即使页面/弹窗上下文未变。
- 电池/广播：时区变更等场景系统常连续投递 `TIMEZONE_CHANGED` 与 `TIME_SET`，`BootReceiver` 每次广播都新起线程重复执行 `AdgodScheduler.rescheduleAll`（12 个 PendingIntent 操作），且可能并发写入闹钟。

### 改动

- `BootReceiver.java`：新增 `private static final AtomicBoolean restoreInFlight`；`onReceive` 先 `compareAndSet(false, true)` 合并重复广播（进行中的重排是幂等的且读取最新配置），线程 `finally` 中复位守卫并 `pending.finish()`；线程启动异常路径同样复位、finish 并记录日志。
- `FrameMetricsRecorder.kt`：
  - `samples` 改用默认容量 `ArrayDeque<FrameSample>()`，仅在启用记录并增长时扩容，仍由 `if (samples.size == capacity) samples.removeFirst()` 强制上限 `capacity`；
  - `updateUiContext` 先计算规范化标签，与当前 `uiContext` 相同则直接返回，避免重复分配 `UiContext` 与原子写。
- 测试：`tools/test_battery_background.py` 新增 `boot_coalesce` 模式（反射置位 `restoreInFlight` 验证重复广播直接跳过不排程；复位后正常重排并复位守卫）与 round163 断言。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（battery 12、cleanup_perf 89、ui_details 86、core_logic 40、security_safety 11 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 164 轮主题 H：测试补强与文档整理。

## 第 165 轮（2026-12-19）— 主题 A：勾选扫描路径 Base64 按 xargs 批合并编码

### 调研

- 子代理并行探测 10 路（`subagents/round165/launch.sh`、`launch2.sh` 与 `*.log`）：openminds/keyruo/xingchi 客户端限制 403、jarvisai/jarvisai2 gpt-6.1-sol 配额用尽、jarvisai gpt-6-astra 额度用尽、omniai gpt-5.6-sol 模型不可用/gpt-6.3-astra 503、p2 429；子代理不可用，由主代理完成。
- `selectionWorker` 的 5 个勾选扫描任务（apkclean / oldfile / logfiles / dupscan / brokenlink）每批 64 条记录逐条调用 `adgod_emit_item` 或直接 `adgod_b64_enc_fill`，每个候选文件/链接一次 `base64` fork。大文件扫描或失效链接扫描可达数千次 base64 进程。
- 既有协议要求 `ADGOD_ITEM_B64` 字段为规范 Base64；路径可能含 TAB/换行/中文，不能按行或字符切分。采用“每条路径补 0..2 个空格对齐到 3 字节、整批一次 `base64 -w 4` 输出 4 字符一组，shell 按路径字节数读组并在末组按规范回填 `=`/`==`”的方案；`base64 -w 0` 探针/单条路径旧路径与回退逻辑保持不变。

### 改动

- `Cleaner.java`：
  - `selectionTmpInit` 增加字节长度能力探针 `adgod_bl='中'; if [ "${#adgod_bl}" = 3 ] ...` 导出 `ADGOD_BYTELEN`；字符计数 shell 自动退回逐条编码。
  - `selectionProtocolFunctions` 新增 `adgod_path_b64`（优先使用本批预编码 `adgod_pre_enc`，否则旧 `adgod_b64_enc_fill`）与 `adgod_b64_pad1`/`adgod_b64_pad2`（按 Base64 字母索引掩码规范化末字符并回填 `==`/`=`，修复补位字符对末组低位的影响）。
  - `selectionWorker`：批内记录数 >1 且 `ADGOD_B64W=1`、`ADGOD_BYTELEN=1` 时，在同一轮预处理中把路径写入 `.rsz.$$.b64in`，一次 `base64 -w 4` 生成组流并打开 FD 4；主循环按每条路径长度读取组、生成规范 Base64 放入 `adgod_pre_enc` 供 `adgod_emit_item` / dupscan body 使用。批编码失败、读取长度不符或 shell 非字节计数时逐记录回退旧编码，不改变输出协议、过滤与 STAT 口径；临时文件随批清理并随 `$T` trap 兜底。
- 测试 `tools/test_cleanup_perf.py` 新增 round165：
  - 70 个混合长度（mod 3 全覆盖）与中文/TAB/换行文件名：断言全部候选与大小正确，`base64 -w 4` 恰好 2 次（64+6 两批）且总 base64 调用 3 次（探针 + 两批），无 selection 临时残留。
  - 模拟 `base64 -w 4` 失败而 `-w 0` 可用：断言自动逐记录回退（探针 + 1 次失败批 + 5 次单条），候选仍完整且无残留。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 91、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 166 轮可继续：cachetop/corpse 批处理路径编码合并，或将同一组流式 Base64 复用于回收站列表/其它逐项编码热点。

## 第 166 轮（2026-12-19）— 主题 A：cachetop/corpse 勾选候选路径批量 Base64

### 调研

- 子代理探测 5 路（`subagents/round166/launch.sh` 与 `*.log`）：openminds/omniai/xingchi 配额/客户端限制、jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 第 165 轮已把 `selectionWorker` 的 5 类扫描路径合并为每批一次 Base64；`cacheTopBatchBody` 与 `corpseBatchBody` 仍对每个目录调用一次 `adgod_emit_item`/`adgod_b64_enc_fill`（每批 32 个目录、每目录一次 base64 fork），这两类扫描同样只做 du 批量，遗漏了路径编码批量。

### 改动

- `Cleaner.java` `selectionProtocolFunctions` 新增可复用批编码助手：
  - `adgod_b64_batch_open <tmp> <paths...>`：批内 >1、`ADGOD_B64W=1`、`ADGOD_BYTELEN=1`、`ADGOD_SEL_TMP` 存在时，所有路径补 0..2 空格对齐 3 字节写入临时输入，一次 `base64 -w 4` 打开 FD 5；条件不满足或失败自动关闭批模式。
  - `adgod_b64_batch_next <path>`：按路径字节长度从 FD 5 读取 4 字符组，调用 `adgod_b64_pad1/pad2` 生成规范 Base64 写入 `adgod_pre_enc`，失败/非批模式置空并回退逐条 `adgod_b64_enc_fill`。
  - `adgod_b64_batch_close`：关闭 FD 5 并删除 `.b64in.$$`/`.b64raw.$$`。
- `cacheTopBatchBody`、`corpseBatchBody`：进入 du 批处理前对整批路径调用 `adgod_b64_batch_open`；成功对齐与 du 回退两条分支都按顺序 `adgod_b64_batch_next` 后再 `adgod_path_b64`/`adgod_emit_item`，结束 `adgod_b64_batch_close`；du 行数、阈值过滤与 STAT 口径不变，失败自动逐目录回退旧编码。
- 测试 `tools/test_cleanup_perf.py` 新增 round166：
  - corpse 勾选扫描 3 个残留目录：断言 base64 仅探针 + 1 次 `-w 4` 批量编码，候选完整、临时文件无残留。
  - cachetop 勾选扫描 35 个缓存目录（假 du 输出带差异大小，覆盖 TOP30 截断与第二批 3 项跨批解码）：断言 2 次 `-w 4` 批量 + 1 次探针、TOP30 结果与大小正确、临时文件无残留。
  - 模拟 `base64 -w 4` 不可用：cachetop 5 个目录自动逐目录回退（探针 + 1 次失败批 + 5 次单条），候选完整、无残留。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 94、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 167 轮候选：回收站索引/恢复逐条 `base64 -d` 解码热点、`adgod_mv_list` 每文件 `mv` 进程、或 UI/启动轮换主题。

## 第 167 轮（2026-12-19）— 主题 A：归档移动非冲突文件批量 mv

### 调研

- 子代理探测 4 路（`subagents/round167/launch.sh`）：openminds Astra 余额用尽、jarvisai/jarvisai2 gpt-6.1-sol 当日配额用尽、omniai gpt-5.6-sol 不可用；主代理完成。
- `sortScript`（文件归类/归档 guilei/mover）经 `adgod_mv_list` 按 32 文件一批执行；此前每个文件都调用 `adgod_unique_dest` 后单文件 `mv -n`，无冲突的常见场景仍是一个文件一次 mv 进程。目标：非冲突文件改为一轮批量 `mv -n`，冲突文件/移动失败文件保留原逐文件唯一命名与重试语义。

### 改动

- `Cleaner.java` `adgod_mv_list` 的 xargs worker：
  - 遍历批内文件，仅把“目标目录中同名路径不存在（`-e`/`-L` 均假）”的普通文件写入 `$T/mvfast.$$`（NUL 分隔，支持换行/TAB/中文文件名），并统计数量；写临时文件失败自动放弃批路径。
  - 非冲突文件数 >3 时，用一次内层 `xargs -0 -n 64 sh -c` 执行 `mv -n "$@" "$dst"`；worker 按文件逐个检查源已消失且目标存在来计数并输出 `数量 0`，避免把移动失败/竞态文件误计。
  - 之后保持原逐文件循环：仍存在的文件（冲突目标、重复 basename 中未移动者、批 mv 失败者）继续 `adgod_unique_dest` + `mv -n`，冲突重命名与时间戳复用、dangling symlink 保护、失败不计数语义全部不变；结束清理 `$T/mvfast.$$`/`.c`。
- 测试 `tools/test_cleanup_perf.py` 新增 round167：
  - 70 个文件（含空格/中文/TAB 名）无冲突归档：`mv` 调用恰好 3 次（32+32+6 外层批次各一次批量 mv，替代 70 次），全部移动、STAT=70|0、不触发 date。
  - 8 个非冲突（含换行文件名）+ 3 个冲突（含 dangling symlink 目标）混合归档：非冲突走批路径、冲突仍重命名保留原文件，时间戳只取一次，STAT=12|0。
  - 模拟批量 `mv` 失败（参数 >5 失败、单文件成功）：断言 1 次失败批 + 10 次逐文件回退，全部移动且 STAT=10|0。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 97、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 168 轮候选：清理引擎 rm/rmdir 内层批大小收紧（16→64）、回收站列表/恢复解码热点、或 UI/玻璃每帧路径轮换。

## 第 168 轮（2026-12-19）— 主题 A：清理引擎内层批大小统一收紧到 64

### 调研

- 子代理探测 4 路（`subagents/round168/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额用尽、omniai Astra 额度用尽；主代理完成。
- 第 148/150/152/167 轮批量化后仍残留的每 16/32 项分叉：`rmListDeleteBody` 内层 rm 每 16 项一次、`adgod_rmdir_list` 内层 rmdir 每 16 项一次、`adgod_consume_index` 永久删除 rm 每 16 项一次、purge/trashlist du 每 32 项一次、`adgod_mv_list` 外层 worker 每 32 项一次、`dbScript` 每 16 库一次 sh。批处理 worker 自身已按 64 项分批，内层再切 16/32 只会增加 fork。

### 改动

- `Cleaner.java`：
  - `adgod_rm_list` 删除内层 `xargs -0 -n 16 rm -f --` → `-n 64`。
  - `adgod_rmdir_list` 内层 `xargs -0 -n 16 rmdir --` → `-n 64`。
  - `adgod_mv_list` 外层 worker `xargs -0 -n 32 sh` → `-n 64`。
  - `adgod_consume_index` purge 大小 `xargs -0 -n 32` → `-n 64`，永久删除 `xargs -0 -n 16 rm -rf --` → `-n 64`。
  - `dbScript` 数据库优化 `xargs -0 -n 16 sh` → `-n 64`。
  - `trashListScript` 回收站列表 du `xargs -0 -n 32` → `-n 64`。
  - 语义不变：xargs 仍按系统参数上限自动拆分；对齐/失败回退逻辑与逐项计数口径不改。
- 测试同步与新增：
  - 更新既有批计数断言（round145 trashlist du 70 项 3→2、round148 rm 70 项 5→2、round152 rmdir 40 项 3→1、round150 core_logic du 40 项 2→1 / rm 3→1、round167 mv 70 项 3→2、sjk xargs 字面量 16→64）。
  - `tools/test_cleanup_perf.py` 新增 round168：130 个文件清理按 64+64+2 三个 worker 批，每批恰好 1 次批量 rm（共 3 次，旧内层 16 需 9 次），字节统计与 stat 批次数一致。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 98、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 169 轮候选：cachetop/corpse 外层 xargs 32→64、回收站列表/恢复解码热点、UI/玻璃每帧路径轮换。

## 第 169 轮（2026-12-19）— 主题 A：残留/缓存勾选与残留报告扫描批大小收紧到 64

### 调研

- 子代理探测 3 路（`subagents/round169/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 第 168 轮统一了删除/回收站/归档侧内层批大小，但勾选扫描与残留报告仍保留 32 项批次：`corpseScan` 修改时间 stat 与大小 du、`corpse` 勾选候选生成、`cachetop` 勾选候选生成都按 32 分叉，大残留集合需要两倍 worker/du/stat 进程。

### 改动

- `Cleaner.java`：
  - `corpseScan` 批量 `stat -c %y --` 与批量 `du -sk`（`corpseSizeWorker`）外层 `xargs -n 32` → `-n 64`。
  - `corpse` 勾选候选目录生成后的 `xargs -n 32 sh`（`corpseBatchBody`）→ `-n 64`。
  - `cachetop` 勾选候选目录 `xargs -0 -n 32 sh`（`cacheTopBatchBody`）→ `-n 64`。
  - 原有的行数对齐才消费、失败逐项回退、基 64 批量路径编码临时文件清理逻辑保持不变。
- 测试 `tools/test_cleanup_perf.py`：
  - round166 cachetop 批编码用例扩到 70 个缓存目录（假 du 前 40 项低占用、后 30 项高占用），断言 64+6 两批各一次 `base64 -w 4`、TOP30 全部来自高占用项且跨批路径全部正确解码。
  - 新增 round169：70 个疑似残留目录报告，断言 stat 批次与 du 批次均为 2（64+6），输出“疑似残留 70 处”。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 99、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 170 轮候选：回收站恢复/列表解码与索引处理热点、UI Hero/StatsRow 重组分配、或启动/电池轮换主题。

## 第 170 轮（2026-12-19）— 主题 C/A：数据库优化无 VACUUM 时跳过属主 stat/chown

### 调研

- 子代理探测 3 路（`subagents/round170/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `dbScript`（数据库优化 sjk）每库固定执行 `stat -c %u:%g` 与 `chown "$own" "$db"` 两个外部进程；但只有配置 `SQLite额外优化=1` 时才执行 `VACUUM`（可能重建文件），默认 `=0` 仅执行 `PRAGMA busy_timeout; PRAGMA optimize;`，该路径不会改变数据库文件属主，stat/chown 纯属冗余。

### 改动

- `Cleaner.java` `dbScript`：Java 生成期按 `vacuum` 布尔分支拼接 worker——`vacuum=false` 时省略每库 `stat` 与 `chown`；`vacuum=true` 时保持原有 `stat` 后 `chown` 恢复属主逻辑与顺序，安全性不回退。
- 测试 `tools/test_cleanup_perf.py` 新增 round170：
  - `SQLite额外优化=0` + 18 个库 + 假 sqlite3：断言 18 次 sqlite3、0 次 stat、0 次 chown、STAT=18|0。
  - `SQLite额外优化=1` + 2 个库 + 假 sqlite3 在 VACUUM 时把属主改为 4321:4321：断言每库仍各 1 次 stat 与 `chown 0:0`，结束后文件属主恢复 0:0。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 101、battery 12、core_logic 40、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 171 轮候选：回收站恢复/列表热点、UI Hero/StatsRow 重组分配、或启动/电池主题轮换。

## 第 171 轮（2026-12-19）— 主题 A：纯 shell 规范 Base64 解码，回收站/勾选恢复零解码 fork

### 调研

- 子代理探测 3 路（`subagents/round171/launch.sh`，前轮 `round170` 亦全失败）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额不可用；主代理完成。
- 回收站列表/恢复/清空与勾选处理反复经 `adgod_decode_path` / `adgod_decode_item` 解码 V2 索引路径：每条记录 2 次 `base64 -d`（dest/orig），每个勾选候选 1 次，大批量时仍是线性 fork 热点。规范校验已纯 shell 化（第 146 轮），解码可同样在 shell 内完成。

### 改动

- `Cleaner.java` 新增 `base64DecodeFunction()`（`adgod_b64_dec <encoded> <outfile>`）：
  - 按 4 字符组读取规范 Base64，字符值通过字母表前缀长度求索引（无外部进程）；
  - 每 3 字节用内置 `printf '%b'` 的 3 位八进制转义直接写入目标文件（保持二进制/换行/TAB/UTF-8 原样），全程零 fork；`=` 填充组按 1/2/3 字节正确截断。
  - `trashShellFunctions` 与 `selectionProtocolFunctions` 均注入该函数；`adgod_decode_path` 不再写 `.work.$$.dec` 输入文件，直接解码到 `.work.$$.dec.out` 后沿用 `adgod_read_var` 读回（保留尾部换行语义）；`adgod_decode_item` 有 `ADGOD_SEL_TMP` 时走纯 shell 解码，无 tmp 的测试/兜底分支保留原 `base64 -d`。
- `tools/test_common.py` `trash_shell_helper()` 同步提取 `base64DecodeFunction()`。
- 测试：
  - 更新 `test_core_logic` round146 断言：V2 恢复/列表不再有 `base64 -d` 调用（仅保留 1 次 `-w 0` 探针），并校验脚本含 `adgod_b64_dec()`；`.work` 清理断言保留。
  - 更新 `test_cleanup_perf` 文件背编码用例静态断言为纯 shell 解码。
  - 新增 `test_round171_pure_shell_base64_decoder_byte_matrix`：空以外长度模 4 全覆盖、中文/UTF-8、换行/TAB、shell 元字符、1..127、128..255 全字节与 1..255 全字节及 257 字节长串，逐字节比对输出文件，断言全程 0 次 base64 外部调用。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 101、battery 12、core_logic 41、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 172 轮候选：存储分析解码路径（top30）纯 shell 化或 `storageScan` 其余 fork、UI Hero/StatsRow 重组分配、启动/电池主题轮换。

## 第 172 轮（2026-12-19）— 主题 A：存储分析排名路径纯 shell 解码

### 调研

- 子代理探测 3 路（`subagents/round172/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 第 171 轮纯 shell Base64 解码已用于回收站与勾选协议，但 `storageScan` 的 TOP30 排名仍对每个路径写 `$T/b64` 后 fork 一次 `base64 -d`，路径解码再被命令替换包裹；最多 30 次解码 fork，且特殊路径依赖外部进程行为。

### 改动

- `Cleaner.java` `storageScan`：
  - 注入 `base64DecodeFunction()` 与本地 `adgod_read_var`（保留多行/尾随换行读回语义）。
  - 排名循环改为 `adgod_b64_dec "$adgod_encoded" "$T/b64"` 直接写文件，追加 `.` 哨兵后 `adgod_read_var` 读回并去哨兵；解码失败继续按原口径打印“排名路径解码失败：结果不完整”并计入 `adgod_failed`；`adgod_storage_enc` 编码路径与格式 awk/条形图逻辑保持不变。
- 测试 `tools/test_cleanup_perf.py`：
  - 更新 `test_storage_scan_encodes_paths_from_file_without_subshell`：断言脚本含纯 shell 解码、无 `base64 -d < "$T/b64"`，运行时 `base64 -d` 调用数 0（原为每项一次）。
  - 新增 round172：`base64` 包装器拒绝 `-d`，目录名含换行/TAB 与尾随换行；断言存储分析仍完成排名并正确转义输出，零 `base64 -d` 调用。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 102、battery 12、core_logic 41、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 173 轮候选：存储分析路径编码/格式 awk 进一步批量化、UI Hero/StatsRow 重组分配、或启动/电池主题轮换。

## 第 173 轮（2026-12-19）— 主题 G：定时排程解析与配置扫描去正则/拆分分配

### 调研

- 子代理探测 3 路（`subagents/round173/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `AdgodScheduler.nextTrigger` 每次排程/触发都用 `Pattern.matcher().matches()` + `trimmed.split(":")` 校验并解析 `H:mm`；`configValues`/`configValue` 都用 `text.split("\n")` 分配整份行数组。排程与每次通知/触发读取配置均会走到这些路径。

### 改动

- `AdgodScheduler.java`：
  - 删除 `java.util.regex.Pattern`/`HHMM`，`nextTrigger` 改为手工扫描 `:` 位置、长度与 ASCII 数字，等价拒绝空串、非法数字、`1:2`、`24:00`、`23:60`、多冒号、负号等；仍复用传入 `Calendar` 与 `now`。
  - `configValues`/`configValue` 改为 `indexOf('\n')` 逐行 substring 扫描，新增 `configLineEnd`/`configEquals` 小工具；保持 `#` 注释跳过、`=`/`＝` 首个分隔符、键值 trim、同名键保留首次出现、`null` 返回空。
- 测试 `tools/test_battery_background.py`：
  - 新增 `trigger_matrix` harness 模式，覆盖 5 个合法时间（含前后空格、单位数小时、`00:00`）与 12 个非法输入。
  - 新增 `test_round173_scheduler_manual_time_parse_and_config_scan`：校验合法时间落在未来 48 小时内、非法时间全返回 `-1`，并静态断言移除 `Pattern.compile`/`split(":")`/`text.split(` 且保留新扫描函数。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（battery 13、cleanup_perf 102、core_logic 41、ui_details 86、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 174 轮候选：`FrameMetricsRecorder` 每帧回调分配优化、`AdgodScheduler` 排程 PendingIntent/Intent 复用、或 UI Hero/StatsRow 重组热路径缓存。

## 第 174 轮（2026-12-19）— 主题 G+UI：底栏配色/选择回调与统计缓存、帧上下文热路径去净化分配

### 调研

- 子代理探测 3 路（`subagents/round174/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `AdgodApp` 每次重组把 `LiquidDockDefaults.colors()` 默认参数重新构造，底栏 `onSelect` 每次重组新建 lambda；`StatsRow` 每次重组重新统计 `Cleaner.TASKS.count` 并格式化上次耗时；`FrameMetricsRecorder.updateUiContext` 在 `SideEffect` 重复调用时仍先对两段字符串做 `filterNot`/trim/take 分配，再比较净化结果。

### 改动

- `MainActivity.kt`：
  - 导入 `LiquidDockDefaults`；`AdgodApp` 用 `remember { LiquidDockDefaults.colors() }` 缓存底栏配色、`remember(state) { { index: Int -> state.switchTab(index) } }` 缓存选择回调，并传给 `LiquidDock`。
  - 顶层新增 `private val CleanTaskCount = Cleaner.TASKS.count { it[2] != "analysis" }`；`StatsRow` 直接引用，并用 `remember(state.lastMs)` 缓存上次耗时格式化结果。
- `FrameMetricsRecorder.kt`：
  - `updateUiContext` 加 `@Synchronized` 与原始输入缓存 `lastSurfaceInput`/`lastLocationInput`，原始 surface/location 均未变时直接返回，不再做 `cleanLabel` 分配；净化值与 `uiContext` 相同的原有短路仍保留。
- 测试：
  - `tools/test_ui_details.py` 新增 round174：断言底栏配色/回调缓存与 StatsRow 常量、耗时缓存。
  - `tools/test_battery_background.py` 新增 round174：断言帧上下文原始输入快路径位于 `cleanLabel` 之前且保留原短路。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 87、battery 14、cleanup_perf 102、core_logic 41、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 175 轮候选：`MainActivity` 其余重组热路径缓存、`Cleaner.java` 存储分析编码/格式批量化、或回收站恢复/列表剩余 fork 减少。

## 第 175 轮（2026-12-19）— 主题 UI：滚动数字动画期间的无障碍语义文案缓存

### 调研

- 子代理探测 3 路（`subagents/round175/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `Hero` 与 `StatsRow` 读取 `rollingCount` 动画值时每帧重组；其 `Modifier.targetText(...)` 的无障碍语义仍是目标值，但每帧都重新拼字符串/`String.format`（`AppState.human(state.totalBytes)` 等），动画越久分配越多。

### 改动

- `MainActivity.kt`：
  - `Hero` 新增 `remember(state.totalItems) { "${state.totalItems} 项" }` 与 `remember(state.totalBytes) { "释放 ${AppState.human(state.totalBytes)}" }`，传给 `Modifier.targetText(...)`；可见文本仍用动画值。
  - `StatsRow` 新增 `remember(state.totalBytes) { AppState.human(state.totalBytes) }` 作为「已释放」语义值，动画帧不再重复格式化目标字节数。
- 测试 `tools/test_ui_details.py`：
  - 更新第 24/82 轮既有语义断言为缓存变量，保留目标文本与动画文本分离口径。
  - 新增 round175：断言语义文案按目标值 `remember` 缓存、`targetText`/`semanticValue` 使用缓存且不再内联 `AppState.human(state.totalBytes)`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 88、battery 14、cleanup_perf 102、core_logic 41、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 176 轮候选：`SelectionSummary`/`TrashSummary` 语义文案缓存、`storageScan` 路径编码批量化、或回收站恢复/列表剩余 fork 减少。

## 第 176 轮（2026-12-19）— 主题 UI：勾选/回收站摘要语义文案在滚动动画期间缓存

### 调研

- 子代理探测 3 路（`subagents/round176/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `SelectionSummary`/`TrashSummary` 每帧随 `rollingCount` 重组时，都会重新拼接无障碍语义文本并调用 `AppState.human(total)`；语义体现的是目标勾选状态，动画帧期间并未变化。

### 改动

- `MainActivity.kt`：
  - `SelectionSummary` 用 `remember(rows, checked.size, total)` 缓存 `semanticText`，`DialogNote` 传 `semanticText = semanticText`；可见文案继续使用 `$count`/`rolledTotal` 动画值。
  - `TrashSummary` 用 `remember(items, checkedCount, total)` 缓存 `semanticText`，同样保留 `emptyNote` 与目标勾选/总量口径。
- 测试 `tools/test_ui_details.py`：
  - 更新第 24 轮语义字段断言，改为在 `val semanticText = remember` 代码块内检查目标文案与禁止动画中间值。
  - 新增 round176：断言两处摘要按目标状态缓存语义、`DialogNote` 使用缓存变量且不再内联条件语义表达式。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 89、battery 14、cleanup_perf 102、core_logic 41、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 177 轮候选：`storageScan` 路径编码/格式批量化、`LiquidDock` 绘制热路径分配、或回收站恢复/删除剩余 fork 减少。

## 第 177 轮（2026-12-19）— 主题 UI/启动：字节人类可读格式化去除每帧 String.format

### 调研

- 子代理探测 3 路（`subagents/round177/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 滚数动画期间 `AppState.human(released)` 每帧调用；原实现每次 `String.format(Locale.US, "%.1f/%.2f …")`，会反复构造 Formatter/格式化状态。字节数在 2^53 以内时除以 2 的幂可精确用整数运算并复现同样的十进制舍入；超过 2^53 才保留原格式化兜底。

### 改动

- `MainActivity.kt`：
  - 新增 `HUMAN_EXACT_LIMIT = 9_007_199_254_740_992L`。
  - `AppState.human(b)` 在 `b < 1024` 仍返回 `"$b B"`，超过上限保留原 `%.2f GB` `String.format`；其余区间改为 `humanScaled(b, divisor, scale, unit)` 整数除法/余数半进位并补零输出 `KB`/`MB`/`GB`。
- 测试：
  - `tools/test_core_logic.py` 更新 MainActivity 源码契约 token 为新实现。
  - `tools/test_ui_details.py` 新增 round177：静态断言无 `%.1f KB/MB` 格式化热路径、存在 2^53 兜底与整数缩放公式，并用 Python 同构公式校验典型边界值。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 90、battery 14、cleanup_perf 102、core_logic 41、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地用 Java 对比新旧实现对 50 万随机值（含边界）逐项一致；未构建/未真机验收，未改版本、不发包、不 push。

### 后续

- 第 178 轮候选：`formatDuration` 同类去 `String.format`、回收站恢复/列表剩余 fork 减少、或 `LiquidDock` 绘制热路径分配。

## 第 178 轮（2026-12-19）— 主题 A：纯 shell Base64 解码改为单次写入

### 调研

- 子代理探测 3 路（`subagents/round178/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 第 171 轮 `adgod_b64_dec` 每解出一个 4 字符组就 `printf '%b' ... >> "$adgod_bo"`，每个组都重新打开/追加输出文件；长路径（回收站索引、勾选协议、存储排名共用）会有大量 open/write 系统调用。

### 改动

- `Cleaner.java` `base64DecodeFunction()`：
  - 解码循环中把各组八进制转义文本累积到 `adgod_out`（变量里是 ASCII 反斜杠+数字，不含 NUL），循环结束后一次 `printf '%b' "$adgod_out" > "$adgod_bo"` 写出全部字节；空输入也会创建空目标文件，写入失败仍返回 1。
- 测试 `tools/test_core_logic.py`：
  - 新增 round178：断言协议函数使用 `adgod_out` 累积和单次重定向写入、不再对 `adgod_e` 逐组追加重定向；行为上解码 4098 字节含 NUL/换行/TAB/高位字节数据并逐字节比对，另验证空输入会覆盖旧文件为空。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 42、battery 14、cleanup_perf 102、ui_details 90、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 179 轮候选：回收站移入批量 Base64 编码、日志时间格式化复用、或 `LiquidDock` 绘制热路径分配。

## 第 179 轮（2026-12-19）— 主题 UI：日志/时钟时间格式器按线程复用

### 调研

- 子代理探测 3 路（`subagents/round179/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `writeLogEntry` 与 `now()` 每次写日志/任务开始结束都新建 `SimpleDateFormat`，重复解析时间图案并构造格式化状态；日志与任务输出本身已知在多个后台线程触发。

### 改动

- `MainActivity.kt`：
  - 新增 `logStampFormat`/`clockFormat` 两个 `ThreadLocal.withInitial` 复用的 `SimpleDateFormat`（分别是 `yyyy-MM-dd HH:mm:ss` 与 `HH:mm:ss`，Locale.US），按线程隔离避免共享可变格式器的线程安全问题。
  - `writeLogEntry` 改用 `logStampFormat.get()!!.format(Date())`，`now()` 改用 `clockFormat.get()!!.format(Date())`；输出格式与原来完全一致。
- 测试 `tools/test_ui_details.py`：
  - 新增 round179：断言两个 ThreadLocal 格式器及图案存在，`writeLogEntry`/`now` 使用复用格式器且不再各自 `new SimpleDateFormat`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 91、battery 14、cleanup_perf 102、core_logic 42、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 180 轮候选：回收站移入批量 Base64 编码、`LiquidDock` 绘制热路径分配、或 `Cleaner.java` 回收站列表/恢复剩余 fork 减少。

## 第 180 轮（2026-12-19）— 主题 A：回收站移入按批编码路径索引（每 64 文件一次 base64）

### 调研

- 子代理探测 3 路（`subagents/round180/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- 回收站模式 `adgod_rm_list` 的 xargs worker（每批 64 文件）此前对每个文件 `adgod_trash_move_locked` → `adgod_pair_b64` 各调用一次 `base64` 编码路径对，70 文件需要 70 次 base64 子进程；同时每文件 `mv` 仍需按安全校验/写前索引语义保留。

### 改动

- `Cleaner.java`：
  - 将 `adgod_b64_pad1`/`adgod_b64_pad2` 移入公共 `base64CanonFunction()`（回收站与勾选脚本共用，去掉 selection 重复定义）。
  - 新增 `adgod_trash_move_locked_b64()`：复用 `adgod_pair_safe`/`adgod_path_present`/`adgod_parent_safe` 校验与写前索引顺序，直接写入预编码的 `ADGOD_TRASH_V2\t<dest_b64>\t<orig_b64>` 记录，失败时与旧路径一样回滚索引记录，再 `mv -n`。
  - 新增 `trashMoveBatchBody()` 替代原内联 worker：当 `$# > 1`、`ADGOD_B64W=1`、字节长度探测可用时，扫描本批可处理文件并生成对齐后的 dest/src 路径流（每段补空格到 3 字节对齐），单次 `base64 -w 4` 生成分组流；同时写逐项 marker 文件对齐跳过项；行数校验通过后逐项读组、用 pad1/pad2 恢复规范 Base64 并调用 `adgod_trash_move_locked_b64`。任一准备/校验失败则完整回退原逐文件 `adgod_trash_move_locked` 循环；worker 临时文件收尾删除。
  - prelude 仅在 `trash` 为真时内嵌 `trashShellFunctions()`，保持非回收站任务脚本体量/静态断言不变。
- 测试 `tools/test_cleanup_perf.py`：
  - 更新 round155：6 文件回收站移入由 7 次 `base64 -w 0` 改为 1 次探针 + 1 次 `base64 -w 4` 批编码，记录字段仍为规范 Base64。
  - 新增 round180 三测：70 文件含换行/TAB/中文名，断言 64+6 两批仅 2 次 `base64 -w 4`、总 base64 3 次、索引 70 条规范 Base64 且解码原路径集合一致；`base64 -w 4` 失败时回退逐文件且全部移入/索引正确；白名单跳过项下 marker 对齐不串位。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 105、core_logic 42、battery 14、ui_details 91、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 181 轮候选：`adgod_trash_move_locked_b64` 路径复用/回收站恢复批次、`selectionProtocolFunctions` 移动 pad 后脚本体积回归，或 `LiquidDock` 绘制热路径分配。

## 第 181 轮（2026-12-19）— 主题 UI：Hero 一键清理回调与按钮 modifier 缓存

### 调研

- 子代理探测 3 路（`subagents/round181/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `Hero` 随 `rollingCount` 每帧重组时，每次重新创建 `MochiButton` 的 `onClick` lambda 和 `Modifier.fillMaxWidth().minHeight(54.dp)` 链；点击回调读取实时 `state.running`，可按稳定 `state` 引用缓存一次。

### 改动

- `MainActivity.kt`：
  - `Hero` 新增 `remember { Modifier.fillMaxWidth().minHeight(54.dp) }` 与 `remember(state) { { if (state.running) state.toast("正在执行，请稍候") else state.confirmAll() } }`，传给 `MochiButton(onClick = startClean, modifier = cleanButtonModifier)`；运行中/空闲分支行为不变。
- 测试 `tools/test_ui_details.py`：
  - 新增 round181：断言按钮 modifier 与点击回调均 `remember`、回调仍含运行中提示与 `state.confirmAll()`、`MochiButton` 使用缓存值且不再内联 `minHeight = 54.dp`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 92、battery 14、cleanup_perf 105、core_logic 42、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 182 轮候选：`MainActivity` 其余按钮/行 modifier 与回调 `remember`、`Cleaner.java` 回收站或选择协议剩余 fork 优化、`LiquidDock` 绘制热路径。

## 第 182 轮（2026-12-19）— 主题 UI：分钟以下耗时格式化去除 String.format

### 调研

- 子代理探测 3 路（`subagents/round182/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `formatDuration` 在任务开始/结束日志与「上次耗时」展示中调用；分钟以下分支原先每次 `String.format(Locale.US, "%.1f 秒", ...)`。毫秒数用整数半进位即可得到相同十进制结果，且无 Formatter 分配。

### 改动

- `MainActivity.kt`：
  - `formatDuration` 的 `seconds < 60L` 分支改为整数计算 `whole/f = elapsed/1000` 与 `frac = (elapsed % 1000 * 10 + 500) / 1000`，满 10 进位并向整秒进位；输出仍为 `X.Y 秒`；分钟/小时分支不变。
- 测试：
  - `tools/test_core_logic.py` 更新 MainActivity 源码契约 token。
  - `tools/test_ui_details.py` 新增 round182：断言分钟以下无 `String.format`、使用整数半进位公式，并用 Python 同构实现校验 0/49/50/950/59949/59950/60000/3600000/3720000 ms 等边界。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 93、battery 14、cleanup_perf 105、core_logic 42、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 Java 对比新旧实现对 0..69999ms 全量及小时级边界逐项一致；未构建/未真机验收，未改版本、不发包、不 push。

### 后续

- 第 183 轮候选：Cleaner 回收站/勾选协议剩余 fork、UI 其余重组热路径、或 `RootShell`/排程小优化。

## 第 183 轮（2026-12-19）— 主题 G：帧时间导出毫秒格式化去 String.format

### 调研

- 子代理探测 3 路（`subagents/round183/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `FrameMetricsRecorder.formatForExport()` 对每个样本最多 15 个字段调用 `formatMillis`，1200 样本导出时约 1.8 万次 `String.format(Locale.US, "%.3f", ...)`；在 2^53 纳秒内，毫秒三位小数可由整数微秒半进位精确得到。

### 改动

- `FrameMetricsRecorder.kt`：
  - 新增 `MILLIS_EXACT_LIMIT = 9_007_199_254_740_992L`。
  - `formatMillis(nanos)` 在负数或超过上限时保留原 `String.format` 兜底；其余用 `whole = nanos / NANOS_PER_MILLI` 与 `frac = (nanos % NANOS_PER_MILLI + 500) / 1000` 计算三位小数，满 1000 进位，手工补零输出 `"$whole.$digits"`。
- 测试 `tools/test_core_logic.py`：
  - 更新帧指标契约 token 为新实现及兜底分支。
  - 新增 round183：断言整数缩放/补零分支与兜底存在，并用 Python 同构实现校验 0/499/500/999/1500/16,666,667/进位边界等输出与旧格式化一致。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 43、battery 14、cleanup_perf 105、ui_details 93、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 Java 对比新旧实现对 0..2,999,999ns 全量、30 万随机值（至 1e15）与边界一致（仅超 2^53 极值走兜底）；未构建/未真机验收，未改版本、不发包、不 push。

### 后续

- 第 184 轮候选：`FrameMetricsRecorder` 导出表头/行循环小优化、`Cleaner.java` 回收站或勾选协议剩余 fork、或 UI 重组热路径。

## 第 184 轮（2026-12-19）— 主题 G+A：帧导出预分配容量与回收站批处理临时文件清理

### 调研

- 子代理探测 3 路（`subagents/round184/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `FrameMetricsRecorder.formatForExport()` 默认 `buildString` 从 16 字符容量增长到导出 1200 样本约 300KB，会反复扩容复制；第 180 轮新增的回收站批编码临时文件 `.work.$$.tb.in/.raw/.mk` 不在 `adgod_cleanup_work` 清理清单，worker 被中断时可能遗留。

### 改动

- `FrameMetricsRecorder.kt`：
  - `formatForExport` 使用 `buildString(1024 + snapshot.size * 320)` 预分配（每样本约 22 列、约 320 字节），减少大导出时的 StringBuilder 扩容复制。
- `Cleaner.java`：
  - `adgod_cleanup_work` 追加删除 `.work.$$.tb.in`、`.work.$$.tb.raw`、`.work.$$.tb.mk`，与 round180 批处理临时文件对应。
- 测试 `tools/test_core_logic.py`：
  - 新增 round184 两测：断言帧导出预分配容量表达式；断言回收站清理函数包含三个批处理临时文件，并在沙箱内创建这三个文件后调用 `adgod_cleanup_work` 验证全部删除。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 45、battery 14、cleanup_perf 105、ui_details 93、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 185 轮候选：`FrameMetricsRecorder` 导出表头常量/回调热路径、`Cleaner.java` 存储分析或回收站恢复剩余优化、UI 重组热路径。

## 第 185 轮（2026-12-19）— 主题 UI/库：液态底栏默认配色单例复用

### 调研

- 子代理探测 3 路（`subagents/round185/launch.sh`）：openminds/jarvisai/jarvisai2 gpt-6.1-sol 当日配额仍不可用；主代理完成。
- `LiquidDock` 的 `colors` 默认参数与 `dockContainerColor` 默认参数均调用 `LiquidDockDefaults.colors()`，每次求值都会新建 `LiquidDockColors` 实例（默认调用方重组时重复分配）；默认调色板完全不可变且一致。

### 改动

- `LiquidDockColors.kt`：
  - `LiquidDockDefaults` 新增 `public val defaultColors: LiquidDockColors` 共享默认调色板。
  - `colors(...)` 的默认参数改为引用 `defaultColors` 各字段，调用行为不变但不再重复构造默认颜色。
  - `dockContainerColor` 默认参数改为 `LiquidDockDefaults.defaultColors`。
- `LiquidDock.kt`：
  - `LiquidDock(colors = ...)` 默认参数改为 `LiquidDockDefaults.defaultColors`。
- 测试 `tools/test_ui_details.py`：
  - 新增 round185：断言共享 `defaultColors`、`colors()` 默认参数引用共享字段、`LiquidDock` 与 `dockContainerColor` 默认值复用单例且不再使用 `colors()`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 94、battery 14、cleanup_perf 105、core_logic 45、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 186 轮候选：`Cleaner.java` 回收站恢复或选择协议剩余 fork、`LiquidDock` 绘制/组合热路径、或 `FrameMetricsRecorder` 导出热点。

## 第 186 轮（2026-12-19）— 主题 Cleaner：配置解析与路径校验去正则/去整份切分

### 调研

- 子代理探测 3 路（`subagents/round186/launch.sh`）：gpt-6.1-sol 配额仍不可用；主代理完成。
- `Cleaner.val`/`readList` 每次都 `text.replace("\r","").split("\n")`：复制整份配置并走 `String.split` 正则路径；`hasUnsafePathComponents` 用 `split("/")`；`safeGlobPath` 用 `String.matches` 每次编译 Pattern。配置在脚本生成、列表读取等热路径反复解析。

### 改动

- `Cleaner.java`：
  - 新增 `configLines(String)` 单次扫描：`indexOf('\n')` 切行，仅当行含 `\r` 时去掉，避免整份 `replace` 复制与正则切分；`val`/`readList` 复用它。
  - `hasUnsafePathComponents` 改为 `indexOf('/')` 手动跳过段，保持 `//`、`.`、`..` 判定一致。
  - `safeGlobPath` 改为前缀/尾部/逐字符白名单校验，等价于原 `/data/local/tmp/[A-Za-z0-9._*?/-]+`，去掉每次 `matches` 的 Pattern 编译。
- 测试 `tools/test_cleanup_perf.py`：
  - 新增 round186：静态断言解析/校验实现不再使用 `split/matches`；以 CRLF/全角等号配置验证 `bigfiles` 仍识别阈值 `>7M`；验证黑名单仅保留合法 `/data/local/tmp/.adgod_bad*` 并过滤 `..`/`;` 路径。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 106、core_logic 45、ui_details 94、battery 14、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 187 轮候选：`deleteSelectedScript` 回收站模式预编码/批量编码、`MainActivity` 一键配置读取、`LiquidDock` 绘制热路径。

## 第 187 轮（2026-12-19）— 主题 UI/FrameMetrics：底栏面色缓存与导出时间格式器复用

### 调研

- 子代理探测（`subagents/187/launch.sh`）：gpt-6.1-sol 配额仍不可用；主代理完成。
- `LiquidDock` 每次因 `selectedIndex` 切换重组都会重新 `dockContainerColor(colors)`（内部复制/混合颜色），而颜色对象不可变且随参数传入；`FrameMetricsRecorder.formatForExport()` 每次导出都新建 `SimpleDateFormat`。

### 改动

- `LiquidDock.kt`：`surfaceColor` 改为 `remember(colors) { dockContainerColor(colors) }`，切换标签不重复计算容器面色。
- `FrameMetricsRecorder.kt`：伴生对象新增 `ExportTimeFormat: ThreadLocal<SimpleDateFormat>`；`formatForExport` 使用 `.get().format(Date(...))`，避免每次导出重建格式器，保持原输出格式。
- 测试：`tools/test_ui_details.py` 新增 round187 断言 `surfaceColor` 被 `remember(colors)`；`tools/test_core_logic.py` 新增 round187 断言导出时间格式器为 ThreadLocal 复用且不再每次 `SimpleDateFormat(...)`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 46、ui_details 95、cleanup_perf 106、battery 14、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 188 轮候选：`MainActivity` 热路径（配置/列表/绘制）、`LiquidDock` 组合与语义修饰符缓存、或 `Cleaner` 回收站恢复/永久删除脚本细节。

## 第 188 轮（2026-12-19）— 主题 UI 重组域：滚动数字下沉到叶子 Composable

### 调研

- 子代理探测（`subagents/round188/launch.sh`）：gpt-6.1-sol 配额仍不可用；主代理完成。
- `Hero` 与 `StatsRow` 直接在自身 Composable 体内读取 `rollingCount(...)` 返回的动画值，滚动期间整个 Hero（卡片/按钮/状态行）与整个 StatsRow 每帧重组；将状态读取下沉到只负责单个数字文本的叶子 Composable，可把每帧重组限制在叶子，父层仅在目标值变化时重组。

### 改动

- `MainActivity.kt`：
  - 新增 `RollingHeroCount`（读取 `rollingCount(target)` 并生成 `BasicText` + `targetText(semanticText)`）。
  - 新增 `RollingReleasedText`（读取 `rollingCount(target)` 并生成“释放 …”文本）。
  - 新增 `RollingBytesStatCell`（读取 `rollingCount(target)` 后调用 `StatCell`）。
  - `Hero` 不再直接调用 `rollingCount`，保留语义缓存 `remember(state.totalItems/totalBytes)` 并把语义文本传给叶子；`StatsRow` 的“已释放”格改用 `RollingBytesStatCell`，自身不再读取动画值。
  - 补充 `TextStyle` 导入。
- 测试 `tools/test_ui_details.py`：
  - 更新 round15/24/82/175 的断言到新的叶子归属（语义缓存仍在 Hero，滚动读取与文本/语义 modifier 在叶子）。
  - 新增 round188：断言 `Hero`/`StatsRow` 体内无 `rollingCount(`，三个叶子组件均调用 `rollingCount(target)`。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 96、cleanup_perf 106、core_logic 46、battery 14、security_safety 12、trash_legacy 13、size_startup 3 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 189 轮候选：`SelectionSummary`/`TrashSummary` 的滚动数字同样下沉叶子以减少每帧重组，或 `LiquidDock` 其余热路径 / Cleaner 回收站脚本优化。

## 第 189 轮（2026-12-19）— 主题 UI 重组域：弹窗摘要滚动数字下沉叶子

### 调研

- 子代理并行探测 4 路（`subagents/round189/launch.sh`）：openminds Astra 余额用尽、jarvisai/jarvisai2 gpt-6.1-sol 当日配额用尽、omniai gpt-5.6-sol 超时无响应；子代理不可用，主代理完成。
- 承接第 188 轮：`SelectionSummary`/`TrashSummary` 直接在父 Composable 内读取 `rollingCount(...)`，勾选/删除触发的滚动动画期间，父级连同标题、进度条一起每帧重组；把动画值读取下沉到只渲染摘要文本的叶子，可把每帧重组限制在该叶子。

### 改动

- `MainActivity.kt`：
  - 新增 `RollingSummaryNote(empty, emptyNote, totalItems, checkedCount, totalBytes, semanticText)`，内部读取 `rollingCount(checkedCount.toLong())` 与 `rollingCount(totalBytes)` 并调用 `DialogNote`；空态文本与语义文本由父级传入。
  - `SelectionSummary`、`TrashSummary` 移除自身 `rollingCount` 调用，保留 `derivedStateOf` 统计与 `semanticText` 缓存，改为调用 `RollingSummaryNote`。
- 测试 `tools/test_ui_details.py`：
  - 更新 round16 断言到新的叶子归属（父级不再直接调用 `rollingCount`，叶子各 2 次）。
  - 新增 round189：断言两个摘要父级不含 `rollingCount(`、均调用 `RollingSummaryNote(`，叶子生成正确文本与语义参数。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（ui_details 97、cleanup_perf 106、core_logic 46、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 190 轮候选：`SelectionSummary`/`TrashSummary` 的 `checked.size`/`checked.values` 仍在父级读取导致勾选变化整块重组，可进一步缓存/下沉；或 `Cleaner` 回收站恢复/永久删除脚本细节、`LiquidDock` 热路径。

## 第 190 轮（2026-12-19）— 主题 Cleaner：配置/路径校验彻底去正则与去切分

### 调研

- 子代理：沿用同日 `subagents/round189/launch.sh` 四路 max 探测结果（openminds Astra 余额用尽、jarvisai/jarvisai2 sol 配额用尽、omniai 超时），子代理不可用，主代理完成。
- 第 186 轮清理了 `val`/`readList`/`hasUnsafePathComponents`/`safeGlobPath` 的正则路径；复查 `Cleaner.java` 仍残留 `sortScript` 的 `rules.split("\n")`、`line.split("\\s+", 2)`，`dex2oat` 的 `apps.matches(...)`，以及 `selectionRoot` 的 `path.split("/")` 与两条 `relative.matches(...)`（每条勾选路径都会调用）。

### 改动

- `Cleaner.java`：
  - 新增 `isConfigSpace(char)`、`isDexPattern(String)`；`dex2oat` 编译应用白名单改逐字符校验，不再每次编译 Pattern。
  - `sortScript` 改用 `configLines(rules)`，空白分隔规则改 `indexOf` 式逐字符找界，去掉 `split` 正则。
  - 新增 `hasUnsafeSelectionSegment(String)`，单次扫描拒绝空段/`.`/`..`/`.adgod-trash`；新增 `isPackageLike(String,int)` 与 `isCacheTopRelative(String)`，用逐字符校验替代 `relative.matches(...)`；`selectionRoot` 复用这些辅助函数，不再 `split("/")` 或编译正则。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 round190：静态断言 `Cleaner.java` 不再含 `.split(` / `.matches(`，对应辅助函数存在且被调用；行为验证 CRLF + 制表符多空白的归类规则可正常归档，dex 编译应用通配通过、非法字符 fail-closed 跳过。
  - `tools/test_core_logic.py` 扩展 `selectionRoot` 边界用例（连续点、前导点、cache 后缀多余路径/前缀）。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 107、core_logic 46、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 191 轮候选：`Cleaner` 回收站恢复/永久删除脚本逐条解码或重复父目录实时校验、`deleteSelectedScript` 回收站模式索引编码复用，或 `MainActivity` 摘要父级 `checked.values` 读取范围。

## 第 191 轮（2026-12-19）— 主题 Cleaner：勾选回收站操作跳过未选条目的双重解码

### 调研

- 子代理：沿用同日四路 max 探测结论（配额/余额不可用），主代理完成。
- `adgod_consume_index` 的勾选恢复/永久删除（`adgod_all=0`）对索引每一行先 `adgod_parse_index_line`，而 V2 记录的 `adgod_parse_index_line` 会对 `dest`/`orig` 各做一次纯 shell Base64 解码（每行两次写临时文件+逐 4 字符循环）；随后 `adgod_index_key` 又直接使用记录里已有的 Base64 字段匹配勾选键。索引较大而只勾选少数条目时，未选中行的解码全部是浪费。

### 改动

- `Cleaner.java`：
  - `trashSelectedScript` 生成的脚本设置 `adgod_fast_select=1`（消费后自动清零，避免污染同 shell 后续操作的默认行为）。
  - `adgod_consume_index` 在 `adgod_all != 1 && adgod_use_fast = 1` 时先做 V2 字段快速匹配：格式不合（缺字段/多 TAB）走原路径；未命中的 V2 行直接原样写回新索引并 `continue`，不再解码/校验；命中的行仍走完整 `adgod_parse_index_line` 校验与解码，语义不变。
  - 未设置该标志的手写/测试 `adgod_selected` 仍走原完整解析路径，兼容旧行为。
- 测试 `tools/test_core_logic.py`：
  - 新增 round191：构造 40 条 V2 索引只勾选最后一条恢复，向 `adgod_parse_index_line` 注入计数，断言仅被选中 1 条被解析（原实现 40 条），恢复成功、其余 39 条索引原样保留；静态断言快速匹配使用预存 Base64 键。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 47、cleanup_perf 107、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 192 轮候选：`adgod_consume_index` 永久删除批量 `rm -rf` 分支仍对未选中行解码（可复用到 all=1 路径的批量 size 统计优化）、`deleteSelectedScript` 回收站模式索引编码复用、或 `MainActivity` 摘要父级读取范围。

## 第 192 轮（2026-12-19）— 主题 UI/协议解析：Base64 校验去正则与扫描结果单遍解析

### 调研

- 子代理：沿用同日四路 max 探测结论（配额/余额不可用），主代理完成。
- `ScanModels.decodeProtocolPath` 对每个扫描候选/回收站条目都走 `Regex.matches` 校验 Base64 字符集；`finishScan`/`openTrash` 先 `lineSequence().filter{...}.toList()` 再 `mapNotNull{...}.toList()`，大批量候选时产生多份中间列表和二次遍历。

### 改动

- `ScanModels.kt`：
  - 删除 `protocolBase64Pattern`，新增 `isProtocolBase64(encoded)` 逐字符校验（字符集、`=` 只能在尾部且最多 2 个、至少一个有效字符，等价原 `[A-Za-z0-9+/]+={0,2}` 全匹配），每次解码不再编译/匹配正则。
- `MainActivity.kt`：
  - `finishScan` 改为单遍遍历 `result.out.lineSequence()` 并用 `ArrayList<ScanItem>` 直接收集；保持协议字段校验、非法协议清空结果与 `complete` 判定语义不变。
  - `openTrash` 同样改为单遍 `for` 循环，去掉 `filter` 中间序列。
- 测试 `tools/test_core_logic.py`：
  - 更新 `test_scanmodels_protocol_and_display_contract`：断言源码不含 `Regex(`/`matches(`，用等价字符规则矩阵校验 `isProtocolBase64` 边界。
  - 新增 round192：断言 `isProtocolBase64` 接入解码入口，`finishScan`/`openTrash` 单遍解析且保留原完整性检查。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 48、cleanup_perf 107、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 193 轮候选：`RootDirectory`/`RootShell` 剩余 `split` 热路径清理、`deleteSelectedScript` 回收站模式索引编码复用，或 `adgod_consume_index` 删除分支解码批量化。

## 第 193 轮（2026-12-19）— 主题 代码质量/解析：目录清单与 PATH 查找去 split 分配

### 调研

- 子代理：沿用同日四路 max 探测结论（配额/余额不可用），主代理完成。
- `RootDirectory.read` 对每条目录记录执行 `substring(...).split(' ', limit = 3)`，每个文件都分配列表与子串；`RootShell.whichInPath` 对每个 PATH 候选拆 `split(":")` 整份数组。两处都在 UI 目录浏览/root 命令解析热路径，且只需顺序取前两段。

### 改动

- `RootDirectory.kt`：目录记录改用 `record` 子串 + 两次 `indexOf(' ')` 定位 mode/size/name，直接取 `record[0]`，不再生成 `fields` 列表；保留所有非法/截断记录判定与 `//\n` 分帧语义。
- `RootShell.java`：`whichInPath` 的 PATH 解析改为 `indexOf(':', start)` 循环逐段取目录，跳过空段和结尾空项，不再分配 `String[]`。
- 测试 `tools/test_core_logic.py`：
  - 更新目录解析契约断言到手动分段实现（不再要求 `split(' ', limit = 3)`）。
  - 新增 round193：断言 `RootDirectory.kt` 不含 `.split(`、`RootShell.java` 不再 `path.split(":")`，具备手动分段关键字。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 49、cleanup_perf 107、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 194 轮候选：`deleteSelectedScript` 回收站模式复用 Java 预编码路径/减少索引编码子进程、`adgod_consume_index` 删除分支批量化，或 `MainActivity` 其他高频文本格式化。

## 第 194 轮（2026-12-19）— 主题 Cleaner：勾选回收站批量编码目标路径并复用 Java 预编码原路径

### 调研

- 子代理并行探测 4 路（`subagents/round194/launch.sh`）：openminds/jarvisai/jarvisai2 当日配额仍不可用、omniai 超时；子代理不可用，主代理完成。
- `deleteSelectedScript` 回收站模式逐项调用 `adgod_trash_move_locked` → `adgod_index_append_locked` → `adgod_pair_b64`，每个勾选项都要重新起 base64 子进程编码 dest+orig；而原路径 Base64 已在 Java 端生成并写入 `e=$encoded`，只用它做了 allowed 匹配。目标路径 `ADGOD_TRASH_DIR/时间戳_$$_序号` 依赖运行期 PID，但整批序号固定为 1..N，可一次批量编码。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 回收站模式加锁后，用一次 `base64 -w 4` 把最多 N（Java 端去重后 entries 数）个目标路径编码结果写入 `ADGOD_SELECTION_DIR/dest.raw`，行数按 `(len+pad)/3` 校验对齐后才启用 `adgod_dbatch=1` 并打开 FD 5；长度/行数不符自动回退旧逐项路径。
  - 逐项处理时纯 shell 按分组读取并补位得到 `adgod_db64`，调用既有 `adgod_trash_move_locked_b64 "$f" "$dest" "$adgod_db64" "$e"` 直接写索引（复用 Java 预编码 orig）；解码失败或 `ADGOD_B64W != 1` 时自动回退原 `adgod_trash_move_locked`。
  - 循环结束关闭 FD 5，临时文件由既有 `trap rm -rf "$ADGOD_SELECTION_DIR"` 清理。
- 测试 `tools/test_cleanup_perf.py` 新增 round194：勾选 5 个含中文/空格/TAB 的 APK 回收站删除，断言生成脚本启用批量编码、只出现 2 次 `base64 -w 4`（扫描路径批 + 目标路径批）、总 base64 调用 ≤4、5 项全部入回收站且索引解码原路径一致、无 `.work.*` 泄漏。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 108、core_logic 49、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 195 轮候选：`adgod_consume_index` 删除分支批量化/减少逐项进程、`trashListScript` 批量解码 V2 索引、或 `MainActivity` 高频格式化路径。

## 第 195 轮（2026-12-19）— 主题 Cleaner：勾选路径根校验去数组与字符串拼接分配

### 调研

- 子代理：沿用同日 `subagents/round194/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `selectionRoot`（`deleteSelectedScript` 每勾选项调用一次，且 `MainActivity.finishScan` 每条扫描结果都经 `isSelectionPathAllowed` 调用）每次 `new String[]{...}` 建根数组，并对每个候选根执行 `root + "/"` 字符串拼接、对不需要相对路径的任务也分配 `relative` 子串。

### 改动

- `Cleaner.java`：
  - 新增 `pathUnderRoot(String path, String root)`，用 `length` + `startsWith` + `charAt(root.length()) == '/'` 判断严格子树，不拼接 `root + "/"`。
  - `selectionRoot` 改为按任务 `if` 分支直接返回静态常量根（`SD + "/Download"` 等为编译期常量），去掉每次调用的 `new String[]{...}` 与循环；仅 `corpse`/`cachetop` 在命中根后截取 `relative` 校验包名/cache 结构，其余任务不再分配相对路径子串。
- 测试 `tools/test_core_logic.py` 新增 round195：断言 `pathUnderRoot` 存在且 `selectionRoot` 内无 `new String[]{`、`root + "/"` 与根数组循环；既有 `selectionroot`/`selectionallowed` 行为矩阵全部保留通过。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 50、cleanup_perf 108、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 196 轮候选：`estimateScript`/`runAllOnce` 多任务重复读取 `config.md` 合并一次读取、`trashListScript` 批量处理优化、或 `MainActivity` 其他文本格式化热路径。

## 第 196 轮（2026-12-19）— 主题 Cleaner：批量/预估脚本生成合并配置读取

### 调研

- 子代理：沿用同日 `subagents/round194/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `runAllOnce`/`estimateScript` 对每个任务调用 `scriptFor`，每次都会 `RootEnv.read(c,"config.md")` 判断回收站；任务内部 `fstrimScript`/`dbScript` 又各读一次，`oldfile`/`dupscan`/`bigfiles`/`scanListScript` 多次读 `scan.md`。一轮 20+ 项一键清理会重复磁盘读/分配 20+ 次。

### 改动

- `Cleaner.java`：
  - 新增 `cfg(Context, String, Map<String,String>)` 配置缓存重载（null 缓存时直读）；`scriptFor` 增加 `cfgCache` 参数并传入 `trashScript`/`fstrimScript`/`dex2Script`/`dbScript`/`sortScript`/`oldFile`/`dupScan`/`bigFiles`。
  - `runAllOnce` 与 `estimateScript` 各建一份 `HashMap` 在当前批次内共享；`scanListScript`/`deleteSelectedScript` 增加私有缓存重载，公共入口仍保持原签名（内部新建缓存），复验子脚本与删除脚本共享同一份 `scan.md`/`config.md` 读取结果。
- 测试 `tools/test_core_logic.py` 新增 round196：断言缓存重载与 `containsKey` 复用、`runAllOnce`/`estimateScript` 共享 `cfgCache`、`scriptFor` 各任务构建器均传缓存、源码不再残留无缓存的 `cfg(c, "config.md")`/`cfg(c, "scan.md")` 直读。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（core_logic 51、cleanup_perf 108、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 197 轮候选：`trashListScript`/`adgod_consume_index` 解码或批量 du 优化、`estimateScript` 预制循环常量、或 UI 文本/格式热路径。

## 第 197 轮（2026-12-19）— 主题 清理引擎：应用缓存跨 base 合并候选后再统一删除

### 调研

- 子代理：沿用同日 `subagents/round194/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `appCacheScript` 对 `$bases`（`/data/user/0 /data/user_de/0` 或 `/data/data`）在循环内每个 base 重置 `$L` 并单独调用 `adgod_rm_list`；回收站模式下每个 base 的 xargs 批次都会单独取时间戳/加索引锁，且多起一批 xargs 子进程。候选清单本身可安全合并（同一 find 谓词、同一 `$R` 汇总）。

### 改动

- `Cleaner.java` `appCacheScript`：
  - 循环前初始化 `$L`，循环内各 base 的 `find ... >> "$L"` 追加候选；移除循环内 `adgod_rm_list`，循环结束后统一 `adgod_rm_list "$L" "$R"`。
  - 保留每 base 的目录存在性检查、`pm`/`ls` 包列表回退、包名字符集与自身包跳过逻辑；`find` 次数仍为每 base 一次。
- 测试 `tools/test_cleanup_perf.py` 新增 round197：
  - 静态断言 `appCacheScript` 只有一个 `adgod_rm_list ` 调用且位于 `done;` 之后。
  - 行为回归：两个 base 各一个缓存文件、回收站开启，fake `pm` 返回两个包名；断言 2 个文件均移入回收站，`date` 仅 1 次、`flock` 仅 2 次（prelude 初始化 + 单批删除），验证跨 base 合并为单批。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 109、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 198 轮候选：`trashListScript` 批量解码/索引遍历、`deleteSelectedScript` 非回收站批量 stat、或 `MainActivity` 日志注解/格式化热路径。

## 第 198 轮（2026-12-19）— 主题 Cleaner：非回收站勾选删除批量 stat 取大小

### 调研

- 子代理并行探测 4 路（`subagents/round198/launch.sh`）：openminds/jarvisai/jarvisai2 当日配额 403、omniai 超时；子代理不可用，主代理完成。
- `deleteSelectedScript` 非回收站模式对每个勾选的普通文件执行一次 `stat -c %s "$f"` 再删除，批量勾选安装包/旧文件/日志/重复项时每项一个 stat 子进程。路径和大小均在脚本生成时已知且去重，可先批量取大小、按行数对齐后逐项消费，失败回退旧口径。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 新增 `batchStat = !trash && !dirs && !link`；启用时把全部 entries 路径 NUL 写入 `$ADGOD_SELECTION_DIR/stats`，一次 `xargs -0 -n 64 stat -c %s --` 输出到 `stats.out`，循环统计输出行数，等于 entries 数才打开 FD 7 启用 `adgod_sok=1`，否则保持逐文件 stat 回退。
  - 逐项循环开头按序从 FD 7 读取 `adgod_bsz`（读失败禁用批量），普通文件分支命中批量时直接使用大小（非数字按 0），未命中或批量禁用时仍执行原 `stat -c %s`；删除成功/失败输出与 `STAT=n|b` 累计口径不变。
  - 循环结束后关闭 FD 7；临时文件随 `trap rm -rf "$ADGOD_SELECTION_DIR"` 清理。
- 测试 `tools/test_cleanup_perf.py` 新增 round198：
  - 静态断言 batchStat 条件、批量 stat 命令与 FD 7 关闭。
  - 行为回归：5 个含空格/中文 APK 成功路径仅 1 次 stat 调用且 `STAT=5|15`；额外加入一个 missing 勾选路径使批量 stat 行数不对齐，验证自动回退逐文件 stat 且其余 5 项仍正确删除。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 110、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 199 轮候选：回收站模式/目录勾选删除的批量 du/stat 或 `trashListScript`/`consume_index` 热路径，或 UI 日志格式化。

## 第 199 轮（2026-12-19）— 主题 Cleaner：目录勾选删除批量 du 取大小

### 调研

- 子代理：沿用同日 `subagents/round198/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `deleteSelectedScript` 对 `corpse`/`cachetop` 等目录任务在非回收站模式逐选中目录执行 `du -sk "$f"`，每项目录一个 du 子进程；与 round198 普通文件批量 stat 同构，可复用同一 NUL 清单与行数对齐机制改为批量 `du -sk --`。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 在 `batchStat` 基础上新增 `batchDu = !trash && dirs` 与 `batchSize = batchStat || batchDu`；批量准备阶段目录任务使用 `xargs -0 -n 64 du -sk --`，普通文件仍用 `stat -c %s --`。
  - 逐项循环对 `batchSize` 都从 FD 7 顺序读取大小行；目录分支命中批量时解析 `du` 输出的 `大小\t路径` 行（非数字按 0，乘 1024），未命中/行数不对齐/读失败时回退原逐目录 `du -sk`；FD 关闭与计数口径保持原样。
- 测试 `tools/test_cleanup_perf.py` 新增 round199：
  - 静态断言 `batchDu`/`batchSize` 与批量 du 命令。
  - 行为回归：fake `pm` 下 2 个残留目录勾选删除，`du` 仅调用 2 次（scanList corpse 候选批 + 删除批），两项均删除且 `STAT=2|...` 字节大于 0。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 111、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 200 轮候选：`trashListScript` 索引遍历/解码热路径、`trashEmptyScript` 批量清空优化、或 `MainActivity` 文本格式化热路径。

## 第 200 轮（2026-12-19）— 主题 Cleaner：分析扫描去 xargs 冗余 sh 外壳

### 调研

- 子代理：沿用同日 `subagents/round198/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `corpseScan` 的 mtime 批处理用 `xargs -n 64 sh -c 'stat -c %y -- "$@"' sh`，只为一层外壳多起 sh 进程；`cacheTopScan` 的 du 管道同样用 `xargs -0 -n 256 sh -c '[ $# -gt 0 ] && du -sk "$@"' sh`。两者都可以由 xargs 直接执行目标命令并保留 `2>/dev/null` 与行数对齐行为。

### 改动

- `Cleaner.java`：
  - `corpseScan` mtime 读取改为 `xargs -n 64 stat -c %y -- < "$T/found" > "$T/mt" 2>/dev/null`。
  - `cacheTopScan` du 管道改为 `xargs -0 -n 256 du -sk 2>/dev/null`。
- 测试 `tools/test_cleanup_perf.py` 新增 round200：静态断言两处不再包 `sh -c` 且为直接命令；回归 corpse 批量 stat 与 cachetop 批量 du/大小过滤既有测试通过。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 112、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 201 轮候选：`trashListScript`/`trashEmptyScript` 热路径、`corpseScan` 尺寸与 mtime 合并批处理、或 `MainActivity` 文本格式化路径。

## 第 201 轮（2026-12-19）— 主题 Cleaner/白名单：Java 预计算小写前缀 + shell 单次规范路径匹配

### 调研

- 子代理：沿用同日 `subagents/round198/launch.sh` 四路 max 探测结论（配额/余额不可用、omniai 超时），主代理完成。
- `trashScript` 生成阶段对每个内置垃圾/黑名单候选调用 `isWhite`，每次重新 lowercase 整份白名单并拼接 `x+"/"`；`WHITE_SKIP_CASE` 在 shell 中对每个候选文件、每条白名单规则都跑 `for check in "$adgod_fp" "$adgod_fc"`，而绝大多数文件不是符号链接且无大写，`fp == fc`，第二条 case 匹配完全重复。

### 改动

- `Cleaner.java`：
  - `trashScript` 生成白名单时一次性构建 `whiteLower[]` 与 `whitePrefix[]`（小写路径 + 带 `/` 前缀），新增 `isWhitePrepared` 只对候选路径 lowercase 一次并直接前缀比较；原 `isWhite` 保留供测试/旧调用。
  - `WHITE_SKIP_CASE` 的预计算白名单分支改为先检查 `adgod_fp`，仅当 `adgod_fc != adgod_fp` 时才检查规范路径，避免多数候选重复匹配；保留 `/` 全保护与旧版白名单兼容回退分支。
- 测试 `tools/test_cleanup_perf.py` 新增 round201：静态断言预计算数组/helper 接入与 shell 单次规范路径检查；既有白名单预计算、大写回退、符号链接白名单行为回归全部通过。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 113、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 202 轮候选：`trashListScript` 白名单读取/批量解码热路径、`deleteSelectedScript` 非回收站批量 rm、或 `MainActivity` 格式化热路径。

## 第 202 轮（2026-12-19）— 主题 Cleaner/白名单：每个 worker 只读一次白名单并恢复 shell 选项

### 调研

- 子代理并行探测 4 路（`subagents/round202/launch.sh`）：openminds/jarvisai 当日配额 403、jarvisai2/omniai 超时；子代理不可用，主代理完成。
- 第 201 轮后 `WHITE_SKIP_CASE` 仍对每个候选文件 `while read ... < "$ADGOD_WHITE_NORM"`，每个文件都重新打开读取白名单文件并逐行匹配；xargs worker 每批 64 个文件重复打开 64 次。另外导出 `ADGOD_LF` 供子 shell 使用才能安全缓存多行白名单。

### 改动

- `Cleaner.java`：
  - `displayShFunction` 导出的 `ADGOD_LF`/`ADGOD_CR` 增加 `export`，保证 xargs 子 shell 可用换行 IFS。
  - `WHITE_SKIP_CASE` 增加每 worker 缓存：首次执行判断 `adgod_wmode`，norm 模式用一次 `cat "$ADGOD_WHITE_NORM"` 载入 `adgod_wvar`；之后用 `IFS=$ADGOD_LF` + `set -f` 的 `for adgod_protected in $adgod_wvar` 内存遍历匹配（仍保留 `/` 全保护与 `fp != fc` 才检查规范路径），结束时恢复 IFS 与 glob 选项；`ADGOD_WHITE_NORM` 不可读时回退旧 LIST 循环。
- 测试 `tools/test_cleanup_perf.py` 新增 round202：静态断言 worker 级缓存、`cat` 只出现于首次加载、旧 `done < "$ADGOD_WHITE_NORM"` 不再存在、IFS/glob 恢复语句；既有白名单预计算/大小写/符号链接回归全部通过。

### 验证

- 串行全部 11 个 `tools/test_*.py` 通过（cleanup_perf 114、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 203 轮候选：`deleteSelectedScript` 非回收站批量 rm、`trashListScript`/`trashEmptyScript` 解码热路径、或 `MainActivity` 格式化热路径。

## 第 203 轮（2026-12-19）— 主题 Cleaner：非回收站勾选普通文件批量 rm + 复核回退

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- `deleteSelectedScript` 非回收站普通文件模式（round198 已批量 stat）仍对每个勾选项单独 `rm -f`，批量勾选安装包/重复项/日志时逐项起进程。可在第一遍复验与记大小的同时把合格路径写入 NUL 清单，整批一次 `xargs -0 -n 64 rm -f --`，第二遍按记录复核删除结果，失败项逐项回退并保持 `STAT=n|b` 与成功/失败输出口径。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - `batchStat` 时初始化 `adgod_rmb` 与 `$ADGOD_SELECTION_DIR/rmlist`，第一遍对通过复验的普通文件仅追加 NUL 路径并记录 `adgod_rmrec="1:$sz,"`（被跳过/未命中记 `0:0`）。
  - 循环结束后 `xargs -0 -n 64 rm -f --` 整批删除，再按 entries 顺序读取记录：已消失计成功并累加对应大小，否则逐项 `rm -f --` 回退，仍失败标记 `adgod_selection_failed=1`，输出顺序与统计口径不变。
- 测试 `tools/test_cleanup_perf.py` 新增 round203：静态断言批量 rm 与记录消费语句；行为回归 4 个含空格/中文路径的 APK，验证仅 1 次 `rm -f --` 批调用、`STAT=4|10` 与全部删除。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 115、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 204 轮候选：`trashListScript`/`trashEmptyScript` 解码热路径、回收站索引消费批处理、或 `MainActivity` 格式化热路径。

## 第 204 轮（2026-12-19）— 主题 Cleaner：非回收站勾选目录批量 rm -rf + 复核回退

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- 第 203 轮把普通文件勾选删除合并为一次 xargs rm，但 `corpse`/`cachetop` 目录任务仍逐目录 `rm -rf`；批量勾选残留目录时仍每项一个进程。可与文件路径复用同一 NUL 清单与复核记录，按任务固定选择 `rm -rf --` / `rm -f --`。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 新增 `batchRmCmd = dirs ? "rm -rf" : "rm -f"`；rmlist 初始化与 `adgod_rmrec` 记录从 `batchStat` 扩展到 `batchSize`（普通文件与目录）。
  - 目录批量 du 分支复用队列逻辑：合格目录写 NUL 清单并记录大小，循环结束后一次 `xargs -0 -n 64 rm -rf --`，第二遍按记录复核并逐项回退，输出与 `STAT=n|b` 口径不变；symlink 任务保留原逐项删除路径。
- 测试 `tools/test_cleanup_perf.py` 新增 round204：静态断言双命令分支与 `batchRmCmd`；行为回归 4 个残留目录，验证仅 1 次批量 `rm -rf --`、全部删除且 `STAT=4|...`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 116、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 205 轮候选：`trashListScript` 列表热路径、`trashEmptyScript` 索引消费、或 `MainActivity` 格式化热路径。

## 第 205 轮（2026-12-19）— 主题 Cleaner：回收站列表直接 xargs du，去掉 sh 外壳与临时文件

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- `trashListScript` 对每 64 个回收站对象启动一次 `sh -c worker`，worker 在 shell 内执行 `du -sb > tmp.b`、统计行数、再循环输出大小，并删临时文件。常见成功路径（对象都存在）额外付出每批一个 sh 进程、一个临时文件写入/删除与两次文件读循环。

### 改动

- `Cleaner.java` `trashListScript`：
  - 正常路径改为 `xargs -0 -n 64 du -sb < "$adgod_tl.d" > "$adgod_tl.s"`，直接调用 du，去掉 sh 外壳与每批临时文件；对记录数与 du 输出总行数各做一次统计，相等即按序消费。
  - 总行数不一致时回退精简 worker（逐项 `du -sb` 输出大小，不重复批量尝试、不建临时文件），输出行数恢复与记录对齐；父循环从 du 输出提取前导数字，兼容两种输出格式。
  - 清理函数移除不再创建的 `.work.$$.tl.b`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 117、core_logic 51、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 206 轮候选：`trashListScript` 索引扫描/输出或 `trashEmptyScript` 索引消费、`MainActivity` 格式化热路径、其他批处理去壳。

## 第 206 轮（2026-12-19）— 主题 Cleaner：回收站永久删除直接 xargs du，去掉 sh 外壳与临时文件

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- `adgod_consume_index` 删除批处理用 `xargs -0 -n 64 sh -c purgeSizeWorker sh "$adgod_pw" < "$adgod_pw.d"`：每个 worker 建临时文件、写 du 输出、两次读文件循环并删除，与第205轮 trashList 同构；正常路径可改为直接 `xargs -0 -n 64 du -sb`。

### 改动

- `Cleaner.java`：
  - `adgod_consume_index` 删除分支正常路径改为 `xargs -0 -n 64 du -sb < "$adgod_pw.d" > "$adgod_pw.s"`；统计总行数并与 `purge.m` 记录数比较，只有不一致时才调用 `purgeSizeWorker()` 逐项 `du -sb` 回退并重新计数。
  - `purgeSizeWorker()` 精简为逐项 du 回退（不再批量重试、不建临时文件）；成功/失败分支读取大小行时统一提取前导数字，兼容 du 的 `大小<TAB>路径` 与回退纯数字输出。
- 测试 `tools/test_core_logic.py` 新增 round206：静态断言直接 xargs du 行；5 个回收站对象清空，断言仅 1 次 du、0 次 sh 调用、1 次批量 rm -rf、`STAT=5|总字节` 且索引为空。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 52、cleanup_perf 117、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 207 轮候选：`corpseScan` 大小批处理去壳、`trashListScript` 索引解析热路径、或 `MainActivity` 文本格式化。

## 第 207 轮（2026-12-19）— 主题 Cleaner：残留报告直接 xargs timeout du，去掉 sh 外壳与临时文件

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- `corpseScan` 读取残留目录大小时用 `xargs -n 64 sh -c corpseSizeWorker sh "$T"`，worker 建临时文件、跑 `timeout 30 du -sk`、统计行数、再循环输出，正常路径每批多一个 sh 进程和临时文件。可改为 `xargs -n 64 timeout 30 du -sk` 直接执行，只有总输出行数与目录数不一致时才回退逐项 `timeout 10 du`。

### 改动

- `Cleaner.java` `corpseScan`/`corpseSizeWorker`：
  - 正常路径改为 `xargs -n 64 timeout 30 du -sk < "$T/found" > "$T/szs"`；统计行数与 `adgod_nf` 比较，不一致时调用精简后的 `corpseSizeWorker()` 逐项 `timeout 10 du -sk` 回退并重新计数。
  - `corpseSizeWorker()` 改为纯逐项回退（不建临时文件、不重复批量尝试）；主报告循环读取大小行时先提取前导数字，兼容 `大小<TAB>路径` 与 `?`。
- 测试 `tools/test_cleanup_perf.py` 新增 round207：静态断言直接 xargs timeout du 行；残留报告回归断言仅 1 次 du 批量调用、0 次 sh 调用、存在 `timeout 30 du -sk` 调用且报告 3 处、无大小未知。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 118、core_logic 52、ui_details 97、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 208 轮候选：`trashListScript` 索引解析热路径、`thumbClean` 内层 find 外壳、或 `MainActivity` 文本格式化。

## 第 208 轮（2026-12-19）— 主题 日志性能：截断滞后与只读尾部

### 调研

- 子代理不可用（沿用当日配额/超时探测结论），主代理完成。
- `writeLogEntry` 每次写日志前判断 `logFile.length() > 2_000_000L`，一旦超过阈值就整份 `readText()`（2MB）再 `writeText(takeLast(1MB))`；日志刚截断到 1MB 后只追加一行又超过 2MB 的窗口内会每次写日志都重写整份文件，且同步调用可能落在主线程回调路径。可使用滞后阈值并只读/重写尾部 1MB，同时按换行对齐避免从 UTF-8 字符或行中间截断。

### 改动

- `MainActivity.kt`：
  - `AppState.companion` 新增 `LOG_TRUNCATE_BYTES = 4_000_000L`、`LOG_KEEP_BYTES = 1_000_000`。
  - `writeLogEntry` 超过阈值时用 `RandomAccessFile` 只读取末尾 1MB 字节，跳过首个不完整行（到下一个换行后），再 `setLength(0)` + `write` 写回；不再整份读/写日志。
- 测试：
  - `tools/test_ui_details.py` 新增 round208：静态断言常量、尾部读取、换行对齐、无整份 readText/writeText。
  - `tools/test_core_logic.py` 更新对应源码断言。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（ui_details 98、core_logic 52、cleanup_perf 118、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push（未做 Kotlin 编译验证）。

### 后续

- 第 209 轮候选：`trashListScript` 索引解码/输出、`MainActivity.writeLogEntry` 追加句柄复用、或 Cleaner 其他批量路径。

## 第 209 轮（2026-12-19）— 主题 Cleaner：数据库瘦身合并 WAL checkpoint 与 VACUUM 调用

### 调研

- 子代理 4 路（`subagents/round209/launch.sh`，分别 openminds gpt-6.3-astra、jarvisai gpt-6-astra、omniai gpt-5.6-sol、omniai gpt-6.3-astra，reasoning max）：gpt-6.3-astra 已暂停、jarvisai Astra 额度用尽、omniai 两路连接重连超时；子代理不可用，主代理完成。
- `dbVacuum` 对每个数据库依次启动 3 个 sqlite3 进程：`integrity_check`、`PRAGMA wal_checkpoint(TRUNCATE)`、`VACUUM`。integrity_check 失败必须跳过 VACUUM，因此保留独立；checkpoint 与 VACUUM 可放在同一 sqlite3 会话内顺序执行，减少每库一次进程启动，VACUUM 失败语义仍由合并命令退出码判断。

### 改动

- `Cleaner.java` `dbVacuum`：把 `PRAGMA wal_checkpoint(TRUNCATE);` 与 `VACUUM;` 合并为单次 `sqlite3 "$db" 'PRAGMA wal_checkpoint(TRUNCATE); VACUUM;'`，失败仍 `continue` 不计数。
- 测试 `tools/test_cleanup_perf.py` 新增 round209：静态断言合并语句且不再单独调用 checkpoint；2 个库回归断言 sqlite3 调用数 = 2×库数、每次合并调用同时包含 checkpoint 和 VACUUM、`STAT=2|0`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 119、core_logic 52、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 210 轮候选：`trashListScript` 索引解析/输出、`scanListScript` selection worker 循环、或 `thumbClean` find 批处理。

## 第 210 轮（2026-12-19）— 主题 Cleaner：大文件/应用排行 TOP 截断并入 awk，去掉 head 与中间文件

### 调研

- 子代理沿用 round209 四路探测结论（模型暂停/额度用尽/连接超时），主代理完成。
- `bigFiles` 先 `sort -rn | head -n 100 > "$T/top"` 再启动第二个 awk 读取 `$T/top`；`appTopScan` 两段排行各自 `sort -rn | head -20 | awk`。`head` 可并入 awk 的 `NR>N{exit}`，`bigFiles` 还可去掉中间文件写入/读取与一次 awk 进程。

### 改动

- `Cleaner.java`：
  - `bigFiles` 改为 `sort -rn "$T/sized" | awk ... 'NR>100{exit} {...} END{printf "STAT=%d|%d\n", n, b}'`，不再写 `$T/top`、不再单独调用 head。
  - `appTopScan` 的 awk 增加 `NR>20{exit}`，内部/外部两段排行均去掉 `head -20`。
- 测试 `tools/test_cleanup_perf.py` 新增 round210：静态断言 bigfiles/apptop 无 head 与 `$T/top`、含 `NR>100{exit}`/`NR>20{exit}`；用 fake `du` 输出 25 项回归 apptop，验证两段各只输出 TOP20、共 40 行且最大项保留。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 120、core_logic 52、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 211 轮候选：`trashListScript`/`adgod_consume_index` 解码或循环热路径、`thumbClean` 内层 find、或 `MainActivity` 其他格式化。

## 第 211 轮（2026-12-19）— 主题 Cleaner：缩略图内层 find 用 -exec {} + 批量替代 xargs 分批

### 调研

- 子代理沿用 round209 四路探测结论（模型暂停/额度用尽/连接超时），主代理完成。
- `thumbClean` 先用 find 找 `image_manager_disk_cache` 目录，再 `xargs -0 -n 64 sh -c 'find "$@" -type f -print0'` 每 64 个目录起一个 sh+find。改用外层 `find ... -exec sh -c 'find "$@" ...' sh {} +`，由 find 按参数上限自行批量，去掉管道与 xargs 进程，并减少目录很多时的 shell/find 次数。

### 改动

- `Cleaner.java` `thumbClean`：外层发现 find 直接 `-exec sh -c 'find "$@" -type f -print0 2>/dev/null' sh {} + >> "$L" 2>/dev/null`，不再 `-print0 | xargs -0 -n 64 sh -c`。
- 测试 `tools/test_cleanup_perf.py` 新增 round211：静态断言无旧 xargs 管道且含 `-exec ... {} +`；创建 70 个 image cache 目录回归，断言仅 3 次 find（静态+发现+1 次批量内层）且仅 1 次内层 find sh，70 个文件全部删除 `STAT=70|70`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 121、core_logic 52、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 212 轮候选：`trashListScript` 索引解析/输出、`selectionWorker` 裸路径分支、或 `adgod_consume_index` 索引消费。

## 第 212 轮（2026-12-19）— 主题 Cleaner：勾选 worker 裸路径 stat 清单延迟创建

### 调研

- 子代理沿用 round209 四路探测结论（模型暂停/额度用尽/连接超时），主代理完成。
- `selectionWorker` 每个 xargs 批次（64 条记录）无条件 `: > "$adgod_rec_bare"` 创建裸路径 stat 清单，即使设备支持 `find -printf`、所有记录都是 `S大小<TAB>路径`（正常路径）。同时裸路径写入失败时没有状态位，可能用不完整清单继续对齐判断。

### 改动

- `Cleaner.java` `selectionWorker`：
  - 新增 `adgod_rec_bok=1`；仅在遇到首条裸路径记录时才创建 `.bare` 文件，创建/追加失败置 `adgod_rec_bok=0` 并停止计数。
  - 仅当 `adgod_rec_n > 0 && adgod_rec_bok = 1` 时才执行批量 stat 并打开 FD 3；否则保持逐记录 stat 回退，不因半截清单误对齐。
- 测试 `tools/test_cleanup_perf.py` 新增 round212：断言生成脚本含延迟创建逻辑且不再 upfront 创建；apkclean 正常路径回归无 stat 调用且候选解析正确。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 122、core_logic 52、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 213 轮候选：`trashListScript` 索引解析/输出、`adgod_consume_index` 恢复批量 mkdir、或 `MainActivity` 剩余格式化路径。

## 第 213 轮（2026-12-19）— 主题 Cleaner：失效链接扫描用 find -exec {} + 替代落盘清单与 xargs

### 调研

- 子代理沿用 round209 四路探测结论（模型暂停/额度用尽/连接超时），主代理完成。
- `brokenLinkScan` 先把全部 symlink 路径 `find ... -print0 > "$L"` 落盘，再 `xargs -0 -n 64 sh -c worker` 每 64 项起一个 sh 汇总数量/前 50 条显示。路径无需保存，可直接由 find `-exec sh -c '...' sh "$T/n" "$T/shown" {} +` 传入，去掉清单文件写入、xargs 进程与 64 项分批外壳。

### 改动

- `Cleaner.java` `brokenLinkScan`：改为 `find <SD> -type l -exec sh -c <worker> sh "$T/n" "$T/shown" {} + 2>/dev/null`；worker 内保持相同的 total/shown 汇总、前 50 条显示与换行/回车清洗逻辑；不再创建 `$L` 清单。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 round213：断言失效链接扫描片段含 find `-exec ... {} +` 且无 xargs；7 个失效链接回归无误触发 xargs。
  - 既有 brokenlink 测试适配无 xargs 调用时可能不生成日志的情况（仍覆盖显示上限、清洗、无 cat/awk）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 123、core_logic 52、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 214 轮候选：`trashListScript` 索引输出/解码、`selectionWorker` 循环热路径、或 `MainActivity` 其他格式化。

## 第 214 轮（2026-12-19）— 主题 Cleaner：回收站恢复仅在新建父目录后复验路径

### 调研

- 子代理沿用 round209 四路探测结论（模型暂停/额度用尽/连接超时），主代理完成。
- `adgod_consume_index` 恢复分支对每个文件执行 `adgod_parent_safe "$orig" && { [ -d parent ] || mkdir -p parent; } && adgod_parent_safe "$orig"`，即使父目录原本存在（绝大多数恢复场景）也会在 mkdir 分组后重复完整路径安全复验；只有实际 `mkdir -p` 改变了文件系统才需要复验。

### 改动

- `Cleaner.java` `adgod_consume_index` 恢复分支：改为 `adgod_parent_safe "$orig" && { [ -d parent ] || { mkdir -p parent 2>/dev/null && adgod_parent_safe "$orig"; }; } && mv ...`，父目录已存在时跳过冗余复验，新建父目录成功后仍复验。
- 测试 `tools/test_core_logic.py` 新增 round214 静态断言新分组与移除旧写法；既有恢复安全/缓存 readlink 回归全部通过。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 53、cleanup_perf 123、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 215 轮候选：`trashListScript` 索引解析/输出、`selectionWorker` 主循环热路径、或 `MainActivity` 其他格式化。

## 第 215 轮（2026-12-19）— 主题 Cleaner：回收站列表索引扫描复用追加文件描述符

### 调研

- 子代理 4 路（`subagents/round215/launch.sh`，openminds/jarvisai gpt-6.1-sol、omniai gpt-6/gpt-5.6-sol，reasoning max）：前两家今日配额用尽，omniai 连接重连超时；子代理不可用，主代理完成。
- `trashListScript` 扫描索引时每个有效记录都执行 `printf ... >> "$adgod_tl.d"` 与 `>> "$adgod_tl.m"`，shell 每条重定向都会重新打开/关闭文件；回收站条目多时产生 2N 次 open/close。索引扫描期间可预先打开两个追加 FD 并复用，循环结束统一关闭。

### 改动

- `Cleaner.java` `trashListScript`：初始化后 `exec 3>> "$adgod_tl.d" && exec 4>> "$adgod_tl.m"`，循环内写入改为 `>&3`/`>&4`，循环结束 `exec 3>&- 4>&-`（在后续复用 FD 4 读大小文件前关闭）。
- 测试 `tools/test_cleanup_perf.py` 新增 round215：静态断言持久 FD 初始化/写入/关闭；70 条回收站记录回归列表输出 70 项且临时文件清理干净。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 124、core_logic 53、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 216 轮候选：`selectionWorker` 主循环、`adgod_consume_index` 索引写入 FD 复用、或 `MainActivity` 其他格式化。

## 第 216 轮（2026-12-19）— 主题 Cleaner：索引消费重写复用追加文件描述符

### 调研

- 子代理沿用 round215 四路探测结论（openminds/jarvisai 配额用尽、omniai 连接超时），主代理完成。
- `adgod_consume_index` 逐行过滤索引时对每条保留记录执行 `printf ... >> "$adgod_next"`，每个保留行都重新 open/close 新索引临时文件；清空/恢复大量记录时产生 N 次 open/close。写回目标文件在函数结束时才 rename 提交，期间可复用一个追加 FD。

### 改动

- `Cleaner.java` `adgod_consume_index`：
  - mktemp 后 `exec 8>> "$adgod_next"` 一次打开，快速跳过、普通保留与 purge 失败保留三处写入改为 `>&8`；`mv -f` 提交前 `exec 8>&-` 关闭（与 purge 分支使用的 FD 3/4/5 不冲突）。
- 测试 `tools/test_core_logic.py` 新增 round216：静态断言 FD 8 打开/写入/关闭且旧的 `>> "$adgod_next"` 写入已移除；既有清空/恢复/失败保留回归全部通过。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 54、cleanup_perf 124、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 217 轮候选：`selectionWorker` 主循环、`MainActivity` 剩余格式化、或 `trashListScript` 输出/解码。

## 第 217 轮（2026-12-19）— 主题 Cleaner：勾选 worker 预编码输入复用追加 FD 与单次写入

### 调研

- 子代理沿用 round215 四路探测结论（openminds/jarvisai 配额用尽、omniai 连接超时），主代理完成。
- `selectionWorker` 预编码阶段（find -printf 支持、多记录批次）在第一遍循环里对每条记录执行 `printf '%s' >> "$adgod_enc_in"`，有 padding 时再执行一次 `printf '%*s' >> "$adgod_enc_in"`，每条记录 1-2 次重定向 open/close；64 条批次最多 128 次 open/close。目标文件在 base64 前只追加写入，可预开持久追加 FD 并合并为单次 printf（`%s%*s`）。

### 改动

- `Cleaner.java` `selectionWorker`：
  - 初始化新增 `adgod_enc_wfd=0`；创建 `$adgod_enc_in` 成功后 `exec 6>> "$adgod_enc_in"`，置 `adgod_enc_wfd=1` 与 `adgod_enc_on=1`。
  - 第一遍循环写入改为单次 `printf '%s%*s' "$adgod_rp" "$(( (3 - adgod_l % 3) % 3 ))" '' >&6 2>/dev/null || adgod_enc_on=0;`，去掉 `adgod_pad` 变量与第二次 printf。
  - 第一遍循环结束立即 `exec 6>&-` 关闭（在任何 base64/stats 调用前），失败中途退出也能释放 FD。
- 测试 `tools/test_cleanup_perf.py` 新增 round217：静态断言 FD 6 打开/写入/关闭、旧 `>> "$adgod_enc_in"` 写入与 `adgod_pad` 已移除；70 个含空格中文名 apk 回归全部输出，base64 `-w 4` 仅 2 次（两个 64 项批次），临时目录清理干净。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 125、core_logic 54、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 218 轮候选：`adgod_b64_batch_open`（cachetop/corpse 批量路径同样逐项 `>> $adgod_b64_batch_in`）、`selectionWorker` 第二遍循环、或 `MainActivity` 剩余格式化。

## 第 218 轮（2026-12-19）— 主题 Cleaner：批处理 base64 输入复用追加 FD 与单次写入

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `selectionProtocolFunctions` 的 `adgod_b64_batch_open`（cachetop / corpse 批量 base64 路径）对每个路径执行 `printf '%s' >> "$adgod_b64_batch_in"`，有 padding 时再写一次，64 项目录批次最多 128 次 open/close。与 round217 相同的可优化模式，且 7 号 FD 在该函数内未被占用（5 号用于回读 base64 结果）。

### 改动

- `Cleaner.java` `adgod_b64_batch_open`：创建输入文件后 `exec 7>> "$adgod_b64_batch_in"`；循环合并为单次 `printf '%s%*s' "$adgod_bp" "$(( (3 - adgod_bl % 3) % 3 ))" '' >&7 2>/dev/null || { adgod_b64_batch_ok=0; break; }`；循环后 `exec 7>&-` 再调用 base64；去掉 `adgod_bpad` 变量。
- 测试 `tools/test_cleanup_perf.py` 新增 round218：静态断言 FD 7 打开/写入/关闭与旧写法移除；5 个 cache 目录 cachetop 批处理回归全部输出且 base64 `-w 4` 仅 1 次，临时目录清理干净。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 126、core_logic 54、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 219 轮候选：`trash` 批量移动的 `$adgod_tb.in`/`$adgod_tb.mk` 逐项写入（同模式，可复用 FD + 合并 printf）、`selectionWorker` 第二遍循环、或 `MainActivity` 剩余格式化。

## 第 219 轮（2026-12-19）— 主题 Cleaner：回收站批量移动复用追加 FD 与单次写入

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `trashMoveBatchBody` 在批量 base64 分组阶段对每个合格文件执行 3 次 `>> "$adgod_tb.in"`（目标+padding、源路径+padding）与 1 次 `>> "$adgod_tb.mk"`，不合格文件也写 1 次 `>> "$adgod_tb.mk"`；64 项批次最多约 256 次 open/close。该阶段 7/8 号 FD 未被占用（5/6 号在 base64 之后才用于回读），可同 round217/218 预开追加 FD 并合并路径+padding 为一次 printf。

### 改动

- `Cleaner.java` `trashMoveBatchBody`：
  - 创建 `$adgod_tb.in`/`$adgod_tb.mk` 后 `exec 7>> "$adgod_tb.in"; exec 8>> "$adgod_tb.mk"`；全部写入改 `>&7`/`>&8`；合格文件目标/源路径各合并为单次 `printf '%s%*s' ... "$adgod_tbpad" '' >&7`；循环结束 `exec 7>&- 8>&-`（在 base64 与 `exec 5</6<` 之前），失败 break 路径同样关闭。
- 测试 `tools/test_cleanup_perf.py` 新增 round219：静态断言 FD 7/8 打开/写入/关闭、合并 printf 与旧 `>>` 写法移除；20 个文件回收站回归全部写入索引且字节口径为 0、无 `.work.*` 残留。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 127、core_logic 54、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 220 轮候选：`rmListDeleteBody` 的 `$adgod_pf`/`$adgod_mf` 逐项追加（FD 复用 + 合并写入）、`adgod_rmdir_list` 的 `$adgod_rd`/`$adgod_rm`、回收站 purge 批次 `$adgod_pw.d`/`.r`/`.m`。

## 第 220 轮（2026-12-19）— 主题 Cleaner：批量删除 worker 复用追加 FD 写 rm/meta 清单

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `rmListDeleteBody` 的批量路径对每个合格文件执行 `printf '%s\000' > "$adgod_pf"` 与 `printf '%s %s\n' > "$adgod_mf"` 两条追加重定向，64 项批次最多 128 次 open/close。该阶段 3 号 FD 用于读大小、4 号仅错误回退时使用，6/7 号空闲，可预开持久追加 FD。

### 改动

- `Cleaner.java` `rmListDeleteBody`：
  - 创建 `$adgod_pf`/`$adgod_mf` 成功后 `exec 6>> "$adgod_pf"; exec 7>> "$adgod_mf"`；循环内两条写入改 `>&6`/`>&7`；循环后 `exec 3<&- 6>&- 7>&-`（在 xargs rm 与回退读清单前关闭）。
- 测试 `tools/test_cleanup_perf.py` 新增 round220：静态断言 FD 6/7 打开/写入/关闭与旧 `>>` 写法移除；70 个文件清理回归全部删除且字节汇总口径一致（70|2485）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 128、core_logic 54、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 221 轮候选：`adgod_rmdir_list` 的 `$adgod_rd`/`$adgod_rm` 逐项追加（可复用 FD）、回收站 purge 批次 `$adgod_pw.d`/`.r`/`.m` 逐项写入、或 `adgod_mv_list` 的 `$adgod_fast` 追加。

## 第 221 轮（2026-12-19）— 主题 Cleaner：批量 rmdir worker 复用追加 FD 写清单

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_rmdir_list` 批量 worker 对每个合格目录执行 `printf '%s\0' > "$adgod_rd"` 与 `printf '%s\n' > "$adgod_rm"` 两条追加重定向，64 项目录批次最多 128 次 open/close。该阶段 3 号 FD 仅在后续读 `$adgod_rm` 时使用，6/7 号空闲，可预开持久追加 FD。

### 改动

- `Cleaner.java` `adgod_rmdir_list` 批量 worker：
  - 创建 `$adgod_rd`/`$adgod_rm` 成功后 `exec 6>> "$adgod_rd"; exec 7>> "$adgod_rm"`；循环内两条写入改 `>&6`/`>&7`；循环后 `exec 6>&- 7>&-`（在 xargs rmdir 与读 `$adgod_rm` 前关闭）。
- 测试 `tools/test_cleanup_perf.py` 新增 round221：静态断言 FD 6/7 打开/写入/关闭与旧 `>>` 写法移除；20 个空目录回归全部删除且 `STAT=20|0`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 129、core_logic 54、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 222 轮候选：回收站清空/purge 批次 `$adgod_pw.d`/`.r`/`.m` 逐项写入、`adgod_mv_list` 的 `$adgod_fast` 追加、或 `adgod_consume_index` 的 purge 临时清单。

## 第 222 轮（2026-12-19）— 主题 Cleaner：索引消费 purge 批次复用追加 FD 写清单

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_consume_index` 删除模式扫描索引时，每个待清空条目执行 3 条追加重定向写 `$adgod_pw.d`/`.r`/`.m`，大批量清空回收站产生 3N 次 open/close。该阶段 6/7/9 号 FD 空闲（3/4/5 只在扫描后的读取阶段使用），可复用为持久追加 FD。

### 改动

- `Cleaner.java` `adgod_consume_index`：
  - 创建 `.d`/`.r`/`.m` 成功后 `exec 6>> "$adgod_pw.d"; exec 7>> "$adgod_pw.r"; exec 9>> "$adgod_pw.m"`；扫描循环三处写入改 `>&6`/`>&7`/`>&9`；循环结束（读取阶段/du/rm 之前）`exec 6>&- 7>&- 9>&-`。
- 测试 `tools/test_core_logic.py` 新增 round222：静态断言 FD 6/7/9 打开/写入/关闭与旧 `>>` 写法移除；10 条回收站条目清空回归删除干净、索引清空且字节汇总一致。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 55、cleanup_perf 129、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 223 轮候选：`adgod_mv_list` 的 `$adgod_fast` 逐项追加、`adgod_rm_list` 估计分支或 `selection` 其他热路径、或 `MainActivity` 剩余格式化。

## 第 223 轮（2026-12-19）— 主题 Cleaner：批量移动 worker 复用追加 FD 写 fast 清单

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_mv_list` 的批量 worker 对每个非冲突源文件执行 `printf '%s\0' "$f" >> "$adgod_fast"`，64 项批次产生 64 次 open/close。该 FD 只需覆盖收集循环（之后批量 mv 通过 stdin 读取文件），6 号 FD 空闲。

### 改动

- `Cleaner.java` `adgod_mv_list` worker：收集循环前 `exec 6>> "$adgod_fast"`，写入改 `>&6`，循环结束后 `exec 6>&-`（在批量 mv 与回退逐文件之前关闭）。
- 测试 `tools/test_cleanup_perf.py` 新增 round223：静态断言 FD 6 打开/写入/关闭与旧 `>> "$adgod_fast"` 移除；20 个文件归批回归全部移动且单次批量 mv。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 130、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 224 轮候选：`adgod_rm_list` 估计分支逐项统计/其他 shell 热路径、删除勾选 `deleteSelectedScript` 的批量写入、或 `MainActivity` 剩余格式化。

## 第 224 轮（2026-12-19）— 主题 Cleaner：勾选删除批量 stat 清单合并为单次 printf

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `deleteSelectedScript` 批量大小路径在 Java 生成阶段为每个勾选路径各生成一条 `printf '%s\000' <path> >> "$adgod_sfile"` 语句，N 个勾选项在 shell 里产生 N 次重定向 open/close；printf 格式可复用参数，一条 `printf '%s\000' p1 p2 ... > "$adgod_sfile"` 即可写出全部 NUL 记录，只开一次文件。

### 改动

- `Cleaner.java` `deleteSelectedScript`：批量 stat/du 清单改为生成单条 `printf '%s\000' <q(path1)> <q(path2)> ... > "$adgod_sfile" 2>/dev/null || adgod_sn=0;`，去掉逐项 `>>` 语句；失败口径（整条失败置 `adgod_sn=0` 回退逐项）不变。
- 测试 `tools/test_cleanup_perf.py` 新增 round224：静态断言无 `>> "$adgod_sfile"` 且单条 printf 列出全部路径；3 个勾选文件（含空格中文名）回归全部删除且 `STAT=3|6`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 131、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 225 轮候选：勾选回收站批量 dest 预编码循环（`$adgod_din` 逐项 open/close + 两次 printf）复用追加 FD + 合并写入、或 `MainActivity` 剩余格式化。

## 第 225 轮（2026-12-19）— 主题 正确性：修复索引消费 purge 清单复用 FD 9 与 flock 索引锁冲突

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 自查 `adgod_lock_index` 发现索引互斥锁使用 `exec 9>>"$ADGOD_INDEX_DIR/lock"` + `flock -x 1 >&9`，`adgod_unlock_index() { exec 9>&-; }`。round222 在 `adgod_consume_index` 中把 purge 清单 `$adgod_pw.m` 也开在 FD 9 上，会替换锁 FD 导致扫描索引期间过早释放 flock，且 `adgod_unlock_index` 关闭的是清单 FD。属于正确性回退，优先修复。

### 改动

- `Cleaner.java` `adgod_consume_index`：purge 清单 `.m` 改用空闲的 FD 4（扫描阶段仅作输入后用，读取阶段才 `exec 4<`）；打开/写入/关闭三处同步更新为 `exec 4>>`/`>&4`/`exec 6>&- 7>&- 4>&-`；FD 9 专留给索引锁。
- 测试 `tools/test_core_logic.py` round222 测试更新为 FD 4 断言，并新增 `adgod_unlock_index() { exec 9>&-; }` 存在与 `exec 9>> "$adgod_pw` 不存在断言。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 55、cleanup_perf 131、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 226 轮候选：勾选回收站批量 dest 预编码循环（`$adgod_din` 逐项 open/close + 两次 printf）复用追加 FD（避开 9）与合并写入。

## 第 226 轮（2026-12-19）— 主题 Cleaner：勾选回收站批量 dest 预编码复用追加 FD 与单次写入

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `deleteSelectedScript` 回收站批量 dest 预编码循环对每个勾选项执行 `printf '%s' >> "$adgod_din"` 与有 padding 时第二条 `printf '%*s' >> "$adgod_din"`，N 项产生最多 2N 次 open/close。该阶段 6 号 FD 空闲（5 号用于后面的 dest.raw 读取、9 号是索引锁），可复用并合并为单次 printf。

### 改动

- `Cleaner.java` `deleteSelectedScript` 回收站预编码：`if : > "$adgod_din" ... then exec 6>> "$adgod_din";`，循环写入合并为 `printf '%s%*s' "$adgod_tbd" "$adgod_tbpad" '' >&6 2>/dev/null || { adgod_dprep=0; break; }`，循环后 `exec 6>&-`（base64 前关闭）。
- 测试 `tools/test_cleanup_perf.py` 新增 round226：静态断言 FD 6 打开/写入/关闭、旧 `>> "$adgod_din"` 与单独 padding printf 已移除；4 个勾选文件含中文空格名回收站回归全部入索引、`base64 -w 4` 仅 2 次（扫描批次 + dest 批次）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 132、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 227 轮候选：`adgod_rm_list` 估计分支（estimate 模式 worker 逐文件 stat/readlink）、`selectionWorker` 第二遍循环、或 `MainActivity` 剩余格式化。

## 第 227 轮（2026-12-19）— 主题 Cleaner：勾选删除记录改用逐项 shell 变量，去掉字符串累积与切片

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `deleteSelectedScript` 批量删除在 shell 里用 `adgod_rmrecs="$adgod_rmrecs$adgod_rmrec"` 把每条记录的标记与大小累积成一个长字符串，第二遍复核再用 `adgod_rmrecs=${adgod_rmrecs#*,}` 反复切片；勾选项多时为 O(n²) 字符串复制。Java 生成阶段已知每项序号，可直接为每项分配独立变量（`adgod_rmrec_0..N`），两遍循环按下标直接读写。

### 改动

- `Cleaner.java` `deleteSelectedScript`：第一遍按 `drawIdx` 生成 `adgod_rmrec_0='0:0';` 与合格时 `adgod_rmrec_N="1:$sz";`（去掉逗号分隔）；移除 `adgod_rmrecs` 初始化、追加与切片；第二遍复核按 `verifyIdx` 读取 `adgod_rmrec=$adgod_rmrec_N`。
- 测试：
  - `tools/test_cleanup_perf.py` round203 静态断言更新为新生成模式并断言源码不再含 `adgod_rmrecs`。
  - 新增 round227：断言导出脚本含 `adgod_rmrec_0='0:0';`、`adgod_rmrec_5='0:0';`、按项读取且不含 `adgod_rmrecs`；6 个勾选文件（含空格中文名）删除回归 `STAT=6|27` 且文件全部消失。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 133、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 228 轮候选：`adgod_pair_b64` 的 3 次 `>> "$adgod_pin"` 合并、`adgod_rm_list` estimate 分支、或 `MainActivity` 剩余格式化。

## 第 228 轮（2026-12-19）— 主题 Cleaner：pair_b64 合并 padding 与第二路径写入

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `trashShellFunctions` 的 `adgod_pair_b64` 快路径把两条路径拼进临时输入文件时，先写第一条路径，再单独一次 `printf` 追加 padding，再单独一次 `printf` 追加第二条路径；每条索引记录 3 次重定向 open/close。padding 与第二条路径可合并为一条 `printf`（按 `adgod_ppad` 选 `\000%s` / `\000\000%s` / `%s` 三分支），减少一次 open/close 并去掉一次 `adgod_pw` 中间检查。

### 改动

- `Cleaner.java` `adgod_pair_b64`：把 padding 写入与 `$adgod_pb` 写入合并为单个 `if/elif/else printf ... >> "$adgod_pin" 2>/dev/null || adgod_pw=0` 分支；失败口径与原来一致（任一步失败 `adgod_pw=0` 并回退 `adgod_b64_fill`）。
- 测试 `tools/test_cleanup_perf.py` 新增 round228：静态断言合并后的三分支 printf 且旧的两段写法已移除；使 `base64 -w 4` 失败以强制走逐文件 `adgod_pair_b64` 快路径，3 个不同长度文件名（覆盖路径长度 mod 3 = 0/1/2）回收站写入索引 + 恢复回归全部字节正确，`base64 -w 0` 调用 >= 3 次。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 134、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 229 轮候选：`adgod_rm_list` estimate worker 其它热点、`adgod_parse_index_line`/`adgod_decode_path` 临时文件复用、或 `MainActivity` 剩余格式化。

## 第 229 轮（2026-12-19）— 主题 Cleaner：疑似残留扫描与勾选复用追加 FD 写目录清单

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `corpseScan` 与 `scanListScript` 的 corpse 分支逐个遍历 `Android/data`、`Android/obb`、`/data/data` 一级目录，每命中一个疑似残留目录就 `printf ... >> "$T/found"` / `>> "$T/dirs"` 追加一次，目录多时产生 N 次 open/close；该阶段 6 号 FD 空闲（4/5 号只用于后面的 mt/szs 读取）。

### 改动

- `Cleaner.java`：
  - `corpseScan`：`$T/found` 创建后 `exec 6>> "$T/found"`，循环写入改 `>&6`，双层循环结束 `exec 6>&-`（后续读取前关闭）。
  - `scanListScript` corpse 分支：`$T/dirs` 创建后 `exec 6>> "$T/dirs"`，写入改 `>&6`，循环结束 `exec 6>&-` 再交给 xargs worker。
- 测试 `tools/test_cleanup_perf.py` 新增 round229：静态断言两处 FD 6 打开/写入/关闭与旧 `>> ... || exit 1` 写法移除；`_corpse_fixture` 报告仍识别 3 处残留，scanlist corpse 成功标记且 3 个候选路径不变。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 135、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 230 轮候选：白名单路径小写化缓存（当前每个含大写路径每文件 fork 一次 `tr`）、`adgod_rig_list` 等其它热点、或 `MainActivity` 剩余格式化。

## 第 230 轮（2026-12-19）— 主题 Cleaner：白名单小写化按目录缓存，路径逐段处理

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `WHITE_SKIP_CASE` 对每个候选文件在启用白名单时先对整个路径检测大写并 `printf | tr` 小写化；Android 常见路径 `/storage/emulated/0/Download/...` 自带大写目录段，导致每个文件都 fork 一次 `tr`（即使目录、文件名全小写）。目录段可像 realpath 一样按目录缓存小写结果，文件名段通常小写无需 `tr`。

### 改动

- `Cleaner.java` `WHITE_SKIP_CASE`：
  - 先按 `case "$f" in */*)` 拆目录/文件名；目录小写首次出现时计算并缓存 `ADGOD_WDIRL`/`ADGOD_WDIRL_LC`，后续同目录文件直接复用。
  - 仅当文件名段含大写才对该段调用 `tr`；无斜杠的相对路径保留原整路径小写回退。后续 realpath 缓存逻辑不变。
- 测试 `tools/test_cleanup_perf.py` 新增 round230：静态断言目录小写缓存变量与 `adgod_fp="$adgod_fpd/$adgod_fbn"` 生成；60 个文件放在含大写 `Bulk` 目录且白名单包含需大写归一化的条目，删除回归只删 60 个、受保护 `keep.tmp` 保留，`tr` 调用 <= 8 次（旧写法约 60 次）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 136、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 231 轮候选：`adgod_fc` realpath 路径的小写化同样复用目录缓存、`adgod_parse_index_line` 解码临时文件复用、或 `MainActivity` 剩余格式化。

## 第 231 轮（2026-12-19）— 主题 Cleaner：白名单 realpath 路径小写化复用目录缓存

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- round230 后词法路径已按目录缓存小写；但白名单比较还要用解析链接后的 `adgod_fc`，现有实现当 `adgod_fc != f`（存在符号链接父目录或大小写差异）时对整个 `adgod_fc` 再 fork 一次 `tr`。realpath 目录同样按目录缓存（`ADGOD_WDIR_REAL`），其小写结果可一并缓存，符号链接目录下每个文件无需再整路径 `tr`。

### 改动

- `Cleaner.java` `WHITE_SKIP_CASE`：
  - realpath 目录缓存新增 `ADGOD_WDIR_REAL_LC`（目录小写值）；若 realpath 目录与原目录字面相同则直接复用已算出的 `adgod_fpd`，不重复 `tr`。
  - 当 `adgod_fc` 由缓存 real 目录 + 文件名拼出时，同时生成 `adgod_fcl="$adgod_fc_dl/$adgod_fbn"`；最终判断改为 `fc==f` 用 `adgod_fp`，否则若 `adgod_fcl` 非空直接用小写缓存值，最后才回退整路径 `tr`。
- 测试 `tools/test_cleanup_perf.py` 新增 round231：从导出脚本提取真实 `WHITE_SKIP_CASE` 片段，在符号链接父目录 + 大写真实目录（`linkdir -> RealDir`）下验证 3 个文件全部被小写白名单保护且整段仅 1 次 `tr`（旧写法 3 次）；静态断言 `ADGOD_WDIR_REAL_LC`/`adgod_fcl` 分支存在。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 137、core_logic 55、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 232 轮候选：`adgod_parse_index_line`/`adgod_decode_path` 临时解码文件复用减少 open/close、`adgod_index_key`/`adgod_pair_b64` 其它热点、或 `MainActivity` 剩余格式化。

## 第 232 轮（2026-12-19）— 主题 Cleaner：纯 shell Base64 解码一次写入尾部标记，去掉二次追加

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_b64_dec` 解码后各调用方均需 `printf '.' >> 输出文件` 再整文件读回以保留末尾换行（`adgod_read_var` 语义）；这次单独追加重定向对每条索引记录会多 2 次 open/close（`adgod_parse_index_line` 解码 dest/orig 两次）。把标记 `.` 合并进解码自身的同一次 `printf '%b.'` 写入即可零额外 open/close。

### 改动

- `Cleaner.java` `adgod_b64_dec`：新增可选第三参数，等于 `1` 时用单条 `printf '%b.' "$adgod_out" > "$adgod_bo"` 写出解码结果加尾部标记；否则保持 `printf '%b'`。
- 三处调用（`adgod_decode_path`、`storage` 排名解码、`selectionProtocolFunctions` 的 `adgod_decode_item`）改为传 `1` 并删除各自单独的 `printf '.' >> ...` 语句。
- 测试 `tools/test_core_logic.py`：
  - 既有 base64 工作文件测试断言更新为新调用形式并断言旧追加语句不存在。
  - 新增 round232：静态断言解码函数三分支与三处调用传 `1`、源码不含旧 `printf '.' >>` 写法；带尾随换行/TAB/中文的恢复路径回归字节正确、`STAT=1|0`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（core_logic 56、cleanup_perf 137、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 233 轮候选：回收站索引解析重复解码的缓存、`adgod_b64_fill` 写文件复用、或 `MainActivity` 剩余格式化。

## 第 233 轮（2026-12-19）— 主题 Cleaner：勾选删除 NUL 清单复用追加 FD

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `deleteSelectedScript` 批量删除路径每个合格勾选项执行 `printf '%s\000' "$f" >> "$adgod_rmfile"`，N 项产生 N 次 open/close；该阶段 6 号 FD 空闲（7 号用于读批量 stat 输出、5 号仅回收站 dest 路径用且与 batchSize 互斥），可预开后整批关闭再交给 xargs rm。

### 改动

- `Cleaner.java` `deleteSelectedScript`：创建 `$adgod_rmfile` 成功后 `exec 6>> "$adgod_rmfile"` 并置 `adgod_rmb=1`；逐项写入改 `>&6`；批量删除前 `if [ "$adgod_rmb" = 1 ]; then exec 6>&-; fi;` 关闭。
- 测试 `tools/test_cleanup_perf.py` 新增 round233：静态断言 FD 6 打开/写入/关闭与旧追加写法移除；6 个勾选文件（含空格中文名）删除回归 `STAT=6|27` 且全部消失。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 138、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 234 轮候选：回收站索引逐条追加（`adgod_index_append_locked` / `adgod_trash_move_locked_b64`）在外层批量循环复用 FD、`adgod_index_drop_record_locked` 回退重写 FD 复用、或 `MainActivity` 剩余格式化。

## 第 234 轮（2026-12-19）— 主题 Cleaner：重复文件哈希分片复用追加 FD 写结果

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `hashShards` 的 4 个分片 worker 对每个同大小候选执行 `printf ... >> "$T/hashed.$k"`，候选多时每文件一次 open/close；分片数量固定为 4，每个 worker 可在 while 读取候选表前打开自己的持久追加 FD（6 号在分片循环内未被 sha256sum/解码路径占用）。

### 改动

- `Cleaner.java` `hashShards`：分片子壳启动后 `exec 6>> "$T/hashed.$k" || exit 1;`，while 结束 `exec 6>&-`；报告版与勾选版 dupscan worker 写入都改为 `>&6 || exit 1;`。
- 测试 `tools/test_cleanup_perf.py` 新增 round234：静态断言报告/勾选两张脚本都含分片 FD 打开/关闭与 `>&6` 写入，且 `>> "$T/hashed.$k"` 仅剩 exec 一处；4 组重复文件 selection 回归候选数量/集合正确。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 139、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 235 轮候选：`adgod_index_append_locked` / `adgod_trash_move_locked_b64` 索引追加 FD 复用（需处理回退重写索引时 FD 失效）、`storage` 排名循环 `$T/sizes` 写入复用 FD、或白名单准备文件写入复用 FD。

## 第 235 轮（2026-12-19）— 主题 Cleaner：存储分析循环复用追加 FD 写 sizes 与 fail

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `storage` 分析脚本对每个一级项目写 `$T/sizes`（成功）或 `$T/fail`（未完成原因三连写：原因、转义路径、换行），每项多次 open/close；该脚本主循环未占用 6/7 号 FD，可在 `: > sizes && : > fail` 后预开持久追加 FD，循环结束统一关闭再进入排序/读取阶段。

### 改动

- `Cleaner.java` storage 脚本：`exec 6>> "$T/sizes"; exec 7>> "$T/fail"`；成功写入改 `>&6`；未完成原因三处写入改 `>&7`（含 `adgod_storage_show "$T/failpath" >&7`）；主循环结束 `exec 6>&- 7>&-`。
- 测试：
  - `tools/test_cleanup_perf.py` 既有 storage 静态断言更新为 `>&7`。
  - 新增 round235：静态断言 FD 6/7 打开/关闭与写入、且 `>> "$T/sizes"`/`>> "$T/fail"` 各只剩 exec 一处；用 du wrapper 让 `Locked` 目录测量失败，回归部分结果、未完成路径及原因输出与 `STAT=0|0`。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 140、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 236 轮候选：白名单准备阶段 `$T/white`/`$T/white.lc` 逐项追加复用 FD、回收站索引逐条追加（需处理回退重写）、或 `MainActivity` 剩余格式化。

## 第 236 轮（2026-12-19）— 主题 Cleaner：白名单准备文件改用单次 printf 与追加 FD

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 规则清理脚本准备白名单时，Java 生成阶段为每条白名单各生成一条 `printf '%s\n' <path> >> "$T/white"` 语句；随后 shell 循环再对每条/每个 realpath 变体用 `>> "$T/white.lc"` 追加小写化结果。白名单条目多时产生大量 open/close。两个阶段都可用单次 printf / 持久追加 FD（6 号此阶段空闲）收敛。

### 改动

- `Cleaner.java` 规则脚本白名单准备：
  - Java 收集所有合格白名单条目后生成单条 `printf '%s\n' <q(w1)> <q(w2)> ... > "$T/white"`（无合格条目时保持 `: > "$T/white"`，避免 printf 空参数产生空行）。
  - 小写化循环预开 `exec 6>> "$T/white.lc"`，两处写入改 `>&6`，循环结束 `exec 6>&-`；去掉每条 `>> "$T/white.lc"`。
- 测试 `tools/test_cleanup_perf.py` 新增 round236：静态断言单条 printf 预热 `$T/white`、FD 6 打开/写入/关闭且 `>> "$T/white.lc"` 仅剩 exec 一处；含大写白名单条目的保护行为回归（keep 保留、gone 删除、`STAT=1|1`）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 141、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 237 轮候选：回收站索引逐条追加（`adgod_index_append_locked` / `adgod_trash_move_locked_b64`，需处理回退重写索引失效）、`adgod_index_drop_record_locked` 重写 FD、或 `MainActivity` 剩余格式化。

## 第 237 轮（2026-12-19）— 主题 Cleaner：回收站索引追加复用 FD 3，回退重写索引后重新打开

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 回收站批量移动/勾选移动对每个文件通过 `adgod_index_append_locked` / `adgod_trash_move_locked_b64` 执行 `printf ... >> "$ADGOD_INDEX_FILE"`，每项一次 open/close；索引锁独占期间（fd9 为锁）可在调用方打开持久追加 FD（3 号在批量 worker 与勾选删除的该阶段空闲）复用。风险点是 mv 失败回退 `adgod_index_drop_record_locked` 会重写并 `mv` 替换索引文件，旧追加 FD 会指向被替换的旧 inode，需在回退前后关闭并按新路径重新打开。

### 改动

- `Cleaner.java`：
  - 新增 `adgod_index_append_open` / `adgod_index_append_close`（`exec 3>> "$ADGOD_INDEX_FILE"`，状态变量 `ADGOD_IDX_WFD`）；`adgod_index_append_locked` 与 `adgod_trash_move_locked_b64` 在 FD 已打开时写 `>&3`，否则保持旧 `>>` 回退。
  - 新增 `adgod_index_drop_and_reopen_locked`：回退前关闭 FD、重写索引、再对当前 `$ADGOD_INDEX_FILE` 重新打开；两个 move_locked 函数的回退分支改用它。
  - `trashMoveBatchBody` 与 `deleteSelectedScript` 回收站路径在 `adgod_lock_index` 后打开持久 FD，结束解锁前关闭（打开失败则解锁并退出）。
- 测试 `tools/test_cleanup_perf.py` 新增 round237：静态断言 open/close/回退重开辅助函数与调用点；3 文件批量回收站移动回归中让 `bad.tmp` 的 mv 失败触发索引回退重写，验证 `bad.tmp` 保留、`a.tmp`/`c.tmp` 正常入索引且索引最终恰好 2 条（关闭重开后写入仍落到新索引）。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 142、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 238 轮候选：`adgod_index_drop_record_locked` 重写临时索引逐行追加复用 FD、`adgod_parse_index_line` 其它热点、或 `MainActivity` 剩余格式化。

## 第 238 轮（2026-12-19）— 主题 Cleaner：索引回退重写临时文件复用追加 FD

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_index_drop_record_locked` 在 mv 失败回退时逐行保留原索引，使用 `printf '%s\n' "$adgod_raw" >> "$adgod_drop_tmp"` 每条保留记录一次 open/close；该函数在回退时被调用，4 号 FD 在所有调用上下文（批量 worker 读 5/6、勾选删除读 5、独立 move）均空闲，可预开持久追加 FD 并在 `mv -f` 前关闭。

### 改动

- `Cleaner.java` `adgod_index_drop_record_locked`：mktemp 后 `exec 4>> "$adgod_drop_tmp"`，保留行写入改 `>&4`（写失败先 `exec 4>&-` 再删除临时文件返回 1），循环结束 `exec 4>&-` 后再 `mv -f` 提交。
- 测试 `tools/test_cleanup_perf.py` 新增 round238：静态断言 FD 4 打开/写入/关闭与旧追加写法；预置 3 条索引记录并让 `bad.tmp` 移动失败触发回退重写，验证索引最终按原样保留 3 条、坏记录被剔除且 `bad.tmp` 未移动。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 143、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 239 轮候选：`adgod_parse_index_line` 解码/校验热点、`selectionWorker` 第二遍解码循环、或 `MainActivity` 剩余格式化。

## 第 239 轮（2026-12-19）— 主题 Cleaner：勾选 worker 裸路径清单复用追加 FD

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `selectionWorker` 在不支持 `find -printf` 的设备上把本批裸路径记录写入 `$adgod_rec_bare`（round212 已改为懒创建），但每条记录仍 `printf '%s\0' >> "$adgod_rec_bare"`，64 项批次最多 64 次 open/close。该阶段 6 号用于预编码输入、3/4 号用于后续读取，7 号空闲；可在首次创建清单文件时打开持久 FD 7，首遍循环结束后关闭再交给 xargs stat。

### 改动

- `Cleaner.java` `selectionWorker`：初始化 `adgod_rec_fd=0`；首条裸记录创建 `$adgod_rec_bare` 成功后 `exec 7>> "$adgod_rec_bare"` 置 `adgod_rec_fd=1`，写入改 `>&7`；首遍循环结束后 `if [ "$adgod_rec_fd" = 1 ]; then exec 7>&-; adgod_rec_fd=0; fi;` 关闭（在批量 stat 前）。
- 测试：
  - `tools/test_cleanup_perf.py` round212 静态断言更新为新的懒创建+FD 打开写法。
  - 新增 round239：静态断言 `adgod_rec_fd`/FD7 打开/写入/关闭；find 包装器拒绝 `-printf` 强制裸路径回退 + 70 个文件分两批回归，候选集合完整且 `stat` 调用恰好 2 次。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 144、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 240 轮候选：`adgod_b64_fill` 输出文件单行快速读取、`selectionWorker` 预编码组读取循环、或 `MainActivity` 剩余格式化。

## 第 240 轮（2026-12-19）— 主题 Cleaner：base64 无换行输出改单次 read 读取

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `adgod_b64_fill`、回收站器批量索引解码预读 `adgod_ps`、`adgod_b64_enc_fill` 在 `ADGOD_B64W=1`（GNU `base64 -w 0`）时输出文件只有一行，但仍走 `while IFS= read -r ... || [ -n ... ]` 逐行循环拼接，每次循环多一次测试与参数展开；单行时可直接 `IFS= read -r` 一次读取，失败时用 `[ -n "$var" ]` 兜底（文件末尾无换行时 read 返回非零但已赋值），空文件再置空。`ADGOD_B64W=0` 的换行输出仍保留原循环去 `\r`。

### 改动

- `Cleaner.java`：
  - `adgod_b64_fill`：`ADGOD_B64W=1` 分支改为 `adgod_encoded=''; IFS= read -r adgod_encoded < "$adgod_bout" || [ -n "$adgod_encoded" ] || adgod_encoded='';`，换行分支保留原 while。
  - 回收站索引批量解码预读 `adgod_ps`：同样按 `ADGOD_B64W` 分支，`=1` 单次 read，否则原 while。
  - `adgod_b64_enc_fill`（selection）：同 `adgod_b64_fill` 处理，`adgod_encoded` 单次 read。
- 测试 `tools/test_cleanup_perf.py` 新增 round240：静态断言三处单次 read 写法存在，并用 scanlist 脚本对 3 个 apk 回归编码输出与 `ADGOD_SCAN_DONE` 及路径集合。

### 验证

- 串行全部 12 个 `tools/test_*.py` 通过（cleanup_perf 145、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7 等），`test_glass_render.py` ALL PASS，`test_module_installer.py` 通过，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 241 轮候选：`adgod_storage_enc` 单行读取失败兜底、`adgod_decode_item`/`adgod_read_var` 热点、或 `MainActivity` 剩余格式化。

## 第 241 轮（2026-12-19）— 主题 Cleaner：大列表行数统计改用单次 wc -l

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 清理引擎中多处要统计生成列表的行数（回收站索引 `$adgod_tl.m`/`.s`、清空清单 `$adgod_pw.m`/`.s`、整数批移动 `$adgod_tb.raw`、残留扫描 `$T/found`/`$T/mt`/`$T/szs`、勾选删除 `$adgod_sout`/`$adgod_draw`），旧实现用 `while IFS= read -r x || [ -n "$x" ]; do n=$((n+1)); done < file` 在 shell 里逐行累加；条目上百/上千（尤其 `$adgod_draw` 是 base64 -w 4 的每 4 字一行，数千行）时耗时明显，且这些生成文件均由 printf/stat/du/base64 换行结尾输出，等价于 `wc -l`。小批（≤64 项）的行数循环保留原样，避免多一次子进程反而更慢。

### 改动

- `Cleaner.java`：
  - 新增 Java helper `lineCountSh()`：`adgod_line_count()` 用单次 `wc -l < "$1"` 取行数、纯 shell 去空白/数字校验后写入 `ADGOD_LINE_COUNT`。
  - 将 helper 接入 `trashShellFunctions()`（覆盖回收站索引/清空/批量移动/列表脚本）、`prelude()` 非回收站分支（覆盖普通勾选删除）与 `corpseScan()`。
  - 替换 13 处逐行计数循环：`trashMoveBatchBody` 的 `.tb.raw`；`adgod_consume_index` 清空的 `pw.m`/`pw.s`（含回退后重数）；`corpseScan` 的 `found`/`mt`/`szs`（含回退后重数）；`deleteSelectedScript` 的 `sout`（stat 行）与 `draw`（dest base64 行）；`trashListScript` 的 `tl.m`/`tl.s`。
- 测试：
  - `tools/test_common.py` `trash_shell_helper()` 提取并编译新增 `lineCountSh()`（否则辅助 Java harness 编译失败）。
  - `tools/test_cleanup_perf.py` 新增 round241：静态断言 helper 与各调用点、旧计数循环移除；运行回收站列表 70 项（wc -l 仅 2 次、输出与体积一致）、非回收站勾选删除 5 项（`STAT=5|15`、文件删除）、回收站勾选删除 4 项（索引 4 条）、残留报告 3 处（wc -l 3 次、大小未知 0 处）。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 146、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 242 轮候选：`adgod_pair_b64` 输入写入合并为单次 printf（每次回收站记录少一次 open/close）、`adgod_read_var` 单行文件快速路径、或 `MainActivity` 剩余格式化。

## 第 242 轮（2026-12-19）— 主题 Cleaner：勾选命中查找改为单次 awk 预生成标记

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- `deleteSelectedScript` 逐项判断勾选路径是否在当前候选 `allowed` 中：小批量（≤256）把 allowed 拼成 `|...|` 长串做 case 匹配，大批量逐项 `grep -Fxq`（每项一次进程，300 项约 0.6s）；长串 case 在大批量时又是 O(n²) 扫描。两种方式都不理想。候选与勾选都是 Base64（无换行/TAB），可在生成阶段一次写入选编码清单，再用一次 awk（关联数组）输出逐项 0/1 命中标记，shell 内只按序 `read` 标记。
- 实测基准：2000 个 apk 的 apkclean 扫描约 0.5s；删除勾选 300 项约 1.1s，其中成员查找的逐项 grep 占主要部分。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 去掉 `setLookup` 分支、`adgod_allowed` 长串构建及逐项 `grep -Fxq`；entries 构建后若有勾选项，用一条 `printf '%s\n'` 写入 `$ADGOD_SELECTION_DIR/chosen`，再跑一次 `awk 'FILENAME==ARGV[1]{a[$0]=1;next}{print (($0 in a)?1:0)}' allowed chosen > hits`，`exec 4< hits`（空 allowed 时 FILENAME 判定仍正确，不用 NR==FNR）。
  - 逐项循环改为 `adgod_hit=0; IFS= read -r adgod_hit <&4 || adgod_hit=0;`，循环结束 `exec 4<&-`；无勾选项时不生成也不打开 4 号 FD。
- 测试：
  - `tools/test_core_logic.py` 旧断言更新为单次 awk + 4 号 FD 读取，并保留大批量无 `adgod_allowed`/无 `grep -Fxq` 断言。
  - `tools/test_cleanup_perf.py` 新增 round242：150 个候选中 145 真文件 + 5 缺失（并含非 apk 小批量场景），断言 `STAT`/删除数正确、`grep` 仅 1 次（ADGOD_SCAN_DONE 校验）、`awk` 仅 2 次（allowed 提取 + 命中标记），非候选文件保留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 147、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 243 轮候选：`adgod_b64_dec` / `adgod_parse_index_line` 热路径、`adgod_pair_b64` 单次 printf 写输入、或 `MainActivity` 剩余格式化。

## 第 243 轮（2026-12-19）— 主题 Cleaner：勾选删除脚本函数化与批量校验（脚本体积 5.2 倍缩减）

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 实测 1000 项勾选删除：生成的 shell 脚本达 1.89MB（每项约 1.77KB，两段逐项展开代码：首轮删除 0.9KB + 复核 0.63KB + 参数），脚本仅 6 行但单行巨大；扫描 2000 个 apk 约 0.5s，而 1000 项删除约 1.59s，其中大量耗时来自脚本传输/解析与逐项重复语句。
- 方案：逐项逻辑只生成一份 shell 函数体 `adgod_del_item()`，勾选项退化为数据赋值 + 函数调用（约 190B/项）；复核阶段把"是否已删/补删"交给一次 xargs 批量 worker 对 rmlist 逐路径输出 0/1，再与元数据文件按序配对，行数不对齐时才逐条纯 shell 解码复核（保留罕见失败的精确口径）。

### 改动

- `Cleaner.java` `deleteSelectedScript`：
  - 新增 `adgod_sname()`、`adgod_del_item()`（一次性生成，按 trash/batchSize/link 模式注入原逻辑体），逐项仅 `f=...; e=...; adgod_eroot=...; adgod_ereal=$adgod_root_real_N; adgod_del_item;`。
  - 普通/目录批量大小模式下新增元数据文件 `$ADGOD_SELECTION_DIR/meta`（3 号 FD 追加，行格式 `编码路径<TAB>大小<TAB>显示名`）；首轮把合格路径写入 NUL 清单同时写元数据。
  - 复核阶段：批量 `xargs -0 -n 64 sh -c` 检查/补删 rmlist 路径输出逐行 1/0 到 `rmres`；`adgod_line_count` 比对行数一致时双 FD 按序消费 meta+rmres 输出 `已删除/删除失败` 与 STAT；行数不一致（如校验批次不可用）回退纯 shell 解码 meta 编码路径逐条复核，`base64DecodeFunction`/`adgod_read_var` 仅在该分支用到（非回收站 prelude 补充定义）。
  - 修正一处语法：`then :; else` 补分号。
- 测试：
  - `tools/test_cleanup_perf.py` 更新 round203/227/233 旧断言为函数化+元数据+批量校验标记；新增 round243：200 项脚本长度 <170KB 且无 `adgod_rmrec`、批量 rm 失败时 worker 逐条补删并正确 STAT、校验 xargs 不可用时走解码复核分支仍正确。
  - `tools/test_core_logic.py` `"$adgod_root_real_0"` 断言改为 `adgod_ereal=$adgod_root_real_0`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 148、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 基准：1000 项删除脚本 1,890,060 → 364,689 字节；本地 dash 删除 1000 项 1.59s → 0.70~1.32s（含 2000 候选扫描）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 244 轮候选：回收站清空/恢复逐项展开检查、`adgod_parse_index_line` 热点、`MainActivity` 剩余格式化、清理扫描 worker 剩余每项子进程。

## 第 244 轮（2026-12-19）— 主题 Cleaner：列表处理 xargs 批量 64 → 256

### 调研

- 子代理沿用 round215 四路探测结论（配额用尽/连接超时），主代理完成。
- 用 strace 分析 trash1 预估/实际各 2000 文件的执行：336 次 execve、238 次 wait4 占 0.48s/0.55s，250/2000 批量共 32 个 worker 批次，每批都要重新 fork sh + stat + rm（并重复 PATH 查找 sh），而每文件 shell 内建语句成本不变。把 xargs 批量从 64 提到 256 可把批次及相关 fork 减少 4 倍，且各 batch body 都按"行数 = 参数个数"对齐、超 ARG_MAX 时 xargs 自动拆分，口径不变。
- 本地基准（2000 文件，3 次中位）：trash1 预估 0.85s→0.29~0.40s，实际 1.21s→0.72~0.81s。

### 改动

- `Cleaner.java`：全部 `xargs ... -n 64 ...` 批量（rm_list 预估/删除、rmdir_list、mv_list、trash 批量移动/清空/列表、残留扫描 stat/du、cachetop/corpse 批量、selectionWorker 预编码与 stat、勾选删除 stat/rm/复核 worker）统一改为 `-n 256`；同步两处注释（每批 256）。
- 测试：
  - `tools/test_cleanup_perf.py` 静态/动态 `-n 64` 断言更新为 `-n 256`；70/130 文件相关批次计数期望 2/3 批改为 1 批（份量/统计/文件结果断言不变）；重命名 round168/169 测试名去掉 64。
  - 新增 round244：静态检查 corpse/scan 使用 `-n 256` 且无 `-n 64`；300 文件 estimate 2 批 stat、实际删除 2 批 rm、`STAT=301|字节` 与空目录清理一致；300 个 apk 勾选扫描预编码 2 批 `base64 -w 4`、候选 300 个完整。
  - `tools/test_core_logic.py` trash 清空 du 批量断言更新为 `-n 256`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 149、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 245 轮候选：trashListScript 索引快速解析热点、`adgod_b64_dec`/`adgod_consume_index` 逐条开销、或 `MainActivity` 剩余格式化。

## 第 245 轮（2026-12-19）— 主题 Cleaner：回收站列表大索引批量解码与校验

### 调研

- 本轮未引入外部代码，主代理在本地用真实 `Cleaner.java` 生成脚本做基准与拆分测量。
- 1000 条 V2 回收站索引：旧 `trashListScript` 逐条 `adgod_parse_index_line` 在纯 shell 里分别解码 dest 与 orig 两个 Base64 字段（`adgod_b64_dec` 每字段约 0.44ms，`adgod_read_var` 约 0.16ms），1000 条列表约 0.95s，列表本身几乎全部耗在逐字段 shell 循环解码。
- 纯 shell 解码器微基准：把 64 字符表查找改成 64 分支 `case`、把字符提取改成定长后缀、把输出改命令替换都无稳定收益（系统负载噪声下甚至更慢）；本轮不折腾解码算法。
- 批量解码思路：把每条 V2 路径的规范 Base64 尾部 `=` 临时替换为 `A`（规范校验已保证补位低位为 0），每个字段后追加 `AAAA`（解码为 3 个 NUL 分隔字节），拼成一条无 padding 的连续 Base64 流；一次 `base64 -d` 得到全部路径，`tr -s` 压缩连续 NUL 后用 `xargs -0` 按 256 个参数交给当前 shell 的 worker 分批校验 `adgod_pair_safe` 与存在性。

### 改动

- `Cleaner.java`：
  - 新增 `trashListWorkerSh()`：worker 自带 `adgod_path_present`/`adgod_root_for_path`/`adgod_pair_safe` 定义与沙箱可映射的 SD/回收站常量；每批记录参数个数到 `.tl.cnt`，按 decode 顺序成对校验路径安全性并检查回收对象存在，输出逐条 0/1 状态到 `.tl.st`、仍存在的对象路径 NUL 清单到 `.tl.d`。
  - `trashListScript` 大索引（>=64 条且全部为合法 V2、规范 Base64）快路径：第一遍 shell 循环校验 V2 字段结构、规范 Base64 并向 `.tl.b64` 写入替换 padding 后的连续流；一次 `base64 -d` + `tr -s` + `xargs` worker 批量校验；校验参数总数严格等于 `2*n`（内部 NUL 等异常会触发回退）；第二遍按原索引行与状态行锁步重建 `.tl.m`，继续复用原有批量 `du -sb` 与输出循环。
  - 非 V2/旧式记录、非规范 Base64、读不到当前 shell 可执行路径、解码或校验异常，以及小索引（<64 条）全部回退原逐条循环，旧行为与静态协议保持不变。
  - `adgod_cleanup_work` 增加 `.work.$$.tl.b64/.bin/.st/.cnt` 临时文件清理。
- 测试 `tools/test_cleanup_perf.py` 新增 round245：静态断言快路径/worker/清理接线；300 条索引（5 条对象缺失、路径含中文空格 TAB 换行）验证 1 次 `base64 -d`、2 批 `du`、输出顺序与大小完全一致且无 `.work.*` 残留；含非 V2 行的 65 条混合索引验证整索引回退旧循环、跳过非法行且不调用 `base64 -d`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 150、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（1000 条 V2 索引，同机多次取最小）：列表脚本 0.95s -> 0.50~0.57s（约 1.7~1.9 倍）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 246 轮候选：把批量解码/校验快路径扩展到 `adgod_consume_index`（恢复/清空/勾选删除）逐条 Base64 解码热点、或 `adgod_parse_index_line` 迁移/回退路径、或 `MainActivity` 剩余格式化。

## 第 246 轮（2026-12-19）— 主题 Cleaner：纯 shell Base64 解码字节内联与读回快路径

### 调研

- 本轮未引入外部代码，主代理本地用真实 `trashShellFunctions` 提取物做微基准（用子进程 CPU 时间计数，避免同机负载导致墙钟抖动）。
- 基准：500 条 V2 回收站记录恢复/清空、小索引列表、勾选删除、索引迁移与回退都必须走纯 shell `adgod_b64_dec`；旧解码每组 4 字先算 `adgod_d1/d2/d3`（3 个变量赋值 + 较多乘除取模），1000 次 56 字节路径解码 CPU 约 0.24~0.30s。
- `adgod_read_var` 对每行都检查 `adgod_rs` 分支并维护循环；改为先单次 read 快路径再仅在多行时进入后续循环，多行路径（含换行文件名）保持拼回原语义。

### 改动

- `Cleaner.java`：
  - `base64DecodeFunction()`：去掉 `adgod_d1/2/3` 中间变量与重复乘减，直接在 `adgod_e` 中内联 `$((adgod_b/64))$(((adgod_b/8)%8))$((adgod_b%8))` 构造八进制转义；补位组合改用 `adgod_v2%16` / `adgod_v3%4`；保留 `adgod_e` 缓冲与单次 `printf %b` 写入不变。
  - `adgod_read_var`（`trashShellFunctions`、`selectionProtocolFunctions`、`deleteSelectedScript` 批大小模式）改为快路径：先读首行，仅当还有后续行时才进入多行循环；保留原有拼接口径与空文件行为。
- 测试 `tools/test_cleanup_perf.py` 新增 round246：静态断言内联字节算术与旧中间变量移除、read_var 快路径；含空格/换行/制表/中文/尾点文件名的恢复回归验证精确恢复且索引清空。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 151、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 微基准（1000 次 56 字节路径纯 shell 解码，3 轮 CPU 时间）：0.242~0.300s -> 0.198~0.205s（约 20%~25%）。`adgod_read_var` 1000 次 CPU 约 0.062~0.070s -> 0.055~0.059s。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 247 轮候选：把批量解码/校验快路径扩展到 `adgod_consume_index`（恢复/清空/勾选选择）逐条 Base64 解码热点、或 `adgod_parse_index_line` 迁移/回退路径、或 `adgod_consume_index` 恢复多父目录 realpath 缓存失效热点。

## 第 247 轮（2026-12-19）— 主题 Cleaner：恢复路径 realpath 4 槽缓存消除多目录抖动

### 调研

- 本轮未引入外部代码，主代理本地基准真实 `trashrestore` 脚本：回收站恢复一批分布在 4 个不同父目录的 500 个对象。
- 旧 `adgod_parent_safe` 只有单槽 `ADGOD_REAL_PARENT_KEY`/`ADGOD_REAL_ROOT_KEY`；索引交错来自 4 个目录时每个文件都缓存未命中，执行一次 `readlink -f "$adgod_parent"`（命令替换子壳 + readlink 进程）。实测 500 项恢复触发 501 次 readlink，墙钟约 2.4s。
- 目录顺序访问场景下 4 槽 FIFO 缓存即可覆盖常见 2~4 个来源目录/根；超过 4 个仍按原逻辑取真实路径并滚动替换最旧槽。

### 改动

- `Cleaner.java` `adgod_parent_safe`：
  - 用 4 槽 `ADGOD_RR_K1..K4`/`V1..V4` 缓存根目录 realpath，4 槽 `ADGOD_RP_K1..K4`/`V1..V4` 缓存父目录 realpath；命中时直接取值，未命中才 `readlink -f` 并滚动插入新槽。
  - 保留原有 `adgod_root_for_path`、祖先目录上爬、真实父路径必须位于真实根内等校验语义，仅替换缓存结构。
- 测试 `tools/test_cleanup_perf.py` 新增 round247：静态断言 4 槽变量与旧单槽键移除；40 项跨 2 个根/4 个父目录恢复，断言 readlink 调用 ≤6（旧实现约 40+）、全部精确恢复且索引清空。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 152、core_logic 56、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（500 项、4 目录交错恢复）：readlink 调用 501 -> 5，墙钟约 2.39s -> 1.02s。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 248 轮候选：`adgod_consume_index` 恢复/清空批处理仍逐条解码，可评估与列表相同的流式批量解码快路径、或继续审查索引迁移/回退与 `MainActivity` 剩余格式化热路径。

## 第 248 轮（2026-12-19）— 主题 Cleaner：勾选回收站索引预计算 awk 命中标记

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashSelectedScript`：1000 条 V2 索引中勾选 500 条交错删除。
- 旧实现把勾选 key 拼成超长 `adgod_selected() { case "$1" in key1|key2|...) ... esac; }`，`adgod_consume_index` 在快速选择分支与解析后通用分支都对每条 V2 记录做长串 case 匹配（未选中记录也要扫完整个模式串）；基准 CPU 约 0.80s / 墙钟 1.67s。
- 勾选 key 形如 `b64dest<TAB>b64orig`，与 V2 索引字段一一对应且不含换行/单引号风险（base64 + tab）；可用一次 awk 关联数组按索引行顺序生成 0/1/2 标记（1=选中 V2、0=未选中 V2、2=非 V2 走旧逻辑）。

### 改动

- `Cleaner.java`：
  - `trashSelectedScript` 不再生成超长 case 模式串：把有效勾选 key 用单条 `printf` 写入 `.work.$$.chosen`（权限临时文件随 trap 清理），`adgod_selected` 改为对 chosen 文件 `grep -Fxq --` 的兼容回退（仅非 V2/标记不可用时使用；空选择直接返回 1）。
  - `adgod_consume_index` 在持锁后、遍历索引前用一次 awk 生成 `.work.$$.marks`：非 V2/字段数不为 3 的行输出 2，V2 行用 `b64dest<TAB>b64orig` 查 chosen 关联数组输出 1/0；成功打开 FD 3 后设置 `adgod_marks=1`。
  - 遍历循环按标记消费：0 直接写回原索引并 continue（不解析/不解码），1 跳过重复 key/case 检查直接 parse 并选中，2 或标记不可用时保留原 `adgod_selected` 快速分支与通用回退；循环结束关闭 FD 3 再进入 purge 清单阶段，旧静态协议行保留。
  - `adgod_cleanup_work` 增加 `.work.$$.chosen/.marks` 清理。
- 测试 `tools/test_core_logic.py` 新增 round248：静态断言 chosen/awk marks/无旧 case 模式；60 条索引勾选 30 条删除，验证仅选中对象被删、剩余索引逐字节保持未选中记录顺序、无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 152、core_logic 57、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（1000 条索引交错勾选 500 条删除）：CPU 约 0.804s -> 0.564s（约 -30%），墙钟约 1.67s -> 1.37s。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 249 轮候选：`adgod_consume_index` 恢复/清空批处理仍逐条解码，可评估与列表相同的流式批量解码快路径、或继续审查索引迁移/回退与 `MainActivity` 剩余格式化热路径。

## 第 249 轮（2026-12-19）— 主题 Cleaner：白名单准备阶段按目录缓存小写化与真实路径

### 调研

- 本轮未引入外部代码，主代理本地基准 `trash1`：1000 个候选文件 + 50 条同目录白名单条目。
- 旧白名单准备循环对每条条目独立执行 `printf|tr` 小写化与 `readlink -f`（各一次命令替换/进程）；50 条同目录条目产生约 100~150 次 fork，CPU 从无白名单 0.083s 升到 0.419s，其中大部分是不必要的逐条外部进程与路径处理，而不是候选匹配本身。
- 与候选 `WHITE_SKIP_CASE` 的目录缓存（round230/231）相同，白名单条目通常共享父目录；目录词法小写化与目录真实路径小写化都可按目录缓存，条目本身仅在文件名段含大写或条目自身为符号链接时才需要额外处理。

### 改动

- `Cleaner.java` `trashScript` 白名单准备循环：
  - 拆分目录/文件名段（处理根 `/` 与顶层 `/foo` 形态），新增 `ADGOD_WL_DIR/ADGOD_WL_DIRLC` 目录词法小写缓存与 `ADGOD_WR_DIR/ADGOD_WR_DIRLC` 目录真实路径小写缓存；同目录多个条目共享一次 `tr`/`readlink -f`。
  - 非符号链接条目由“真实目录小写 + 文件名小写”直接拼出规范化真实路径，不再逐条 `readlink -f` 整路径和整路径 `tr`；符号链接条目仍单独 `readlink -f` 并小写化，保持符号链接白名单语义；根 `/` 直接写一条 `/`。
  - 仍使用单条 `printf` 写 `$T/white` 与 FD 6 写 `$T/white.lc`（round236 协议不变）。
- 测试 `tools/test_cleanup_perf.py` 新增 round249：静态断言目录缓存变量与空真实路径处理；50 条同目录大写目录白名单 + 200 个候选回归，断言受保护文件保留、候选删除且 `tr` ≤8 次、`readlink` ≤6 次。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 153、core_logic 57、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（1000 候选 + 50 条同目录白名单）：CPU 0.419s -> 0.224s（约 -47%）；单条白名单 0.166s -> 0.123s。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 250 轮候选：`adgod_consume_index` 恢复/清空批处理仍逐条解码，可评估与列表相同的流式批量解码快路径、或审计回收站索引恢复/mkdir 与 `MainActivity` 剩余格式化热路径。

## 第 250 轮（2026-12-19）— 主题 Cleaner：回收站列表快路径元数据筛选并入单次 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 1000 条 V2 回收站列表。
- round245 快路径在 worker 产出逐行状态后，又用一段 shell 循环重新读取原始索引与状态文件、拆分字段并重建 `.tl.m`；这相当于对 1000 条索引再跑一遍纯 shell 解析，CPU 仍占列表耗时约三成。
- 第一遍扫描时把原始规范 Base64 字段直接写入 `.work.$$.tl.all`（与 padding 替换后的解码流并行），随后用一次 awk 同时校验状态行只含 0/1、状态行数/元数据行数都等于记录数，并按状态 1 过滤输出 `.tl.m`；awk 失败或计数不对仍走原回退路径。

### 改动

- `Cleaner.java` `trashListScript` 快路径：
  - 第一遍扫描保存原始 `adgod_fd64/adgod_fo64`，新增 FD 4 写 `.work.$$.tl.all`，与 FD 5 解码流同轮写入并在循环后统一关闭；失败自动置 `adgod_fast_ok=0` 回退。
  - 删除第二遍 shell 状态配对循环，改为单个 `awk -v nrec=...` 同时校验状态与行数并过滤生成 `.tl.m`；失败回退旧逐条循环。
  - `adgod_cleanup_work` 增加 `.work.$$.tl.all` 清理。
- 测试 `tools/test_cleanup_perf.py` 新增 round250：静态断言 `.tl.all`/FD4 写入/单次 awk 过滤且旧 `adgod_fast_seen` 已移除；模拟 awk 不可用时回退旧逐条循环，70 项列表仍完整输出且无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 154、core_logic 57、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（1000 条 V2 回收站列表，同机对比）：CPU/墙钟约 0.474/0.484s -> 0.330/0.330s（约 -30%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 251 轮候选：`adgod_consume_index` 恢复/清空批处理仍逐条解码，可评估与列表相同的流式批量解码快路径、或审计回收站索引恢复/mkdir 与 `MainActivity` 剩余格式化热路径。

## 第 251 轮（2026-12-19）— 主题 Cleaner：回收站恢复批处理 Base64 解码与 worker 校验恢复

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashrestore`：500 条 V2 索引分布在 4 个父目录，分别测短文件名与 80 个中文字符长路径。
- 旧 `adgod_consume_index` 对每条 V2 记录调用两次 `adgod_decode_path`（纯 shell 逐 4 字符解码 + 写 `.work.$$.dec.out` + 读回）再逐条校验恢复。微基准 1000 次 40/100/250 字节路径纯 shell 解码约 0.25/0.63/1.94s，长路径时成为主要 CPU 开销；而外部 `base64 -d` 一次可解完整批字段流。
- 沿用 round245 回收站列表的快路径协议：规范 Base64 字段剥离 `=` 为 `A` 并追加 `AAAA` 保证每个字段至少 3 个 NUL 分隔，整批 `base64 -d | tr -s '\000' '\000'` 后交给 `xargs -0 -n 512`（256 对）的 worker；worker 内复用 `pair_safe` / `parent_safe` 4 槽缓存做校验、mkdir 与 mv，并按原顺序输出逐项状态。

### 改动

- `Cleaner.java`：
  - 新增 `restoreWorkerSh()`：接收 NUL 分隔的 `dest/orig` 路径对，逐对执行与原脚本一致的 `pair_safe`、存在性检查、`parent_safe` + 缺失父目录 mkdir、`mv -n` 与恢复后验证，输出 `状态<TAB>清洗后显示名`（1 恢复成功、2 对象缺失、3 原位置冲突、4 恢复失败、0 非法路径静默保留）。
  - `adgod_consume_index` 在持锁、创建下一索引 FD 后增加恢复批处理快路径：仅当 `mode=restore && all=1` 且索引全部为规范 V2 记录、记录数 >= 32 时，一次扫描生成批量解码流（同时写入 `.work.$$.fb64`），外部 `base64 -d` 解码后通过 `xargs -0 -n 512 sh -c` worker 恢复并把状态写入 `.work.$$.fres`；行数对齐才启用快路径，否则回退原有逐条循环（旧循环与 purge/marks 逻辑保持不动）。
  - 快路径第二遍按索引顺序读回状态，保持原有 `已恢复`、`跳过（回收站对象不存在）`、`跳过（原位置已有文件）`、`恢复失败，索引已保留` 文案、统计与退出码；未恢复记录原样写回新索引，最后原子替换索引并解锁。
  - `adgod_cleanup_work` 增加 `.work.$$.fb64` 与 `.work.$$.fres` 清理。
- `tools/test_cleanup_perf.py` 新增 round251：静态断言批量解码/worker/临时文件；80 条含空格/TAB/换行/中文/长路径恢复 + 缺失对象 + 原位置冲突 + 越界原路径，断言仅 1 次 `base64 -d`、统计/文案/索引保留精确正确、无 `.work.*` 残留；混入旧格式行时回退旧逐条循环且不使用 `base64 -d`。
- `tools/test_common.py` 的 `TrashShell` 编译夹具补充 `SD` 常量与 `restoreWorkerSh` 提取，保证既有源码级测试可编译。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 155、core_logic 57、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（500 项恢复，3 轮取最好）：短路径 0.902s -> 0.739s（约 -18%）；80 个中文字符长路径 2.165s -> 1.083s（约 -50%，且抖动大幅降低）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 252 轮候选：把 `adgod_consume_index` 的 `delete`（清空/勾选删除）也接入同样的批处理解码快路径，保留现有 purge 批量 du/rm 与失败回退语义；或审计 `adgod_index_drop_record_locked` 迁移/回退路径逐条解码。

## 第 252 轮（2026-12-19）— 主题 Cleaner：清空/勾选删除接入批处理解码与 worker 校验

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashEmptyScript`：500 条 V2 索引（4 个父目录），分别测短文件名与 80 个中文字符长路径。
- 旧 `adgod_consume_index` 删除路径仍逐条调用 `adgod_parse_index_line`，每条记录用纯 shell 逐 4 字符解码 dest/orig 两次再校验；清空/勾选删除选中记录越多，解码热点越明显。删除本身已有 round150 的批量 `du -sb` / `rm -rf --` 流程，因此只需替换逐条解码与校验阶段，保持 purge 三文件协议和失败回退不变。
- 复用 round251 的批量解码协议：规范 V2 字段剥离 `=` 为 `A` 并追加 `AAAA` 保证 NUL 分隔，整批 `base64 -d | tr -s '\000' '\000'` 后按 256 对交给 worker；worker 用 `pair_safe` 校验并只把存在对象写入 purge NUL 清单 `.d`，按原顺序输出逐项状态（1 存在入队、2 缺失跳过、0 非法静默保留）。

### 改动

- `Cleaner.java`：
  - 新增 `deleteWorkerSh()`：接收 NUL 分隔 `dest/orig` 路径对和 purge `.d` 文件路径，逐对 `pair_safe`、存在性检查与 sanitize 名称，存在对象写入 `.d`（`printf '%s\000'`），输出 `状态<TAB>显示名`。
  - `adgod_consume_index` 增加删除批处理快路径：仅当 `mode=delete && purge=1`，且为 `all=1` 或已由 round248 awk marks 标记勾选时启用；预扫描校验全部选中行均为规范 V2、凑满 >=32 项后生成 `.work.$$.fb64` 并运行 batch worker 写 `.work.$$.fres`；行数对齐才启用，否则清空 `.d` 并安全回退旧逐条循环。
  - 快路径第二遍按索引与 marks 顺序消费状态：未勾选/缺失/非法记录原样写回新索引（保持顺序），合法且存在的对象记录原始行到 `.r`、`d64<TAB>名` 到 `.m`（`.d` 已由 worker 按同序写入）；随后沿用原 purge 批量 du/rm 与失败回滚索引逻辑与文案。
  - 原逐条循环仅在 `adgod_del_fast != 1` 时执行；既有静态断言与回退语义保持。
- `tools/test_common.py` 的 `TrashShell` 编译夹具同步提取 `deleteWorkerSh`，保持既有源码级测试可编译。
- `tools/test_core_logic.py` 新增 round252：断言批量解码/worker/临时文件标记；清空 76 个含空格/TAB/换行/中文/长路径对象 + 缺失 dest + 越界原路径，仅 1 次 `base64 -d`、1 次批量 `du` 与 1 次批量 `rm -rf --`，索引仅保留缺失与越界记录；勾选删除 100 条中选 40 条（含缺失与越界）验证未勾选项逐行保留、统计与索引正确；混入旧格式行时回退旧逐条循环且不使用 `base64 -d`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 155、core_logic 58、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（500 项清空，3 轮取最好）：短路径 0.501s -> 0.263s（约 -47%）；80 个中文字符长路径 1.725s -> 0.779s（约 -55%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 253 轮候选：审计 `adgod_index_drop_record_locked` / 旧索引迁移逐条解码路径，或优化 `trashSelectedScript` 勾选 key 生成/匹配与 `adgod_index_key` 回退；也可继续回收站列表/扫描脚本热点。

## 第 253 轮（2026-12-19）— 主题 Cleaner：勾选恢复接入批量解码与 marks 顺序保留

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashSelectedScript(restore=true)`：100 条 V2 索引中勾选 60 条恢复，测短文件名与 80 个中文字符长路径。
- round251 的批量恢复快路径仅覆盖 `all=1`（整库恢复）；勾选恢复仍走 `adgod_consume_index restore 0` 的旧逐条循环，即使 round248 已生成 marks 标记精确命中，仍要逐条纯 shell 解码 dest/orig。将该快路径扩展到勾选模式可复用同一 `restoreWorkerSh` 与 marks 文件。
- 与删除快路径不同，恢复 worker 会实际移动文件，因此预扫描阶段只要有一条选中行不是规范 V2 或 marks 为 2 就不启动 worker、直接回退旧循环；marks=0 的未勾选行不进入解码流，第二遍按 marks 原位置原样写回。

### 改动

- `Cleaner.java` `adgod_consume_index`：
  - 恢复快路径启用条件扩展为 `mode=restore` 且（`all=1` 或 `use_fast=1 && marks=1 && marks_file 可用`）；新增 `adgod_rp_marks` 标记，预扫描在勾选模式下从 marks FD 读取标记：0 跳过不参与批量解码，非 1 则放弃快路径并回退。
  - 预扫描后关闭/按需重开 marks FD，保证回退旧循环与快路径第二遍都能从 marks 头部顺序消费；快路径第二遍对 marks=0 行直接原样写入新索引，对选中行按序消费 worker 状态并保持原有恢复/跳过/失败文案与索引顺序。
  - 恢复快路径仍要求选中项 >=32 且 worker 结果行数对齐，否则走旧逐条循环；清理 marks 状态与 `.work.$$.fb64/.fres`。
- `tools/test_core_logic.py` 新增 round253：100 条索引勾选 60 条（含空格/TAB/换行/中文/长路径、缺失对象、原位置冲突、越界原路径），断言仅 1 次 `base64 -d`、57 项恢复、未勾选与失败/缺失/越界记录按原顺序逐行保留；另测 40 条中勾选 20 条(<32) 回退旧逐条循环且不调用 `base64 -d`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 155、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（100 条勾选 60 条恢复，3 轮取最好）：短路径 0.131s -> 0.111s（约 -15%）；80 个中文字符长路径 0.259s -> 0.174s（约 -33%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 254 轮候选：优化 `trashSelectedScript` 大批量勾选 key 的脚本生成/写入（目前按键逐个拼进 Java 字符串与 `printf` 参数，脚本体积随勾选项线性膨胀），或审计 `adgod_index_drop_record_locked` / 旧索引迁移逐条解码路径。

## 第 254 轮（2026-12-19）— 主题 Cleaner：批量解码预扫描迁移到单次 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashRestoreScript` / `trashEmptyScript`（500 条 V2 索引，短路径与 80 个中文字符长路径）。
- round251–253 的恢复/清空/勾选批处理快路径虽然已用一次外部 `base64 -d` 取代逐条纯 shell 解码，但预扫描阶段仍在 shell `while read` 循环里逐条拆分字段、调用两次 `adgod_b64_canon`（纯 shell 字符集/长度/补位低位校验）并 `printf` 写解码流。长 Base64 字段下该循环仍占用可观 CPU，且与已有 marks 文件消费逻辑耦合了 FD 关闭/重开。
- 将预扫描改为单次 `awk`：一次读取索引（勾选模式同时按行顺序读取 marks 文件），在 awk 内完成 V2 三字段校验、规范 Base64 校验（含尾部 `=` 数量、位置与末位字符未用低位）、`=`→`A`+`AAAA` 补位与解码流写出，并输出选中记录数；校验失败直接非零退出回退旧逐条循环。shell 不再消耗 marks FD，勾选快路径/回退都从 marks 头部顺序开始。

### 改动

- `Cleaner.java`：
  - 新增 `batchDecodeAwkScript()`：awk 函数 `canon(s)` 等价实现规范 Base64 校验（字符集、长度 4 倍数、仅尾部最多 2 个 `=`、未用低位为 0）；主规则在 `mf` 非空时用 `getline m < mf` 同步消费 marks（0 跳过、非 1 失败），校验 `NF==3 && $1=="ADGOD_TRASH_V2"`，将两字段转换补位后 `printf "%sAAAA%sAAAA" > out`，END 输出记录数。
  - `adgod_consume_index` 恢复与删除快路径的预扫描循环统一替换为 `adgod_fast_n=$(awk -F"$ADGOD_TAB" -v mf=... -v out="$adgod_fb64" ... "$ADGOD_INDEX_FILE")`；记录数非数字或 awk 非零退出时置 `adgod_fp_ok=0` 回退旧循环；移除预扫描期间对 marks FD 的关闭/重开逻辑，删除快路径回退只需清空 `.work.$$.purge.d`。
  - 保留原有快路径门槛（>=32）、worker、行数对齐、清理与索引协议不变。
- `tools/test_common.py` 的 `TrashShell` 编译夹具同步提取 `batchDecodeAwkScript`。
- `tools/test_cleanup_perf.py` 新增 round254：断言 awk 预扫描代码存在；42 条记录覆盖 dest/orig Base64 三种 padding 长度组合，恢复成功且仅 1 次 `base64 -d`；追加一条非规范 Base64 尾部字段记录触发 awk 拒绝并回退旧循环，旧循环同样拒绝并原样保留该记录，40 条合法记录正常恢复且不使用 `base64 -d`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 156、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（500 条，3 轮取最好；同机负载有波动）：恢复短路径 2.073s -> 1.463s（约 -29%）、长路径 2.511s -> 1.869s（约 -26%）；清空短路径 0.693s -> 0.608s（约 -12%）、长路径 1.830s -> 0.997s（约 -46%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 255 轮候选：把单次 awk 预扫描同样用于 `trashListScript` 大索引快路径（替代其 shell 逐行拆分/规范化循环），或继续审计勾选扫描 `selectionWorker` / 解析回退热点。

## 第 255 轮（2026-12-19）— 主题 Cleaner：回收站列表预扫描迁移到单次 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashListScript`：500 条 V2 索引（4 个父目录），短路径与 80 个中文字符长路径。
- round245/250 的列表快路径仍用 shell `while read` 逐行拆分 V2 字段、调用两次 `adgod_b64_canon`、写 `.tl.b64` 与 `.tl.all` 两个文件；与 round254 修复的恢复/清空预扫描是同一类热点。把预扫描改为单次 awk 可在同一进程内完成全部行校验、字段拆分、补位转换与双文件输出。
- 仍在 awk 中保持与旧 `adgod_b64_canon` 等价的规范 Base64 校验（字符集、长度 4 倍数、仅尾部最多 2 个 `=`、未用低位为 0），任一行非法即非零退出，列表脚本回退原有逐条循环，输出顺序与过滤协议不变。

### 改动

- `Cleaner.java`：
  - 新增 `trashListPreAwkScript()`：awk 函数 `canon(s)` 校验规范 Base64；主规则要求 `NF==3 && $1=="ADGOD_TRASH_V2"`，先写原始规范字段到 `all`（`printf "%s\t%s\n", d, o > all`），再剥离 `=` 转 `A` 并追加 `AAAA` 写解码流到 `b64`，END 输出记录数；非法行 `exit 1`。
  - `trashListScript` 快路径删除 shell 逐行预扫描与 FD5/FD4 写入，改为 `adgod_fast_n=$(awk -F"$ADGOD_TAB" -v b64="$adgod_tl.b64" -v all="$adgod_tl.all" ... "$ADGOD_INDEX_FILE")` 并校验数字/退出码，失败时 `adgod_fast_ok=0` 回退旧逐条循环；其余批量解码、worker、状态校验、awk 过滤、du 与输出逻辑不变。
- `tools/test_cleanup_perf.py`：
  - 更新 round245/round250 的静态断言以匹配新的 awk 预扫描实现（行为断言不变）。
  - 新增 round255：断言 awk 预扫描与双文件输出标记；70 条记录（覆盖三种 padding 长度）末尾追加非规范 Base64 字段记录，断言 awk 拒绝并回退旧循环，69 条合法记录完整列出、非法行跳过、不调用 `base64 -d`、无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 157、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（500 条列表，3 轮取最好）：短路径 0.175s -> 0.115s（约 -34%）；80 个中文字符长路径 0.486s -> 0.249s（约 -49%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 256 轮候选：优化 `adgod_index_drop_record_locked` / 旧索引迁移路径，或审计 `selectionWorker` 批量编码与 `adgod_index_key` 回退热点，也可把 awk 规范校验函数抽成共享 Java 片段消除两份 awk 脚本重复。

## 第 256 轮（2026-12-19）— 主题 Cleaner：白名单匹配拆分词法路径与真实路径循环

### 调研

- 本轮未引入外部代码，主代理本地基准 `trash1`：1000 个 `.cache` 候选文件 + 100 条同目录白名单条目（均不命中候选）。
- `WHITE_SKIP_CASE` 的规范白名单匹配对每个候选都在同一个 `for` 循环里逐条比较：先 `case "$adgod_fp"`，未命中时再对每条做 `[ "$adgod_fc" != "$adgod_fp" ]` 测试并可能比较 `$adgod_fc`，且每条都重复判断白名单根条目 `/`。多数候选没有符号链接/大小写差异（`fc == fp`），内层判断与第二条 case 完全多余。
- 将 `/` 根保护提前用一次 `case "$adgod_wvar" in /|...` 判定；词法路径 `fp` 与真实路径 `fc` 分成两个循环，仅在 `fc != fp` 且词法未命中时才比较真实路径；每个循环内只保留一次 `case` 与 `break`。保留 `IFS`/`set -f` 保存恢复与原有大小写/符号链接防护语义。

### 改动

- `Cleaner.java` `WHITE_SKIP_CASE`（norm 分支）：
  - 用一次 `case "$adgod_wvar" in /|"/$ADGOD_LF"*|*"$ADGOD_LF/$ADGOD_LF"*|*"$ADGOD_LF/")` 预先检测根保护，命中直接 `adgod_ws=1`，不再在每个白名单条目里判断 `/`。
  - 词法路径循环改为单条件 `case "$adgod_fp" in "$adgod_protected"|"$adgod_protected"/*) adgod_ws=1; break;; esac`；仅当未命中且 `$adgod_fc != $adgod_fp` 时再运行第二个循环比较真实路径。
- `tools/test_cleanup_perf.py`：
  - 更新 round201 静态断言匹配拆分后的条件。
  - 新增 round256：静态断言根保护预检测与两段循环结构；构造 70 条同目录白名单 + 大写文件名条目 + 符号链接别名条目，120 个候选删除后验证精确保护与统计/空目录清理（STAT=121|total），无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 158、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（1000 候选 + 100 条白名单，5 轮）：最好 0.345s -> 0.208s（约 -40%），中位数 0.377s -> 0.312s（约 -17%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 257 轮候选：继续审计白名单匹配（可按父目录/首段预分桶或把每批候选交给 awk 一次匹配），或优化 `adgod_index_drop_record_locked` / 旧索引迁移路径；也可抽取共享 awk 规范校验片段消除重复。

## 第 257 轮（2026-12-19）— 主题 Cleaner：回收站列表输出合并迁移到单次 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashListScript`：500 条 V2 索引（4 个父目录），短路径与 80 个中文字符长路径。
- 分段计时（`date +%s%N` 注入）显示 round255 的列表快路径在 500 条短路径下约 0.12s，其中最后一段 `while read meta + read size + printf` 输出循环占约 0.10s；长路径 500 条约 0.29s，输出循环占约 0.44s（抖动后仍超过一半），原因是纯 shell 逐条读两路文件并做字段切分/大小规范化。
- 将输出阶段改为一次 `awk` 合并 `.m` 元数据与 `.s` 大小：`BEGIN` 用 `getline < sfile` 读入大小行数组，主规则按 `FNR` 对齐、用 `sub(/[^0-9].*/,"",s)` 复刻 `${s%%[!0-9]*}` 取前导数字（空或非数字回退 0），按 `index(d, FS)` 精确切分 `d64/o64` 并输出 `ADGOD_ITEM_B64` 行；结果先写 `.work.$$.tl.out`，awk 成功才 `cat`，失败回退原 shell 循环（保持 awk 不可用/异常时的既有行为与条目输出）。

### 改动

- `Cleaner.java` `trashListScript`：快速路径 `.m/.s` 输出合并由 shell `while read` 改为单次 awk（带临时文件原子输出与 shell 回退）；`trashShellFunctions` 的 `adgod_cleanup_work` 增加 `.work.$$.tl.out` 清理。
- `tools/test_cleanup_perf.py` 新增 round257：断言 awk 合并标记与 `.tl.out` 清理；72 条记录 + 1 条缺失对象，`du` 包装器把首行大小改为 `12x34`、次行改为 `oops`，断言输出顺序/原路径/大小解析（12 与 0）与旧口径一致、awk 调用不超过 3 次且无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 159、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 A/B 基准（500 条，交替 6 轮）：短路径 min 0.108s -> 0.040s（约 -63%）、med 0.113s -> 0.043s；80 个中文字符长路径 min 0.288s -> 0.057s（约 -80%）、med 0.295s -> 0.060s。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 258 轮候选：把 `adgod_consume_index` 快路径第二遍（索引 + worker 状态回写/输出文案 shell 循环）同样迁移到 awk，或审计 `adgod_index_drop_record_locked` / 旧索引迁移逐条解码路径；也可合并两份 awk 规范校验脚本消除重复。

## 第 258 轮（2026-12-19）— 主题 Cleaner：回收站恢复/清空快路径第二遍迁移到 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashRestoreScript` / `trashEmptyScript`：500 条 V2 索引，短路径与 80 个中文字符长路径。
- 分段计时（`date +%s%N` 注入）：恢复短路径 0.60s 中 worker（xargs 批量 mv）约 0.54s、第二遍 shell 回写循环约 79ms；清空短路径 0.18s 中 worker 仅 22ms、第二遍 shell 循环 78ms、purge 阶段（du/rm/输出）103ms。第二遍 `while read index + read fres + case + printf` 对恢复和清空都是纯 shell 逐条热点（清空占比超过 40%）。
- 将恢复/清空快路径第二遍改为一次 awk：预先把 worker 状态文件 `.fres` 与可选 marks 文件（按行）读入数组，再顺序扫描原索引；marks=0 行原样写入新索引且不消耗状态，状态 1/2/3/4 分别生成新索引保留/丢弃与中英文案（stdout/stderr 中间文件），END 输出 `n|failure`。awk 先写临时新索引/文案文件，全部成功才 `cat` 追加到原有 fd8/fd7/fd4 与对应输出流；awk 失败或结果校验不通过时回退原 shell 循环（保持 awk 异常时行为不变）。

### 改动

- `Cleaner.java`：
  - 新增 `restoreSecondPassAwkScript()` / `deleteSecondPassAwkScript()`：读入 fres 状态与 marks 行数组，双分支生成新索引、恢复/删除逐项文案与 `n|failure`（删除分支从原行提取 `d64` 并按 purge 条件写 `.r`/`.m` 追加清单）。
  - `adgod_consume_index` 恢复快路径第二遍与删除快路径第二遍改为 awk 合并 + 临时文件原子 `cat` 接线；awk 输出异常/状态格式非法/写入失败时回退原 while read 循环（保留原逐条语义与文案）；`adgod_cleanup_work` 增加 `.work.$$.fout/.ferr/.fnext/.fradd/.fmadd` 清理。
  - `restoreSecondPassAwkScript`/`deleteSecondPassAwkScript` 加入 `tools/test_common.py` 的 `TrashShell` 编译夹具提取，`Export` 夹具增加 `trashempty` 导出模式。
- `tools/test_cleanup_perf.py` 新增 round258：静态断言两套 awk 合并片段；恢复 80 条（含缺失对象、原位置冲突）断言 stdout/stderr 文案逐行精确、索引保留缺失/冲突记录、文件状态正确、merge awk 被调用；清空 80 条（含缺失对象）断言 purge 统计精确、索引仅保留缺失记录、无 `.work.*` 残留；两者均用条件失败 awk 包装器强制 merge awk 失败，验证回退循环输出/文件/索引完全一致。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 161、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 A/B 基准（500 条，交替 4 轮）：恢复短路径 min 0.573s -> 0.506s（约 -12%），80 个中文字符长路径 0.809s -> 0.530s（约 -34%）；清空短路径 0.175s -> 0.103s（约 -41%），长路径 0.483s -> 0.208s（约 -57%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 259 轮候选：优化清空 purge 阶段输出/统计循环（500 条 `while read m + read s + echo` 约 40ms，可一次性 awk 输出），或恢复 worker 中 xargs 分批（512 对）并行度/父目录缓存；也可审计 `adgod_index_drop_record_locked` 与旧索引迁移逐条解码路径，并合并两份 awk 规范校验脚本。

## 第 259 轮（2026-12-19）— 主题 Cleaner：清空 purge 阶段输出与统计迁移到单次 awk

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashEmptyScript`：500 条 V2 索引，短路径与 80 个中文字符长路径。
- 分段计时：round258 后清空短路径约 0.108s，其中 purge 阶段 `while read meta + read size + echo` 输出循环约 97ms（500 条逐条读两路文件、剥离前导数字、累加 n/b 并 echo），成为最大单项热点；du 与批量 rm 各约 7ms。
- 将 purge 成功路径输出循环改为单次 awk：`BEGIN` 用 `getline < sfile` 读入 du 大小行数组，主规则按 `FNR` 对齐、`sub(/[^0-9].*/,"",s)` 复刻 shell 前导数字解析（空/非数字回退 0），按首个 TAB 取显示名，写逐项“已永久删除”文案到临时 `.work.$$.pout` 并在 END 输出 `count|bytes`；shell 校验两段均为纯数字后才累加 n/b 并 `cat` 文案，否则回退原 shell 循环。

### 改动

- `Cleaner.java`：
  - 新增 `purgeOutputAwkScript()`：合并 `.pw.s` 大小与 `.pw.m` 元数据，输出逐项文案与统计。
  - `adgod_consume_index` purge 成功分支接入 awk 合并 + 临时文案文件；awk 失败或统计格式非法时回退原 while read 输出循环；`adgod_cleanup_work` 增加 `.work.$$.pout` 清理。
  - `tools/test_common.py` 的 `TrashShell` 夹具同步提取 `purgeOutputAwkScript`。
- `tools/test_cleanup_perf.py` 新增 round259：静态断言 awk 合并标记；80 条（含 8 条缺失对象）断言 stdout/stderr 逐行文案、统计精确、索引仅保留缺失记录、无 `.work.*` 残留；再用条件失败 awk 包装器强制 purge 输出 awk 失败，验证回退 shell 循环结果完全一致。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 162、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 A/B 基准（500 条，交替 4 轮，对比 round258 HEAD）：清空短路径 min 0.110s -> 0.050s（约 -55%），80 个中文字符长路径 0.216s -> 0.068s（约 -69%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 260 轮候选：恢复 worker 阶段 500 条约 0.50s 主要是 xargs 每 512 对一批串行 `mv`，可评估并行分片（保序分片状态文件）或降低每条 mv 开销；也可审计 `adgod_index_drop_record_locked`/旧索引迁移逐条解码并合并两份 awk 规范校验脚本。

## 第 260 轮（2026-12-19）— 主题 Cleaner：恢复批处理按 128 条分片并发执行并保序合并

### 调研

- 本轮未引入外部代码，主代理本地基准 `trashRestoreScript`：500 条 V2 索引，短路径与 80 个中文字符长路径。
- 分段计时显示恢复短路径 0.50s 中 worker（xargs 串行 500 次 `mv`）约 0.50s，第二遍已压缩到 ms 级；恢复的大头是单进程串行 `mv` 队列。
- 将批量解码预扫描按每 128 条规范记录切成连续分片解码流（`out.0`、`out.1`…），各分片独立 `base64 -d | tr | xargs -0 -n 512 worker` 后台并发执行（每批最多 4 路），结果写分片状态文件后按分片序号顺序合并，既并发又严格保持原索引顺序；分片文件全部进入 `adgod_cleanup_work` 清理。分片写入在 awk 内切换文件时关闭上一分片，避免 fd 泄漏。

### 改动

- `Cleaner.java`：
  - `batchDecodeAwkScript` 增加可选 `chunkv` 参数：非空时按 `int(n/chunkv)` 写 `out.<c>`，切换分片时 `close` 旧文件；恢复快路径传入 `-v chunkv=128`，删除快路径保持单流不变。
  - `adgod_consume_index` 恢复快路径改为分片并发 worker（每批 4 个后台子进程 + `wait`），再按序 `cat "$adgod_fres.$i" >> "$adgod_fres"` 合并并校验总行数；失败/行数不齐仍回退旧逐条循环；新增 `adgod_chunks` 初始化与分片临时文件清理。
  - `adgod_cleanup_work` 增加 `.work.$$.fb64.*` / `.work.$$.fres.*` 清理。
- `tools/test_cleanup_perf.py`：更新 round251 的静态断言为分片形式；新增 round260 静态断言与 300 条恢复（跨 3 个分片，含缺失对象、原位置冲突与中文路径），断言 3 次 `base64 -d`、逐项文案/顺序、索引保留、文件状态与无 `.work.*` 残留；`tools/test_common.py` 提取新 awk 方法。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 163、core_logic 59、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地 A/B 基准（500 条，交替 4 轮，主机平均负载约 3.7）：恢复短路径 min 1.426s -> 0.693s（约 -51%），80 个中文字符长路径 1.651s -> 0.776s（约 -53%）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 261 轮（最高优先级，来自实机日志）：v3.4.9 碎片文件清理(scan) 与短视频缓存(dy) 90s 超时 -99，碎片重试 9.7s 成功、短视频仍超时；需避免全盘 find 慢路径、扫描分片/增量、超时前输出部分结果，并补超时场景回归。

## 第 261 轮（2026-12-19，最高优先级实机故障）— 主题 Cleaner：碎片清理/短视频缓存避免全盘 find、分片增量与超时前部分结果

### 调研

- 来自老大 v3.4.9 实机日志：碎片文件清理(scan) 与短视频缓存(dy) 均超过 90000ms 被判 -99 超时失败；碎片重试 9.7s 成功，短视频仍超时。
- 代码审查定位：
  1. `scanScript` 对 `/storage/emulated/0/Android/data` 整棵树做 `-maxdepth 5 -path '*/cache/*'` find，`-path` 只过滤结果不阻止遍历，FUSE 上枚举全部应用数据/媒体元数据会卡满 90s（重试命中页缓存后才降到秒级）。
  2. `videoScript` 对所有候选缓存根做一次无深度上限 find，且 `adgod_rm_list` 只有在整个列表处理完才输出统计；中途被 90s 杀掉时既无部分统计也无已完成进度。
  3. 超时返回的 `Result.out` 已包含被终止前的 stdout，但脚本此前没有任何增量输出；UI 也只在超时分支显示超时文案，没有利用部分结果。
- 本轮未引入外部代码，按工单要求实现扫描分片/增量、单根有界 find、超时前输出部分结果并补超时回归。

### 改动

- `Cleaner.java`：
  - 新增 `deadlineInit(70)`：scan/dy 脚本启动即计算并导出 `ADGOD_DEADLINE`（支持环境变量覆盖），每根/每批前检查，到期置 `adgod_expired` 并优雅收尾输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”，不再撞 90s 超时。
  - 新增 `adgod_timeout`（有 timeout 用 timeout，否则直跑）与 `adgod_progress_flush`/`adgod_scan_flush` 增量累加助手；`tailFilesAccum` 直接输出累计 n/b，避免重复求和。
  - `scanScript`：Android/data 不再全树 find，改为只枚举一级应用目录下 `cache`/`code_cache`/`files/cache`，每 16 个缓存根一批 `adgod_timeout 10 find -maxdepth 4` 并立即 `adgod_rm_list` + 累加进度；公共目录合并 find 也加 10s 超时与 `-maxdepth 4`；到期前结束。
  - `videoScript`：改为逐缓存根 `adgod_timeout 10 find -maxdepth 8`，每个根扫描完立即处理并累加，deadline 到期停止剩余根。
  - `rmListBatchBody`（预估/删除）与 `trashMoveBatchBody`：新增 `rmDeadlineGuardSh()`，在设置了 `ADGOD_DEADLINE` 时每批先检查 stop 文件/到期时间，到期快速退出；每批完成的 n/b 同时写入结果文件并即时打印 `PARTIAL=n|b` 进度行（无 deadline 的任务保持零额外 date 调用）。
  - `adgod_rm_list`：预估/删除/回收站三路通过 `ADGOD_RM_TMP`/`ADGOD_RM_RES` 环境变量把结果写回 R，stdout 专用于实时 PARTIAL 进度（不再等整表结束）。
  - 新增 `PARTIAL_PATTERN` 与 `parsePartialStats(text)`：汇总 `PARTIAL=n|b`，溢出仍走 saturatingAdd。
- `MainActivity.kt` `runAsync`：`countStats` 且 `r.timeout` 时优先用 `parsePartialStats(body)`（无结果再回退 `parseStats`），超时文案后追加“（已处理 N 项，释放 X）”，保留原超时文案前缀；超时仍累计部分统计。
- 测试：`tools/test_cleanup_perf.py` 新增 round261 四项：scan 仅枚举 cache 子树且拒绝 `-path '*/cache/*'` 全树 find（find 调用为公共目录 + 具体 cache 根、非 cache 文件不触碰）；scan 假时钟递增 25s 触发 deadline 仅处理公共目录后返回 `PARTIAL=1|100`/预算提示/`STAT=1|100` 且 cache 文件保留；dy 假时钟 deadline 仅处理首个缓存根后部分返回、第二根保留；dy 正常多根运行输出 PARTIAL 进度且计数和等于最终 STAT；并更新原 dy 合并 find 断言为 4 个分根 find。`tools/test_core_logic.py` 新增 `parsePartialStats`（含空/非法/溢出）与 MainActivity 部分结果文案断言，Java 夹具增加 parsepartialstats 模式。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 167、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地假时钟超时回归：scan/dy 均在预算到期前正常返回部分结果与进度行，退出码 0（不再 -99）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 262 轮候选：把 deadline/PARTIAL 机制同样用于常见耗时任务（app/system/trash1/emptydir 等）与 `adgod_rmdir_list`/`adgod_mv_list`；或把 scan/dy 的 `maxdepth` 与批量根数做成可配置，继续压缩扫描面。

## 第 262 轮（2026-12-19）— 主题 Cleaner：空文件/空目录清理同样消除 Android/data 全树 find

### 调研

- 本轮未引入外部代码，审查实机超时同源路径：`emptyScript()` 仍对 `/storage/emulated/0/Android/data` 做整树 `-maxdepth 5 -type f -empty -path '*/cache/*'` 与 `-depth -type d -empty -path '*/cache/*'` 两次 find（`-path` 不阻止遍历），与已修复的 `scan` 属于同一类 90s 超时风险；同时公共目录 find 没有深度上限/超时保护。
- 把 round261 的 Android/data 缓存根枚举 + 分批量有界 `adgod_timeout 10 find` 抽成共享 Java 生成器 `androidDataCacheBatches(...)`，scan 与 empty 复用：只枚举一级应用目录下 `cache`/`code_cache`/`files/cache`，每 16 个根一批；每批 maxdepth 限制文件 4/目录 6，空文件/空目录场景改为目标子树扫描，不再遍历整棵 Android/data。

### 改动

- `Cleaner.java`：
  - 新增 `androidDataCacheBatches(String findTail, String redirect, String afterFind)`：统一生成缓存根分片枚举、预算判断与有界 find，scan 改为调用该生成器（行为不变）。
  - `emptyScript`：文件/目录两阶段公共目录 find 加 `adgod_timeout 10` 与 `-maxdepth 4`；Android/data 两阶段改走 `androidDataCacheBatches`（文件 maxdepth 4、目录 maxdepth 6），保持 `adgod_rm_list` / `adgod_rmdir_list` 单次调用与统计口径不变。
- `tools/test_cleanup_perf.py` 新增 round262：静态断言无全树 `-path '*/cache/*'`、共享枚举标记与深度/超时限制；构造公共缓存与 Android/data cache 下的空文件/空目录 + 非 cache 目录空文件，断言 `STAT=4|0`、cache 内清理完成、非 cache 文件保留、find 调用均带 `-maxdepth` 且不存在以 Android/data 为根的整树 find。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 168、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 263 轮候选：`logFilesScript`/`thumbClean` 仍含整棵 Android/data find，可复用 `androidDataCacheBatches` 或按一级包目录白名单化；或继续审计 `scanListScript` 大目录扫描的耗时与超时部分结果。

## 第 263 轮（2026-12-19）— 主题 Cleaner：日志/缩略图清理消除剩余 Android/data 全树 find

### 调研

- 本轮未引入外部代码，继续清理超时同源路径：`logFilesScript` 对 `Download` + 整棵 `Android/data`（maxdepth 6）合并 find；`thumbClean` 对整棵 `Android/data`（maxdepth 4）做 `-type d -name image_manager_disk_cache -exec find` 遍历。二者在 FUSE 大目录下与已修复的 scan/empty 属同一类慢路径。
- `logFiles` 是需勾选删除的任务，通用入口为 `ADGOD_EST=1` 预估；`thumbClean` 通用入口可删除。复用 round261 的 `androidDataCacheBatches` 与 `deadlineInit`，把扫描范围收敛到真实缓存子树并对每段 find 加超时。

### 改动

- `Cleaner.java`：
  - `logFilesScript`：Download 改为 `adgod_timeout 10 find ... -mindepth 1 -maxdepth 6 -type f ... -print0`；Android/data 改为 `androidDataCacheBatches`（仅 cache/code_cache/files/cache 子树，maxdepth 6，每批 timeout 10），每段扫描后 `adgod_scan_flush` 增量处理并输出 PARTIAL，`deadlineInit(180)` 预算保护 + 预算提示，末尾 `tailFilesAccum()`。
  - `thumbClean`：静态 `.thumbnails` 三根 find 加 `adgod_timeout 10` 与 `-maxdepth 8`；Android/data 不再全树搜索，枚举一级应用目录检查 `image_manager_disk_cache` 五个已知位置（直接子目录与 `cache`/`code_cache`/`files/cache`/`files` 下），合并到一次 `adgod_timeout 15 find -maxdepth 0 -exec sh -c ...`，内层 `timeout 8 find "$@" -type f -print0`（无 timeout 命令回退直跑）；`deadlineInit(70)` 预算保护。
- `tools/test_cleanup_perf.py`：
  - 更新 round211 的 `-exec` 静态断言以匹配内层超时包装（`find "$@" -type f -print0` 片段与 sh 调用次数断言保持）。
  - 新增 round263 两项：logfiles 预估模式静态断言无合并整树 find、仅缓存子树分片与 `ADGOD_DEADLINE`；旧 Download 日志与 cache 旧文件命中（`STAT=2|30`）、新日志与非 cache 子树旧文件不计入且不删除，find 调用 2 次均带 `-maxdepth`。thumbclean 静态断言无整树发现 find、使用已知位置候选与 `-maxdepth 0 -exec` 内层超时；构造直接子目录与 `cache/` 下两类 image_manager_disk_cache + 普通缩略图 + 非 image cache，断言 `STAT=3|60`、非 image 文件保留、find 调用 3 次且无以 Android/data 为根的整树 find。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 170、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 264 轮候选：审计其余 `find ... Android/data` 使用点（如 `trash1` 的 `Android/data/*/cache` 合并 find 的深度/预算、dupscan/bigfiles 全 SD 扫描的超时部分结果），以及 `scanListScript` 大目录扫描的分片与超时输出。

## 第 264 轮（2026-12-19）— 主题 Cleaner：规则垃圾清理(trash1) 三段 find 加超时与预算

### 调研

- 本轮未引入外部代码，继续收口超时风险：`trashScript()` 默认一键清理任务（timeout 90s）的三段 find（黑名单/内置根、Android/data 下 `*/cache` 与 `*/files/cache`、垃圾目录空子目录清理）均无深度上限或超时保护，命中大目录时同样可能撞 90s -99；删除列表已有 rm_list 批处理但未启用预算。
- 复用 round261 的 `deadlineInit` 与 rm_list `ADGOD_DEADLINE` 批前守卫/PARTIAL 输出：为 trash1 建立 70s 预算，三段 find 各用 `adgod_timeout 20`，rm_list 到期后快速停止剩余批并输出预算提示。

### 改动

- `Cleaner.java` `trashScript`：
  - head/tmpInit 后加入 `deadlineInit(70)`。
  - 黑名单/内置根 find、Android/data 外部 cache 合并 find、空子目录 find 均包一层 `adgod_timeout 20 find`。
  - 收尾 `adgod_sumv "$R"` 后检测 `$T/stop` 输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”提示，再清理临时目录与输出 STAT（保持原有统计口径）。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_trash_mode_batches_timestamp_and_skips_unused_stat` 的 date 调用次数断言（预算起始 + worker 预算检查 + 单一回收站时间戳 = 3）。
  - 新增 round264：静态断言 trash1 脚本包含 `ADGOD_DEADLINE`、`adgod_timeout 20 find` 与预算提示；正常清理 2 个垃圾文件 `STAT=2|150`；用假时钟令预算立即过期后运行，断言退出码 0、输出预算提示与 `STAT=0|0`、文件保留（不再 -99 且 worker 批被跳过）。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 171、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 265 轮候选：`scanListScript`（分析/勾选扫描）大目录超时与增量输出；或给 `adgod_rmdir_list`/`adgod_mv_list` 也加上预算守卫与 PARTIAL 进度，使 emptydir/guilei/mover 同样具备超时前部分结果能力。

## 第 265 轮（2026-12-19）— 主题 Cleaner：空文件夹深度清理加预算守卫与超时 find

### 调研

- 本轮未引入外部代码，继续处理超时同源路径：`emptyDirScript()`（timeout 240s）对整棵 `/storage/emulated/0` 做一次无超时 `find -depth -type d -empty`，大存储/慢 FUSE 下可能长时间无输出；后续 xargs rmdir worker 也无预算守卫，可能持续运行到外层超时 -99。
- 复用 round261 `deadlineInit` + `rmDeadlineGuardSh`：给 emptydir 建立 180s 预算，find 加 60s 超时，worker 批前检查预算/stop 文件，到期快速跳过并输出部分统计与提示。

### 改动

- `Cleaner.java` `emptyDirScript`：head/tmpInit 后增加 `deadlineInit(180)`；整存储空目录 find 包 `adgod_timeout 60`；真实执行分支的 xargs 传入 `ADGOD_RM_TMP="$T"` 并在 worker 头部加入 `rmDeadlineGuardSh()`，到期批次直接退出；收尾检测 `$T/stop` 输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”提示（统计仅计已处理批次），预估分支不变。
- `tools/test_cleanup_perf.py` 新增 round265：静态断言 emptydir 含 `ADGOD_DEADLINE`、`adgod_timeout 60 find`、`ADGOD_RM_TMP="$T" xargs` 与预算提示；用假时钟令预算过期运行，断言退出码 0、预算提示、`STAT=0|0`、空目录保留；随后正常时钟再跑，断言 `STAT=3|0` 且父目录链清除，保持既有保护语义（原 emptydir 测试全部继续通过）。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 172、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 266 轮候选：给 `adgod_rmdir_list` / `adgod_mv_list` 也接入预算守卫与 PARTIAL 进度（覆盖 empty/trash1 空目录、guilei/mover 大批量移动），并评估 `scanListScript` 分析扫描的超时前部分结果。

## 第 266 轮（2026-12-19）— 主题 Cleaner：rmdir 列表预算守卫、PARTIAL 进度与 empty 预算接入

### 调研

- 本轮未引入外部代码，补齐 `adgod_rmdir_list` 缺少的超时保护：empty 空目录阶段与 trash1 空子目录批量 rmdir 在超大列表下没有预算检查与进度输出；`emptyScript` 本身也没有 `ADGOD_DEADLINE`，只靠外层 90s 超时。
- 复用 `rmDeadlineGuardSh` 与 rm_list 的 `ADGOD_RM_RES`/PARTIAL 协议：rmdir 预估/真实两路 worker 批前检查预算并在完成批次即时输出 `PARTIAL=n|0`，结果行写入 `$T/cnt.$$` 保持 `adgod_sum_count` 统计口径；`emptyScript` 增加 70s 预算与预算提示。

### 改动

- `Cleaner.java`：
  - `adgod_rmdir_list`：预估与真实分支统一通过 `ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$"` 传入预算目录/结果文件；worker 头部加入 `rmDeadlineGuardSh()`；完成批次结果写入 `ADGOD_RM_RES` 并同时输出 `PARTIAL=%s|0` 进度行（不再用外重定向吞掉 stdout）。
  - `emptyScript`：head/tmpInit 后加入 `deadlineInit(70)`；收尾检测 `$T/stop` 输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”提示。
- `tools/test_cleanup_perf.py` 新增 round266：静态断言 empty 脚本包含 `ADGOD_DEADLINE`、`ADGOD_RM_TMP/ADGOD_RM_RES`、预算守卫与 PARTIAL 输出；假时钟令预算过期运行断言退出码 0、预算提示、`STAT=0|0`、空目录保留；正常时钟复跑断言 `STAT=1|0`、输出 `PARTIAL=1|0` 且空目录删除。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 173、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 267 轮候选：`adgod_mv_list`（guilei/mover）批前预算守卫与 PARTIAL 进度；或 `scanListScript` 分析扫描的超时前部分结果与全 SD 扫描分片（dupscan/bigfiles/brokenlink）。

## 第 267 轮（2026-12-19）— 主题 Cleaner：adgod_mv_list（guilei/mover）预算守卫、PARTIAL 进度与规则跳过

### 调研

- 本轮未引入外部代码，继续收口超时风险：`sortScript()`（guilei/mover，timeout 180s）按 `file_sort.md`/`mounter_mover.md` 规则逐条 `find -maxdepth 1` + `adgod_mv_list`，此前无 `ADGOD_DEADLINE` 预算、无 find 超时，`adgod_mv_list` 的批量 worker 既没有批前守卫，也把计数重定向到 `$T/cnt.$$` 无法输出 `PARTIAL` 进度；单条规则的 find 在大目录/FUSE 下卡住或 256 批量内大量重名冲突（每文件 `adgod_unique_dest` 多次 `[ -e ]`）时仍可能撞 180s 外层超时 -99。
- 复用 round261/266 的协议：`deadlineInit`、`adgod_timeout`、`rmDeadlineGuardSh`、`ADGOD_RM_TMP`/`ADGOD_RM_RES` 与 `PARTIAL=n|b` 行；预算到期后由 worker 写 `$T/stop`，后续规则整条跳过。

### 改动

- `Cleaner.java`：
  - `adgod_mv_list`：xargs 前注入 `ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$"`，worker 头部加入 `rmDeadlineGuardSh()`；去掉 `> "$T/cnt.$$"` 输出重定向，完成批次的计数写入 `ADGOD_RM_RES` 并即时输出 `PARTIAL=%s|0`。
  - 重名回退循环前增加第二次预算检查（只在设置了 `ADGOD_DEADLINE` 时多一次 `date +%s`）：快速批量移动已完成计数先落盘并输出 `PARTIAL`，过期立即置 `$T/stop` 退出，不再逐文件回退冲突处理；同时清理临时 `mvfast.*`。
  - `sortScript`：head/tmpInit 后加入 `deadlineInit(150)`；每条规则的整块逻辑包在 `if [ ! -e "$T/stop" ]; then ... fi;` 中，预算到期后其余规则不再 find/移动；`find` 改为 `adgod_timeout 15 find`；收尾在 `rm -rf "$T"` 前检测 `$T/stop` 输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”提示（统计仍为已移动计数）。
- `tools/test_cleanup_perf.py`：
  - 更新 round144/round167 的 `date` 调用断言（预算起始 + 批前守卫 + 回退前守卫，回收站/归档时间戳仍为每批一次）。
  - 新增 round267 两项：静态断言 guilei 脚本含 `ADGOD_DEADLINE`、`adgod_timeout 15 find`、`ADGOD_RM_TMP/ADGOD_RM_RES`、规则 stop 守卫、`PARTIAL=%s|0` 与预算提示且不再重定向计数；假时钟令预算起始即过期，断言退出码 0、预算提示、`STAT=0|0`、文件保留；正常时钟复跑断言 `PARTIAL=3|0`/`STAT=3|0` 且文件归档到位。第二项用 5 个不冲突 + 3 个重名文件 + 第二条规则，假时钟令批前守卫通过、回退前守卫过期：断言 5 个不冲突文件已移动并输出 `PARTIAL=5|0`、`STAT=5|0`，3 个重名文件原样保留未生成时间戳副本，第二条规则文件未处理（stop 生效）。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 175、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 268 轮候选：`scanListScript`（分析/勾选扫描）大目录超时前部分结果与分片（dupscan/bigfiles/brokenlink/oldfile）；或给 `app`/`system`/`corpse`/`cachetop` 等剩余任务补 `deadlineInit` 与批前守卫；亦可审计 `adgod_mv_list` 估算分支与 `adgod_rmdir_list` 在预估模式下的预算行为。

## 第 268 轮（2026-12-19）— 主题 Cleaner：logfiles 勾选扫描消除 Android/data 全树 find + 扫描 find 超时

### 调研

- 本轮未引入外部代码，审计所有 `find ... Android/data` 剩余使用点：`scanListScript("logfiles")` 仍对整棵 `/storage/emulated/0/Android/data` 做 `selectionFind(..., "-maxdepth 6 ... -iname '*.log' ...")`，`-maxdepth`/`-name` 只过滤结果不阻止遍历，与 round261（scan/dy）和 round263（logfiles 通用入口）属于同一类实机 90s+ 慢路径；且 `deleteSelectedScript` 删除前会在子壳中重跑同一 `scanListScript` 复验候选，拖慢勾选删除。
- `selectionFind` 与 `cachetop` 勾选扫描的 `find` 没有任何超时保护；`selectionTmpInit` 的 CLI 前奏没有 `timeout` 包装器（普通任务 prelude 才有 `adgod_timeout`）。勾选扫描要求候选完整（`finishScan` 在缺少 `ADGOD_SCAN_DONE` 时拒绝整批），因此不能像普通清理那样输出部分候选，正确做法是缩小扫描面并给 find 加硬超时。

### 改动

- `Cleaner.java`：
  - `selectionTmpInit` 新增 `adgod_sel_timeout`（有 `timeout` 用 `timeout`，否则直跑），勾选扫描/复验共用。
  - 新增 `selectionAndroidDataCacheScan(predicate)`：复用 androidDataCacheBatches 的缓存根枚举思路，只枚举一级应用目录下 `cache`/`code_cache`/`files/cache`，每 16 根一批 `adgod_sel_timeout 10 find`，按 `adgod_pf` 结果选择 `-printf 'S%s\t%p\0'` 或 `-print0` 输出到 `$L`，保留 `.adgod-trash` 排除与 `|| exit 1` 失败语义。
  - `scanListScript("logfiles")` 的 Android/data 从 `selectionFind(SD + "/Android/data", predicate, true)` 改为 `selectionAndroidDataCacheScan(predicate)`；Download 仍用 `selectionFind`。
  - `scanListScript("cachetop")` 的缓存目录枚举 find 包上 `adgod_sel_timeout 20 find`。
- `tools/test_cleanup_perf.py` 新增 round268：断言 logfiles scanlist 脚本不含以 Android/data 为根的 find、包含缓存根枚举与 `adgod_sel_timeout 10 find`、cachetop 含 `adgod_sel_timeout 20 find`；构造 Download 旧日志、cache 旧 tmp、非 cache 子树旧日志与新日志，断言扫描返回恰好 2 个候选、`ADGOD_SCAN_DONE` 正常、find 调用为 Download 与具体 `Android/data/com.app/cache` 各一次且没有以 Android/data 为根的整树 find。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 176、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 269 轮候选：给 `app`/`system`/`corpse`/`cachetop`/`apptop`/`bigfiles`/`oldfile` 等尚未接入 `deadlineInit` 的任务补预算与批前守卫；或审计 `dupscan` 勾选扫描的 4 分片 SHA-256 与整盘 find 的预算/超时；也可给 `scanListScript("corpse")` 的 `pm list packages`/`du` 加超时。

## 第 269 轮（2026-12-19）— 主题 Cleaner：app/system/wx/qq/logcat 预算守卫与有界 find

### 调研

- 本轮未引入外部代码，继续审计剩余无预算清理任务：`appCacheScript`（app 180s）按包合并 find 数百个 cache/code_cache 目录、`systemCacheScript`（system 180s）合并 5 个系统目录 find、`imScript`（wx/qq 90s）按包缓存目录 find + MicroMsg 子树 find、`logcatScript`（90s）合并 crash 目录 find 与 `/data/log`、`/data/local/tmp` find、逐个 `logcat -c`，全部没有 `ADGOD_DEADLINE` 和 find 超时；`adgod_rm_list` 虽已支持预算守卫/PARTIAL，但未设置 `ADGOD_DEADLINE` 时守卫不生效。
- 复用既有 `deadlineInit` / `adgod_timeout` / `rmDeadlineGuardSh` / `PARTIAL` 协议：为这些任务建立 70~150s 内部预算（低于各自外层 90/180s 超时），find 加超时，预算到期由 worker 写入 `$T/stop` 跳过剩余批次并在收尾输出部分结果提示。

### 改动

- `Cleaner.java`：
  - `LOG_FIND` 与 `TMP_LOG_FIND` 的 find 包上 `adgod_timeout 15`（system/logcat 共用）。
  - `appCacheScript`：加入 `deadlineInit(150)`；`pm list packages -3` 包 `adgod_timeout 10`；每 base 合并 find 包 `adgod_timeout 45`；base 循环头 `[ -e "$T/stop" ] && break;`；收尾在 `tailFiles()` 前输出预算提示。
  - `systemCacheScript`：加入 `deadlineInit(150)`；合并 5 目录 find 包 `adgod_timeout 20`；收尾输出预算提示。
  - `imScript`（wx/qq）：加入 `deadlineInit(70)`；缓存目录 find 包 `adgod_timeout 20`，MicroMsg 子树 find 包 `adgod_timeout 15`；收尾输出预算提示。
  - `logcatScript`：加入 `deadlineInit(70)`；crash 目录合并 find 包 `adgod_timeout 15`；逐个 `logcat -c` 包 `adgod_timeout 10`；收尾输出预算提示。
- `tools/test_cleanup_perf.py`：
  - 更新 round197 的 app 回收站 `date` 断言为 3（预算起始 + worker 批前守卫 + 一次时间戳）。
  - 新增 round269 两项：静态断言五个任务含 `ADGOD_DEADLINE`/预算提示/`adgod_timeout`，并核对 app 的 pm/find 超时与 stop 跳出、system/wx/logcat 的 find/logcat 超时；假时钟令预算在 worker 前过期，断言 app/system/wx 退出码 0、输出预算提示与 `STAT=0|0`、文件保留；正常时钟复跑断言删除成功并输出 `PARTIAL` 与正确 `STAT`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 178、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 270 轮候选：给剩余分析/报告任务（`bigfiles`/`oldfile`/`dupscan`/`corpse`/`cachetop`/`apptop`/`brokenlink`）补 `deadlineInit` 与 find/du 超时（报告类可输出部分结果与说明）；或给 `apkClean`/`dex2`/`sjk` 等补预算守卫；也可审计 `adgod_rm_list` 非 deadline 路径与 `collectSizes` 的大目录超时策略。

## 第 270 轮（2026-12-19）— 主题 Cleaner：报告/扫描任务预算与超时、回归夹具并行日志修复

### 调研

- 本轮未引入外部代码，审计剩余无超时的 `find`/`du`：`collectSizes`（bigfiles/oldfile/dupscan 共用）整盘 find、`apkClean` Download find、`brokenLinkScan` 全盘 `-type l` find、`dbScript`（sjk）databases find 与批量 sqlite3 worker、`cacheTopScan`/`appTopScan` 的 du 批量，均无超时或预算，慢存储/FUSE 下仍可能撞外层 90/240s 超时。
- 同时定位到回归夹具偶发失败：并行 worker（`xargs -P 4`）同时用 shell `printf` 追加长调用记录时，stdio 把长行拆成多次 `write()` 造成多条日志交错成一行，导致 `test_round244_xargs_batch_256_splits_large_lists` 统计 `stat` 调用数偶发 1 != 2（本轮全量回归中复现一次）。核实为测试夹具竞争，与引擎逻辑无关。

### 改动

- `Cleaner.java`：
  - `collectSizes`：find 包 `adgod_timeout 120`，捕获退出码 124 时置 `adgod_expired=1`（保留原有 -printf/回退两分支与输出语义）。
  - `dupScan`/`bigFiles`/`oldFile`：加入 `deadlineInit(200)`，`collectSizes` 后若 `adgod_expired=1` 输出“已达单次时间预算，已返回部分结果，剩余项目下次继续”提示（只报告任务仍输出已扫描部分）。
  - `apkClean`：加入 `deadlineInit(70)`、`adgod_timeout 20 find` 与预算提示。
  - `dbScript`（sjk）：加入 `deadlineInit(200)`、databases find 包 `adgod_timeout 30`；worker 改为 `ADGOD_RM_TMP/ADGOD_RM_RES` + `rmDeadlineGuardSh()`，完成批次计数写结果文件并输出 `PARTIAL=%s|0`，收尾预算提示（sqlite3 逐库寻优与 chown 语义不变）。
  - `brokenLinkScan`：加入 `deadlineInit(70)`、`adgod_timeout 60 find`，捕获退出码 124 输出预算提示。
  - `cacheTopScan`：find 包 `adgod_timeout 20`，批量 du 改为 `timeout 20 du -sk`；`appTopScan` 两处 du 改为 `timeout 30 du -sk`。
- `tools/test_common.py`：测试用工具包装器在参数数 >20 时用宿主机 `flock` 绝对路径串行化写调用日志（短行保持原样避免额外 fork），消除并行 worker 日志交错导致的偶发失败。
- `tools/test_cleanup_perf.py`：更新 round200 的 cachetop 静态断言（timeout 20 du）；新增 round270 三项：静态断言各任务 `ADGOD_DEADLINE`/超时 find/logcat/du 与预算提示；假时钟令 sjk/apkclean worker 前预算过期断言不调用 sqlite3、`STAT=0|0`、文件保留，正常时钟复跑断言 `PARTIAL` 与统计；用退出码 124 的 timeout 包装器断言 brokenlink 输出预算提示与 `STAT=0|0`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 181、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过；`test_cleanup_perf.py` 另连续复跑 3 次全过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 271 轮候选：`dex2Script`（240s）逐包 `cmd package compile` 与 `dbVacuum` 逐库 VACUUM 补预算守卫；或给 `corpseScan`/`cacheTopScan` 批量 stat/du 接入预算跳过；也可审计 `selectionFind` 整盘 find（dupscan/brokenlink 勾选扫描）的超时与候选完整性策略。

## 第 271 轮（2026-12-19）— 主题 Cleaner：dex2oat/dbvacuum/corpse 预算守卫与逐项跳过

### 调研

- 本轮未引入外部代码，审计剩余长循环任务：`dex2Script`（dex2，240s）逐包 `cmd package compile`（加速模式先 `-j 4` 再回退单线程），`dbVacuum`（dbvacuum，240s）逐库 `integrity_check` + `wal_checkpoint/VACUUM`，`corpseScan`（corpse，240s）逐候选目录打印报告；三者都没有 `ADGOD_DEADLINE`，大包列表或大量残留目录时会一直跑到外层 240s 被 -99 杀掉且无部分结果。
- prelude 已有 `adgod_timeout`，但缺少普通脚本可复用的"预算检查并置 stop"助手；`rmDeadlineGuardSh` 面向 xargs worker（含 `exit 0`），不适用于主 shell 循环。

### 改动

- `Cleaner.java`：
  - prelude 新增 `adgod_deadline_hit`：未设置 `ADGOD_DEADLINE` 返回 1；`$T/stop` 存在或 `date +%s >= ADGOD_DEADLINE` 时写 stop 并返回 0，供主 shell 循环 `break`。
  - `dex2Script`：加入 `deadlineInit(200)`；两处 `pm list packages -3` 包 `adgod_timeout 10`；真实编译循环在 `patternCase` 后加 `if adgod_deadline_hit; then break; fi;`；收尾 `$T/stop` 存在时输出预算提示（编译数与 STAT 保持已处理计数）。
  - `dbVacuum`：加入 `deadlineInit(200)`；真实循环逐库前 `adgod_deadline_hit` 跳过；`integrity_check` 包 `adgod_timeout 30`，`wal_checkpoint/VACUUM` 包 `adgod_timeout 120`；收尾输出预算提示。
  - `corpseScan`：加入 `deadlineInit(200)`；报告循环逐目录前 `adgod_deadline_hit` 跳过；摘要前输出预算提示。
- `tools/test_cleanup_perf.py` 新增 round271：静态断言 dex2/dbvacuum/corpse 的 `ADGOD_DEADLINE`、`adgod_deadline_hit`、超时包装与预算提示；假时钟令 dex2 首个包编译前预算过期断言 `cmd` 零调用、`STAT=0|0`，正常时钟复跑断言编译 1 个包；dbvacuum 假时钟断言 `sqlite3` 零调用并输出提示。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 182、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、code_quality 7、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 272 轮候选：`corpseScan`/`cacheTopScan` 批量 `stat`/`du` 接入 `adgod_deadline_hit` 或整体超时（需同步测试断言）；`storageScan` 已自带 210s 单调时钟预算可复核；`selectionFind` 整盘扫描（dupscan/brokenlink）超时与候选完整性策略；或转向玻璃 GPU/UI 主题轮换。

## 第 272 轮（2026-12-19）— 主题 C/G：跨 UI/定时/回收站 root 执行统一串行化

### 调研

- 对照 `OPTIMIZATION.md` 未闭环 P2「缺少跨 UI/定时入口的统一串行执行队列」与定时审查 P2「多个定时任务和手动任务没有共享串行/去重保护」：`RootShell.run/exec` 是所有 UI 任务、勾选扫描/删除、回收站列表/恢复/清空、定时 Receiver 与目录浏览的唯一执行入口，此前没有任何互斥；同一时刻多个闹钟或 UI 任务与闹钟可并发起 root 脚本，最坏情况是并发操作回收站索引或互相打断高 I/O 扫描。
- `isRoot()` 是只读短探测，若也排队会因长清理卡住“检测 ROOT”反馈，因此单独绕过串行锁；其余经过 `RootShell.exec` 的任务全部串行。

### 改动

- `RootShell.java`：
  - 新增公平 `ReentrantLock EXEC_LOCK` 与 `execBusy()` 状态查询；`exec(cmd, timeoutMs)` 获取锁后调用 `execRaw`，`finally` 释放锁；`isRoot()` 直接调用 `execRaw("id -u", 6000L)`。
  - 锁只包住子进程执行，不改变各调用方自己的 `timeoutMs` 与输出/截断语义。
- `tools/test_code_quality.py`：
  - Harness 新增 `rootlock` 模式：两个线程用 CountDownLatch 同时发起 `RootShell.exec`；
  - 新增 `test_root_shell_serializes_concurrent_exec`：用仅位于 PATH 的假 `su`（sleep 0.8 并回显 `-c` 命令）验证两次调用完成时间相差 >=500ms、总时长 >=1400ms（串行而非并行），两者输出均正确、结束后 `execBusy()` 为 false；并静态断言公平锁已接入 `exec`、`isRoot` 走 `execRaw`。

### 验证

- 串行全部 `tools/test_*.py` 通过（cleanup_perf 182、code_quality 8、core_logic 60、ui_details 98、battery 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过），`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 273 轮候选：给 ScheduleReceiver 长任务做前台/持久化替代（JobScheduler）探查；或继续 Cleaner：`corpseScan`/`cacheTopScan` 批量 stat/du 预算、selectionFind 整盘超时；也可回到玻璃 GPU/UI 主题轮换。

## 第 273 轮（2026-12-19）— 主题 Cleaner：回收站移动/列表路径剔除 `adgod_consume_index` 大函数

### 调研

- 第 243 轮把勾选删除脚本函数化后，`trashShellFunctions()` 仍把 `adgod_consume_index`（恢复/清空索引重写函数，约 20KB）与核心函数一起注入所有回收站入口。
- 规则垃圾清理（`trash1`）与回收站列表（`trashlist`）只做 `adgod_trash_move_locked*`/读取索引，从不调用 `adgod_consume_index`；`prelude`/`adgod_rm_list` 的每条 `xargs -n 256 sh -c` worker 也重复携带该函数体，脚本体积与每个 worker 的解析开销被无谓放大。
- 恢复（`trashrestore`）、清空（`trashempty`）、勾选删除/恢复（`trashSelectedScript`）仍需 consume，保持完整版。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：复用已有的 `trashCoreFunctions()` 拆分——
  - `prelude(trash)`、`adgod_rm_list` 回收站 worker 的 `sh -c` 脚本、`trashListScript()` 改用 `trashCoreFunctions()`（线计数/Base64/路径校验/索引锁与移动均在其内）。
  - `trashRestoreScript`/`trashEmptyScript`/`trashSelectedScript` 继续走 `trashShellFunctions()`（核心 + consume）。
- `tools/test_cleanup_perf.py`：新增 `test_round273_trash_core_split_omits_consume_on_move_paths`：移动/列表/勾选删除脚本不含 `adgod_consume_index()` 与 `adgod_fast_n=$(awk…` 片段、回收站列表比完整版短 20KB 以上；移动 40 个文件仍全部入索引（V2 记录 40 条、`STAT=41|0`），恢复脚本仍携带 consume 并能全部恢复。

### 验证

- `PYTHONDONTWRITEBYTECODE=1 python3 tools/test_cleanup_perf.py`：183 项通过（含新增用例），退出码 0。
- 串行全部 `tools/test_*.py` 通过：cleanup_perf 183、code_quality 8、core_logic 60、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 274 轮候选：继续 Cleaner 脚本体积/worker 载荷（`rmListBatchBody`、`adgod_rmdir_list` worker 内联函数、`selectionFind` 整盘超时），或转向定时/后台（`ScheduleReceiver` 长任务）与玻璃渲染主题轮换。

## 第 274 轮（2026-12-19）— 主题 Cleaner：一键批量清理共享函数前奏（脚本体积 8.6 倍缩减）

### 调研

- 本地测量（真实 `Cleaner.java` 编译导出脚本）：一键清理走 `runAllOnce`，每个任务脚本都由 `scriptFor` 生成 `prelude + 任务体`，于是 N 项开启任务把约 50~96KB 的公共函数前奏（`trashCoreFunctions` + 各 `adgod_*` 函数 + 内嵌 worker 字符串）重复注入 N 份。11 项常见任务（回收站=1）合计 **1,078,852 字节**。
- 任务之间只需要变量/退出状态隔离（已由 `( ... )` 子 shell 保证）；POSIX sh 的函数定义由子 shell 继承，因此公共前奏只需在批次开头注入一次。
- 回收站模式的 prelude 里带 `adgod_lock_index || exit 1; adgod_unlock_index;` 能力探测：在批次顶层执行 `exit 1` 会中止整批，旧行为是每个任务子 shell 各自失败并逐项报错；共享前奏版改为记录 `adgod_batch_lock`，由每个任务子 shell 开头的守卫 `exit 1`，保持逐任务隔离与「任务失败：id（退出码 1）」展示。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 从 `scriptFor` 抽出 `scriptBody(Context, String, Map)`（单项任务体，不含前奏）；`scriptFor` 逻辑与输出逐字节不变。
  - 新增 `batchScriptFor(Context, String[] ids, List safeIds, List skippedIds)`（包内可见，供测试）：先用 `cfgCache` 读一次 `回收站` 决定前奏变体，再按原跳过/去重规则收集任务体；空批次返回 null。
  - `runAllOnce` 改为调用 `batchScriptFor`，不再为每个任务拼完整前奏。
  - `preludeForBatch(trash)`：回收站模式把顶层锁探测替换为 `adgod_batch_lock` 标记；`BATCH_TASK_PREFIX` 在每个任务子 shell 开头执行锁守卫并复位 `ADGOD_EST=0; ADGOD_TAG='';`。
  - `runAllScript(ids, skipped, scripts)` 保留原三参签名（旧测试/兼容），内部委托四参重载；四参仅在 `sharedPrelude != null` 时在批次头部注入一次前奏并给每个任务加前缀。
- 测试：
  - `tools/test_common.py`：Export 夹具新增 `batch` 模式调用 `Cleaner.batchScriptFor`。
  - `tools/test_cleanup_perf.py` 新增 `test_round274_batch_script_shares_single_prelude`：15 个 id（含重复 `scan`、只读 `dupscan`、需勾选 `logfiles`/`apkclean`）批量脚本中 `adgod_sumv/adgod_rm_list/adgod_rmdir_list` 定义各 1 份、任务前缀数量 = 11、跳过提示正确、批量体积 < 逐项之和的 1/5；单项脚本仍保留完整前奏；回收站模式下批量脚本与逐项脚本在隔离树中统计与入站原路径集合一致；注入恒失败 `flock` 时整批不中止、逐项 `任务失败：scan（退出码 1）` 且不移动任何文件。
  - `tools/test_core_logic.py` `test_round196...` 同步断言配置缓存与任务体构建迁移到 `batchScriptFor`/`scriptBody`（配置共享语义不变）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 184、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 本地基准（11 项任务，回收站=1，同机 7 次取中位/最优）：脚本 1,078,852 → 125,334 字节（8.61 倍）；空树整批执行 median 149.8ms → 83.5ms、best 144.3ms → 77.7ms（约 1.8 倍，主要是 dash 解析开销）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 275 轮候选：批量/estimate 脚本的 `estimateScript` 同样把 N 份前奏拼接（预估批量可复用同一共享前奏思路）；或继续 `rmListBatchBody`/worker 载荷、`selectionFind` 整盘超时；也可转向玻璃渲染或定时后台主题轮换。

## 第 275 轮（2026-12-19）— 主题 Cleaner：`adgod_rm_list` 按前奏变体特化，剔除不可达分支的 worker 载荷

### 调研

- `prelude(false)` 恒设 `ADGOD_TRASH=0`、`prelude(true)` 恒设 `ADGOD_TRASH=1`；脚本内没有任何地方再改写 `ADGOD_TRASH`，而 `adgod_rm_list` 仍同时内嵌两条分支的 xargs worker 字符串：
  - 非回收站脚本（含默认 `回收站=0`、全部分析/勾选/预估脚本）内嵌 `trashCoreFunctions + trashMoveBatchBody` 约 12.7KB 的回收站移动 worker（永不可达）；
  - 回收站脚本内嵌非回收站 `rmListBatchBody(false)` 约 12.0KB（永不可达）。
- 另外回收站分支里 `adgod_p` 恒为空（`[ "$ADGOD_TRASH" != 1 ]` 为假），连带 `-P 4` 能力探测也是死代码。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `prelude(boolean trash)`：
  - `adgod_rm_list` 只生成该变体可达的删除分支：回收站使用 `trashCoreFunctions() + trashMoveBatchBody()`，非回收站使用 `rmListBatchBody(false)`；预估分支保留在两边（非回收站带 `$adgod_p`，回收站不带，与旧行为一致）。
  - 非回收站变体无条件计算 `adgod_p`/`-P 4` 探测；回收站变体不再生成该探测与 `ADGOD_TRASH` 判断。函数名、`adgod_l/adgod_r` 约定与统计/回退口径不变。
- 测试 `tools/test_cleanup_perf.py` 新增 `test_round275_rm_list_specialized_per_trash_variant`：
  - 静态断言两种配置的 `script`/`estimate`/`delete` 脚本不再含 `if [ "$ADGOD_TRASH"`，非回收站变体含 `adgod_mf="$ADGOD_RM_TMP/meta.$$"`/`-P 4` 不含 `adgod_trash_move_locked_b64`，回收站变体反之；单项脚本上限 46KB/86KB。
  - 动态验证非回收站直接删除（不入回收站）、回收站入索引（V2 原路径 Base64 匹配）、预估不删除且 `STAT` 正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 185、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（真实 `Cleaner.java` 导出，前后对比）：`回收站=0` 每项脚本 56,290→43,568 / 57,977→45,255（-12,722 字节，约 -22%）；`回收站=1` 每项 95,988→84,003 / 97,675→85,690（-11,985 字节，约 -12%）；`trash1`/`thumbclean`/`empty` 同等幅度。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 276 轮候选：`adgod_rmdir_list`/`adgod_mv_list` 同样按模式特化（勾选/预估里 `WHITE_SKIP_CASE` 等大块仅在需要时注入）；或看 `ADGOD_EST` 在回收站变体中的可达性；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 276 轮（2026-12-19）— 主题 Cleaner：白名单保护块只注入 trash1 脚本（每脚本再省约 27.5KB）

### 调研

- `WHITE_SKIP_CASE`（大小写/符号链接规范化 + 白名单前缀匹配）约 4.5KB。它被 `SKIP_CASE` 与 `adgod_rmdir_list` 两个 worker 各嵌入一次、`SKIP_CASE` 又在 `adgod_rm_list` 的预估/删除 worker 与 `trashMoveBatchBody` 各出现一次，单脚本重复 4~6 段。
- 整个引擎只有 `trashScript`（任务 `trash1`）会在运行时把 `ADGOD_WHITE_LIST` 指向白名单文件；其他所有脚本由 `prelude` 固定 `ADGOD_WHITE_LIST=''`，`if [ -n "$ADGOD_WHITE_LIST" ]` 永不成立，这段代码只被解析执行判断。`emptyDirScript` 的 worker 同样恒为空（`ADGOD_WHITE_LIST` 从未在该任务赋值）。
- 白名单相关回归（大小写、符号链接别名、目录缓存、大写回退等）全部走 `trash1`，非 trash1 任务没有白名单语义依赖。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 拆分 `SKIP_CASE_CORE`（不含白名单）与 `SKIP_CASE = SKIP_CASE_CORE + WHITE_SKIP_CASE`；新增 `skipCase(boolean white)`、`whiteSkip(boolean white)`。
  - `prelude(boolean trash, boolean white)`、`preludeForBatch(trash, white)`、`rmListBatchBody(estimate, white)`、`rmListDeleteBody(white)`、`trashMoveBatchBody(white)` 按 `white` 决定是否嵌入白名单块；`adgod_rmdir_list` 两个 worker 改用 `whiteSkip(white)`。
  - `scriptFor`：`white = "trash1".equals(id)`；`batchScriptFor`：仅当批次包含 `trash1` 时 `white=true`；`deleteSelectedScript` 传 `white=false`。
  - `emptyDirScript` worker 去掉无意义的 `WHITE_SKIP_CASE`（该任务从不设置白名单）。
  - `trashDirClimbWorker`（仅 trash1 使用）保持 `WHITE_SKIP_CASE` 不变。
- 测试 `tools/test_cleanup_perf.py` 新增 `test_round276_whitelist_block_only_for_trash1`：
  - 两种回收站配置下：`trash1`（script/estimate）保留白名单元数据与块，scan/empty/emptydir/thumbclean/logcat/app 及 estimate/scanlist/delete 均不含 `adgod_wmode`/`adgod_fc_dir=`，`ADGOD_WHITE_LIST` 仅剩 prelude 的空值赋值 2 处；批量仅含 trash1 时注入白名单块。
  - 脚本上限：`回收站=0` scan < 18KB、`回收站=1` scan < 59KB、两任务批脚本 < 62KB。
  - 行为：trash1 仍保护白名单目录并移动其余文件（STAT=2|0，含清空变空目录）；`empty` 对白名单目录内空文件的行为与改动前一致（不读白名单）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 186、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（真实 `Cleaner.java` 导出，第 275 轮后 → 本轮）：`回收站=0` 单项 45,255→17,752（-27,503，约 -61%）；`回收站=1` 单项 85,690→58,187（-27,503，约 -32%）；`trash1` 保持 49,913 / 90,348（白名单块完整保留）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 277 轮候选：`adgod_mv_list`（仅 guilei/mover 使用，约 3.3KB）与 `adgod_scan_flush`/`adgod_countv` 等按任务裁剪；`adgod_rm_list` 预估/删除两个 worker（各约 10KB）可评估只在 `ADGOD_EST` 可达的脚本里保留预估分支；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 277 轮（2026-12-19）— 主题 Cleaner：按任务裁剪 `adgod_rmdir_list` / `adgod_mv_list` 前奏定义

### 调研

- 前两轮把脚本前奏按回收站/白名单变体裁剪后，剩余重复主要来自"只有少数任务调用的公共函数"：`adgod_rmdir_list`（约 2.9KB）只被 `empty`/`emptydir`/`trash1` 调用，`adgod_mv_list`（约 3.3KB）只被 `guilei`/`mover`（`sortScript`）调用；其余 15+ 任务以及勾选删除/扫描脚本都完全不用它们，却每份脚本都携带定义（勾选删除脚本也带两份约 6.2KB 死载荷）。
- `adgod_rmdir_list` 与 `adgod_mv_list` 在 `prelude` 末尾按固定顺序紧邻输出，可确定性地按定义头标记裁剪，不需要改动各函数主体。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `prelude(boolean trash, boolean white)` 改名为 `preludeCore`；新增 `prelude(trash, white, rmdir, mv)` 调用 `preludeCore` 后按需裁剪 `adgod_rmdir_list() {`/`adgod_mv_list() {` 定义（新增 `dropDefinition(script, from, to)`）。
  - 新增 `needsRmdirList(List)`（`empty`/`emptydir`/`trash1`）与 `needsMvList(List)`（`guilei`/`mover`）。
  - `scriptFor`：`rmdir = empty|emptydir|trash1`、`mv = guilei|mover`；`batchScriptFor`/`preludeForBatch` 按批次内任务集合取并集；`deleteSelectedScript` 用 `prelude(trash, false, false, false)`（勾选删除脚本不调用两者）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round277_prune_rmdir_and_mv_list_per_task`：两种回收站配置下逐任务断言 rmdir/mv 定义出现或缺失（含 estimate、scanlist、delete、批量并集）；体积上限 memtrim<10.5KB、scan<12.5KB（回收站=0）/52KB+（回收站=1）；动态验证 `guilei` 仍按规则移动、`empty` 仍删空目录、`emptydir` 仍删深层空目录。
  - 更新 `test_round233_delete_selected_reuses_append_fd_for_rm_list` 一处断言：旧字符串误命中 `adgod_mv_list` worker 的同名片段，改为断言真正的 `adgod_del_item` FD 6 写入语句（本轮裁剪后暴露，非行为回归）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 187、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（真实 `Cleaner.java` 导出，第 276 轮后 → 本轮）：`回收站=0` scan 17,752→11,613、memtrim 16,065→9,926（相对第 273 轮前 56,290 已 -82%）；`回收站=1` scan 58,187→52,048、memtrim 56,500→50,361；guilei/mover 保留 mv 定义、empty/emptydir/trash1 保留 rmdir 定义。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 278 轮候选：`adgod_rm_list` 的预估分支在非预估脚本中不可达（再约 3.2KB/脚本）；`prelude` 中 `uniqueMvFunction()`/`adgod_scan_flush`/`adgod_countv` 等也可按任务裁剪；`trash` 模式脚本仍内嵌两份 `trashCoreFunctions`（顶层 + worker），可评估把函数库写入私有目录文件后 source 去重；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 278 轮（2026-12-19）— 主题 Cleaner：预估分支只注入可能以 ADGOD_EST=1 运行的脚本

### 调研

- 第 277 轮把 `adgod_rmdir_list`/`adgod_mv_list` 按任务裁剪后，剩余最大死载荷是三个列表函数里的 `ADGOD_EST=1` 预估分支：`adgod_rm_list` 的预估 worker（内嵌 `rmListBatchBody(true)`，约 2.1KB）、`adgod_rmdir_list` 的计数 worker（约 0.25KB）、`adgod_mv_list` 的 `adgod_countv` 分支。
- `scriptFor` 里只有 `estimate || reportOnly`（分析任务与勾选删除任务）的脚本会写 `ADGOD_EST=1`；其余执行脚本在 body 前固定写 `ADGOD_EST=0`，`batchScriptFor`（`preludeForBatch`）与 `deleteSelectedScript` 同样固定 0。这些执行脚本永远走不到预估分支，却仍携带并解析它们（trash1 回收站变体因白名单块更大，单脚本约 15KB）。
- 预估脚本（`estimate` 与 `reportOnly`）的 `ADGOD_EST=1` 分支仍全部保留，语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `preludeCore(trash, white, est)` 与 `prelude(trash, white, rmdir, mv, est)` 新增 `est` 参数；`est=true` 时保留 `adgod_rm_list`/`adgod_rmdir_list`/`adgod_mv_list` 三处 `if [ "$ADGOD_EST" = 1 ]` 预估分支，`est=false` 时整段不注入。
  - `scriptFor`：`est = estimate || reportOnly`，分别传 `est=true`（`prelude(false, ...)` + `ADGOD_EST=1`）与 `est=false`。
  - `preludeForBatch`、`deleteSelectedScript` 传入 `est=false`（两者脚本体固定 `ADGOD_EST=0`）。
- 测试 `tools/test_cleanup_perf.py` 新增 `test_round278_estimate_branch_only_in_estimate_scripts`：
  - 两种回收站配置下：全部执行任务脚本（含 empty/emptydir/trash1/guilei/mover）与批量、勾选删除脚本均不含三处预估分支标记且含 `ADGOD_EST=0; ADGOD_TAG=''; `；分析任务（dupscan/apkclean/oldfile/bigfiles）脚本保留 `adgod_rm_list` 预估分支；`estimate` 脚本按其所需定义保留对应预估分支。
  - 体积上限：`回收站=0` scan < 9.5KB、memtrim < 7.8KB、trash1 < 33KB、三任务批 < 12KB；`回收站=1` scan < 50.5KB、trash1 < 73.5KB。
  - 行为：`estimate guilei` 只统计不移动（STAT=3|0，源文件保留、目标目录不创建）；`script guilei` 正常移动。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 188、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（真实 `Cleaner.java` 导出，第 277 轮后 → 本轮）：`回收站=0` scan 11,613→9,211、memtrim 9,926→7,524、trash1 46,660→31,724（-14,936，含白名单预估 worker）、guilei 13,065→10,563；`回收站=1` scan 52,048→49,655、trash1 87,095→72,168；三任务批 14,195→11,793（`回收站=0`）；estimate 脚本不变（scan 11,681、trash1 46,728）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 279 轮候选：任务体内 `if [ "$ADGOD_EST" = 1 ]` 分支在固定 `ADGOD_EST=0` 的执行脚本与批处理里同样不可达（scan/memtrim/app/system/wx/qq/dy/sjk/dbvacuum 等都有），可按 est 裁剪任务体；`adgod_countv`/`adgod_sum_count`/`uniqueMvFunction` 定义可按任务裁剪；`trash` 模式脚本仍内嵌两份 `trashCoreFunctions`（顶层 + worker），可评估文件 source 去重；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 279 轮（2026-12-19）— 主题 Cleaner：任务体按 est 只生成可达分支

### 调研

- 第 278 轮把前奏里的 `ADGOD_EST` 分支按 `est` 裁剪后，任务体内还剩 9 处运行时 `if [ "$ADGOD_EST" = 1 ]` 分派：`trash1`（空目录清理的预估/爬升 worker 分派）、`logcat`（logcat -c 清缓冲）、`f2fs`（TRIM/GC）、`dex2`（包列表预估 vs 编译）、`sjk`（数据库数预估 vs xargs 优化 worker）、`guilei`/`mover`（mkdir+mv vs 计数）、`dbvacuum`（预估计数 vs integrity_check+VACUUM）、`memtrim`（drop_caches）、`emptydir`（预估 rmdir_list vs 爬升 worker）。
- `scriptFor` 里执行脚本恒 `ADGOD_EST=0`、预估/分析/勾选脚本恒 `ADGOD_EST=1`，batch 恒 0；因此每类脚本只生成实际可达的一支即可，预估脚本可省掉执行 worker（`trash1` 的 `trashDirClimbWorker` 约 5KB，`emptydir`/`sjk`/`f2fs`/`dbvacuum` 各约 1KB），执行脚本去掉预估小分叉。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `scriptBody(c, id, cfgCache, est)` 新增 `est` 参数；`scriptFor` 先算 `est = estimate || reportOnly` 再生成 body；`batchScriptFor` 传 `false`。
  - 9 个生成器按 `est` 只输出可达分支：`trashScript`、`logcatScript`、`fstrimScript`、`dex2Script`、`dbScript`、`sortScript`、`dbVacuum`、`memTrimScript`、`emptyDirScript`（`est=true` 时跳过 worker/mkdir/mv/系统操作，`est=false` 时跳过预估输出分支）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round279_task_body_est_branch_pruned_per_mode`：两种回收站配置下逐任务断言执行脚本只含执行标记、预估脚本只含预估标记（含 guilei/mover 的 mkdir/mv 与计数分支），批处理只含执行分支；体积上限（estimate trash1 < 42KB、emptydir < 13.5KB、sjk < 10.5KB、f2fs < 9.8KB、dbvacuum < 10.2KB、memtrim < 9.7KB、script dex2 < 8.5KB）；动态验证 estimate logcat 只计数不删、script logcat 删除、estimate memtrim/emptydir 无副作用且计数正确。
  - 更新 `tools/test_core_logic.py::test_round196_batch_script_generation_shares_config_reads` 的签名断言（第 279 轮新签名 `scriptBody(c, id, cfgCache, est)` / `scriptBody(c, id, cfgCache, false)`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 189、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（`回收站=0`，第 278 轮后 → 本轮）：estimate trash1 46,728→41,649（-5,079）、estimate emptydir 14,278→13,177、estimate sjk 11,217→10,360、estimate f2fs 10,524→9,561、estimate dbvacuum 11,096→10,058、estimate memtrim 9,994→9,553、script dex2 8,699→8,407、script memtrim 7,524→7,448；`trash=1` 对等缩小。
- 所有任务 script/estimate 导出脚本经 `sh -n` 语法检查通过（两种回收站配置 × 27 任务）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 280 轮候选：`adgod_countv`/`adgod_sum_count`/`uniqueMvFunction` 前奏定义按任务裁剪（仅 sjk/guilei/mover 等使用）；`trash` 模式脚本仍内嵌两份 `trashCoreFunctions`（顶层 + worker），可评估私有目录文件 source 去重（约 20KB+）；分析/勾选任务前奏仅走 `adgod_rm_list` 预估分支，可进一步裁剪 execute worker（`rmListDeleteBody` 约 10KB）与 `trashCoreFunctions`/`uniqueMvFunction` 等不可达定义；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 280 轮（2026-12-19）— 主题 Cleaner：预估/分析脚本去掉不可达的执行 worker

### 调研

- 第 278/279 轮把预估分叉裁剪到前奏与任务体后，`est=true` 脚本（`estimate` 与分析/勾选任务）里 `adgod_rm_list`/`adgod_rmdir_list`/`adgod_mv_list` 仍同时携带 `if [ "$ADGOD_EST" = 1 ]; then <预估>; return 0; fi;` 之后的整套执行 worker：`rmListBatchBody(false)` 的删除 worker（约 4.5KB）、`adgod_rmdir_list` 的 rmdir 爬升 worker（约 3.5KB）、`adgod_mv_list` 的移动 worker（约 3KB，含内嵌 `uniqueMvFunction`）。
- 但 est 脚本在调用任何函数前就固定 `ADGOD_EST=1`，三个函数的预估分支都以 `return 0` 结束，执行 worker 永不可达；`uniqueMvFunction()` 定义只被这些执行 worker 与 `sortScript` 非预估分支调用，est 脚本也无需定义。
- 因此 est 前奏只注入各自预估 worker，执行前奏保持原样（第 280 轮前已有全部回归覆盖执行路径）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `preludeCore(trash, white, est)`：`est=true` 时 `adgod_unique_dest` 不再定义；`adgod_rm_list` 只输出预估 worker + `return 0`（不再包 `if [ "$ADGOD_EST" = 1 ]` 也不再追加执行 worker）；`adgod_rmdir_list` 只输出计数 worker + 求和 + `return 0`；`adgod_mv_list` 只输出 `adgod_countv` 计数 + `return 0`。`est=false` 分支行为不变。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round280_estimate_scripts_drop_execute_workers`：两种回收站配置下 `estimate`（trash1/scan/empty/emptydir/guilei/mover/logcat/sjk）与分析/勾选脚本（dupscan/apkclean/oldfile/cachetop/brokenlink）均不含删除/rmdir/mv 执行 worker 与 `adgod_unique_dest() {` 定义且保留 `ADGOD_EST=1; ADGOD_TAG='[分析] '; `；执行脚本、批处理、勾选删除脚本仍保留各自 worker；体积上限 estimate scan < 7.2KB、trash1 < 20KB、emptydir < 6.6KB、guilei < 6KB、dupscan < 8.3KB；动态验证 estimate scan 只计数不删、script scan 删除。
  - 更新两处旧断言：`test_round275_rm_list_specialized_per_trash_variant`（estimate scan 改为断言不含删除 worker、含预估 worker）、`test_round278_estimate_branch_only_in_estimate_scripts`（est 标记改为 `= 1 ]; then while IFS= read -r adgod_sz; do f=$1; shift;`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 190、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 279 轮后 → 本轮）：estimate trash1 41,649→19,209（-22,440，约 -54%）；estimate scan 11,681→7,043；estimate emptydir 13,177→6,453；estimate guilei 13,552→5,823；estimate mover 13,563→5,834；estimate sjk 10,360→5,722；estimate f2fs 9,561→4,923；estimate dbvacuum 10,058→5,420；estimate memtrim 9,553→4,915；estimate dex2 10,565→5,927；estimate logcat 10,401→5,763。执行脚本不变。
- 所有任务 script/estimate 导出脚本经 `sh -n` 语法检查通过（两种回收站配置 × 27 任务）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 281 轮候选：执行脚本前奏里 `adgod_countv`/`adgod_sum_count`/`findPrintfProbeFunction` 等定义按任务裁剪；`trash` 模式脚本仍内嵌两份 `trashCoreFunctions`（顶层 + worker 内嵌，约 20KB+），可评估把函数定义写入 `$T` 私有文件后由 worker `.` source 去重（需核实 mksh/toybox sh 兼容与 FD 限制）；`adgod_rm_list` 预估 worker 的 `rmListBatchBody(true)` 里也内嵌 `skipCase(white)`（trash1 预估约 4.5KB 白名单块，可评估白名单仅用规范化前缀较简化版）；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 281 轮（2026-12-19）— 主题 Cleaner：回收站核心函数库文件共享，去掉第二份内嵌（每脚本约 -19KB）

### 调研

- `回收站=1` 时每个脚本前奏同时内嵌两份 `trashCoreFunctions()`（约 22KB/份）：一份顶层定义，一份塞进 `adgod_rm_list` 的 `xargs -0 -n 256 sh -c '<函数库 + trashMoveBatchBody>'` 移动 worker（子 `sh` 不继承父 shell 函数）。`trash=1` 脚本因此比 `trash=0` 多约 40KB，批处理脚本同样重复携带。
- 移动 worker 是串行 xargs（回收站为索引一致性不做并行），改法是把函数库文本写入一个临时文件，顶层 shell 与 worker 都 `.` source 该文件，脚本只内嵌一份文本。
- 兼容性：mksh/toybox sh 均支持 `. 文件` 与变量 `export`；未用 `export -f`。worker 通过环境变量 `ADGOD_TRASH_LIB` 取路径。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `trashLibPrelude()`：把 `trashCoreFunctions()` 用单引号字面量写入 `ADGOD_TRASH_LIB=/data/local/tmp/.adgod-tl.$$`（写入前 `rm -f` 避免被预置符号链接跟随；失败回退 `/tmp/.adgod-tl.$$`），`export ADGOD_TRASH_LIB` 后 source；source 前检查可读否则报错退出（fail-closed）。
  - `preludeCore` 的 `trash=true` 分支改用 `trashLibPrelude()`。
  - `adgod_rm_list` 的回收站 worker 改为 `ADGOD_TRASH_WORKER=1` + `. "$ADGOD_TRASH_LIB" 2>/dev/null || exit 1;` + `trashMoveBatchBody(white)`，不再内嵌函数库。
  - `adgod_cleanup_work` 末尾仅在非 worker（`ADGOD_TRASH_WORKER` 未设）时删除 `$ADGOD_TRASH_LIB`，避免首个 worker 退出就删掉后续批次要 source 的库文件；EXIT trap 在顶层脚本结束时清理。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round281_trash_core_functions_shared_via_lib_file`：`回收站=1` 下 scan/trash1/empty 脚本 `adgod_lock_index() {` 恰好 1 次、含 `ADGOD_TRASH_LIB`/`ADGOD_TRASH_WORKER=1`/source 语句，`回收站=0` 不含；体积上限 scan < 31KB、trash1 < 53.5KB、batch < 40KB；动态验证回收站移动仍写 `ADGOD_TRASH_V2` 索引、`$T` 外无 `.adgod-tl.*` 残留，批量两任务在子 shell 间共享库文件均成功移动。
  - 更新 5 处旧静态断言以适配函数库单引号包裹（`'\''` 还原后断言，不修改执行脚本）：`test_round228_pair_b64_merges_padding_and_second_path_write`、`test_round238_index_drop_record_rewrite_reuses_append_fd`、`test_round240_b64_output_single_read_when_nowrap`、`test_round241_large_line_counts_use_single_wc`、`test_round274_batch_script_shares_single_prelude`（批量共享倍数断言 5→4）；`tools/test_core_logic.py::test_trash_mode_selection_delete_skips_size_probe` 中 `adgod_disp() {` 出现次数 2→1。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 191、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（`回收站=1`，第 280 轮后 → 本轮）：scan 49,655→30,429、trash1 72,084→52,858、empty 52,316→33,090、emptydir 51,421→32,195、三任务批 52,189→32,963、batch(scan+empty+guilei) 59,048→39,822；`回收站=0` 不变。
- 所有任务 script/estimate 导出脚本经 `sh -n` 语法检查通过（两种回收站配置 × 27 任务）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 282 轮候选：回收站核心库里只被恢复/清空入口使用的函数（`adgod_consume`、restore 相关）仍全在 `trashCoreFunctions`，可拆分为移动必需子集给 prelude、完整集给恢复/清空脚本；执行脚本前奏里 `adgod_countv`/`adgod_sum_count`/`findPrintfProbeFunction` 等定义按任务裁剪；勾选删除/扫描脚本（`selectionProtocolFunctions`）也有大量重复定义可按任务裁剪；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 282 轮（2026-12-19）— 主题 Cleaner：勾选协议函数库文件共享（scanlist/delete 每份 -6.4KB）

### 调研

- `scanListScript`（分析/勾选任务的候选复验脚本）在 `回收站=0` 时约 16~20KB，其中 `selectionProtocolFunctions()`（约 6.4KB：Base64 编解码、`adgod_emit_item`/`adgod_decode_item`、batch 优化等）重复出现两次：顶层一次，`selectionWorker()` 的 `xargs sh -c`（以及 `corpseBatchBody`、`cacheTopBatchBody` 两个 worker）又各自内嵌一份。`deleteSelectedScript` 又内嵌整份 `scanListScript`，同一份重复再次带入。
- 第 281 轮的库文件方案（写入临时文件后 source）同样适用：`selectionTmpInit()` 已创建 `$T` 并 `trap 'rm -rf "$T"' EXIT`，把协议函数写入 `$T/.selib` 后顶层与 worker 都 source 即可，退出自动清理。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `selectionLibPrelude()`：把 `selectionProtocolFunctions()` 写入 `$T/.selib`，`export ADGOD_SEL_LIB` 后 source；写入/加载失败 fail-closed 退出。
  - `scanListScript` 改用 `selectionLibPrelude()` 替代顶层内嵌 `selectionProtocolFunctions()`。
  - `selectionWorker()`、`corpseBatchBody` worker、`cacheTopBatchBody` worker 开头改为 `. "$ADGOD_SEL_LIB" 2>/dev/null || exit 1;`，不再各自内嵌协议函数。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round282_selection_protocol_shared_via_lib_file`：7 个勾选/分析任务的 scanlist 与两种回收站配置下的 delete 脚本中 `adgod_b64_canon() {`/`adgod_emit_item() {` 只 1 份（回收站=1 delete 因 trashCoreFunctions 自带 canon 为 2）、含 `ADGOD_SEL_LIB` 与 worker source 语句；体积上限 scanlist apkclean < 12.5KB、dupscan < 14KB、cachetop < 10KB、delete apkclean < 27.5KB、delete dupscan < 29KB；动态验证带空格/换行文件名仍能正确列出并只删勾选项。
  - 更新 `test_round240_b64_output_single_read_when_nowrap` 的 scanlist 静态断言（还原单引号库串后再断言，不改执行脚本）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 192、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 281 轮后 → 本轮）：scanlist apkclean 18,515→12,126、dupscan 20,053→13,664、oldfile 19,269→12,880、cachetop 16,173→9,784、brokenlink 18,366→11,977；delete apkclean 33,440→27,051（`回收站=0`）/ 51,607→45,218（`回收站=1`）；delete dupscan 34,960→28,571。
- 所有任务 script/estimate/scanlist/delete 导出脚本经 `sh -n` 语法检查通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 283 轮候选：`trashCoreFunctions` 拆分移动必需子集（prelude 只带移动/索引追加函数，恢复/清空脚本单独带完整集）可再省数 KB；`deleteSelectedScript` 非回收站 batchSize 分支的 `base64DecodeFunction`/`adgod_read_var` 与勾选协议库重名可评估复用（需保证父 shell 可用）；执行前奏按任务的 `adgod_countv`/`adgod_sum_count` 等裁剪；也可转向玻璃渲染/定时后台/UI 主题轮换。

## 第 283 轮（2026-12-19）— 主题 Cleaner：前奏通用辅助定义按实际引用裁剪

### 调研

- 第 276~282 轮把列表函数与协议函数按模式/任务裁剪后，前奏里剩余约 6~7KB 的通用辅助定义（`adgod_line_count`、`adgod_disp`、`adgod_unique_dest`、`adgod_pf`、`ADGOD_TAB`、`adgod_sumv`、`adgod_timeout`、`adgod_deadline_hit`、`adgod_progress_flush`、`adgod_scan_flush`、`adgod_countv`、`adgod_sum_count`、`adgod_rm_list` 约 4.1KB）仍然无条件注入所有任务。实际上 f2fs/memtrim/guilei(无规则)/dex2/sjk 等任务从不调用 `adgod_rm_list`，delete 脚本只用 `adgod_line_count`/`adgod_pf`/`ADGOD_TAB`，分析脚本也只引用少数辅助。
- 任务体与函数之间的引用是静态可判定的（Java 侧生成 body 文本后按标识符边界查找），可用不动点算法：一个定义只在其主标识符（`adgod_disp` 额外含共享变量 `ADGOD_LF`/`ADGOD_CR`）被 consumer（任务体/批处理体）或其它保留定义引用时才保留。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `pruneHelpers(p, consumer, trash)`、`containsIdent`/`isIdentChar`/`refsIdent`：在 `prelude(...)` 末尾按定义标记计算各辅助段范围，按引用不动点裁剪后重组；`prelude`/`preludeForBatch` 新增 consumer 参数，`scriptFor` 传任务体、`batchScriptFor` 传拼接后的批量体、`deleteSelectedScript` 先构建任务体再拼接裁剪后的前奏。
  - 安全边界：`回收站=1` 时 `adgod_line_count`/`adgod_disp` 在函数库串内（单引号包裹）不做顶层裁剪；定义顺序异常时保守返回原前奏；`adgod_disp` 段同时提供 `ADGOD_LF`/`ADGOD_CR`，白名单匹配 worker 引用其中任一即保留（本轮实测踩到，已由回归拦截并修正）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round283_prune_unused_helper_definitions_per_script`：两种回收站配置下 memtrim/f2fs/guilei/mover 无 `adgod_rm_list` 等未用定义，dex2 保留 `adgod_timeout`、sjk 保留 `adgod_countv`、empty 保留 `adgod_rmdir_list` 但不带 `adgod_unique_dest`，delete 脚本只留 `line_count`/`pf`/`tab`，corpse/dupscan 只留各自引用，批量取并集；体积上限（memtrim < 800、f2fs < 1.4KB、emptydir < 2.7KB、guilei < 900、scan < 7.6KB、delete < 24KB、`回收站=1` scan < 30KB、trash1 < 42KB）；动态验证 estimate memtrim 与 empty 清理仍正常。
  - 更新旧静态断言：`test_rmdir_and_mv_list_set_global_count_without_subshell`（改用有规则配置的 empty/guilei 与 estimate trash1）、`test_round275`（delete 脚本不再携带 `adgod_rm_list` 执行 worker）、`test_round277`（trash1/emptydir 执行脚本不再带 `adgod_rmdir_list` 定义，预估仍带）、`test_round278`（apkclean 保留预估 rm worker，dupscan/oldfile/bigfiles 裁剪；guilei/mover 需规则才保留 mv 预估分支）、`test_round280`（empty 不再带 `adgod_unique_dest`，delete 不带删除 worker）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 193、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 282 轮后 → 本轮，`回收站=0`）：memtrim 7,448→676、f2fs 7,970→1,198、emptydir 10,977→2,407、guilei(无规则) 10,563→638、dex2 8,407→1,997、sjk 8,647→2,364、trash1 31,640→19,983、scan 9,211→7,358、logcat 8,126→6,043、delete apkclean 27,051→20,918、batch(scan+memtrim+logcat) 11,682→9,829；`回收站=1`：memtrim 28,666→21,476、empty 33,090→31,461、delete apkclean 45,218→38,274、batch 32,963→31,349。
- 所有任务 script/estimate/scanlist/delete 导出脚本经 `sh -n` 语法检查通过（两种回收站配置 × 28 模式）。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 284 轮候选：`trashCoreFunctions` 按恢复/清空 vs 仅移动拆分（prelude 回收站脚本与恢复/清空脚本共用同一大库，恢复/清空特有函数可拆出）；`adgod_rm_list` 执行 worker 的 `rmListDeleteBody` 仍占约 4KB×2（est/execute），可评估更紧的内嵌；`runAllScript` 的 batch 任务每项还可能带重复 `adgod_pf` 等；也可转向玻璃 GPU 渲染/定时后台/UI 动效轮换（OPTIMIZE-LOG 已连续多轮 Cleaner，考虑换主题）。

## 第 284 轮（2026-12-20）— 主题 Cleaner：回收站函数库按移动需求拆分 + 删除零引用死函数

### 调研

- 第 283 轮后回收站脚本仍整体内嵌 `trashCoreFunctions()`（约 20KB）：包含索引追加/回滚（`adgod_index_append_open/close`、`adgod_index_append_locked`、`adgod_index_drop_and_reopen_locked`、`adgod_index_drop_record_locked`）与移动核心（`adgod_trash_move_locked`、`adgod_trash_move_locked_b64`，合计约 3.4KB）。这些只被 `adgod_rm_list` 的移动 worker、勾选删除脚本与批量移动体调用；`回收站=1` 下的 memtrim/f2fs/dex2/sjk/emptydir/guilei/mover、恢复/清空/列表脚本都**不移动文件**，却每份都携带。
- 另有零引用死函数：`adgod_disp()`（显示清洗已内联，只剩共享变量 `ADGOD_LF`/`ADGOD_CR` 仍有引用）和 `adgod_trash_move()`（只做 锁→`adgod_trash_move_locked`→解锁 的包装，已无调用方；调用方直接用同样三步）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashCoreFunctions()` 拆出 `trashMoveFunctions()`（`adgod_index_append_open/close`、`adgod_index_append_locked`、`adgod_index_drop_and_reopen_locked`、`adgod_index_drop_record_locked`、`adgod_trash_move_locked`、`adgod_trash_move_locked_b64`）。
  - `preludeCore(...)` 新增 `moveLib` 参数；`prelude(...)` 用 `containsIdent` 检查 consumer（任务体）是否引用 `adgod_rm_list`/`adgod_scan_flush`/`adgod_trash_move_locked(_b64)`/`adgod_index_append_open/close`，只有需要时才把 `trashMoveFunctions()` 拼进 `trashLibPrelude`；仅移动函数库文件共享机制不变（仍单份写入 `$ADGOD_TRASH_LIB`）。
  - `adgod_index_key()` 从核心库移入 `trashConsumeFunction()`（只有恢复/清空/列表消费路径使用）。
  - 删除零引用的 `adgod_disp()` 包装（`displayShFunction()` 只保留 `ADGOD_LF`/`ADGOD_CR` 导出）；删除无调用方的 `adgod_trash_move()` 包装。
- 测试：
  - `tools/test_common.py`：`trash_shell_helper(include_move=True)` 默认拼 `trashMoveFunctions()`，可关掉测纯基础库。
  - `tools/test_cleanup_perf.py` 新增 `test_round284_trash_lib_omits_move_functions_and_dead_helpers`：回收站=0 无 `adgod_disp`；回收站=1 的 scan/trash1/empty 仍含完整移动库且无 `adgod_trash_move()`/`adgod_disp`；memtrim/f2fs/dex2/sjk/emptydir/guilei/mover 不含移动函数与 `index_key`、保留锁；勾选删除脚本仍含完整库；helper(include_move=False) 含 `adgod_index_key`/`adgod_consume_index`、无移动函数；体积上限 scan<28.5K、trash1<41K、f2fs<18.2K、memtrim<17.6K、delete<38K、batch<31K；动态验证移动写索引且不含移动库的脚本可直接运行。
  - 更新旧断言：`test_cleanup_perf.py::test_round281...`（tl 不再含移动函数）、`test_code_quality.py`（`adgod_disp` 改为断言 `ADGOD_LF=`/无 `adgod_disp`）、`test_core_logic.py::test_trash_mode_selection_delete_skips_size_probe`（改用 `adgod_lock_index() {` 计数 1 次）、`test_security_safety.py`（SIGKILL/失败回报用 锁→`adgod_trash_move_locked`→解锁 直接组合）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 194、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（回收站=1，第 281 轮后→本轮）：scan 30,429→27,922、trash1 52,858→40,339、empty 33,090→30,568、emptydir 32,195→18,898、memtrim 21,476→17,167、f2fs 17,689、delete apkclean 45,218→37,381、batch(scan+memtrim+logcat) 31,349→30,456；回收站=0：scan 7,412、trash1 19,829、memtrim 730、f2fs 1,252、empty 10,058（不变）。
- 136 份 script/estimate 导出脚本（两种回收站配置 × 34 模式）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 285 轮候选：`回收站=1` 下恢复/清空脚本携带完整 `trashCoreFunctions` + `trashConsumeFunction` + 恢复/删除 worker，仍是最大单份（empty ~30KB）；`trashCoreFunctions` 里只被恢复/清空用的 worker 脚本可再按入口裁；`batch` 仍共享单前奏但每任务体重复 `adgod_pf` 等；或转向玻璃 GPU 渲染/定时后台/UI 动效轮换（已连续第 280~284 轮 Cleaner，可考虑换主题）。

## 第 285 轮（2026-12-20）— 主题 Cleaner：回收站消费函数按模式生成（恢复/清空各去约 12~13KB）

### 调研

- 第 284 轮后，恢复/清空/勾选回收站脚本仍内嵌完整 `adgod_consume_index`（约 29KB，加上核心库合计 44.7KB），但每次调用只用一个模式（`adgod_consume_index restore 1` / `delete 1` / `restore|delete 0`）。函数体同时携带：
  - 恢复快路径：`batchDecodeAwkScript`（1.4KB）+ `restoreWorkerSh`（4.4KB）+ `restoreSecondPassAwkScript`（0.8KB）+ 分块/合并/提交壳 ~3KB；
  - 删除/清空快路径：`batchDecodeAwkScript`（1.4KB）+ `deleteWorkerSh`（1.9KB）+ `deleteSecondPassAwkScript`（0.8KB）+ purge 清理 `purgeSizeWorker`/`purgeOutputAwkScript`（~0.3KB）+ 壳 ~5KB；
  - 慢路径里的 `elif [ "$adgod_mode" = restore ] … else … fi` 两支。
- 调用点模式都是编译期常量（MainActivity 的 恢复全部 / 清空 / 勾选恢复 / 勾选删除），可按模式生成两份互斥的最小函数体。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashConsumeFunction()` 拆成 `trashConsumeCore(boolean restore, boolean delete)` 生成器 + 两个包装：`trashConsumeFunction()`（双模式，测试/兼容用）与 `trashConsumeFunction(boolean restore)`（单模式）。
  - `trashConsumeCore` 按标志拼接：`delete` 才输出 purge 初始化（`adgod_pw`/`exec 6/7/4`）、删除快路径（`adgod_del_fast` 预扫+二段+慢路径外层的 `if [ "$adgod_del_fast" != 1 ]` 包装）与末尾 purge 清理块；`restore` 才输出恢复快路径（`adgod_fast` 预扫、`restoreWorkerSh` 分块、`restoreSecondPassAwkScript` 与快路径内提交）；慢路径 `adgod_mode` 分支按标志生成：单模式时直接 `else <该模式体> fi`，双模式保持原 `elif … else … fi`。
  - 新增 `trashShellFunctions(boolean restore)`；`trashRestoreScript()` 用 `trashShellFunctions(true)`、`trashEmptyScript()` 用 `trashShellFunctions(false)`、`trashSelectedScript(items, restore)` 用 `trashShellFunctions(restore)`。
- 测试：
  - `tools/test_common.py`：`trash_shell_helper` 的 Java 抽取改为同时带入 `trashConsumeFunction()`/`trashConsumeFunction(boolean)`/`trashConsumeCore(boolean,boolean)` 三段（帮助函数仍取双模式完整版）。
  - `tools/test_cleanup_perf.py` 新增 `test_round285_consume_function_split_by_mode`：恢复脚本含恢复 worker/恢复二段 awk/`adgod_rp_marks`，不含删除 worker/purge/`adgod_del_fast`/`已永久删除`；清空脚本含删除 worker/purge/`adgod_purge`，不含恢复快路径/`adgod_rp_marks`/`chunkv=128`/`已恢复`；体积上限 trashrestore<32KB、trashempty<33KB；动态验证恢复两条记录后文件回到原位置且索引清空、清空脚本删除两条记录并清索引。
  - 更新 `test_round273_trash_core_split_omits_consume_on_move_paths`：按模式分别断言恢复/删除快路径标记，体积差阈值 18KB→8KB。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 195、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 284 轮→本轮）：trashrestore 44,706→31,508（-13,198）、trashempty 44,705→32,624（-12,081）、trashSelected(restore=true) 31,849、trashSelected(restore=false) 32,965；trashlist 22,611、任务脚本/delete 脚本不变。
- 139 份导出脚本（trashlist/trashrestore/trashempty + 两种回收站配置 × 34 任务 × script/estimate）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 286 轮候选：`trashCoreFunctions`（15.6KB）里 `adgod_read_var`/`adgod_b64_dec` 等仅恢复/列表路径用到的慢速 Base64 解码可评估按需拆分；恢复/清空脚本仍内嵌两份 `adgod_pair_safe`/`adgod_parent_safe`（worker 各自一份，合计 ~3KB）可考虑 worker 只 source 库文件；`回收站=1` 的 trash1 脚本 40.3KB 仍是最大单份（移动 worker + 规则垃圾体），可分析 trashMoveBatchBody/rmListDeleteBody 内嵌；或转向玻璃 GPU 渲染/定时后台/UI 动效轮换换主题。

## 第 286 轮（2026-12-20）— 主题 Cleaner：worker 内跳过/白名单守卫去重为单次函数定义

### 调研

- 第 285 轮后，`trash1`（规则垃圾清理）脚本仍是白名单逻辑重复最多的一处：`skipCase(white)`（`SKIP_CASE_CORE` ~0.6KB + `WHITE_SKIP_CASE` ~3.9KB）在每个 rm-list worker 里被内嵌两份——`trashMoveBatchBody` / `rmListDeleteBody` / `rmListBatchBody(estimate)` 都分了「批量 stat 对齐分支」与「回退分支」两个循环，各拷一份跳过/白名单代码；`adgod_rmdir_list` 的 execute worker 也同样是两分支各一份 `RMDIR_SKIP_CASE + whiteSkip(white)`。整份 `trash1` 脚本里 `WHITE_SKIP_CASE` 出现 3 份（worker 2 份 + 目录爬升 worker 1 份，共约 11.8KB），`estimate trash1` 同样 3 份。
- 两个分支在同一个 `sh -c` 脚本内（同一 shell 进程），可以用一个函数共享；`WHITE_SKIP_CASE` 内层 `while IFS= read -r adgod_w` 的 `|| continue` 属于内层循环，不能一并改成跳过文件（本轮实测踩到并修正）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `skipCaseFn(white)`/`skipCall()`：把 `skipCase(white)` 转成 worker 顶部单次定义的 `adgod_skipf() { … return 0(跳过)/1(处理); };`，循环处只调用 `adgod_skipf && continue;`。转换用 `skipCaseAsFn()`：外层文件循环的 `continue` 改 `return 0`，并显式恢复 `[ -n "$adgod_w" ] || continue;` 内层循环语义。
  - 新增 `rmdirSkipFn(white)`/`rmdirSkipCall()`：`adgod_rmdir_list` execute worker 的两分支共用 `adgod_skipdir()`。
  - `rmListBatchBody`（estimate）、`rmListDeleteBody`、`trashMoveBatchBody` 均在 worker 顶部定义一次 `adgod_skipf`，两处 `skipCase(white)` 换成 `skipCall()`；`adgod_rmdir_list` execute worker 顶部定义 `adgod_skipdir`，两处换 `rmdirSkipCall()`。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round286_skip_guard_defined_once_per_worker`：两种回收站配置下 trash1/estimate trash1/scan 各只定义 1 次 `adgod_skipf()` 且调用 2 次；`adgod_skipf` 体内保留 `[ -n "$adgod_w" ] || continue;`、只有 1 个 `continue`；empty 只定义/调用 1/2 次 `adgod_skipdir`；体积上限（trash1 回收站1<36.5K、回收站0<16K，estimate<14K，scan<7.1K/27.6K，empty<9.7K/30.2K）；动态验证白名单目录内文件保留、其余 `.tmp` 被清且 `STAT=` 正常。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 196、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 285 轮→本轮）：trash1（回收站=1）40,339→36,005、trash1（回收站=0）19,829→15,495、estimate trash1 18,010→13,676、scan（回收站=1）27,922→27,517、（回收站=0）7,412→7,007、empty（回收站=1）30,568→30,123、（回收站=0）10,058→9,613；batch(trash1,empty) 24,899。
- 139 份导出脚本（trashlist/trashrestore/trashempty + 两种回收站配置 × 34 任务 × script/estimate）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 287 轮候选：`trash1` 里目录爬升 worker（`trashDirClimbWorker`）仍内嵌一份 `WHITE_SKIP_CASE`（~3.9KB）；`回收站=1` 时可让它 source `$ADGOD_TRASH_LIB` 并把 `adgod_skipdir`/白名单守卫放进共享库文件，或改为由父 shell 单次调用（非 xargs）；`adgod_rmdir_list` estimate 分支仍单份内嵌 RMDIR+whiteSkip；`trashCoreFunctions`（15.6KB）里 `adgod_read_var`/`adgod_b64_dec` 等慢速路径可按入口裁剪；或转向玻璃 GPU 渲染/定时后台/UI 动效换主题（Cleaner 已连续第 280~286 轮）。

## 第 287 轮（2026-12-20）— 主题 Cleaner：白名单跳过守卫经 $T/wl.lib 共享（trash1 每份再省约 3.7KB）

### 调研

- 第 286 轮把同一 worker 内两份守卫合并成一次函数定义后，单项 `trash1` 脚本里 `WHITE_SKIP_CASE`（约 3.9KB，随 `adgod_skipf` 函数约 4.4KB）仍被两个**不同**的 `sh -c` worker 各内嵌一份：`adgod_rm_list` 的移动/预估 worker（`trashMoveBatchBody`/`rmListBatchBody`）与目录爬升 worker（`trashDirClimbWorker`），预估脚本里则是 rm_list worker + `adgod_rmdir_list` 预估 worker。两个 worker 都在 `trashScript` 的 `$T`（tmpInit 创建、结尾 `rm -rf "$T"` 清理）生命周期内运行，可经文件共享一份函数定义（第 281/282 轮的库文件方案）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `whiteLibWrite()`：在 `trashScript` 的 `tmpInit()` 后写入 `$T/wl.lib`（`rm -f` 后写字面量 `skipCaseFn(true)`，失败 fail-closed 退出），`ADGOD_WL_LIB="$T/wl.lib"` 并 `export`。
  - 新增 `skipWorkerPrelude(white, wlLib)`：`wlLib` 时只输出 `. "$ADGOD_WL_LIB" 2>/dev/null || exit 1; `，否则仍内嵌 `skipCaseFn(white)`。
  - `rmListBatchBody` / `rmListDeleteBody` / `trashMoveBatchBody` 增加 `wlLib` 参数并用 `skipWorkerPrelude`；`adgod_rmdir_list` 预估 worker 在 `wlLib` 时同样 source 库并用 `adgod_skipf && continue;`；`trashDirClimbWorker(roots, wlLib)` 在 `wlLib` 时 source 库，守卫改为内联 `RMDIR_SKIP_CASE`（去掉 continue）+ `adgod_skipf || adgod_protected=0`。
  - `prelude`/`preludeCore` 增加 `wlLib` 参数；`scriptFor` 对单项任务传 `white`（仅 trash1），`preludeForBatch`/`deleteSelectedScript` 传 `false`（批量共享前奏与勾选脚本保持内嵌单份，避免跨任务子 shell 依赖）；`scriptBody`/`trashScript` 增加 `wlLib` 参数并在批量路径传 `false`（批量不写无用库）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round287_white_skip_lib_shared_via_temp_file`：两种回收站配置下单项 trash1（执行/预估）写 `$T/wl.lib` 并导出 `ADGOD_WL_LIB`、`adgod_skipf() { ` 只 1 份、worker source 至少 2 处、爬升 worker 用 `adgod_skipf || adgod_protected=0`；scan/empty/memtrim 与 batch(trash1,empty) 不含 `ADGOD_WL_LIB` 且 batch 仍 1 份内嵌函数；体积上限 trash1 回收站0<12K、estimate<10.2K、回收站1<32.5K；动态验证白名单保护仍生效且运行后 `$T` 无 `.adgod.*` 残留。
  - 适配旧断言：`test_round231_whitelist_caches_lowercase_real_directory`（摘取 `adgod_skipf()` 函数体并把 harness 改为调用函数；`continue`→`return 0`）、`test_round286_skip_guard_defined_once_per_worker`（预估脚本 rm_list×2 + rmdir 预估×1 共 3 处调用）、`test_core_logic.py::test_round196`（scriptBody/trashScript 新签名）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 197、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 286 轮→本轮）：trash1（回收站=1）36,005→32,303、trash1（回收站=0）15,495→11,793、estimate trash1 13,676→10,022；scan/empty/batch 不变（batch(trash1,empty) 24,899）。
- 139 份导出脚本（trashlist/trashrestore/trashempty + 两种回收站配置 × 34 任务 × script/estimate）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 288 轮候选：批量共享前奏含 trash1 时仍内嵌完整白名单守卫（batch(trash1,empty) 24.9KB），可在批次开头统一写一次 wl.lib（不依赖各任务 `$T`，用 /data/local/tmp 临时文件 + trap 清理）供批次内所有 worker source；`trashCoreFunctions`（15.6KB）里 `adgod_read_var`/`adgod_b64_dec` 等慢速解码可按入口裁剪；或转向玻璃 GPU 渲染/定时后台/UI 动效轮换（Cleaner 已连续第 280~287 轮）。

## 第 288 轮（2026-12-20）— 主题 Cleaner：白名单跳过库前奏统一写入（批量含 trash1 每份再省约 3.4KB）

### 调研

- 第 287 轮把单项 trash1 的白名单跳过守卫写入 `$T/wl.lib`，但批量共享前奏（`preludeForBatch`）仍传 `wlLib=false`，含 trash1 的批量脚本（一键批量清理常见组合）仍内嵌一份完整白名单守卫（约 4.4KB）；且 `$T` 由各任务体创建/删除，批量共享前奏在任务子 shell 之外的时刻才能写入，不能沿用 `$T` 路径。
- 回收站脚本已有 `trashLibPrelude()`（写 `/data/local/tmp/.adgod-tl.$$` + /tmp 回退，失败 fail-closed）与 `adgod_cleanup_work` EXIT trap 清理；非回收站脚本无清理 trap（`scanListScript` 等独立脚本除外）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `whiteLibPrelude()`（替换第 287 轮的 `whiteLibWrite()`）：在前奏把 `skipCaseFn(true)` 写入 `/data/local/tmp/.adgod-wl.$$`（`rm -f` 后写字面量，失败回退 `/tmp/.adgod-wl.$$`，仍失败 fail-closed 退出），`export ADGOD_WL_LIB`。
  - `preludeCore` 在 `wlLib` 时输出 `whiteLibPrelude()`：回收站脚本放在 `trashLibPrelude()` 之后（EXIT trap 已由库安装）；非回收站脚本附带 `WL_LIB_TRAP_SH`（`trap ... EXIT` 清理库文件，子 shell 不继承 trap）。
  - `adgod_cleanup_work` 在非 worker 时一并 `rm -f "$ADGOD_WL_LIB"`（回收站脚本清理通道）。
  - `preludeForBatch` 传入 `wlLib=white`（批量含 trash1 时前奏写一次库）；`batchScriptFor` 对 trash1 任务体传 `wlLib=true`（目录爬升 worker 用库）；`trashScript` 不再在 `$T` 写库。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round288_batch_white_skip_lib_shared`：两种回收站配置下 batch(trash1,empty,scan) 只写 1 次 `ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$`、1 份 `adgod_skipf() { `、≥2 处 worker source；不含 trash1 的批次不写；体积上限（batch(trash1,empty) 回收站0<21.8K、回收站1<42.5K，batch(trash1,scan,empty) 回收站0<24.8K）；动态验证两种配置下 batch(trash1,empty) 白名单保护生效、清理完成且 `.adgod-wl.*`/`.adgod-tl.*`/`.adgod.*` 无残留（回收站=1 时索引有记录）。
  - 适配旧断言：`test_round287_white_skip_lib_shared_via_temp_file`（库路径改为 `/data/local/tmp/.adgod-wl.$$`，批量断言改为写库；体积阈值更新）、`test_round286`（empty 回收站1 上限 30200→30300，库文本略增 70B）、`test_core_logic.py::test_round196`（批量 scriptBody 末参改为 `"trash1".equals(id)`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 198、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 287 轮→本轮）：batch(trash1,empty) 回收站=0 24,899→21,522（-3,377）、回收站=1 42,088（首次统一）；batch(trash1,scan,empty) 回收站=0 24,215；单项 trash1 回收站=1 32,303→32,621（+318，库写入回退逻辑）、回收站=0 11,793→12,118、estimate 10,022→10,347；非白名单任务仅 trash=1 脚本 +76B（cleanup_work 增加清理）。
- 145 份导出脚本（trashlist/trashrestore/trashempty + 两种回收站配置 × 34 任务 × script/estimate + 6 组 batch）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 289 轮候选：`trashCoreFunctions`（15.6KB）里 `adgod_read_var`/`adgod_b64_dec` 等慢速解码可按入口裁剪；`adgod_rmdir_list` estimate 分支仍单份内嵌 RMDIR+whiteSkip（非白名单任务不受影响）；也可转向玻璃 GPU 渲染/定时后台/UI 动效/启动性能轮换换主题（Cleaner 已连续第 280~288 轮）。

## 第 289 轮（2026-12-20）— 主题 Cleaner：核心库补位函数下放到移动库、包名解析按需、勾选删除去重复 pf

### 调研

- 逐脚本扫描函数定义/引用发现三处 284~288 轮后仍残留的通用定义（按入口裁剪不彻底）：
  1. `adgod_b64_pad1`/`adgod_b64_pad2`（约 690B）在 `trashCoreFunctions` 里随 `base64CanonFunction()` 注入所有回收站脚本，但只被批量 Base64 编码路径调用（`trashMoveBatchBody` 的 `adgod_tb_dec` 与勾选回收站删除）；`trashlist`/`trashrestore`/`trashempty`、无移动任务的回收站脚本都零引用。
  2. `packageParseSh()` 同时定义 `adgod_pkg_lines`（app/dex2 用）与 `adgod_pkg_index`（corpse/corpse 扫描用），各任务都多带另一份（约 220~280B）。
  3. `deleteSelectedScript` 内嵌 `scanListScript`，而前奏已定义 `adgod_pf`（子 shell 继承函数），`ensureSizeProbe()` 又完整内嵌一份定义（约 200B/脚本）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `base64CanonFunction()` 拆为 `base64CanonOnlyFunction()` + `base64PadFunction()`（组合输出与原串字节一致）；`trashCoreFunctions()` 改用 `base64CanonOnlyFunction()`，`trashMoveFunctions()` 开头拼 `base64PadFunction()`（移动 worker 与勾选回收站删除都经广告源库拿到）。
  - `packageParseSh()` 拆为 `packageLinesSh()` / `packageIndexSh()` 并删除无调用方的 `packageParseSh()`；`appCacheScript`/`dex2Script` 用 `packageLinesSh()`，`corpseScan`/`scanListScript` corpse 分支用 `packageIndexSh()`。
  - `scanListScript(..., boolean ensureProbe)`：公开入口传 `true`，`deleteSelectedScript` 传 `false`（前奏已有 `adgod_pf`）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round289_trim_pad_and_pkg_helpers_and_duplicate_pf`：app/dex2 只带 `adgod_pkg_lines`、corpse 只带 `adgod_pkg_index`；两种回收站配置下 delete 脚本 `adgod_pf() {` 只 1 份；trashlist/trashrestore/trashempty 无 `adgod_b64_pad1/2` 定义但保留 `adgod_b64_canon`；回收站=1 的 trash1 仍从 move 库拿到补位函数、memtrim 不带；体积上限（trashlist<22.1K、trashrestore<31K、trashempty<32.1K、memtrim<16.7K、dex2<1.8K、delete<20.7K）；动态验证回收站恢复仍正常。
  - 适配：`tools/test_common.py`（canon 抽取补 `base64PadFunction`/`base64CanonOnlyFunction`）、`test_core_logic.py::test_round196`（scanListScript 新签名、deleteSelected 调 `scanListScript(c, id, cfgCache, false)`）、`test_code_quality.py`（`packageParseSh` 改为断言 `packageLinesSh`/`packageIndexSh` 各 3 处）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 199、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 288 轮→本轮）：trashlist 22,691→22,002、trashrestore 31,588→30,899、trashempty 32,704→32,015、memtrim（回收站1）17,167→16,558、dex2（回收站1）18,493→17,580、dex2（回收站0）1,976→1,752、delete apkclean 回收站0 20,764→20,566 / 回收站1 37,461→37,263；app/corpse 各 -220~280B。
- 209 份导出脚本（trashlist/trashrestore/trashempty + 两种回收站配置 × 34 任务 × script/estimate/scanlist + delete）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 290 轮候选：`trashCoreFunctions` 里 `adgod_line_count`/`displayShFunction` 在无 consume/移动的回收站任务（f2fs/sjk/dex2/emptydir/guilei…）仍零引用可再按入口裁剪；`adgod_read_var`/`adgod_b64_dec` 等慢速路径可评估按入口拆；或轮换到玻璃 GPU 渲染/定时后台/启动性能主题（Cleaner 已连续第 280~289 轮 10 轮）。

## 第 290 轮（2026-12-20）— 主题 Cleaner：按入口裁剪 adgod_line_count 与 cleanup_work 临时文件名清单

### 调研

- 第 289 轮后逐脚本扫描定义/引用，`trashCoreFunctions`（约 15.6KB）里仍有两处“一份通用定义服务所有入口”的残留：
  1. `adgod_line_count`（191B，`lineCountSh()`）随核心库注入所有回收站脚本，但 7 个无移动/消费/列表路径的回收站任务（emptydir/memtrim/f2fs/dex2/sjk/guilei/mover）完全零引用；真正需要它的只有 move worker（`trashMoveBatchBody` 的 `.tb.raw` 与 move 批记录）、消费脚本（`adgod_consume_index` 统计 `.fres`）和 `trashlist`。
  2. `adgod_cleanup_work`（1,243B）无条件 `rm -f` 33 个 `.work.$$.*` 临时文件：base 组（`.in/.out/.dec/.dec.out`，b64 编解码，所有回收站脚本用）、tb 组（`.tb.in/.raw/.mk`，仅移动 worker 创建，注意 worker 的 `$$` 是子进程 PID）、consume 组（`.purge.d/.r/.m/.s/.b`、`.chosen/.marks/.fout/.ferr/.fnext/.fradd/.fmadd/.pout/.fb64/.fres/.fb64.*/.fres.*`）、list 组（`.tl.d/.m/.s/.b64/.bin/.st/.cnt/.all/.out`）。其它组对不经过该路径的入口是纯冗余（约 0.4~1.0KB/脚本）。
- 调研成熟 OSS（Termux `termux-exec`/`libtermux` 的 per-entry 最小脚本、Android toybox `mkfs`/`rm` 包装和 AOSP `init` 的 workdir 清理）都采用“只清自己会建的文件”这一最小清理面思路，既减字节也缩小误删面。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `cleanupWorkFn(boolean move, boolean consume, boolean list)`：按入口拼 base + 可选 tb / consume / list 文件名组，尾部统一处理 `ADGOD_TRASH_WORKER` 与 `$ADGOD_TRASH_LIB`/`$ADGOD_WL_LIB` 清理。
  - `trashCoreFunctions(boolean move, boolean consume, boolean list)` 取代无参版本，改用 `cleanupWorkFn(...)`；`lineCountSh()` 从核心库移出：`trashMoveFunctions()`（连同 `base64PadFunction()`）与 `trashConsumeCore(...)`、`trashListScript()` 各自按需拼入。
  - 调用方：`trashLibPrelude(includeMove)` → `trashCoreFunctions(includeMove, false, false)`；`trashShellFunctions()`（测试帮助函数）→ `(true, true, true)`；`trashShellFunctions(boolean restore)` → `(false, true, false)`；`trashListScript()` → `(false, false, true) + lineCountSh()`。
- 测试：
  - `tools/test_common.py` 抽取 `cleanupWorkFn` 并把 `trashCoreFunctions` 正则改为新签名。
  - `tools/test_cleanup_perf.py` 新增 `test_round290_trash_work_names_and_line_count_trimmed_per_entry`：move 脚本（scan）有 `.tb.in` + `adgod_line_count()` 且无 tl/purge/fb64/fres；7 个非移动回收站任务无 `adgod_line_count()` 与 tb/tl/purge 名；restore/empty 有 `adgod_line_count()` + `.purge.d` + `.fb64.` 且无 tb/tl；trashlist 有 `.tl.d` 无 tb/purge/fres；batch 含 tb 不含 tl；体积上限（memtrim<16K、dex2<17K、emptydir<17.7K、trashrestore<30.8K、trashempty<31.9K、trashlist<21.7K）；动态验证回收站移动、列表解码路径、清空后索引目录无 `.work.*` 残留且 `$ADGOD_TRASH_LIB` 已清理。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 60、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 脚本体积（第 289 轮→本轮，回收站=1）：trash1 32,303→31,727、scan 27,597→26,703、empty 30,203→29,309、app 26,554→25,660、logcat 26,282→25,388、thumbclean 26,583→25,689、emptydir 18,289→17,101、memtrim 16,558→15,370、f2fs 17,080→15,892、dex2 17,580→16,392、sjk 18,246→17,058、guilei 16,520→15,332、mover 16,531→15,343、trashlist 22,002→21,313、trashrestore 30,899→30,488、trashempty 32,015→31,604；batch(scan,empty,guilei) 回收站=1 33,118、回收站=0 13,359。
- 59 份导出脚本（两种回收站配置 × 13 任务 × script/estimate + batch + thrashlist/trashrestore/trashempty）经 `sh -n` 全部通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 291 轮候选：`trashrestore`/`trashempty`/`trashlist` 体积仍约 21~32KB，其中 `trashConsumeCore` 的 v2 快路径 awk、慢路径循环与 `trashListScript` 的 pre-awk 有重复的索引解析逻辑可再合并；或轮换主题到玻璃 GPU 渲染 / 定时后台 / UI 动效 / 启动性能（Cleaner 已连续 11 轮 280~290）。

## 第 291 轮（2026-12-20）— 主题 Cleaner：勾选恢复/删除索引只读一次（marks 与解码流合并预扫描），awk 校验/补位共用 Java 源

### 调研

- 第 290 轮候选：`trashConsumeCore` 的勾选快路径先用一次 marks awk 由 `ADGOD_SEL_CHOSEN` 读取整个索引生成每行 marks（1/0/2），随后 batchDecode awk 再完整读取同一索引写出解码流；大索引/多勾选时同一索引被 awk 全量扫描两遍（加第二遍合并 awk 共 3 遍）。
- 逐个 awk 脚本比对发现 `batchDecodeAwkScript()` 与 `trashListPreAwkScript()` 各自内嵌一份逐字相同的 `canon(s)` 函数与两行补位改写（`==`→`AA`、`=`→`A`），属 Java 源重复。
- 成熟 OSS（`xargs`/`find -exec` 类批处理、`rsync`/`unzip` 等一次性预扫描模式）都把“选择判定 + 校验 + 输出解码流”放在单遍扫描里；索引解析同理可单遍完成。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `awkCanonFunction()` 与 `awkPadFix(String v)`：`consumeDecodeAwkScript()`、`trashListPreAwkScript()` 共用同一份 Java 源生成 canon 与补位改写（生成脚本文本不变）。
  - 删除 `batchDecodeAwkScript()` 与临时 `selectedPrepAwkScript()`，改为统一 `consumeDecodeAwkScript()`：`marksf` 为空时走严格校验（全量恢复/清空，`ARGV[1]=/dev/null` 占位，末尾输出 `n|bad`，bad 时 exit 1）；`marksf` 非空时一次扫描同时写 marks（1/0/2，逐行对齐索引）与规范化解码流（勾选模式），末尾输出 `n|bad`，bad=1 时仍保留完整 marks 供慢速逐条回退。`chunkv` 区分恢复分片 128 与删除单文件 `''`。
  - `trashConsumeCore`：预扫描统一提前到 purge 初始化之后、恢复/删除分支之前；`adgod_pre_ok`/`adgod_pre_n`/`adgod_pre_bad` 记录结果，恢复/删除快路径直接复用 `adgod_pre_n`，不再各自再跑一次 awk；`adgod_marks_file` 仅在勾选且 marks 可写时非空。恢复分支不再引用 `adgod_purge`（保持第 285 轮按模式裁剪）；删除分支 gate 为 `adgod_purge=1`。
  - 测试：
    - `tools/test_core_logic.py` 新增 `test_round291_selected_prep_merges_marks_and_decode_single_index_pass`：源码断言 canon 只出现一份、`batchDecodeAwkScript`/`selectedPrepAwkScript` 已移除、`consumeDecodeAwkScript()` 被消费路径引用；用 awk/grep 包装器动态验证勾选恢复 40/60、勾选删除 40/60 各只跑 1 次合并预扫描 + 1 次第二遍 awk（不再有 batchDecode），混入旧格式行时 bad=1 回退慢循环且 marks 完整（grep 调用 0 次），无 `.work.*` 残留。
    - 适配旧断言：`tools/test_common.py`（抽取 `consumeDecodeAwkScript` 与两个共用 awk 帮助方法）、`test_cleanup_perf.py`（第 254 轮 awk 标记、第 273 轮恢复/清空 chunkv 标记、第 285 轮预扫描标记，第 289/290 轮体积上限按本轮 +0.65KB 调整：trashrestore<31400、trashempty<32500）。
- 体积：trashrestore 30,488→31,135（+647B）、trashempty 31,604→32,261（+657B）、trashlist 21,313 不变；换得勾选恢复/删除少一次全量索引 awk 扫描与进程。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 61、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`bench_cleanup.py` 正常输出，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 292 轮候选：`trashlist` 的 `trashListPreAwkScript` 仍保留自己的 canon/补位移位拼接，可与刷新后的 `consumeDecodeAwkScript` 再做函数级合并（如统一输出格式参数化）；或清理 `trashConsumeCore` 慢速循环里与快路径重复的 v2 行选择判定；或轮换主题到玻璃 GPU 渲染 / 定时后台 / UI 动效 / 启动性能（Cleaner 已连续 12 轮 280~291）。

## 第 292 轮（2026-12-20）— 主题 B：液态玻璃重组时复用绘制 Modifier 工厂（LiquidButton / LiquidBottomTabs）

### 调研

- 第 291 轮后续建议轮换主题（Cleaner 已连续 12 轮）。本轮转玻璃 GPU/重组性能：检查 `LiquidButton.kt` 与 `LiquidBottomTabs.kt` 的组合期分配。
- 第 151/161 轮已把底栏 `lensFrameModifier`/`recordingCanvasModifier`、`layerBlock`、mix/几何/文本样式 `remember` 起来，但：
  - `LiquidButton` 仍在每次重组内联构造 `.drawBehind {}` 与 `.then(if (backdrop != null) Modifier.drawBackdrop(shape/effects/highlight/onDrawSurface))`，共 5 个 lambda/Modifier 元素；其依赖（backdrop、surfaceColor、rim、shadowCache、layerBlock、interactiveHighlight、maxDragScalePx）在重组间稳定。
  - `LiquidBottomTabs` 中始终挂载的绘制链（base 阴影 + layerBackdrop/backdropReplay、base 玻璃 `drawBackdrop`/`drawWithContent`、面板 `graphicsLayer`、lens 阴影、labels 裁切 + layerBackdrop/backdropReplay）仍是内联 lambda，每次标签切换/父级重组都会重建。
- 参考 Compose 官方“remember modifier factories / defer state reads”与 Kyant backdrop 的 modifier 用法：复用 Modifier 元素能减少组合期分配与节点更新。

### 改动

- `liquid-dock/.../internal/LiquidButton.kt`：新增 `glassModifier`（`remember(backdrop, surfaceColor, rim, shadowCache, layerBlock, interactiveHighlight, maxDragScalePx)`），把地面阴影与玻璃/底色绘制链收进单一复用 Modifier；`Row` 改为 `modifier.then(glassModifier)`。`buttonTransform(size, maxDragScalePx)` 仍保留两处消费者（layer 与阴影），每帧缓存语义不变。
- `liquid-dock/.../internal/LiquidBottomTabs.kt`：新增复用工厂 `panelLayerModifier`、`baseShadowModifier`、`baseGlassModifier`、`lensShadowModifier`、`labelsSurfaceModifier`（键覆盖动画/几何/尺寸/方向/缓存/lensMounted 等全部变化来源），替换树中内联的 `.drawBehind`/`.drawBackdrop`/`.drawWithContent`/`.graphicsLayer` 链；base 阴影与 labels 的 layerBackdrop + backdropReplay 接线原样保留在工厂内（第 161/161 轮契约不变）。`recordingCanvasModifier` 仍传给两处录屏包装，`lensFrameModifier` 仍被 lens 阴影工厂复用。
- 测试：`tools/test_glass_render.py` 新增 `test_recomposition_modifier_factories_remembered()`（校验 6 个 remembered modifier 工厂、复用调用点、base 阴影 replay 链位于工厂内、内联 lens 阴影链已移除），并接入 `main()` 输出。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 61、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（宿主机无 Kotlin/Android 编译工具链，Kotlin 改动仅静态校验）；未改版本、不发包、不 push。

### 后续

- 第 293 轮候选：`LiquidBottomTabs` 内 `if (lensMounted)` 的两个 `drawPlainBackdrop` 仍每次挂载构造 effects/shape lambda，可把非空 backdrop 以参数工厂抽取（或仅在 mounted 期间复用缓存）；`MainActivity` 的 `LogAnnotationCache.annotate` 每次日志更新重建整段 AnnotatedString，可按行增量缓存；或轮换回 Cleaner（如统一 `trashListPreAwkScript` 与消费 awk 的输出格式/选择判定）或启动/后台主题。

## 第 293 轮（2026-12-20）— 主题 E：路径守卫函数单一 Java 源（核心库与 3 个 xargs worker 去重）

### 调研

- 逐方法扫描 `Cleaner.java` 发现回收站安全守卫在 Java 源里被复制了多份：`adgod_path_present` 4 处、`adgod_root_for_path` 4 处、`adgod_pair_safe` 4 处、`adgod_parent_safe` 2 处（核心库 `trashCoreFunctions` 与 `deleteWorkerSh` / `restoreWorkerSh` / `trashListWorkerSh`）。每份生成文本虽都需随各 worker 的 `sh -c` 脚本内嵌（worker 进程独立），但 Java 源里 4 份拷贝意味着任何边界修正（如第 3 轮审计的 `../../`、`.index*` 拒绝规则）都要同步 4 处，易分叉。
- 成熟清洗工具（如 SD Maid 的 worker 脚本生成、Termux 的 per-worker prelude）通常把共享守卫集中到一个生成函数，再按 worker 需要的“结束符/组合方式”参数化输出。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 4 个 Java 生成帮助方法：`pathPresentSh(String tail)`、`rootForPathSh(String tail)`、`pairSafeSh(String tail)`、`parentSafeSh()`；`tail` 参数保持原有换行 `}\n` 与紧凑 `}; ` 两种拼接形式，因此生成脚本与改前逐字一致。
  - `trashCoreFunctions`、`deleteWorkerSh`、`restoreWorkerSh`、`trashListWorkerSh` 改用上述帮助方法，删除 4 份内联守卫定义（Java 源净减约 150 行重复字符串）。
- 测试：`tools/test_core_logic.py` 新增 `test_round293_path_guards_single_source_java_helpers`（源码断言每个守卫定义只存在一份 Java 字面量、各入口调用对应帮助方法、worker 内不再有内联定义；动态生成 trashrestore/trashempty/trashlist/trashselected 断言每个脚本内守卫副本数仍为 core 1 份 + worker 1 份，且列表 worker 仍为 `}; ` 紧凑拼接）。
- 适配：`tools/test_common.py::trash_shell_helper` 抽取新增的 4 个帮助方法供测试用 TrashShell 编译。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 62、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 生成脚本体积与第 291 轮完全一致：trashrestore 31,135、trashempty 32,261、trashlist 21,313。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 294 轮候选：`adgod_parent_safe` 的 realpath 4 槽缓存在核心库被所有入口携带，但 trashmove/list 之外仍有可裁剪空间；或把 `adgod_b64_fill`/`adgod_decode_path` 等核心函数按入口进一步拆分；或轮换到启动性能/后台电池主题（如 `ScheduleReceiver` 通知格式化器复用、`AdgodScheduler.onAlarm` 复用 configValues Map 避免重复扫描）。

## 第 294 轮（2026-12-20）— 主题 B：前景透镜两个 drawPlainBackdrop 改为 remembered Modifier

### 调研

- 第 292 轮后续：`LiquidBottomTabs` 中 `if (lensMounted)` 内的前景透镜底座/标签两个 `Modifier.drawPlainBackdrop`（各带 `shape` 与 `effects` lambda，内部还有 `lensCenter`/`basePosition`/`baseSize` 三个局部闭包）仍在每次挂载/重组时重建；依赖的 animation、geometry、dimensions、lensBackdrop、recordedLabels 都是稳定对象。
- 查看本地参考仓库 `research-repo-wb/android-liquid-glass/backdrop/src/commonMain/kotlin/com/kyant/backdrop/DrawBackdropModifier.kt`：`drawPlainBackdrop` 接收的 `shape`/`effects` 是普通 lambda，没有任何内部缓存；每次调用还会构造 `ShapeProvider` 和 `DrawBackdropElement`。因此在 Compose 侧 remember 整个 Modifier 能避免元素/闭包重建，effects 仍每帧读取 `animation.frame`。

### 改动

- `liquid-dock/.../internal/LiquidBottomTabs.kt`：在 `if (lensMounted && lensBd != null && labelBd != null)` 内新增 `lensBackdropModifier` 与 `labelBackdropModifier` 两个 `remember(...)` 工厂（键覆盖 backdrop、高度、宽度、tab 宽度/数量、animation、geometry、dimensions、isLtr、direction），把原两个 `drawPlainBackdrop` 与 `basePosition`/`baseSize`/`lensCenter` 闭包收进工厂；effects 内公式与原实现一致。
- 测试：`tools/test_glass_render.py::test_recomposition_modifier_factories_remembered` 补充断言两个透镜 backdrop 工厂存在、树中使用 remembered modifier、`Modifier.drawPlainBackdrop(` 仍为 2 处。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 62、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（Kotlin 改动仅静态与现有测试校验）；未改版本、不发包、不 push。

### 后续

- 第 295 轮候选：轮换回 Cleaner/后台/启动主题——`AdgodScheduler.onAlarm` 仍创建新 Calendar 与重复扫描 config（可复用 `configValues` 与 `Calendar.getInstance()` 局部复用）；`MainActivity` 的 `openLogPaths`/`LogAnnotationCache` 可避免整段重建；或为 `storageScan` TOP30 的单次 awk 输出做安全批量化（保留路径编码/转义）。

## 第 295 轮（2026-12-20）— 主题 A：dupscan 候选分片由一次 awk 切好，4 个 hash worker 各读自己的分片

### 调研

- 前一轮遗留的半成品（工作区未提交）：`dupscan`（报告版 `dupScan` 与勾选复验版 `scanListScript("dupscan")`）的 4 路 SHA-256 worker 原本各自 `while read` 整份 `$T/cand`，再靠 `i=$((i+1)); [ $((i%4)) -eq $k ]] || continue` 丢掉 3/4 的行，等于候选表被完整读 4 遍 + 每行 4 次算术判定 + 分支。
- 成熟 OSS 的分区并行（GNU `parallel --pipepart`、`sort`/`split` 预分片 + 每 worker 独占一份输入、MapReduce 的静态分区）都是先做一次分区写盘，worker 只流式读自己那一片，避免重复读取与行过滤；分片归属按序号轮转，保证输出可预测合并。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `dupCandidateAwk()`：一次遍历 `sized`，同时写 stdout（`$T/cand`，与原分组口径完全一致）与 4 个分片文件 `$T/cand.0..3`（BEGIN 先截断）；分片归属与原 `i%4`（i 从 1 起）逐行一致：候选序号 1/2/3/4 → `cand.1/cand.2/cand.3/cand.0`。
  - `dupScan` 与 `scanListScript("dupscan")` 的 awk 改为 `awk -v d="$T" -F'\t' '<dupCandidateAwk>' ... > "$T/cand"`。
  - `hashShards(candFile, ...)`：worker 不再 `i%4` 过滤，直接 `done < "candFile.$k"`；同时整理了该方法与前一轮遗留 docstring（去掉重复/过时说明，合为一份准确注释）。
  - 分片文件位于 `$T`，随 `rm -rf "$T"` / `adgod_cleanup_work` 一起清理，无新增残留。
- 测试：
  - `tools/test_core_logic.py` 新增 `test_round295_hash_shards_split_cand_once_and_read_own_shard`：源码断言分组 awk 只出现 1 处、两个 dupscan 入口都用它、worker 读 `$T/cand.$k`、旧的 `i%4` 过滤与整份 `done < "$T/cand"` 已移除、空候选仍不启动 worker。
  - `tools/test_cleanup_perf.py` 适配第 295 轮分片读取断言（`done < "$T/cand.$k"; exec 6>&-; exit 0 )`）。
- 体积：dupscan 报告/勾选脚本 awk 参数各 +8B，worker 每路少一次 `$((...))` 判定；候选表由 4 次全量读降为 1 次（每行只读 1 遍，另 3 份为 awk 写出的分片）。
- 基准（`bench_cleanup.py --files 60 --repeat 2 --baseline-ref HEAD`）：dupscan 输出 hash 与基线一致（`9ca33134…`，scanlist `e75fc5b5…`）；本机 dupscan 报告版 best 194.5→203.9ms、median 242.3→206.1ms（小样本噪声内，主要收益在真机大候选表的 4 遍读取降为 1 遍）。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 63（含本轮新增）、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`bench_cleanup.py` 正常输出，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 296 轮候选：`dupScan` 的最终分组 awk 与 `scanListScript("dupscan")` 的条目输出可共用同一 `hsorted` 列布局（前者 `h\tsz\tf`、后者 `h\tsz\te` 已同构，可抽取共享 "分组预扫描" 帮助方法对照）；或 `trashConsumeCore` 慢速回退循环与快路径仍未复用的 v2 行选择判定；或轮换主题 D/E/F/G（启动、后台、代码质量）。

## 第 296 轮（2026-12-20）— 主题 A/F：dupscan 去掉 $T/hashed 中转与 cat 拼接，4 份分片直接一次 sort

### 调研

- 第 295 轮收尾：4 个 hash worker 分片写好后，旧流程还要 `: > "$T/hashed"` + 4 次 `cat "$T/hashed.$k" >> "$T/hashed"` 拼接，再 `sort "$T/hashed"`。等于多一次全量读+写（N 行）与一个临时文件；cat 循环里还是每片一个外进程。
- 成熟工具（GNU/BSD/toybox `sort` 都接受多个输入文件并在一次调用内全局排序，等价于旧式管道 `cat f* | sort` 但少一个管道阶段与一份中间文件；`sort_file` 语义见 POSIX sort）——把 4 份分片直接作为 sort 的输入文件即可，输出与拼接后排序逐字节相同。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `hashShards`：
  - 删除空候选分支里无用的 `: > "$T/hashed"`（只保留 `: > "$T/hsorted"`）；
  - 非空分支删除 `: > "$T/hashed"` 与 4 次 `cat "$T/hashed.$k" >> "$T/hashed"`，改为 `sort "$T/hashed.0" "$T/hashed.1" "$T/hashed.2" "$T/hashed.3" > "$T/hsorted" || { onFail; }`；
  - 该函数 docstring 合入第 296 轮说明（261→295 遗留 docstring 已在上轮整理）。
  - 失败/中断语义不变：worker 失败仍通过 `adgod_hash_failed` 走 `onFail`，sort 失败也走 `onFail`。
- 测试：
  - `tools/test_core_logic.py` 新增 `test_round296_hash_shards_sort_four_shards_directly_without_hashed_concat`：断言两处 dupscan 脚本都是 4 分片一次 sort，且不再出现 `$T/hashed"` 中间文件、`cat "$T/hashed.$k" >> "$T/hashed"`、`sort "$T/hashed"`；空候选断言改为 `if [ ! -s "$T/cand" ]; then : > "$T/hsorted"`。
- 体积：dupscan 报告/勾选脚本各缩短约 120B，临时文件由 6 个（cand，cand.0..3，hashed，hashed.0..3，hsorted）减到无 `hashed` 中转。
- 基准（`bench_cleanup.py --files 60 --repeat 1 --baseline-ref HEAD`）：dupscan 报告版输出 hash 与基线一致（`535fac51f811`，scanlist `42fd4c672aca`）；scanlist median 325.4→287.9ms。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 64、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 297 轮候选：`androidDataCacheBatches` / `thumbClean` 的 Android/data 枚举循环里每个缓存目录都 `$(date +%s)` 一次（外进程），可改为每个 16 目录批次 / 每轮 find 前检查一次，语义等价（两次 find 之间只有 shell 内建操作）；或 `storageScan` TOP30 循环每项一个 awk + base64 进程，可考虑合并；或轮换主题 D/G/B。

## 第 297 轮（2026-12-20）— 主题 G/A：Android/data 缓存枚举的预算检查由每目录一次 date 改为每批/每 64 目录一次

### 调研

- grep `date +%s` 发现两类循环内的外进程：`androidDataCacheBatches` 在 `for adgod_ac ...` 内对每个存在的缓存目录（每个应用最多 cache/code_cache/files/cache 三个）调一次 `date +%s`，`thumbClean` 在 `for adgod_ad` 内对每个 Android/data 一级应用目录调一次 `date +%s`（数百个应用就是数百次 fork+exec toybox date；Android 上每次外进程约 5~10ms）。
- 两次 find 之间循环体只有 `[ -d ]`/`case`/`set --` 等 shell 内建操作（微秒级），预算判定的粒度从“每目录”降到“每批 find 前”（androidDataCacheBatches 每 16 目录一批）与“每 64 目录 + find 前”（thumbClean）对实际截止时间没有可感知差异。
- 成熟做法（xargs/find 批处理、GNU parallel 的调度粒度）：时间/资源检查按“工作单元（批）”而不是按“枚举项”做，检查次数与真正耗时的外进程数同阶。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `androidDataCacheBatches`：抽出 `expiredSh`（批次边界用，含 `break`），循环体内去掉 `set --` 前的每目录 date；改为 `set -- "$@" "$adgod_ac"; if [ "$#" -ge 16 ]; then <预算检查> adgod_timeout 10 find ...`；最后一批 find 前同样检查一次（`... then adgod_expired=1; else adgod_timeout 10 find ...`）。因调用脚本都由 `deadlineInit` 导出 `ADGOD_DEADLINE`，去掉多余的 `${ADGOD_DEADLINE:-}` 空值保护（旧写法两处共 72B），scan 脚本体积回到 7,045B（第 286 轮上限 7100）。
  - `thumbClean`：`adgod_img_n` 计数，每 64 个应用目录检查一次；循环后 find 前再检查一次（`adgod_img_stop` 语义保留，预算耗尽时不跑 find 并置 `adgod_expired=1`）。
- 测试：`tools/test_core_logic.py` 新增 `test_round297_android_data_deadline_checked_per_batch_and_every_64_dirs`：对 scan/empty/logfiles 断言批次边界检查形式、旧的每目录检查已移除、最后一批的 else 分支检查；thumbclean 断言 64 目录计数与 find 前检查；动态跑一次 `ADGOD_DEADLINE=1` 的 scan，确认不跑任何 find、输出部分结果提示与 `STAT=0|0`。
- 外进程：`androidDataCacheBatches` 从每缓存目录 1 次 date 降到每 16 目录 1 次（+最后一批 1 次）；`thumbClean` 从每应用目录 1 次降到每 64 目录 1 次 + 1 次。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 200、core_logic 65、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 298 轮候选：`trashConsumeCore` 慢速回退循环里与快路径重复的 v2 行选择/`marks` 判定可合并（第 291 轮后续清单遗留）；`corpseScan` 报告循环对每个疑似目录调 `adgod_deadline_hit`（内含 date 外进程，可每 32 条检查一次）；或轮换主题 E/D/F。

## 第 298 轮（2026-12-20）— 主题 G/A：corpse 报告循环的预算检查每 32 条一次（快路径无外进程时）

### 调研

- 第 297 轮后续清单：`corpseScan` 报告循环对每个疑似残留目录调 `adgod_deadline_hit`，其内部是 `date +%s`（外进程）。批量 `stat`/`du`（第 102/145 轮）已把循环体变成纯内建操作（`read -r <&4`/`<&5` + `printf`），此时每目录一次 date 完全没必要：数百个疑似目录就是数百次 fork+exec。
- 但该循环在快路径失败时会回退逐目录 `timeout 10 du -sk` / `stat -c %y`（每条可达数秒），因此不能无条件降频。
- 做法：只有 `$adgod_sz_ok$adgod_mt_ok = 11`（两条批量路径都可用）时按 32 条一次检查（首条立即查）；任一快路径不可用则保持每条都查——与成熟批处理“按工作单元节流检查”一致，不放大最坏延迟。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `corpseScan` 报告循环：
  - 新增计数器 `adgod_dh_n=0;`，循环内 `adgod_dh_n=$((adgod_dh_n+1)); if [ "$adgod_sz_ok$adgod_mt_ok" = 11 ] && [ $((adgod_dh_n % 32)) -ne 1 ]; then :; elif adgod_deadline_hit; then break; fi;` 取代原 `if adgod_deadline_hit; then break; fi;`。
- 测试：`tools/test_cleanup_perf.py` 新增 `test_round298_corpse_report_throttles_deadline_checks`：40 个疑似残留目录 + date 包装器计数，断言脚本含节流条件、报告 40 处，且 `date +%s` 调用 ≤4 次（预算起始 1 次 + 循环第 1/33 条各 1 次），远少于逐条 41 次。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 201（含本轮新增）、core_logic 65、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 299 轮候选：`dupScan` 与 `scanListScript("dupscan")` 的 sha 校验 worker 体、分组 awk 头仍是两处几乎相同的 Java 字符串，可抽出一份 Java 源帮助方法避免漂移（纯 E 主题）；或轮换主题 B/D/F（玻璃、UI、启动/体积）。

## 第 299 轮（2026-12-20）— 主题 E：dupscan 哈希校验段与候选分组调用收敛为单一 Java 源

### 调研

- 第 295/296 轮改 dupscan 时，报告版 `dupScan` 与勾选复验版 `scanListScript("dupscan")` 的哈希 worker 体（sha256sum 失败判定、长度 64 校验、字符集校验、printf 输出）与候选分组 awk 调用在 Java 源里各写了两份，只有第三列变量（`$f` / `$e`）与失败分支（清理退出 / `exit 1`）不同；两份 sha256sum 字面量一旦边界修正（如第 19x 轮的不可读文件判失败）就要同步改两处。
- 成熟做法的经验：同一 shell 逻辑在多入口复用就只保留一份生成源（第 293 轮路径守卫同理），参数化差异部分而不是复制文本。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `dupHashEmitSh(String thirdVar)`：哈希读取失败且文件仍存在可读时 `exit 1`（让扫描失败而不是误报完整），长度/字符集非法跳过，输出 `"$h" "$sz" "$thirdVar"` 到 FD 6；两处调用分别传 `"$f"`（报告版）与 `"$e"`（勾选版，编码路径）。
  - 新增 `dupCandidateGroupSh(String sizedFile, String failClause)`：包装 `dupCandidateAwk()` 的 awk 调用，写 `$T/cand` 与 4 个分片；报告版传 `{ rm -rf "$T"; exit 1; }`，勾选版传 `exit 1`，生成文本与旧版逐字一致（仅勾选版 printf 引号由单引号归一为双引号，语义等价）。
  - 整理 `hashShards` 的 docstring 位置（原被新增方法隔开）。
- 测试：`tools/test_core_logic.py` 新增 `test_round299_dupscan_hash_worker_and_candidate_group_single_source`：Java 源内 `sha256sum <` 只剩 1 处、`dupHashEmitSh(`/`dupCandidateGroupSh(` 各 3 处（1 定义 + 2 调用）、`dupCandidateAwk()` 2 处；两入口生成脚本都含完整校验段与对应第三列变量，失败分支文本正确。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 201、core_logic 66、code_quality 8、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 300 轮候选：扫描生成脚本里“定义了但本任务从不引用”的前奏函数（第 277~285 轮做过一轮裁剪，可复查剩余）；或 `storageScan` TOP30 格式化/转义的每项 awk 进程；或轮换主题 B/D/G/F。

## 第 300 轮（2026-12-20）— 主题 E：cachetop / corpse 勾选候选的 du 批处理 worker 骨架收敛为单一 Java 源

### 调研

- 对 `Cleaner.java` 做“单处引用”静态扫描（生成脚本里的 `adgod_*` 函数定义、私有 Java 方法全部有引用或仅被测试反射引用），确认前几轮裁剪后已无未使用前奏函数。
- 逐段比对勾选候选批处理 worker：`cacheTopBatchBody` 与 `corpseBatchBody` 的 du 批处理骨架逐字相同（`adgod_tmp/adgod_n/adgod_dup` 初始化、`adgod_b64_batch_open`、一次 `du -sk "$@"` 写临时文件、内建 `read` 数行、`case` 数字校验、行数=参数数判定、按行 `while ... adgod_b64_batch_next`、对齐失败时逐目录回退 `du -sk`、收尾 `adgod_b64_batch_close` + `rm -f`），只有每行的处理语句不同（缓存排行要阈值过滤+编码输出，残留要把 KB 转字节+`adgod_emit_item`）。两份 15 行 Java 拼接只差中间两行，修改回退/对齐逻辑要同步两处。
- 与第 293/299 轮相同的思路：把共享 shell 骨架收到一个生成方法，参数化差异行。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `duBatchBodySh(String batchLine, String fallbackLine)`，承载 du 批处理骨架，两处 per-line 段作为参数传入。
  - `cacheTopBatchBody()` / `corpseBatchBody()` 改为各只提供快路径行与回退行两段文本，调用 `duBatchBodySh`；生成的脚本与改前逐字一致。
- 测试：`tools/test_core_logic.py` 新增 `test_round300_cachetop_and_corpse_du_batch_bodies_single_source`：Java 源里 `duBatchBodySh(` 3 处（1 定义 + 2 调用）、`adgod_tmp/du.$$` 只剩 1 处；生成的两份 scanlist 脚本各含一份骨架与对应的快/回退 per-line 段（按 `q()` 单引号转义后断言）。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 201、core_logic 67、code_quality 8（含 SuArgLengthRegressionTest 2 项）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 301 轮候选：继续做 Java 源近重复段收敛（如 `purgeSizeWorker`/`corpseSizeWorker`、`trashListPreAwkScript` 与消费侧 canon 段）；或回到性能主题——`storageScan` TOP30 格式化/转义的每项 awk 改为批量；或轮换主题 B/D/F/G。

## 第 301 轮（2026-12-20）— 主题 A：storageScan TOP30 排名由每条一个 awk 改为单次 awk，转义体与失败列表共用

### 调研

- 工单优先项：`storageScan` 的 TOP30 排行循环对每条目都启动一个 `LC_ALL=C awk -v size -v max`（最多 30 个外进程，加上 `$T/shown`、`$T/fmt` 两个临时文件每条的写+读），而循环内的路径解码（`adgod_b64_dec`）已是纯 Shell 内建实现、无 fork。
- 同一脚本里 `adgod_storage_show` 的失败原因转义 awk 与排行 awk 的逐字符转义逻辑逐字相同（反斜杠/TAB/CR/控制字符 → `?`，换行由记录分隔产生 `\n`），两处各自维护。
- 成熟做法（批处理、减少每项 fork）：逐项只做无法批次的纯内建解码，把可以合并的输出计算（条形、MB、转义、标签）交给一次 awk；共享的转义规则只保留一份。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `storageAwkEscapeFn()`：`adgod_esc(s)` awk 函数（`\`→`\\`、TAB→`\t`、CR→`\r`、LF→`\n`、其他控制字符→`?`，其它字节原样）；`adgod_storage_show` 与排名 awk 共用。`adgod_storage_show` 改为 `NR>1{printf "\\n"} {printf "%s", adgod_esc($0)}`（输出与旧逐字符循环逐字节相同）。
  - 新增 `storageRankAwkScript()`：单次 awk 读 `$T/top`（大小\t路径编码\t标签），按 `FNR` 读取 Shell 解码出的 `$T/p.<行号>`（`adgod_b64_dec` 带 `.` 标记，含换行路径可无损还原，读完 `close()`），首条成功项定 max，输出与旧格式完全一致 `%.1f MB %s [%s] %s`。
  - 主循环就地计算条目分类标签（Android/媒体/下载文档/归属未知 + 符号链接覆盖）并写入 `$T/sizes` 第三列，排名阶段不再重建路径/重新分类。
  - 排名阶段：Shell 循环逐条 `adgod_b64_dec "$adgod_encoded" "$T/p.$adgod_i" 1`（解码失败仍报 `排名路径解码失败：结果不完整` 并计数），随后一次 `LC_ALL=C awk -v dir="$T" '<rank>' "$T/top"`；删除 `$T/shown`、`$T/fmt` 与逐条 `awk -v size=`；移除 storage 前奏中不再使用的 `adgod_read_var` 定义。
- 测试：
  - `tools/test_core_logic.py` 新增 `test_round301_storage_rank_single_awk_and_shared_escape_fn`（源码/脚本契约：转义体单源、排名只 1 次 awk、无 `$T/fmt`/`$T/shown`/`adgod_read_var`、标签第三列）与 `test_round301_storage_rank_output_matches_expected`（动态跑 storage 脚本验证排行顺序、特殊路径转义、标签与 `STAT=0|0`）；适配第 232 轮源码断言中的解码目标改为 `$T/p.$adgod_i`。
  - `tools/test_cleanup_perf.py`：`test_storage_scan_single_awk_per_ranked_item` 与 `test_storage_scan_escapes_special_paths_in_single_awk` 收紧为 `awk` 调用恰好 1 次；`test_storage_scan_encodes_paths_from_file_without_subshell` 改断言新解码目标与 `-v dir="$T"`、无 `$T/fmt`；`test_round235_storage_scan_reuses_append_fds_for_sizes_and_fail` 改为三列 `printf`。
- 外进程：30 项排行由 30 次 awk + 约 30 次 `$T/shown` 写/`$T/fmt` 写读降为 1 次 awk；base64 编码仍为每项 1 次（`du` 与 `base64 -w 0` 属于测量/编码必需，未变）。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 201、core_logic 69、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 302 轮候选：主题 E —— `rmListBatchBody(estimate)` 与 `rmListDeleteBody` 的批量 stat 前奏（stat -c %s、内建数行、bok 判定）在 Java 源里仍两份；`adgod_trash_move_locked` 与 `adgod_trash_move_locked_b64` 两个函数只差索引写入行；`if [ -e "$T/stop" ]; then echo '已达单次时间预算…'` 在 6 处重复；`purgeSizeWorker`/`corpseSizeWorker` 可参数化共享 du 循环骨架。

## 第 302 轮（2026-12-20）— 主题 E：预算提示、rm_list 批量 stat 前奏、回收站移动函数三处 Java 源去重

### 调研

- 工单优先项之一（统一重复段）。对 `Cleaner.java` 字符串字面量做频次统计发现：
  - 时间预算耗尽提示 `已达单次时间预算，已返回部分结果，剩余项目下次继续` 在 Java 源里复制了 21 处（`$T/stop`、`adgod_expired=1`、`adgod_bl_rc=124` 三种条件）；
  - `adgod_rm_list` 的估计 body 与删除 body 的批量 stat 前奏（`stat -c %s -- "$@"` 写 `sz.$$`、内建 `read` 数行与数字校验、行数=参数数才置 `adgod_bok=1`）逐字相同；
  - `adgod_trash_move_locked` 与 `adgod_trash_move_locked_b64` 的路径守卫、mv 与索引回滚段完全相同，只差签名与索引写入行。
- 与第 293/299/300 轮一致的单一源原则：一处逻辑只留一份 Java 生成源，差异用参数表达。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `budgetNoticeSh(String cond)`：`if <cond>; then echo '已达单次时间预算，已返回部分结果，剩余项目下次继续'; fi; `。替换全部 20 处调用点（含 estimate 与各 task 脚本里的 6 处内联段）；源内文案只剩 helper 一处。
  - 新增 `rmBatchStatHeadSh(String extraVars, String extraAfterBok)`：`adgod_rm_list` 估计/删除 body 共用；估计传 `("", "")`，删除传 `(adgod_pf/adgod_mf 声明, " adgod_idx=0;")`。
  - 新增 `trashMoveLockedSh(boolean precomputed)`：生成两个移动函数（`adgod_trash_move_locked` / `adgod_trash_move_locked_b64`），`trashMoveFunctions()` 各调用一次。
- 测试/工具：
  - `tools/test_core_logic.py` 新增 `test_round302_budget_notice_rm_stat_head_and_trash_move_single_source`（各帮助方法定义+调用次数、源内提示文案仅 1 处、生成脚本里两个移动函数与批量 stat 前奏仍按名称存在）。
  - `tools/test_common.py::trash_shell_helper` 抽取方法清单加入 `trashMoveLockedSh(boolean)`（测试用 TrashShell 需要编译它）。
- 生成脚本：对 84 份导出脚本（27 task × script/estimate/scanlist + trashlist/trashrestore/trashempty）与第 301 轮逐字节对比，**0 处差异**（纯 Java 源去重，无行为/体积变化）。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 201、core_logic 70、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 303 轮候选：`purgeSizeWorker`/`corpseSizeWorker` 的 du 循环骨架；`trashConsumeCore` 慢速回退与快路径的 v2 选择判定；或轮换主题 B（玻璃渲染）/ D（UI）/ F（体积启动）/ G（后台电池）。

## 第 303 轮（2026-12-20）— 主题 E：回收站永久删除 / 残留报告 du 逐项回退 worker 收敛为单一 Java 源模板

### 调研

- 工单接续项（第 302 轮日志的候选）：`purgeSizeWorker`（回收站永久删除回退，`du -sb`，无效归 0）与 `corpseSizeWorker`（残留报告回退，`timeout 10 du -sk`，失败/无效输出 `?`）的 shell 循环骨架逐字相同，只差 du 命令、结果变量名和无效值口径；`adgod_trash_purge_list` 里的大索引批量快路径又内联了第三份 `du -sb` 循环。
- 与第 299/300/302 轮一致的单一源原则：一处循环骨架只保留一份 Java 生成源，差异用参数表达。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `duSizeWorkerSh(String duExpr, String var, boolean unknown)`：参数化 du 命令、结果变量名和失败口径（`unknown=false` → 无效归 0 并打印数字；`unknown=true` → du 非零退出或无效输出打印 `?`）。
  - `purgeSizeWorker()` → `duSizeWorkerSh("du -sb", "adgod_sz", false)`；`corpseSizeWorker()` → `duSizeWorkerSh("timeout 10 du -sk", "adgod_kb", true)`。
  - `adgod_trash_purge_list` 批量快路径的 `worker` 由内联字符串改为 `purgeSizeWorker()`。
- 测试/工具：
  - `tools/test_core_logic.py` 新增 `test_round303_du_size_workers_single_template`（`duSizeWorkerSh(` 定义+调用 3 处、源内 du 循环 `for adgod_dd in "$@"; do adgod_u=$(` 仅 2 处、两处调用参数断言、corpse 生成脚本中 `?` 兜底仍在）。
  - `tools/test_common.py::trash_shell_helper` 抽取方法清单加入 `duSizeWorkerSh(String, String, boolean)`（测试用 TrashShell 需要编译它）。
- 生成脚本：`purgeSizeWorker` / `corpseSizeWorker` 输出与第 302 轮逐字符一致（纯 Java 源去重，无行为/体积变化）。

### 验证

- 串行全部 `tools/test_*.py` 通过（`/home/hatch/workspace/jdk17/bin` 加入 PATH）：cleanup_perf 201、core_logic 71、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 304 轮候选：`trashConsumeCore` 慢速回退与快路径的 v2 选择判定；或 `trashListPreAwkScript` 与消费侧 canon 段去重；或轮换主题 A（清理引擎性能，如批量而非逐项 spawn）/ B（玻璃渲染）/ D（UI）/ F（体积启动）/ G（后台电池）。

## 第 304 轮（2026-12-20）— 主题 A：storageScan 已测量项目路径由逐条 base64 改为整批一次 `base64 -w 4`

### 调研

- 第 301 轮把 TOP30 排名的逐条 awk 合并为一次 awk 后，storageScan 主循环里仍剩下的每项外进程是：`timeout du -sb`（测量必需，保留）、`adgod_storage_enc`（每项一次 `base64 -w 0`，另写 `$T/dpath`/`$T/enc` 两个临时文件再读回）。
- 路径编码可以整批做：成熟做法（本仓库回收站批量移动 `trashMoveBatchBody`、勾选 worker 的 `adgod_enc_on` 流）就是「每条路径补位到 3 字节对齐 → 一次 `base64` → 按组数切回」。本轮复用同一思路做 storageScan，并把补位改成 NUL 字节：零位使末组高 6 位天然是规范值，还原只需按余数把末 2/1 字符换成 `==` / `=`，不再需要引入回收站的 pad 改写函数表。
- 保留能力门：`ADGOD_B64W=1` 与 `${#adgod_bl}=3`（字节长度口径）才走批量，否则维持原逐条 `adgod_storage_enc`（含无 `-w` 设备的 `tr` 回退）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`（`storageScan`）：
  - 主循环前打开 `$T/enc.in`（fd 8），供整批补位路径流；`adgod_enc_batch=1` 时才启用。
  - 主循环成功分支：批量模式下按路径字节长度算 `rem/pad/groups`，写 `sz\trem\tgroups\ttag` 到 `$T/sizes`（fd 6）并把路径补 NUL 字节写 fd 8；逐条回退分支保持原样。
  - 循环后新增整批还原段：一次 `base64 -w 4 < $T/enc.in > $T/enc.raw`，`wc -l` 校验总组数，纯 Shell 按行组数读回 4 字符组拼接、按余数改回规范 `==`/`=`，写出 `sz\tb64\ttag` 并 `mv` 回 `$T/sizes`（后续 sort/TOP30/decode/rank 完全不变）。组数不对齐即报「路径编码失败：扫描未完成」，不输出可能错位的排名。
  - 回退分支保留 `adgod_storage_enc "$T/dpath" "$T/enc"`（无 `-w` 或非字节口径）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round304_storage_paths_encoded_in_single_batch_base64`（5 项含换行/制表符/130 字符长路径：`base64 -w 4` 恰好 1 次、`base64 -w 0` 仅探测 1 次、无 `tr`、排名内容逐项还原） ；`test_storage_scan_encodes_paths_from_file_without_subshell` 收紧为 `-w 0` 1 次 + `-w 4` 1 次。
  - `tools/test_core_logic.py` 新增 `test_round304_storage_path_encoding_single_batch`（批量门、补位/还原文本、回退分支仍在）。
- 外进程：已测量项目路径编码由 N 次 `base64` + 2N 次临时文件写读降为 1 次 `base64 -w 4` + 1 次 `wc -l`；storage 脚本 8305 → 10298 字节（多出批量门/还原段，保留逐条回退）。
- 验证：串行全部 `tools/test_*.py` 通过：cleanup_perf 202、core_logic 72、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 305 轮候选：主题 A/E —— `trashListPreAwkScript` 与消费侧 `consumeDecodeAwkScript` 的 canon/pad 段去重；或 `videoScript` 每缓存目录一次 `date` 预算检查（30 个目录）评估按批；或 `dupscan` 逐候选 `sha256sum` 的批量化可行性；或轮换主题 B（玻璃渲染）/ D（UI）/ F（体积启动）/ G（后台电池）。

## 第 305 轮（2026-12-20）— 主题 E/F：批量 Base64 补位统一改用 NUL 字节，删除 pad 查表函数（脚本更小、单一写法）

### 调研

- 第 304 轮在 storageScan 里验证了「NUL 补位 + 后缀改回规范 `==`/`=`」：补位字节为零时，末组第 2/3 字符的低位天然为 0，规范 Base64 只需按余数去掉末 2/1 字符补 `==`/`=`，不再需要对末位字符做 16/32 分支的 pad 查表。
- 仓库里其余三处批量 Base64 编码（回收站批量移动 `trashMoveBatchBody`、勾选 worker 的 `adgod_enc_on` 流、勾选批量 `adgod_b64_batch_open/next`、勾选回收站删除 dest 预编码）仍用空格补位 + `adgod_b64_pad1/pad2` 查表（`base64PadFunction`，约 0.7KB，被回收站移动库与勾选函数库各带一份）。统一成 NUL 补位后查表函数整体可删。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 删除 `base64PadFunction()` 与 `base64CanonFunction()`（校验统一用 `base64CanonOnlyFunction()`；`trashMoveFunctions()` 不再拼 pad 库）。
  - 四处批量编码补位改 NUL：`adgod_b64_batch_open`（`adgod_bnul`）、`selectionWorker`（`adgod_rnul`）、`trashMoveBatchBody`（`adgod_tbnu`）、`deleteSelectedScript` dest 预编码（`adgod_tbnu`），写法统一为 `adgod_*nul=''; ...; printf "%s$adgod_*nul" "$path" >&fd`。
  - 四处还原统一为后缀写法：余 1 → `${v%??}==`，余 2 → `${v%?}=`（`adgod_pre_enc` / `adgod_tbout` / `adgod_db64`）。
- 测试：
  - `tools/test_common.py`：TrashShell 测试只抽取 `base64CanonOnlyFunction()`。
  - `tools/test_cleanup_perf.py`：round217/218/219/226 的补位文本断言改为 NUL 写法并否定 `%s%*s`；round289 断言回收站/选择脚本不再含 pad 函数、收紧体积上限（batch trash1+empty 回收站=1 42500→41500，delete apkclean 20700→20300）。
  - `tools/test_core_logic.py`：新增 `test_round305_batch_base64_nul_padding_single_source`（源内无 pad 表/`%s%*s`，四类脚本均含 NUL 补位与后缀还原文本）。
- 体积：`scanlist apkclean` 12126 → 11489 字节（-637）；`batch trash1+empty`（回收站=1）40755 字节；行为回归（特殊文件名/中文名/长路径、30+ 候选批量、回收站移动与恢复）全部通过。

### 验证

- 串行全部 `tools/test_*.py` 通过：core_logic 73、code_quality 8（含 SuArgLengthRegressionTest）、cleanup_perf 202、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 306 轮候选：主题 A —— `oldFile` 报告在 awk 内直接累计数量/字节（去掉每文件 `$R` 写与 Shell 求和循环）；或 `videoScript` 每缓存目录一次 `date`；或 `trashListPreAwkScript`/`consumeDecodeAwkScript` 的 V2 字段校验/pad/emit 段 Java 源去重；或轮换主题 B/D/G。

## 第 306 轮（2026-12-20）— 主题 A：oldFile 报告的个数/字节在单次 awk 内累计（去掉每文件写 $R 与 Shell 求和循环）

### 调研

- `oldFile`（旧文件报告，只读）在按大小收集后，用 `awk -F'\t' -v out="$R" '{printf ...; printf "1 %s\n", $1 >> out}'` 为每个文件再写一行到 `$R`，随后 `adgod_sumv "$R"` 在 Shell 里逐行 read+算术求和。`$R` 只有这一处用途，不参与任何勾选/删除逻辑。
- 同批报告任务（bigfiles/dupscan）已在单次 awk 内用 `END{printf "STAT=%d|%d\n", n, b}` 直接出结果；oldFile 也照此在 awk 内 `BEGIN{n=0;b=0}` + 累计并直接输出文案与 STAT，省掉 N 行临时文件写与 N 次 Shell 循环迭代，`adgod_sumv` 在 oldfile 脚本里因无引用被 `pruneHelpers` 裁掉。

### 改动

- `app/src/com/adgod/app/Cleaner.java`（`oldFile`）：awk 改为 `BEGIN{n=0; b=0} {printf "%s 字节  %s\n", $1, $2; n++; b+=$1} END{printf "旧文件 %s 个，共 %s 字节（只报告，点「处理」可勾选删除）\nSTAT=%s|%s\n", n, b, n, b}`，删除 `-v out="$R"` 与 `1 %s >> out`、`adgod_sumv "$R"` 与对应 echo。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round306_oldfile_report_sums_inside_awk`（0 项与 2 项两场景文案与 `STAT` 口径、awk 恰好 1 次、脚本无 `adgod_sumv`/`>> out`）；`test_prelude_sum_and_count_helpers_avoid_command_substitution` 的 oldfile 断言改为新 awk 文本并否定 `adgod_sumv`。
- 外进程/脚本：oldfile 报告由「1 次 awk + N 行 $R 写 + Shell 求和循环」变为「1 次 awk」；脚本 3494 字节（裁剪掉 `adgod_sumv` 定义）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 203、core_logic 73、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 307 轮候选：主题 E —— `trashListPreAwkScript`/`consumeDecodeAwkScript` 的 V2 行校验+字段补位+emit 段 Java 源去重；或主题 A —— `videoScript` 每缓存目录一次 `date` 的预算检查；或 `dupscan` 逐候选 `sha256sum` 批量化评估；或轮换主题 B/D/G。

## 第 307 轮（2026-12-20）— 主题 E：回收站 V2 索引行 awk 判定/补位/解码流前缀收成共用 Java 源（导出脚本逐字节不变）

### 调研

- 发现物：`trashListPreAwkScript`（回收站列表预扫描）与 `consumeDecodeAwkScript`（恢复/清空/勾选消费预扫描）两段 awk 里逐字重复的片段：
  - 行结构判定 `NF != 3 || $1 != "ADGOD_TRASH_V2"`（源内 3 处）；
  - 规范字段判定 `!canon(d) || !canon(o)`（源内 3 处）；
  - `awkPadFix("d") + awkPadFix("o")` 成对调用（源内 2 处）；
  - 解码流前缀写入 `printf "%sAAAA%sAAAA", d, o > <target>`（源内 3 处）。
- 与第 299/302/303 轮一致的单一源原则：抽取 Java 帮助方法拼装片段，生成脚本文本保持逐字节不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `awkV2LineBadCond()`、`awkV2CanonBadCond()`、`awkPadFixPair()`、`awkV2EmitB64(String target)` 四个帮助方法（均在 `awkPadFix` 之后，带第 307 轮注释）。
  - `trashListPreAwkScript()` 与 `consumeDecodeAwkScript()` 全部改用这四个方法拼装；源内三处判定/前缀文本各只剩定义里的 1 处。
- 测试/工具：
  - `tools/test_common.py::trash_shell_helper` 抽取方法清单加入四个新方法（测试用 TrashShell 需要编译它们）。
  - `tools/test_core_logic.py` 新增 `test_round307_trash_v2_awk_fragments_single_source`（四个帮助方法定义+调用次数、源内判定/前缀各 1 处、trashlist/trashrestore 生成脚本里判定与 `%sAAAA%sAAAA` 前缀出现次数）。
- 生成脚本：对 136 份导出（27 task × script/estimate/scanlist + 7 个可勾选任务的 delete/scanlist + trashlist/trashrestore/trashempty + batch，回收站=0/1）与第 306 轮逐字节对比，**0 处差异**（纯 Java 源去重，无行为/体积变化）。

### 验证

- 串行全部 `tools/test_*.py` 通过：core_logic 74、code_quality 8（含 SuArgLengthRegressionTest）、cleanup_perf 203、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收；未改版本、不发包、不 push。

### 后续

- 第 308 轮候选：主题 A —— `videoScript` 每缓存目录一次 `date` 的预算检查（30 目录）；或 `dupscan` 逐候选 `sha256sum` 批量化评估；或 `storageScan` 失败项逐条 awk 转义合并；或轮换主题 B（玻璃渲染）/ D（UI）/ F（体积启动）/ G（后台电池）。

## 第 308 轮（2026-12-20）— 主题 A：dupscan 分片哈希由每候选一次 `sha256sum` 改为每分片一次 `xargs sha256sum --`（带逐文件回退）

### 调研

- `bench_cleanup.py` 快照显示 dupscan 的每候选外进程只剩 `sha256sum`：32 个同大小候选 → 32 次 `sha256sum`（4 个 worker 每文件 fork 一次），是 dupscan 最大头；其余 find/awk/sort 已是最少次数。
- 仓库内既有的批处理惯例（`stat -c %s --`、`du -sk`、`base64 -w 4`）都是「一次批量 + 行数对齐校验 + 失败退回逐条」，本轮把同一模式用在哈希：每分片把合格路径写 NUL 清单并逐条记 1/0 标记，`xargs -0 -n 256 sha256sum --` 整批求哈希，行数与哈希格式全合法才按标记顺序回填 `$T/hashed.$k`；任何不合（含老版 sha256sum 不认 `--`、文件名换行导致输出拆行、不可读文件）都退回原逐文件 `sha256sum < "$f"` 口径，错误语义（可读但哈希失败则 exit 1）不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `dupHashWorkerSh(String candFile, boolean encoded)`：报告版裸路径 / 勾选版 Base64 路径共用的哈希 worker 模板（第一趟校验+清单+标记 → 整批 `xargs -0 -n 256 sha256sum --` → 校验行数/格式（含 GNU 转义行 `\` 前缀剥离）→ 按标记顺序写 `h\tsz\t第三列`；单条合格记录或任何不合即走逐文件回退 `dupHashEmitSh`）。
  - `hashShards(String candFile, boolean encoded, String onFail)` 改为调用该模板；`dupScan` 与 `scanlist dupscan` 两个调用点改为传 `false`/`true`（不再各自拼 workerBody）。
- 测试：
  - `tools/test_cleanup_perf.py` 新增 `test_round308_dupscan_hash_batched_per_shard_with_fallback`（10 个 1.5MB 同内容文件：4 个分片各 1 次 `sha256sum --`、9 个候选正确；包装器拒绝 `--` 时退回逐文件 `sha256sum <` 且输出与快路径逐字节一致）；既有 dupscan 计数断言 11 → 4 并断言带 `--`；round282 体积上限 scanlist dupscan 14000 → 15200（+0.9KB 备注）。
  - `tools/test_core_logic.py`：round299 `dupHashEmitSh(` 计数 3 → 2（定义 + worker 回退段调用）。
- 基准（`tools/bench_cleanup.py`，32 个同大小候选）：sha256sum 32 → 4 次；dupscan script 258.6ms → 103.5ms、scanlist 217.9ms → 83.9ms（宿主机，仅供参考）；输出哈希一致。
- 体积：`scanlist dupscan` 14000→14874 字节；`script dupscan` 5685 字节。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 204、core_logic 74、code_quality 8（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer 通过，`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未构建/未真机验收（设备 toybox `sha256sum --` 兼容性未实测：若不认 `--` 会整批失败并自动退回逐文件口径，结果不变）；未改版本、不发包、不 push。

### 后续

- 第 309 轮候选：主题 A —— `videoScript` 每缓存目录一次 `date` 的预算检查；或 `storageScan` 失败项逐条 awk 转义合并为一次；或主题 E —— `selectionWorker` 与勾选批量 open 的编码/解码段进一步单一源；或轮换主题 B（玻璃渲染）/ D（UI）/ F（体积启动）/ G（后台电池）。
## 第 273 轮（2026-12-19）— 主题 E：单引号转义单遍扫描 + UI 回归对齐

### 改动

1. **`Cleaner.escape` 与 `RootShell.quote` 改为单遍扫描**
   - 仅在含单引号时构建结果，避免 `String.replace` 整串扫描与中间字符串；语义不变。
2. **`tools/test_ui_details.py` 对齐 v3.5.0 重构后的 UI 文本**
   - 更新 5 处过期断言（`remember` 键、`boxMaxWidth`、`heightIn`），保持断言强度。

### 验证结果

- 串行全部 `tools/test_*.py` 均 rc=0。
- `git diff --check` 通过。

## 第 274 轮（2026-12-19）— 主题 E：配置行拆分与 CR 去除单遍合并

### 改动

1. **`Cleaner.configLines` 改为单遍扫描**
   - 拆行与 CR 去除合并，避免 `substring` + `String.replace` 的整串扫描与中间字符串；语义不变（保留行尾空行）。
2. **`Cleaner.norm` 已在未提交半成品中改为无重复 `endsWith`/`substring` 扫描**
   - 与本轮一并提交。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 275 轮（2026-12-19）— 主题 E：readList 配置键判定单次 trim

### 改动

- `Cleaner.readList`：`开启/开关` 键判定只 trim 一次，避免重复 `substring().trim()`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK；`tools/test_core_logic.py` 60 tests OK。

## 第 276 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 避免子串分配

### 改动

- `Cleaner.hasUnsafePathComponents`：`.` / `..` 段判定改为长度与字符比较，避免 `substring` + `String.equals`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK；`tools/test_security_safety.py` 12 tests OK。

## 第 277 轮（2026-12-19）— 主题 E：白名单前缀生成避免 endsWith

### 改动

- `Cleaner` 白名单前缀生成改为末字符比较，避免 `String.endsWith`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 278 轮（2026-12-19）— 主题 E：isWhite 末字符判定

### 改动

- `Cleaner.isWhite`：白名单目录末尾斜线判定改为末字符比较。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 279 轮（2026-12-19）— 主题 E：安全路径尾斜线判定

### 改动

- `safeGlobPath` / `safeJunkPath` / `safeRulePath`：尾斜线判定改为末字符比较。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 280 轮（2026-12-19）— 主题 E：Android/data 缓存根判定避免子串

### 改动

- `Cleaner.isAndroidDataCacheRoot`：用偏移与 `startsWith(prefix, offset)` 判定，避免 `substring`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 281 轮（2026-12-19）— 主题 E：微优化 endsWith/trim/分配

### 改动

- `Cleaner.selectionRoot`：尾斜线判定从 `String.endsWith("/")` 改为末字符比较。
- `Cleaner.valInt`：移除对已 trim 结果的冗余 `trim()`。
- `Cleaner.appendPackageCacheDirs`：避免 `dirs.toString().trim()` 的尾部空格与 trim 分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 282 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 单遍字符扫描

### 改动

- `Cleaner.hasUnsafePathComponents`：改为单遍字符扫描检测 `//` 与 `.`/`..` 段，避免 `indexOf` 与多段索引。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 283 轮（2026-12-19）— 主题 E：配置解析首字符判定

### 改动

- `Cleaner.readList` / `val` / `sortScript`：`startsWith("#"|"="|"-")` 改为首字符比较，避免方法调用与前缀扫描。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 284 轮（2026-12-19）— 主题 E：路径前缀判定首字符化

### 改动

- `Cleaner` 中多处 `startsWith("/")` 改为首字符比较（白名单遍历、`normalizeWhitePath`、`selectionRoot`）。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 285 轮（2026-12-19）— 主题 E：isWhite 边界避免字符串拼接

### 改动

- `Cleaner.isWhite`：末尾斜线边界判定改为字符检查，避免 `x + "/"` 的中间字符串分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 286 轮（2026-12-19）— 主题 E：trashNeedsDedupe 边界避免拼接

### 改动

- `Cleaner.trashNeedsDedupe`：`a.startsWith(b + "/")` 改为 `startsWithSlashBoundary`，避免中间字符串分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 287 轮（2026-12-19）— 主题 E：sortScript 归档边界避免拼接

### 改动

- `Cleaner.sortScript`：目标根判定 `nd.startsWith(ns + "/")` 改为 `startsWithSlashBoundary`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 288 轮（2026-12-19）— 主题 E：safe 路径前缀避免拼接

### 改动

- `Cleaner.safeJunkPath` / `safeRulePath`：`s.startsWith(SD + "/")` 改为 `startsWith(SD)` + 边界字符检查，避免中间字符串分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 289 轮（2026-12-19）— 主题 E：Android/data 前缀常量化

### 改动

- `Cleaner` 新增 `ANDROID_DATA_PREFIX` 常量，`isAndroidDataCacheRoot` 不再每次拼接 `SD + "/Android/data/"`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 290 轮（2026-12-19）— 主题 E：RootShell.isRoot 避免子串

### 改动

- `RootShell.isRoot`：改为直接检查尾段单字符，避免 `substring`/`trim` 与字符串比较。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 291 轮（2026-12-19）— 主题 E：RootEnv 扩展名判定避免 endsWith

### 改动

- `RootEnv`：`.md` 后缀判定改为末字符比较。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 292 轮（2026-12-19）— 主题 E：AdgodScheduler 配置注释判定

### 改动

- `AdgodScheduler.configValues` / `configValue`：`startsWith("#")` 改为首字符比较。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 293 轮（2026-12-19）— 主题 E：RuleDoc 扩展名判定避免 endsWith

### 改动

- `RuleDoc.toDisplay`：`.md` 后缀判定改为末字符比较。

### 验证

- `tools/test_code_quality.py` 8 tests OK。
- `git diff --check` 通过。

## 第 294 轮（2026-12-19）— 主题 E：selectionRoot 双斜线判定避免 contains

### 改动

- `Cleaner.selectionRoot`：`path.contains("//")` 改为 `indexOf("//")`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 295 轮（2026-12-19）— 主题 E：RootShell 错误描述避免 contains

### 改动

- `RootShell.describe`：`msg.contains(...)` 改为 `indexOf(...) >= 0`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 296 轮（2026-12-19）— 主题 E：safeJunkPath 受保护目录避免拼接

### 改动

- `Cleaner` 新增受保护目录常量；`safeJunkPath` 改用 `startsWithSlashBoundary`，避免 `SD + "/..."` 中间字符串分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 297 轮（2026-12-19）— 主题 E：Android/data 缓存根长度前置检查

### 改动

- `Cleaner.isAndroidDataCacheRoot`：在 `startsWith` 前先比较长度，避免对过短路径做前缀扫描。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 299 轮（2026-12-19）— 主题 E：val 键名比较避免 substring/trim 分配

### 改动

- `Cleaner.val`：键名比较改为 `trimmedKeyEquals`，直接按字符比较等号前键名，避免 `substring`/`trim` 中间字符串分配。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 300 轮（2026-12-19）— 主题 E：readList 键名比较避免 substring/trim 分配

### 改动

- `Cleaner.readList`：`开启`/`开关` 键名比较改为 `trimmedKeyEquals`，避免键名 `substring`/`trim` 分配。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 301 轮（2026-12-19）— 主题 E：trashNeedsDedupe 预计算 b 前缀

### 改动

- `Cleaner.trashNeedsDedupe`：对每个 b 预计算通配前缀，避免重复 `firstWildcard`/`substring`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 302 轮（2026-12-19）— 主题 E：isCacheTopRelative 尾段比较避免 regionMatches

### 改动

- `Cleaner.isCacheTopRelative`：`cache`/`code_cache` 尾段改为字符比较，避免 `regionMatches`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 303 轮（2026-12-19）— 主题 E：isAndroidDataCacheRoot 尾段比较避免 startsWith

### 改动

- `Cleaner.isAndroidDataCacheRoot`：`cache`/`files/cache` 判定改为字符比较。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 304 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 冗余边界检查移除

### 改动

- `Cleaner.hasUnsafePathComponents`：`..` 段判定移除冗余 `segStart + 1 < len` 检查。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 305 轮（2026-12-19）— 主题 E：/data/local/tmp 前缀判定辅助方法

### 改动

- `Cleaner` 新增 `isDataLocalTmpPath`；`safeGlobPath`、`safeJunkPath` 与垃圾目录白名单过滤改用该方法，避免重复 `startsWith` 扫描。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 306 轮（2026-12-19）— 主题 E：isAndroidDataCacheRoot 前缀判定避免 startsWith

### 改动

- `Cleaner.isAndroidDataCacheRoot`：先 `startsWith(SD)`，再逐字符校验 `/Android/data/`，避免整段前缀扫描。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 307 轮（2026-12-19）— 主题 E：safeJunkPath 复用 pathUnderRoot

### 改动

- `Cleaner.safeJunkPath`：SD 根判定改为复用 `pathUnderRoot(s, SD)`，减少重复边界检查。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 308 轮（2026-12-19）— 主题 E：safeRulePath 复用 pathUnderRoot

### 改动

- `Cleaner.safeRulePath`：SD 根判定改为复用 `pathUnderRoot(s, SD)`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 309 轮（2026-12-19）— 主题 E：safeJunkPath 受保护目录复用 pathUnderRoot

### 改动

- `Cleaner.safeJunkPath`：受保护目录边界判定改为复用 `pathUnderRoot`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 310 轮（2026-12-19）— 主题 E：firstWildcard 避免 Math.min

### 改动

- `Cleaner.firstWildcard`：用条件返回代替 `Math.min`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 311 轮（2026-12-19）— 主题 E：val 返回值避免 substring+trim 双分配

### 改动

- `Cleaner.val`：返回值改为 `trimSubstring`，一次截取并 trim。
- `Cleaner` 新增 `trimSubstring` 辅助方法。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 312 轮（2026-12-19）— 主题 E：readList 返回值避免 substring+trim 双分配

### 改动

- `Cleaner.readList`：值与 `-` 前缀处理改为 `trimSubstring`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 313 轮（2026-12-19）— 主题 E：sortScript 分隔符分支避免 substring+trim 双分配

### 改动

- `Cleaner.sortScript`：`|`/`｜` 分隔分支改为 `trimSubstring`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 314 轮（2026-12-19）— 主题 E：norm 初始 trim 改用 trimSubstring

### 改动

- `Cleaner.norm`：初始 `trim()` 改为 `trimSubstring`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 315 轮（2026-12-19）— 主题 E：safeJunkPath/safeRulePath 初始 trim 改用 trimSubstring

### 改动

- `Cleaner.safeJunkPath`、`safeRulePath`：初始 `trim()` 改为 `trimSubstring`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 316 轮（2026-12-19）— 主题 E：白名单去重改用 HashSet

### 改动

- `Cleaner.trashScript`：白名单去重改用 `HashSet`，避免 `ArrayList.contains`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 317 轮（2026-12-19）— 主题 E：黑名单去重改用 HashSet

### 改动

- `Cleaner.trashScript`：额外黑名单去重改用 `HashSet`，避免 `ArrayList.contains`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 318 轮（2026-12-19）— 主题 E：runAllOnce 去重改用 HashSet

### 改动

- `Cleaner.runAllOnce`：安全/跳过任务 ID 去重改用 `HashSet`，避免 `ArrayList.contains`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 319 轮（2026-12-19）— 主题 E：trashNeedsDedupe 避免重复 indexOf/firstWildcard

### 改动

- `Cleaner.trashNeedsDedupe`：缓存 `*`/`?` 位置与首个通配符下标，避免重复扫描。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 320 轮（2026-12-19）— 主题 E：selectionRoot 路径常量缓存

### 改动

- `Cleaner` 新增 `SD_DCIM_SCREENSHOTS`、`SD_PICTURES_SCREENSHOTS`、`SD_ANDROID_DATA`、`SD_ANDROID_OBB` 常量；`selectionRoot` 复用常量避免重复拼接（`SD + "/Download"` 保留回归断言形式）。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 321 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 合并双斜线扫描

### 改动

- `Cleaner.hasUnsafePathComponents`：将双斜线检测合并进分段扫描单遍循环。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 322 轮（2026-12-19）— 主题 E：trashNeedsDedupe 边界判定复用 pathUnderRoot

### 改动

- `Cleaner.trashNeedsDedupe`：`startsWithSlashBoundary` 改为 `pathUnderRoot`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 323 轮（2026-12-19）— 主题 E：sortScript 边界判定复用 pathUnderRoot

### 改动

- `Cleaner.sortScript`：`startsWithSlashBoundary(nd, ns)` 改为 `pathUnderRoot(nd, ns)`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 324 轮（2026-12-19）— 主题 E：trashNeedsDedupe 预计算通配符与前缀

### 改动

- `Cleaner.trashNeedsDedupe`：预计算每个条目的通配符标志与前缀字符串，内层循环复用，避免重复 `indexOf`/`substring`。

### 验证

- 串行运行全部 `tools/test_*.py`，全部 OK。
- `git diff --check` 通过。

## 第 325 轮（2026-12-19）— 主题 E：normalizeWhitePath 词法规范化替代 NIO

### 改动

- `Cleaner.normalizeWhitePath`：改为手写词法规范化（折叠重复斜线与 `.` 段，`..` 不越过根），避免 `Paths.get().normalize()` 对象分配；行为经多用例对照 Java `Path.normalize` 一致。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 326 轮（2026-12-19）— 主题 E：hasUnsafeSelectionSegment 单遍扫描

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：改为单遍字符扫描，避免 `indexOf('/')` 重复扫描。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 327 轮（2026-12-19）— 主题 E：safeJunkPath/safeRulePath/norm 跳过无空白 trim

### 改动

- `Cleaner.safeJunkPath`、`safeRulePath`、`norm`：输入两端无空白时直接复用原字符串，避免不必要的 `trimSubstring` 分配。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 328 轮（2026-12-19）— 主题 E：val/readList 跳过无空白 trim

### 改动

- `Cleaner.val`、`readList`：输入两端无空白时直接复用原字符串，避免不必要的 `trim` 分配。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 329 轮（2026-12-19）— 主题 E：valInt 空值提前返回

### 改动

- `Cleaner.valInt`：配置值为空时提前返回默认值，避免不必要的 `Integer.parseInt` 异常路径。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 330 轮（2026-12-19）— 主题 E：isWhitePrepared 长度快速分支

### 改动

- `Cleaner.isWhitePrepared`：按长度先分支，减少不必要 `startsWith` 全串扫描。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 331 轮（2026-12-19）— 主题 E：isPackageLike 最小长度提前返回

### 改动

- `Cleaner.isPackageLike`：包名至少 `a.b`（3 字符），提前拒绝过短输入。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 332 轮（2026-12-19）— 主题 E：isCacheTopRelative 最小长度提前返回

### 改动

- `Cleaner.isCacheTopRelative`：缓存目录名至少 5 字符，提前拒绝过短输入。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 333 轮（2026-12-19）— 主题 E：isAndroidDataCacheRoot 最小长度提前返回

### 改动

- `Cleaner.isAndroidDataCacheRoot`：缓存根路径至少包含包名与 cache 段，提前拒绝过短输入。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 334 轮（2026-12-19）— 主题 E：safeJunkPath 复用 SD 边界结果

### 改动

- `Cleaner.safeJunkPath`：SD 边界判定结果复用至最终返回，避免重复 `pathUnderRoot`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 335 轮（2026-12-19）— 主题 E：isWhite 长度快速分支

### 改动

- `Cleaner.isWhite`：按长度先分支，减少不必要 `startsWith` 全串扫描。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 336 轮（2026-12-19）— 主题 E：trashNeedsDedupe 复用 firstWildcard

### 改动

- `Cleaner.trashNeedsDedupe`：使用 `firstWildcard` 计算通配符位置，减少重复 `indexOf` 逻辑。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 337 轮（2026-12-19）— 主题 E：isAndroidDataCacheRoot 使用原生 startsWith

### 改动

- `Cleaner.isAndroidDataCacheRoot`：前缀判定改用 `p.startsWith(ANDROID_DATA_PREFIX)`，移除逐字符 SD/Android/data 校验。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 338 轮（2026-12-19）— 主题 E：isDataLocalTmpPath 使用原生 startsWith

### 改动

- `Cleaner.isDataLocalTmpPath`：前缀判定改用 `s.startsWith("/data/local/tmp/")`，移除逐字符校验。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 339 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 双斜线原生检测

### 改动

- `Cleaner.hasUnsafePathComponents`：双斜线检测改用 `s.indexOf("//")`，移除循环内逐字符判断。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 340 轮（2026-12-19）— 主题 E：hasUnsafeSelectionSegment 双斜线原生检测

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：双斜线检测改用 `path.indexOf("//")`，提前返回。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 341 轮（2026-12-19）— 主题 E：白名单前缀 endsWith 原生判定

### 改动

- `Cleaner.trashScript`：白名单尾斜杠判定改用 `wl.endsWith("/")`。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 342 轮（2026-12-19）— 主题 E：尾斜杠 endsWith 原生判定

### 改动

- `Cleaner.safeJunkPath`、`safeRulePath`：尾斜杠判定改用 `s.endsWith("/")`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 343 轮（2026-12-19）— 主题 E：selectionRoot 原生字符串判定

### 改动

- `Cleaner.selectionRoot`：双斜线与尾斜杠判定改用 `contains`/`endsWith`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 344 轮（2026-12-19）— 主题 E：安全路径换行/NUL 原生检测

### 改动

- `Cleaner.safeJunkPath`、`safeRulePath`：换行/回车/NUL 检测改用 `contains`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 345 轮（2026-12-19）— 主题 E：normalizeWhitePath 原生字符串判定

### 改动

- `Cleaner.normalizeWhitePath`：NUL/换行/回车检测改用 `contains`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 346 轮（2026-12-19）— 主题 E：selectionRoot NUL 原生检测

### 改动

- `Cleaner.selectionRoot`：NUL 检测改用 `contains`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `git diff --check` 通过。

## 第 347 轮（2026-12-19）— 主题 E：readList/val 原生 startsWith

### 改动

- `Cleaner.val`、`readList`：注释/等号/减号判定改用 `startsWith`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 348 轮（2026-12-19）— 主题 E：isWhitePrepared 使用 isEmpty

### 改动

- `Cleaner.isWhitePrepared`：空字符串判定改用 `isEmpty()`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 349 轮（2026-12-19）— 主题 E：isWhite 使用 isEmpty

### 改动

- `Cleaner.isWhite`：空字符串判定改用 `isEmpty()`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 350 轮（2026-12-19）— 主题 E：isSelectable 使用静态集合

### 改动

- `Cleaner.isSelectable`：改为静态 `HashSet` 包含判定，避免链式 `equals`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_code_quality.py` 8 tests OK。
- `git diff --check` 通过。

## 第 351 轮（2026-12-19）— 主题 E：isAnalysisTask 使用静态集合

### 改动

- `Cleaner.isAnalysisTask`：静态初始化分析任务集合，查询改为 `contains`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_code_quality.py` 8 tests OK。
- `git diff --check` 通过。

## 第 352 轮（2026-12-19）— 主题 E：isCacheTopRelative 使用 regionMatches

### 改动

- `Cleaner.isCacheTopRelative`：缓存目录名判定改用 `regionMatches`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 353 轮（2026-12-19）— 主题 E：isAndroidDataCacheRoot 使用 regionMatches

### 改动

- `Cleaner.isAndroidDataCacheRoot`：缓存目录名判定改用 `regionMatches`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 354 轮（2026-12-19）— 主题 E：hasUnsafeSelectionSegment 使用 regionMatches

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：`.adgod-trash` 段判定改用 `regionMatches`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 355 轮（2026-12-19）— 主题 E：hasUnsafePathComponents 使用 startsWith

### 改动

- `Cleaner.hasUnsafePathComponents`：`.`/`..` 段判定改用 `startsWith`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 356 轮（2026-12-19）— 主题 E：hasUnsafeSelectionSegment 使用 startsWith

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：`.`/`..` 段判定改用 `startsWith`。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `git diff --check` 通过。

## 第 357 轮（2026-12-19）— 主题 E：trashNeedsDedupe 数组缓存

### 改动

- `Cleaner.trashNeedsDedupe`：列表转数组，避免循环中重复 `get` 调用。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 358 轮（2026-12-20）— 主题 E：trimSubstring 空范围与越界防护

### 改动

- `Cleaner.trimSubstring`：增加 `start >= end` 提前返回空串与循环后边界检查，避免 `substring` 越界；无空白时复用原字符串。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 359 轮（2026-12-20）— 主题 E：sortScript 使用 trimSubstring

### 改动

- `Cleaner.sortScript`：规则行初始 `trim()` 改为 `trimSubstring`，无空白时复用原字符串。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 360 轮（2026-12-20）— 主题 E：isWhitePrepared 长度快速分支

### 改动

- `Cleaner.isWhitePrepared`：候选路径长度小于白名单项时提前跳过，减少 `startsWith` 全串扫描。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 361 轮（2026-12-20）— 主题 E：normalizeWhitePath 段判定字符比较

### 改动

- `Cleaner.normalizeWhitePath`：`.` / `..` 段判定改为长度与字符比较，避免 `substring` + `equals`。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 362 轮（2026-12-20）— 主题 E：hasUnsafePathComponents 段判定字符比较

### 改动

- `Cleaner.hasUnsafePathComponents`：`.` / `..` 段判定改为字符比较，避免 `startsWith` 调用开销。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 363 轮（2026-12-20）— 主题 E：hasUnsafeSelectionSegment 段判定字符比较

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：`.` / `..` 段判定改为字符比较，避免 `startsWith` 调用开销。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `git diff --check` 通过。

## 第 364 轮（2026-12-20）— 主题 E：路径前缀判定改为字符比较

### 改动

- `Cleaner.startsWithSlashBoundary`、`Cleaner.isDataLocalTmpPath`、`Cleaner.pathUnderRoot`：把 `startsWith`/长度判定改为显式字符循环比较，避免前缀检查中的额外方法调用与中间字符串分配；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 365 轮（2026-12-20）— 主题 E：白名单前缀匹配改为字符比较

### 改动

- `Cleaner.isWhite` 与 `Cleaner.isWhitePrepared`：等长比较改用 `equals`，前缀比较改用显式字符循环，避免 `startsWith` 调用开销；匹配语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 366 轮（2026-12-20）— 主题 E：白名单路径规范化避免集合分配

### 改动

- `Cleaner.normalizeWhitePath`：用单个 `StringBuilder` 直接折叠 `.`/`..` 段，移除 `ArrayList<String>` 与每段 `substring` 分配；`..` 通过截断最后一个斜杠实现，语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 367 轮（2026-12-20）— 主题 E：Android/data 缓存根与去重前缀判定字符比较

### 改动

- `Cleaner.isAndroidDataCacheRoot` 与 `Cleaner.trashNeedsDedupe`：前缀匹配改为显式字符循环，避免 `startsWith` 调用；去重判定语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 368 轮（2026-12-20）— 主题 E：配置解析前缀判定字符比较

### 改动

- `Cleaner.val` 与 `Cleaner.readList`：`#`/`=`/`-` 前缀判定改为 `charAt(0)` 字符比较，避免 `startsWith` 调用；解析语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 369 轮（2026-12-20）— 主题 E：不安全路径组件检测单遍扫描

### 改动

- `Cleaner.hasUnsafePathComponents`：把独立的 `//` 检测合并进同一遍历循环，避免二次字符串扫描；检测语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 370 轮（2026-12-20）— 主题 E：勾选路径不安全段检测去冗余

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：移除冗余的 `//` 预扫描，因分段遍历已能检出空段；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 371 轮（2026-12-20）— 主题 E：尾斜杠判定字符比较

### 改动

- `Cleaner` 白名单前缀生成与 `safeJunkPath`/`safeRulePath`：尾斜杠判定改为 `charAt` 字符比较，避免 `endsWith` 调用；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 372 轮（2026-12-20）— 主题 E：通配符位置查找单遍扫描

### 改动

- `Cleaner.firstWildcard`：由两次 `indexOf` 改为单遍字符扫描，减少重复遍历；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 373 轮（2026-12-20）— 主题 E：selectionRoot 尾斜杠判定字符比较

### 改动

- `Cleaner.selectionRoot`：尾斜杠判定改为 `charAt` 字符比较，避免 `endsWith` 调用；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- 其余 `tools/*.py` 串行全过。
- `git diff --check` 通过。

## 第 401 轮（2026-12-20）— 主题 C：补完 su stdin 迁移与参数长度回归

### 改动

- `RootShell`：完成 su 脚本经 stdin 管道写入（argv 恒定 `{su}`），移除临时脚本文件路径；`isRoot`/`quote`/`describe` 简化。
- `Cleaner.isPackageLike`：首字符查表快速拒绝。
- `tools/test_code_quality.py`：并发 su 桩改为校验 argv 为空并从 stdin 读脚本；新增 `SuArgLengthRegressionTest`（禁止 `-c` 传脚本）。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- 其余 `tools/*.py` 串行全过。

## 第 402 轮（2026-12-20）— 主题 E：移除已保证非空路径的冗余长度检查

### 改动

- `Cleaner.safeGlobPath`/`safeJunkPath`/`safeRulePath`/`selectionRoot`：此前已校验长度，去掉 `length() > 0 &&` 冗余判断；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 403 轮（2026-12-20）— 主题 E：selectionRoot 安全段检测吸收冗余扫描

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：新增 NUL 检测，单遍覆盖。
- `Cleaner.selectionRoot`：移除 `contains("\u0000")`/`contains("//")`/尾斜杠三项冗余校验，全部由安全段检测覆盖；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_code_quality.py` 10 tests OK。

## 第 404 轮（2026-12-20）— 主题 E：白名单前缀末字符判定去冗余长度检查

### 改动

- `Cleaner` 白名单前缀生成：白名单项经 `normalizeWhitePath` 保证非空，去掉 `wl.length() > 0 &&` 冗余判断；语义保持不变。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 405 轮（2026-12-20）— 主题 E：isWhite 尾斜杠判定去冗余长度检查

### 改动

- `Cleaner.isWhite`：白名单项已过滤空值，去掉 `xlen > 0 &&` 冗余判断；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 406 轮（2026-12-20）— 主题 E：pathUnderRoot 首字符快速拒绝

### 改动

- `Cleaner.pathUnderRoot`：在 `startsWith` 前先比较首字符，避免对首字符不匹配的候选做前缀扫描；空 root 直接拒绝；语义保持不变。

### 验证

- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_core_logic.py` 60 tests OK。

## 第 407 轮（2026-12-20）— 主题 E：startsWithSlashBoundary 首字符快速拒绝

### 改动

- `Cleaner.startsWithSlashBoundary`：在 `startsWith` 前先比较首字符，空 b 直接拒绝；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。

## 第 408 轮（2026-12-20）— 主题 E：isAndroidDataCacheRoot 首字符快速拒绝

### 改动

- `Cleaner.isAndroidDataCacheRoot`：空/非斜杠路径直接拒绝，避免对过短/非法路径做前缀扫描；语义保持不变。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 409 轮（2026-12-20）— 主题 E：isDataLocalTmpPath 首字符快速拒绝

### 改动

- `Cleaner.isDataLocalTmpPath`：空/非斜杠路径直接拒绝，避免对非法路径做前缀扫描；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。

## 第 410 轮（2026-12-20）— 主题 E：白名单条目输出去冗余校验

### 改动

- `Cleaner` trash 脚本白名单输出：白名单经规范化与去重，去掉长度/NUL 冗余校验，只保留首字符 `'/'` 判定；语义保持不变。

### 验证

- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 411 轮（2026-12-20）— 主题 E：isPackageLike 末字符快速拒绝

### 改动

- `Cleaner.isPackageLike`：包名不能以点号结尾，末字符为 `'.'` 时直接拒绝，避免无效输入进入主循环；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。

## 第 412 轮（2026-12-20）— 主题 E：timeoutFor 改用 switch 分派

### 改动

- `Cleaner.timeoutFor`：由多条字符串 `equals` 链改为 `switch` 分派，语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。

## 第 413 轮（2026-12-20）— 主题 E：isSelectable 改用 switch 分派

### 改动

- `Cleaner.isSelectable`：由 `HashSet.contains` 改为 `switch` 分派，移除集合分配；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。

## 第 414 轮（2026-12-20）— 主题 E：通配符检测复用 firstWildcard

### 改动

- `Cleaner` 黑名单/勾选处理：两处 `indexOf('*')/indexOf('?')` 改为复用 `firstWildcard` 单遍扫描；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。

## 第 415 轮（2026-12-20）— 主题 E：isWhitePrepared 相等引用快速命中

### 改动

- `Cleaner.isWhitePrepared`：精确匹配先做引用相等判断，再调用 `equals`；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。

## 第 416 轮（2026-12-20）— 主题 E：isWhite 相等引用快速命中

### 改动

- `Cleaner.isWhite`：精确匹配先做引用相等判断，再调用 `equals`；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。

## 第 417 轮（2026-12-20）— 主题 E：hasUnsafePathComponents 空路径快速返回

### 改动

- `Cleaner.hasUnsafePathComponents`：空字符串直接返回 false，跳过扫描；语义保持不变。

### 验证

- `tools/test_security_safety.py` 12 tests OK。

## 第 418 轮（2026-12-20）— 主题 E：isAnalysisTask 改用 switch 分派

### 改动

- `Cleaner.isAnalysisTask`：由集合初始化与 `contains` 改为 `switch` 分派，移除运行时集合分配；语义保持不变。

### 验证

- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_code_quality.py` 10 tests OK。

## 第 419 轮（2026-12-20）— 主题 E：isWhite/isWhitePrepared 首字符快速拒绝

### 改动

- `Cleaner.isWhite` / `Cleaner.isWhitePrepared`：在长度与空值校验后、进入前缀/相等比较前，先比较候选路径与白名单条目的首字符，不一致直接跳过；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 420 轮（2026-12-20）— 主题 E：isCacheTopRelative 首字符快速拒绝

### 改动

- `Cleaner.isCacheTopRelative`：入口增加空值/空串与首字符包名字符表校验，不匹配时直接返回 false，跳过 `indexOf('/')` 与后续包名扫描；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 421 轮（2026-12-20）— 主题 E：firstWildcard 改用原生 indexOf

### 改动

- `Cleaner.firstWildcard`：由字符循环改为两次 `String.indexOf` 取最小，语义保持不变，利用原生扫描。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 422 轮（2026-12-20）— 主题 E：trimmedKeyEquals 改用 regionMatches

### 改动

- `Cleaner.trimmedKeyEquals`：键名比较由字符循环改为 `String.regionMatches`，语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 423 轮（2026-12-20）— 主题 E：parseStats/parsePartialStats 空文本快速返回

### 改动

- `Cleaner.parseStats` / `parsePartialStats`：空字符串直接返回零值，跳过正则匹配；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 424 轮（2026-12-20）— 主题 E：RootShell.quote 改用单遍转义

### 改动

- `RootShell.quote`：由 `String.replace` 改为单遍 `StringBuilder` 转义，语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 425 轮（2026-12-20）— 主题 E：q 空值快速返回

### 改动

- `Cleaner.q`：null 输入直接返回 `''`，避免进入 `escape`；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 426 轮（2026-12-20）— 主题 E：norm 空值快速返回

### 改动

- `Cleaner.norm`：null 输入直接返回空串，避免后续 trim 判断；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 427 轮（2026-12-20）— 主题 E：configLines 空文本快速返回

### 改动

- `Cleaner.configLines`：空字符串直接返回空列表，跳过遍历；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 428 轮（2026-12-20）— 主题 E：trimSubstring 空串快速返回

### 改动

- `Cleaner.trimSubstring`：空字符串直接返回空串，跳过边界判断；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 429 轮（2026-12-20）— 主题 E：AdgodScheduler 配置空文本快速返回

### 改动

- `AdgodScheduler.configValue` / `configValues`：空字符串直接返回空值/空映射，跳过逐行扫描；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 430 轮（2026-12-20）— 主题 E：RootShell.whichInPath 空 PATH 快速跳过

### 改动

- `RootShell.whichInPath`：PATH 为空时跳过目录扫描循环；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 431 轮（2026-12-20）— 主题 E：RootEnv.read 空 Context 快速返回

### 改动

- `RootEnv.read`：Context 为 null 时直接返回空串，避免空指针；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 432 轮（2026-12-20）— 主题 E：LogTail.read 空文件快速返回

### 改动

- `LogTail.read`：file 为 null 时直接返回空串，避免空指针；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 433 轮（2026-12-20）— 主题 E：Notifier 空 Context 快速返回

### 改动

- `Notifier.enabled` / `hasPermission`：Context 为 null 时直接返回 false，避免空指针；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 434 轮（2026-12-20）— 主题 E：RootEnv.dir 空 Context 快速返回

### 改动

- `RootEnv.dir`：Context 为 null 时返回基于目录名的 File，避免空指针；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 435 轮（2026-12-20）— 主题 E：AdgodScheduler.rescheduleAll 空 Context 快速返回

### 改动

- `AdgodScheduler.rescheduleAll`：Context 为 null 时直接返回 -1，避免空指针；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 436 轮（2026-12-20）— 主题 E：RootShell.isRoot 空输出快速返回

### 改动

- `RootShell.isRoot`：输出为空时直接返回 false，跳过后续查找；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 437 轮（2026-12-20）— 主题 A：Cleaner.saturatingAdd b==0 快速返回

### 改动

- `Cleaner.saturatingAdd`：b 为 0 时直接返回 a，跳过溢出比较与加法；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 438 轮（2026-12-20）— 主题 E：AdgodScheduler.nextTrigger 空输入快速返回

### 改动

- `AdgodScheduler.nextTrigger`：输入为 null 或空串时直接返回 -1，跳过 trim 与后续解析；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。

## 第 439 轮（2026-12-20）— 主题 E：RootEnv.isKnown 空/null 快速返回

### 改动

- `RootEnv.isKnown`：name 为 null 或空串时直接返回 false，跳过归一化与遍历；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 440 轮（2026-12-20）— 主题 E：RootEnv.fileNameOf 空/null 快速返回

### 改动

- `RootEnv.fileNameOf`：display 为 null 或空串时直接返回空串，跳过归一化；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 441 轮（2026-12-20）— 主题 E：Cleaner.isAnalysisTask 空串快速返回

### 改动

- `Cleaner.isAnalysisTask`：id 为 null 或空串时直接返回 false，跳过 switch；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 442 轮（2026-12-20）— 主题 E：Cleaner.timeoutFor 空串快速返回

### 改动

- `Cleaner.timeoutFor`：id 为 null 或空串时直接返回默认 90000ms，跳过 switch；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 443 轮（2026-12-20）— 主题 E：RuleDoc.docFor 空/null 快速返回

### 改动

- `RuleDoc.docFor`：displayName 为 null 或空串时直接返回 intro()，跳过 toDisplay；语义保持不变。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 444 轮（2026-12-20）— 主题 E：多处空串快速返回

### 改动

- `Cleaner.isSelectable`：id 为 null 或空串时直接返回 false，跳过 switch。
- `Cleaner.firstWildcard`：s 为 null 或空串时直接返回 -1，与 indexOf 语义一致。
- `Cleaner.safeJunkPath` / `safeRulePath`：p 为 null 或空串时直接返回 false。
- `Cleaner.norm` / `escape`：空串直接返回，避免后续扫描。
- `Cleaner.q`：空串直接返回 `''`。
- `Cleaner.pathUnderRoot`：path/root 为空时直接返回 false。
- `Cleaner.val`：text 为空时直接返回空串。
- `RootEnv.displayNameOf` / `resolveName`：空串直接返回空串。
- `RuleDoc.toDisplay`：空串直接返回空串。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 445 轮（2026-12-20）— 主题 E：更多空串快速返回

### 改动

- `Cleaner.readList`：text 为空时直接返回空列表。
- `Cleaner.isWhitePrepared`：path 为空时直接返回 false。
- `RootShell.quote`：空串直接返回 `''`。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 446 轮（2026-12-20）— 主题 E：hasUnsafeSelectionSegment 空串快速返回 + startsWithSlashBoundary 早退

### 改动

- `Cleaner.hasUnsafeSelectionSegment`：空串直接视为不安全（与 null 一致）。
- `Cleaner.startsWithSlashBoundary`：提前缓存 a/b 长度并合并空串/长度条件，减少重复 length() 调用。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 447 轮（2026-12-20）— 主题 E：trashNeedsDedupe 小列表早退

### 改动

- `Cleaner.trashNeedsDedupe`：列表元素数 <= 1 时直接返回 false，跳过数组分配与双重循环。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 448 轮（2026-12-20）— 主题 E：val/valInt/trimmedKeyEquals 空串快速返回

### 改动

- `Cleaner.val`：key 为空时直接返回空串。
- `Cleaner.valInt`：text 为空时直接返回默认值。
- `Cleaner.trimmedKeyEquals`：key 为空时直接返回 false。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 449 轮（2026-12-20）— 主题 E：hasUnsafePathComponents 空串视为不安全

### 改动

- `Cleaner.hasUnsafePathComponents`：空串与 null 一样返回 true（调用方均在更早阶段拦截空串，语义保持不变）。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 450 轮（2026-12-20）— 主题 E：AdgodScheduler configLineEnd/configEquals 空串快速返回

### 改动

- `AdgodScheduler.configLineEnd`：text 为 null 时直接返回 0。
- `AdgodScheduler.configEquals`：line 为空时直接返回 -1。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 451 轮（2026-12-20）— 主题 E：MainActivity valueOf/parseKeyValue 空串快速返回

### 改动

- `MainActivity.valueOf`：cfg 或 key 为空时直接返回空串。
- `MainActivity.parseKeyValue`：空行直接返回 null。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。

## 第 452 轮（2026-12-20）— 主题 E：BootReceiver.handlesAction 空串快速返回

### 改动

- `BootReceiver.handlesAction`：action 为 null 或空串时直接返回 false。

### 验证

- `tools/test_code_quality.py` 10 tests OK。
- `tools/test_core_logic.py` 60 tests OK。
- `tools/test_security_safety.py` 12 tests OK。
- `tools/test_cleanup_perf.py` 182 tests OK。
- `tools/test_ui_details.py` 98 tests OK。
- `tools/test_battery_background.py` 14 tests OK。
- `tools/test_size_startup.py` 3 tests OK。
- `tools/test_trash_legacy_warnings.py` 13 tests OK。
- `tools/test_glass_render.py` ALL PASS。
- `tools/test_module_installer.py` OK。
## 第 273 轮（newsites round 206，2026-12-19）— 主题 A：回收站脚本去除未使用的索引消费逻辑

### 调研

- 阅读 Toybox `toys/posix/xargs.c`（`~/workspace/adgod-codex-loop/research-repo-wb/toybox`，commit `887dc65`，0BSD）：`xargs_main` 按参数/命令行预算组批，并为每批构造 argv 后执行命令。worker 的 `sh -c` 程序串会作为每批的参数传递并解析，故应避免注入该 worker 不会调用的索引恢复/删除函数；只借鉴最小 worker 负载原则，不复制上游代码。
- 回看半成品提交 `37460af`：已拆出 `trashCoreFunctions()` 与 `trashConsumeFunction()`，但清理前奏、嵌套移动 worker 与回收站列表仍拼接完整 helper，拆分尚未产生脚本体积/解析成本收益。

### 改动

- `Cleaner.java`：清理前奏、回收站 `adgod_mv_list` 批 worker 和 `trashListScript()` 改用核心 helper；恢复、清空及勾选恢复/删除仍使用完整 helper，消费能力未移除。
- `tools/test_cleanup_perf.py`：新增 round206 生成脚本与真实回收站移动回归，验证清理/列表脚本不包含 `adgod_consume_index()`、恢复/清空仍包含，并检查两项文件、索引记录与 `STAT`；更新 round241 断言，将清空专用计数检查放回清空脚本。

### 验证

- 清理回归 `test_cleanup_perf.py` 183 项通过；此前 `test_ui_details.py` 的 5 个失败均为已提交 UI 优化后的旧源码字符串预期（Hero modifier、FlowRow 宽度变量、Hero span style remember key），已同步断言，不改 UI 实现。
- 串行执行全部 `tools/*.py` 通过：benchmark、cleanup 183、code quality 8、core logic 60、glass ALL PASS、installer 7、security 12、size/startup 3、trash legacy 13、UI 98；`test_common.py` 无独立测试入口。
- 未做 Android/Kotlin 构建或真机验证；未改版本、不发包、不 push。
- 未做 Android/Kotlin 构建或真机验证；未改版本、不发包、不 push。

## 第 274 轮（newsites round 207，2026-12-19）— 主题 A/F：一键批处理脚本共享前奏

### 调研

- 承接半成品提交 `37460af`（拆出 `trashCoreFunctions()` / `trashConsumeFunction()`）与 round206，审视一键清理路径 `runAllOnce`：旧实现把每个任务的 `scriptFor(c,id,false,cfgCache)` 完整拼进批次脚本，而每个 `scriptFor` 都自带一份完整 `prelude()`（几十个 shell 函数定义 + 常量大段）。N 项开启任务即重复 N 份前奏，脚本体积与 `su` 一次性传给 shell 的解析成本随任务数线性膨胀，属纯浪费。
- 参考 Toybox `xargs` 的组批思路（每批最小负载、避免注入 worker 不用的代码），结合此前 round273 的 helper 拆分：批处理只需在批次头部注入一份公共函数，任务体在各自子 shell 中执行即可（子 shell 继承父 shell 的函数定义与导出变量），任务间变量/退出码仍互相隔离。

### 改动

- `Cleaner.java`：
  - 新增 `batchScriptFor(c, ids, safeIds, skippedIds)`：统一遍历 id，只收集 `scriptBody()`（不含前奏），返回 `runAllScript(..., sharedPrelude)`；`runAllOnce` 改为调用它。
  - `preludeForBatch(trash)`：回收站模式下把前奏里的一次性锁探测 `adgod_lock_index || exit 1; adgod_unlock_index;` 改写为批次级标记 `adgod_batch_lock`，避免前奏重复注入时的整体 `exit` 中断整批。
  - `BATCH_TASK_PREFIX`：每个任务子 shell 开头检查 `adgod_batch_lock`（锁不可用则仅该任务 exit 1）并复位 `ADGOD_EST/ADGOD_TAG`；`runAllScript` 新增 `sharedPrelude` 重载，前奏仅出现一次。
  - `scriptFor` 抽出 `scriptBody()`，单项/预估路径行为不变。
- `tools/test_common.py`：harness 新增 `batch` 导出模式。
- `tools/test_cleanup_perf.py`：新增 round207，断言批次只含一份 `adgod_sumv/adgod_rm_list/adgod_rmdir_list`、每任务体一份状态前缀、体积 < 逐项总和的 1/5、跳过项提示正确、无 `adgod_consume_index`；并用 `flock` 退出 1 的包装器断言锁不可用时两个任务均退出 1、输出「任务失败」且不打印「全部完成」。
- `tools/test_core_logic.py`：同步 `runAllOnce`/`batchScriptFor`/`scriptBody` 结构断言。

### 验证

- 串行全部 `tools/*.py` 通过：cleanup 184、code quality 8、core logic 60、battery 14、security 12、trash legacy 13、size/startup 3、module installer 通过、UI 98；`test_glass_render.py` ALL PASS，`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验证；未改版本、不发包、不 push。

### 后续

- 第 275 轮候选：`estimateScript` 同样为每项注入完整前奏，可复用批次共享前奏降低预估调用体积；或继续 `selectionFind` 整盘超时、`cacheTopScan` 批量 `du` 预算；也可回到玻璃 GPU/UI 主题轮换。

## 第 275 轮（newsites round 208，2026-12-19）— 主题 A/F：预估批次共享 shell 前奏

### 调研

- 承接 round207 的一键清理共享前奏优化，检查 `estimateScript` 仍对每个有效 id 调用 `scriptFor(..., true, ...)`，导致任务数为 N 时重复注入 N 份相同 `prelude(false)`；这是批量预估脚本体积及 shell 解析成本的线性冗余。
- 阅读 Toybox `toys/posix/xargs.c`（本地 `research-repo-wb/toybox`，commit `887dc65`，Toybox LICENSE 为 0BSD）：其 worker 按参数/字节预算分组执行；本轮仅借鉴“共享不变运行时、保留每项隔离负载”的结构，不复制上游代码。
- 预估仍需每任务在子 shell 重置 `ADGOD_EST`/`ADGOD_TAG`；各任务体负责自己的临时目录，子 shell 保持变量及函数修改隔离。

### 改动

- `Cleaner.java`：`estimateScript` 改为复用已缓存配置生成 `scriptBody()`；首个有效任务前只拼接一份 `prelude(false)`，每个任务仍用独立子 shell 和原分析标记运行；未知 id 仍跳过，空 id 输入行为不变。
- `tools/test_common.py`：预估 harness 支持一次导出多个任务。
- `tools/test_cleanup_perf.py`：新增 round208，验证多任务脚本只有一份公共 helper、体积不足逐项拼接的一半，预估统计与逐项输出相同，且不删除候选文件。
- `tools/test_core_logic.py`：同步预估脚本结构断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery 14、cleanup 185、code quality 8、core logic 60、security 12、size/startup 3、trash legacy 13、UI 98；module installer 通过，glass render ALL PASS；`test_common.py` 无独立测试入口。
- `tools/bench_cleanup.py` 七项基准均通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

## 第 278 轮（newsites round 211，2026-12-20）— 主题 A：缓存排行消除 Android/data 全树 find

### 调研

- 阅读本地 SD Maid SE（HEAD `48f4871`，GPL-3.0，仅阅读）缓存扫描实现：`InaccessibleCacheProvider` 按应用生成理论缓存路径，`DefaultCachesPrivateFilter`/`CodeCacheFilter` 按已知 cache/code_cache 目录名匹配，而不是从 `Android/data` 深度递归猜测缓存目录。
- 对照现有 `cachetop`：报告路径仍用 `find /data/data /storage/emulated/0/Android/data -mindepth 2 -maxdepth 2`，即使结果深度受限也会枚举整个一级应用树；每批 `du` 之前也没有统一的任务级预算守卫。
- 本轮只借鉴“显式缓存根集合 + 有界批量统计”结构，不复制上游代码；保留当前仅报告大于 1MB、TOP30、`du -sk` 输出口径。

### 改动

- `Cleaner.java`：`cacheTopScan` 改为逐个枚举 `/data/data/*/{cache,code_cache}` 与 `Android/data/*/{cache,code_cache}` 已知目录，32 个根一批直接调用一次 `adgod_timeout 20 du -sk`，不再对 `Android/data` 调用 `find`；加入 70 秒任务预算，超时输出已有部分结果并清理临时目录。
- `tools/test_cleanup_perf.py`：更新旧的 `cachetop` 调用断言；新增 round278，构造内部/外部 direct cache 与 `files/cache` 非目标目录，验证只报告已知根、一次批量 `du`、零次 `find`，并保留 1MB 过滤行为。

### 验证

- 串行运行全部 `tools/*.py` 通过：cleanup 188、code quality 8、core logic 60、security 12、size/startup 3、battery 14、trash legacy 13、UI 98；glass render ALL PASS；module installer `--check` 通过；`bench_cleanup.py` 七项基准通过；`make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 279 轮候选：继续审计 `corpseScan`/`appTopScan` 的一级目录批量 `du` 是否仍会在任务预算后启动新批次，并评估将应用缓存根枚举抽成共享 shell helper 以减少重复逻辑。

### 后续

- 第 276 轮候选：审计 `selectionFind`/缓存 top 分析等仍无有界扫描预算的引擎路径，优先处理整盘 find 超时与部分结果正确性。

## 第 276 轮（newsites round 209，2026-12-20）— 主题 A/C：勾选扫描 find 分级超时与完整性失败关闭

### 调研

- 审计 `selectionFind`：APK、旧文件、日志、重复文件与失效链接的勾选候选 find 尚未加限时；`scanListScript` 最后才输出 `ADGOD_SCAN_DONE`，而 `finishScan` 只接收完整标记的结果，因此扫描中断可安全失败关闭，不能展示/删除不完整候选。
- 对照 UI `RootShell.run(..., 240000L)` 上限与普通任务已有预算：局部 Download/截图根用较短限时，`dupscan` 全盘遍历留 120 秒，`brokenlink` 全盘遍历留 60 秒，避免 find 无限占用 root 执行队列。
- 阅读 Toybox `toys/other/timeout.c`（本地 Toybox，0BSD）：timeout 会向命令进程组发信号，默认超时退出码为 124；仅借鉴系统工具提供的进程级限时，不复制上游实现。

### 改动

- `Cleaner.java`：`selectionFind` 默认用 `adgod_sel_timeout 30` 包装 find，并新增秒数重载；重复文件扫描使用 120 秒，失效链接扫描使用 60 秒。超时/扫描失败保留 `|| exit 1`，不输出 `ADGOD_SCAN_DONE`。
- `tools/test_cleanup_perf.py`：新增 round209，检查局部/全盘超时参数；模拟 `dupscan` 与 `brokenlink` find 超时，验证命令失败、无候选记录、无完整标记。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery 14、cleanup 186、code quality 8、core logic 60、security 12、size/startup 3、trash legacy 13、UI 98；module installer 通过，glass render ALL PASS；`test_common.py` 无独立测试入口。
- `tools/bench_cleanup.py` 七项基准均通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 277 轮候选：审计全盘勾选扫描的 `.adgod-trash` 排除是否只过滤结果而未 prune 目录，评估能否避免遍历回收站数据。

## 第 277 轮（newsites round 210，2026-12-20）— 主题 A：勾选扫描跳过回收站子树

### 调研

- 克隆并阅读 GNU findutils 上游镜像（`bernhard-voelker/findutils`，HEAD `722c98e`）；`doc/find.texi` 明确 `-prune` 阻止向匹配目录继续遍历，`find/ftsfind.c` 将该状态映射为 `FTS_SKIP`。
- 只借鉴 `-prune` 与 `-o` 的标准遍历结构和 `-D search` 调试观测方式，没有复制代码；上游许可证为 GPL-3.0，项目未引入其源码。

### 改动

- `Cleaner.java`：`selectionFind` 在两种输出能力分支中先 prune 名为 `.adgod-trash` 的目录，再执行原候选条件；保留路径排除条件，避免回收站目录本身或其文件成为结果。这样整盘勾选扫描不再遍历已排除的回收站树。
- `tools/test_cleanup_perf.py`：新增 round210 回归，用 GNU find `-D search` 追踪原始表达式的实际遍历；确认回收站根被看到但其后代未访问，且回收站外失效链接仍作为唯一候选。追踪 wrapper 原样转发原 find 参数，不注入表达式谓词。

### 验证

- 定向 prune 回归通过；串行运行全部 `tools/test_*.py` 通过：battery 14、cleanup 187、code quality 8、core logic 60、security 12、size/startup 3、trash legacy 13、UI 98；module installer 通过，glass render ALL PASS；`test_common.py` 无独立测试入口。
- 串行运行 `tools/bench_cleanup.py` 七项基准均通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

## 第 279 轮（newsites round 212，2026-12-20）— 主题 A：残留报告统计批处理接入任务预算

### 调研

- 阅读本地 ncdu（`~/workspace/adgod-codex-loop/research-repo-ncdu`，HEAD `a216bc2`，MIT）`src/dir_scan.c`：一次 `readdir` 枚举目录项、逐项 `lstat` 后立即累计 `st_blocks * S_BLKSIZE`（磁盘占用）与 `st_size`（表观大小），不在后续阶段重复遍历或重复测量；帮助文档也把两种口径分开。
- 借鉴点：尺寸统计是整条报告最昂贵的阶段，必须在枚举后尽快完成且有界，不能先把整份目录列表攒起来再无上限地测量；不复制其 C 代码或遍历器。
- 复核 GNU/Toybox `timeout`（本地 Toybox，0BSD；round209 已读 `toys/other/timeout.c`）：超时向命令进程组发信号、超时退出码 124，可用于把一整段 xargs 批处理限制在剩余预算内。
- 审计 `appTopScan`：内部/外部两次 `timeout 30 du -sk` 各自有上限、没有 xargs 批循环，最坏 60 秒，已满足「预算后不再起新批次」，本轮不改。

### 改动

- `Cleaner.java` `corpseScan`：
  - mtime（`stat -c %y`）与尺寸（`timeout 30 du -sk`）两段 xargs 批处理都改为 `timeout "$adgod_left" xargs ...`，其中 `adgod_left = ADGOD_DEADLINE - $(date +%s)`；预算不足（<=0）时直接跳过该段，不再启动新批。
  - 保留 round207 的「xargs 直接执行 du、不再套 sh」快路径与 256 分批，不引入每批一个 sh 的额外开销。
  - 尺寸批处理记录退出码；若外层 timeout 杀掉整个 xargs（124），跳过逐项 `du` 回退，避免预算耗尽后每个残留目录再各跑最多 10 秒；逐项回退本身也受剩余预算 timeout 约束。
- `tools/test_cleanup_perf.py`：新增 round279 两项回归：
  - 静态：两段批处理都带 `timeout "$adgod_left"`、保留直接 xargs、124 时跳过回退；
  - 行为：递增时钟让 mtime 阶段跑完、尺寸阶段开始时预算刚好耗尽，断言 stat 批处理仍为 1 次、du 调用为 0、输出预算提示且不启动回退。

### 验证

- 串行运行 `tools/test_cleanup_perf.py`：**190 项通过**（新增 2 项）；corpse 相关 17 项全过。
- 串行其余：code quality 8、core logic 60、security 12、size/startup 3、battery 14、trash legacy 13、module installer 7、glass render ALL PASS。
- `bench_cleanup.py` 七项基准通过；`make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 280 轮候选：审计 `storageScan` 的 210 秒预算与逐项 `du` 交错是否把最慢分区留到最后、以及 `appTopScan` 超时后的部分结果提示；或继续把 `cacheTopScan`/`corpseScan` 的「已知缓存根/残留根枚举」抽成共享 shell helper 以减少重复逻辑。

## 第 280 轮（newsites round 213，2026-12-20）— 主题 A：规则垃圾清理跳过重复遍历的应用缓存根

### 调研

- 复核本地 ncdu（`rofl0r/ncdu`，HEAD `a216bc2`，MIT）`src/dir_scan.c`：每个目录只 `readdir` 一次并逐项 `lstat`，同一子树不会被第二次遍历；这是磁盘分析器能保持可用的前提。
- 对照既有 SD Maid SE 阅读笔记（round 1）：候选流先物化一次，避免多个 sleuth 重复遍历文件系统；共享区域只走一遍。
- 审计 `trashScript`：默认 `blacklist.md` 列了 5 个 `Android/data/<pkg>/cache` 根，文件阶段先按显式根 `find` 一遍，随后又用 `Android/data/*/cache` 广扫同一子树；`sort -z -u` 只能去掉重复输出，重复的目录项读取/stat 仍然发生。
- 空目录阶段只 `find` 非 glob 根，广扫 glob 不参与；因此显式根不能直接从 `roots` 删除，只应从文件收集的 `find` 参数中省略。

### 改动

- `Cleaner.java` `trashScript`：文件遍历根与空目录根分离。`isAndroidDataCacheRoot(d)` 为真的显式根不再进入文件 `find` 参数（其文件已由 `Android/data/*/cache`、`Android/data/*/files/cache` 广扫覆盖），但仍保留在 `roots` 中用于空目录清理与爬升边界；`sort -z -u` 去重兜底与 `needsDedupe` 判定保持不变。
- `tools/test_cleanup_perf.py`：新增 round213 回归，断言生成脚本第一个文件 `find` 的参数前缀不含显式 cache 根、脚本仍保留该根供空目录阶段使用，并验证预估/实际清理的文件数与字节不变、根目录本身保留。

### 验证

- 串行运行 `tools/test_cleanup_perf.py`：**191 项通过**（新增 1 项）；trash 相关 35 项全过。
- 串行其余：code quality 8、core logic 60、security 12、size/startup 3、battery 14、trash legacy 13、module installer 7、glass render ALL PASS。
- `bench_cleanup.py` 七项基准通过；`make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 281 轮候选：显式 cache 根跳过文件遍历后，默认配置仍会因 `needsDedupe` 跑一次 `sort -z -u`；评估把去重判定改为基于跳过后的根集合（并对同时列出的父目录/Android/data glob 保守保留），从而省掉这次排序，同时保留 round88 的重复计数语义。

## 第 281 轮（newsites round 214，2026-12-20）— 主题 A：按实际扫描根跳过缓存候选表排序

### 调研

- 按接续工单抓取 deepnote `main` 的 `e83b0b1`；当前分支已有 `82ab612`，两提交所改 6 个文件的结果内容相同，stdin 喂入 su 与参数长度回归均已存在，因此不重复 cherry-pick。
- 阅读本地 Toybox（HEAD `887dc65`，0BSD）`toys/posix/sort.c`：`-z` 按 NUL 分隔读取候选，随后 `qsort` 并以 `-u` 压缩重复项；当扫描根已保证互斥时，整表排序是不必要的额外进程和候选表处理。
- round213 后，显式 Android cache 根已从文件 find 移除，但原 `trashNeedsDedupe(junk)` 仍因这些根无条件打开 `$L` 和 `$L2` 排序；文件扫描根与空目录扫描根现在可能有不同的重叠关系，不能继续共用一个门控。

### 改动

- `Cleaner.java`：分别构造文件根和空目录根；文件列表只在有效根互相重叠、或剩余显式根可能覆盖自动 Android/data cache sweep 时执行 `sort -z -u`；空目录列表独立判断嵌套根，避免漏掉其去重。
- `tools/test_cleanup_perf.py`：缓存专用根只由自动 sweep 收集时断言省去排序且估算/清理仍一致；新增 Android/data 包父根与自动 cache sweep 重叠回归，确认排序仍保留；新增嵌套 cache 空目录回归，确认只排序空目录列表。更新 round213 与缓存重叠回归以断言不再启用多余排序。

### 验证

- 串行运行全部 `tools/*.py`：全部通过；cleanup 193、code quality 8、core logic 60、UI 98、battery 14、security 12、size/startup 3、trash legacy 13、module installer 7；glass render ALL PASS，`test_common.py` 无独立测试入口。
- `bench_cleanup.py` 七项基准通过；`make_icon.py` 五档图标生成通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 282 轮候选：继续审计规则垃圾扫描的根匹配门控和任务预算交互，优先找仍会重复读取大树或在预算耗尽后启动昂贵后处理的路径；也可轮转到 storage/appTop 的预算与部分结果提示。

## 第 309 轮（2026-12-20）— 主题 A：空文件夹深度清理改按轮批处理 rmdir（去掉每目录一个 rmdir 进程）

### 调研

- 自建并发剖析（复用 `tools/bench_cleanup.py` 的 `Bench` 包装器，把 24 文件夹具扩成 300 小文件 / 120 空文件 / 87 空目录 / 60 旧日志 / 40 失效链接 / 6 图片缓存树）跑全部任务脚本统计外进程：`emptydir:script` 87 个待删空目录产生 **rmdir=87**（一目录一进程），是剩余按目录线性增长的唯一大头；`scan/empty/logfiles/trash1/thumbclean/brokenlink` 均已批处理（find/xargs/base64 常数级）。
- 对照既有批处理惯例（`xargs -0 -n 256 rmdir --`、`sort -zu` 处理 NUL 记录、NUL 补位/清单）与 toybox/GNU rmdir 逐参数顺序处理、失败继续的语义：先删子目录再删父目录可以在**单次** `xargs rmdir` 内完成；但 `find -empty` 只列出扫描瞬间的空目录，父目录要等子目录删完才变空，因此需要「轮次」把父目录作为下一轮候选喂回。
- 计数口径：不能靠 rmdir 退出码（批处理只给整体退出码），改为每轮先记录「通过保护判定且存在的候选」，批删后按「已不存在」计数，天然只数实际删掉的目录；保护边界（根深度 `root/*/*`、回收站/Android/相册/同步标记）抽成一个 shell 判定函数，候选与上爬父目录共用。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `emptyDirWorkerSh()`：`adgod_ep()` 保护判定（深度 + `.adgod-trash*`/`.stfolder`/`.trash-storage`/`Android`/`DCIM`/`Pictures`/`Movies`/`Music`）；第一趟过滤存在候选写 NUL 清单，整批一次 `xargs -0 -n 256 rmdir --`；第二趟按 `[ ! -e ]` 累计本轮删除数，并把通过保护的父目录（NUL 分隔）追加到 `$ADGOD_EB_NEXT`。
  - `emptyDirScript(boolean est)` 执行版改为外层轮次循环：每轮 `: > "$T/e.next"` → `xargs -0 -n 256 sh -c worker sh < "$L2" >> "$T/cnt.$$"` → `sort -zu` 去重父目录并 `mv -f` 回 `$L2`，直到无父目录 / 命中 `$T/stop` / 64 轮上限；`adgod_sum_count` 收尾一次汇总。预估版（`adgod_rmdir_list "$L2"`）不变。
  - 保留 `ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c` 前缀与 `rmDeadlineGuardSh`：每轮仍检查预算，命中后写 `$T/stop`，外层循环立刻停，已累计计数作为部分结果输出。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round309_emptydir_rmdir_batched_per_round`：静态断言 `xargs -0 -n 256 rmdir -- < "$adgod_eb"`、`ADGOD_EB_NEXT`、`sort -zu "$T/e.next"`、不再含 `rmdir "$adgod_cur"`；行为夹具 60 个深度 3 叶子 + 40 条 3 层空链 + 5 层嵌套链 + 含空格/换行的目录名 + 非空父目录 `mix` + 8 个保护目录，断言 `STAT=147|0`、目录与保护结果正确、rmdir 调用标记 `rmdir --` ≤ 8 次（旧实现 147 次）。
  - 体积上限按新增 worker 调整（带备注）：round283 `script emptydir` 2700 → 3300、round290 17700 → 18300；实测 `script emptydir`（回收站=0）3087 字节、预估 2825 字节（不变）。
- 实测（宿主机，87 个空目录夹具）：`rmdir` 87 → 3，`sh` 2 → 3、`xargs` 3 → 6、`sort` 0 → 2，外进程总数 90 → 15，脚本墙钟 143ms → 105ms；输出 `STAT` 一致。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 208、core_logic 74、code_quality 11（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS；`tools/bench_cleanup.py` 七项基准通过且输出哈希一致；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 310 轮候选：主题 A —— `thumbClean` 仍为每图片缓存根 `timeout 8 find`（外加外层 `find -maxdepth 0 -exec sh` 包装，每批 1 sh + 1 外 find）；或 `storageScan` 失败项逐条 awk 转义合并为一次；或 `videoScript` 每缓存目录一次 `date` 预算检查；或轮换主题 B/D/F/G。

## 第 310 轮（2026-12-20）— 主题 C：修复规则垃圾目录爬升 worker 在 wlLib 模式下丢失标记目录保护

### 调研

- 并发审查（第 309 轮后顺带核对 `skipCaseAsFn` / `continue` 改写点）发现 `trashDirClimbWorker` 的 wlLib 分支：
  `guard = "d=$adgod_cur; f=$adgod_cur; " + RMDIR_SKIP_CASE.replace("continue;;", ";;") + "adgod_skipf || adgod_protected=0;"`。
  `RMDIR_SKIP_CASE` 是 `case "$d" in ... ) continue;; esac;`，把 `continue` 删掉后整个 case 匹配分支变成空语句，等于把 `.stfolder` / `.trash-storage` / `.adgod-trash` 目录保护短路；`adgod_skipf`（白名单库）来自 `SKIP_CASE_CORE + WHITE_SKIP_CASE`，只覆盖 `.adgod-trash`，不含 `.stfolder` / `.trash-storage`。
- 复现：黑名单根下建空目录 `custom/keep/.stfolder` 与 `custom/keep/.trash-storage`，执行 `script trash1`（`scriptFor`/`batch`/`estimate` 三条入口的 trash1 都是 `wlLib=true`）→ 两个标记目录被 rmdir 删除（`STAT=6|1`）。
- 正确口径：与同文件非 wlLib 分支（`RMDIR_SKIP_CASE` + `WHITE_SKIP_CASE` 内联在 `for adgod_once in 1` 里）一致 —— 标记目录保护与白名单/核心规则是**并集**。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `trashDirClimbWorker`：
  - wlLib 分支改为把 `RMDIR_SKIP_CASE` 用同一 `skipCaseAsFn` 改写为 `adgod_skipdir()`（匹配即 `return 0`，否则 `return 1`，与 `rmdirSkipFn` 同口径），worker 顶部定义一次；
  - 保护判定改为 `adgod_skipdir || adgod_skipf || adgod_protected=0;`（两者任一命中即保持 protected=1 → break/不上爬）；非 wlLib 内联分支保持不变。
  - 保留 287/288 轮的白名单库单份定义结构：`adgod_skipdir` 只描述 `RMDIR_SKIP_CASE`（约 200 字节），不复制 4.5KB 白名单块。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round310_trash1_climb_protects_marker_dirs`：静态断言 `adgod_skipdir || adgod_skipf || adgod_protected=0;`、`adgod_skipdir() { case "$d" in */.adgod-trash|...` 存在、旧的空 case 拼接 `continue;; esac; adgod_skipf` 不存在；行为夹具（黑名单根下 `.stfolder`/`.trash-storage`/`.adgod-trash` 空目录 + SD/DCIM、SD/Pictures 保护 + 普通空目录链）断言 `STAT=3|1`、标记与相册目录保留、普通空目录及父目录被清；同一断言对 `batch trash1 empty` 再验一次。
  - round286 的 `assertNotIn("adgod_skipdir() {", t1)` 改为 `assertEqual(t1.count("adgod_skipdir() {"), 1)`（本轮起 trash1 爬升 worker 需要这份定义，条数断言仍校验「每 worker 只定义一次」，不弱化）。

### 验证

- 串行全部 `tools/test_*.py` 通过（第 310 轮最终版）：cleanup_perf 209、core_logic 74、code_quality 11（含 SuArgLengthRegressionTest）、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS；`tools/bench_cleanup.py` 七项基准输出哈希一致；`git diff --check` 通过。
- 体积无回归：script trash1（回收站=0）12174、batch trash1+empty 21658（上限 21800）、script trash1（回收站=1）31264，均在既有上限内。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 311 轮候选：主题 A —— `trashDirClimbWorker` 的逐目录 `rmdir` 也改成第 309 轮式的按轮 `xargs rmdir` 批处理（规则垃圾空目录上爬最后一个按目录 fork 的 rmdir）；或 `thumbClean` 去掉外层 `find -maxdepth 0 -exec sh` 包装；或 `dbVacuum` 的每库 `head -n 1` 管道可省；或 `videoScript` 每缓存目录一次 `date`。

## 第 311 轮（2026-12-20）— 主题 A：规则垃圾空目录爬升改按轮批处理 rmdir

### 调研

- 第 309 轮已把 emptydir 的逐目录 rmdir 改为按轮 `xargs -0 -n 256 rmdir --`；对照 `trashDirClimbWorker` 仍是每空目录一个 `rmdir` 进程，是规则垃圾清理里最后一个按目录线性 fork 的外进程。
- 逐个删除改为整批删除后，父目录变空靠外层轮次把 `$T/e.next` 去重回灌 `$L2` 完成；计数改为第一趟列存在候选、第二趟按 `[ ! -e ]` 统计实际删除，天然与退出码无关。
- 保护边界复用第 310 轮的 `adgod_skipdir`（RMDIR_SKIP_CASE）与白名单库 `adgod_skipf` 并集，并新增 `adgod_tok`：只允许严格位于清理根之下的路径（`root/?*`），嵌套根自身用精确 case 拒绝。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `trashDirClimbWorker` / `trashScript`：worker 改为第一趟 NUL 清单 + 一次 `xargs rmdir --`，第二趟计数并写下一轮父目录候选；外层按轮循环（上限 64 轮）`sort -zu` 去重回灌 `$L2`，保留 `ADGOD_RM_TMP` 预算与 `ADGOD_DEADLINE`。
- `tools/test_cleanup_perf.py`：新增 round311 回归（批处理断言、嵌套根/白名单/标记目录保护、计数 `STAT=129|1`、rmdir 调用 ≤ 8 次）；更新 round287/288/310 的静态断言到新的 `adgod_tok` 保护口径并校验批处理 rmdir 存在；体积上限按新增 worker 调整（trash1 12500→13300、batch 21800→22800/24800→25500、回收站=1 41500→42000）。

### 验证

- 串行全部 `tools/*.py` 测试通过：cleanup_perf 210、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery 14、security 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py` 七项基准通过（输出哈希不变）；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 /tmp 与仓库内的旧测试残留和 `__pycache__`。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 312 轮候选：主题 A —— `thumbClean` 去掉外层 `find -maxdepth 0 -exec sh` 包装（每批 1 sh + 1 外 find）；或 `videoScript` 每缓存目录一次 `date` 预算检查改批；或 `dbVacuum` 每库 `head -n 1` 管道可省。

## 第 312 轮（2026-12-20）— 主题 A：thumbClean 去掉外层 find -maxdepth 0 -exec sh 包装

### 调研

- 第 263 轮把 `thumbClean` 的 Android/data 图片缓存扫描改为「枚举一级应用目录 → 收集五个已知 `image_manager_disk_cache` 位置到位置参数 → 外层 `adgod_timeout 15 find "$@" -maxdepth 0 -exec sh -c '...timeout 8 find "$@"...' sh {} +`」。
- 位置参数 `"$@"` 本身已经只包含通过 `-d && ! -L` 检查的缓存目录，再套一层 `find -maxdepth 0 -exec sh {} +` 只为批处理参数，但外层 find 同样已经接全量 `"$@"`；每次调用平白多出 1 个外层 find + 1 个 sh + 1 个内层 timeout（`adgod_timeout` 本身已带一次 timeout）。若路径数超过 ARG_MAX，两者同样在传参时受限，外层包装并无额外保护。
- 直接 `adgod_timeout 15 find "$@" -mindepth 1 -type f -print0` 与旧实现覆盖范围一致（15 秒总上限不变，旧实现是外层 15s 套内层 8s），并补上 `-mindepth 1`，防止根位置若为普通文件被 `-type f` 命中。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `thumbClean`：删掉外层 `find "$@" -maxdepth 0 -exec sh -c ... sh {} +` 中转与内层 `timeout 8`，改为一次 `adgod_timeout 15 find "$@" -mindepth 1 -type f -print0 2>/dev/null >> "$L"`。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round312_thumbclean_flat_batched_find_without_exec_sh_wrapper`：静态断言无 `-maxdepth 0 -exec sh -c` / `timeout 8 find "$@"`、存在扁平 `adgod_timeout 15 find "$@" -mindepth 1 -type f -print0`；行为夹具（75 个缓存目录覆盖五个已知位置 + 静态 `.thumbnails` + 普通文件占位）断言 `STAT=76|2855`、非目录占位保留，find=2、无 find 批处理 sh、timeout=2（删前为 find=3/sh=2/timeout=3，少 3 个外进程），且 75 个目录全部进入同一次 find。
  - 更新 round211 / round263 / 基础 thumbclean 动态用例的 find 调用数 3→2，静态断言改为校验扁平 find（保留已知位置白名单、非整棵 Android/data 扫描与 batching 断言，不弱化）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 211、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 七项基准通过且输出哈希不变；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 313 轮候选：主题 A —— `videoScript` 每缓存目录一次 `date` 预算检查改按批/循环前；或 `dbVacuum` 每库 `head -n 1` 管道可省；或 `storageScan` 失败项逐条 awk 转义合并为一次；或轮换主题 B/D/F/G。

## 第 313 轮（2026-12-20）— 主题 A：storageScan 失败项改为扫描后单次 awk 批量转义输出

### 调研

- 第 301 轮把 storageScan 的 TOP30 排名合并为单次 awk，但失败列表仍保留 `adgod_storage_show`（每条失败项调用一次外部 `LC_ALL=C awk` 对路径转义）。一级目录大量不可读/du 失败时，外部 awk 进程数随失败项线性增长，是 storageScan 剩余最明显的按项 fork 点。
- 失败原因文本均为固定短语（不含换行），路径唯一可能含任意字符但不可能含 NUL；循环内只需用 Shell 内建 `printf` 重定向把「原因一行 + 原始路径一文件」落盘，无外进程。扫描结束后用一次 awk 读取原因文件行号 `FNR`，打开对应 `$T/failp.<FNR>`（与排名 awk 读 `$T/p.<FNR>` 同法，保留路径内换行），复用 `storageAwkEscapeFn` 转义并输出 `原因：转义路径`。
- 兼容旧的 `$(...)` 命令替换禁忌与输出格式：`adgod_storage_show` 删除；最终 awk 失败时报「未完成路径记录输出失败：扫描未完成」并退出 1（旧实现逐条写失败即退出 1）。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `storageScan`：
  - 删除 `adgod_storage_show()` 定义；主循环失败分支只保留 `printf '%s\n' "$adgod_reason" >&7` 与 `printf '%s' "$d" > "$T/failp.$adgod_failed"`（均带失败即退 1 守卫），不再逐条 spawn awk。
  - 结尾 `[ ! -s "$T/fail" ] || { echo ...; cat "$T/fail"; }` 改为 `if [ -s "$T/fail" ]; then ... LC_ALL=C awk -v dir="$T" '... f=dir "/failp." FNR ... printf "%s：%s\n", $0, adgod_esc(path)' "$T/fail"; fi`，失败时退出 1。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round313_storage_failures_single_awk_batch`：1 个成功目录 + 6 个失败目录（空格/换行/制表/反斜杠/回车/控制字符），断言输出 `一级项目 1/7；未完成 6 项` 与各转义形式、awk 调用数 2（旧实现 7：6 失败 + 1 排名），且两次 awk 均带 `-v dir=`。
  - 更新 `test_storage_scan_failure_paths_escape_without_command_substitution` 与 round235 静态断言到「写原因/路径文件 + 单次 awk」结构（保留不弱化：仍校验无命令替换、append FD 复用、失败输出转义）。
- `tools/test_core_logic.py`：round301 测试更新为失败列表与排名共两份 awk 程序（`LC_ALL=C awk -v dir="$T"` 计数 1→2），断言失败批处理读 `failp.<FNR>` 且 `adgod_esc(` 定义/调用总数仍为 4。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 212、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 七项基准通过（工具计数稳定）；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 314 轮候选：主题 A —— `videoScript` 每缓存根一次 `date` 预算检查（最多 20 个缓存根 × date 外进程）可改读 `/proc/uptime` 或按批；或 `dbVacuum` 每库 `head -n 1` 管道可省；或 `storageScan` 的 `du`/`df` 循环热路径；或轮换主题 B/D/F/G。

## 第 314 轮（2026-12-20）— 主题 A：dbVacuum 去掉每库 head -n 1 管道

### 调研

- `dbVacuum` 执行版对每个 `/data/data/*/databases/*.db` 的完整性校验写成 `ok=$(adgod_timeout 30 sqlite3 "$db" 'PRAGMA integrity_check;' 2>/dev/null | head -n 1)`：每库固定多一个 `head` 外进程（sqlite3 管道右侧），数据库多时线性增长；且 `head` 被脚本里的工具依赖检查不需要，dbVacuum 自身也未检查 head。
- 语义上只需要取 `PRAGMA integrity_check` 输出的第一行并与 `ok` 比较：可用 Shell 命令替换捕获全部输出，再用 POSIX 参数展开按首个换行截断（`case "$ok" in *'<换行>'*) ok=${ok%%'<换行>'*}; esac`），纯内建无 fork；首行非 ok 仍跳过、首行 ok 后跟多余行（如异常附加输出）仍按旧 `head -n 1` 判为通过。管道退出码原本就是 head 的 0，改后命令替换同样不因 sqlite 退出码中断（旧行为保持一致）。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `dbVacuum`：`sqlite3 ... | head -n 1` 改为 `ok=$(adgod_timeout 30 sqlite3 ... 2>/dev/null); case "$ok" in *'\n'*) ok=${ok%%'\n'*}; esac;`（脚本中为真实换行字面量）。
- `tools/test_cleanup_perf.py`：新增 `test_round314_dbvacuum_trims_integrity_output_without_head_pipeline`：静态断言无 `head -n 1`、含首换行截断；行为夹具 3 库（`ok\nnoise`、`bad\nerror`、`ok`），断言 `STAT=2|0`、bad 被跳过、sqlite integrity 3 次 + VACUUM 2 次、head 外进程 0 次（旧实现每库 1 次共 3 次）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 213、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 七项基准通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 315 轮候选：主题 A —— `videoScript` 每缓存根一次 `date +%s` 预算检查（可改按批或用内置时钟）；或 `sjk` 的 `dbWorker` 逐库 sqlite3 前预算 date 检查；或 `storageScan` 主循环每项 `adgod_storage_now` 读 /proc/uptime（已纯内置，无外进程）；或轮换主题 B/D/F/G。

## 第 315 轮（2026-12-20）— 主题 A：sjk 数据库扫描合并两个数据 base 为单次 find

### 调研

- `dbScript`（sjk）在 `APP_DATA_BASES` 下逐 base 扫描 `*.db`/`*.sqlite`：`for base in $bases; do [ -d "$base" ] || continue; adgod_timeout 30 find "$base" ... ; done`。Android /data/user/0 与 /data/user_de/0 通常同时存在，固定产生 2 次 find + 2 次 timeout 外进程；预估分支同样。
- 两 base 扫描条件完全相同且输出同追加到 `$L`，存在性在 Shell 内预先筛选后合并为一次 `find $adgod_bases ...` 语义等价（缺失 base 不传入，避免 find 报错）；扫描总量与每库处理逻辑不变，只是合并一次遍历启动开销。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `dbScript`：扫描段改为 `adgod_bases=''; for base in $bases; do [ -d "$base" ] && adgod_bases="$adgod_bases $base"; done; [ -n "$adgod_bases" ] && adgod_timeout 30 find $adgod_bases -maxdepth 4 -type f \( -name '*.db' -o -name '*.sqlite' \) -print0 >> "$L" 2>/dev/null;`。
- `tools/test_cleanup_perf.py`：新增 `test_round315_sjk_merges_existing_bases_into_single_find`：静态断言合并写法与预估脚本同用；行为夹具在 user0 放 2 个库、user_de 放 1 个库，断言 `扫描 3 个库, 优化成功 3 个`、`STAT=3|0`、find=1、timeout=1（旧实现 find=2/timeout=2），sqlite3 仍 3 次。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 214、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 七项基准通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 316 轮候选：主题 A —— `videoScript` 首轮可复用 deadlineInit 的已取时间省一次 date 外进程；或 `storageScan` 主循环/`cachetop` 热路径；或 `logcatScript` 缓冲区清空批量合并评估；或轮换主题 B/D/F/G。

## 第 316 轮（2026-12-20）— 主题 A：cachetop TOP30 选择改为单次 awk 内插入排序

### 调研

- `cacheTopScan` 报告链路为 `find … | xargs timeout du -sk | sort -rn | awk '… NR/30'`：对全部 cache 目录做完整外部 sort，再由 awk 截断 TOP30。
- `scanListScript("cachetop")` 勾选链路为 `awk …` 之后 `sort -rn "$T/top" | head -30 | awk -F'\t' '{printf "ADGOD_ITEM_B64…"}'`：每条 cache 目录先批量 du/base64 写 `$T/top`，再外部 sort + head + awk 截断 TOP30。审计 `cachetop` 热路径只有这两处仍按目录数做全量排序与多余外进程。
- 单次 awk 内维护 30 槽降序插入排序（`adgod_put(sz,line)`，同尺寸先到先得；新条目 ≤ 第 30 名直接丢弃）即可在 O(N×30) 内完成 TOP30，去掉 sort/head 外进程与全量排序；报告与勾选共用 `topCacheInsertAwkFn(30)` 插入函数定义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `topCacheInsertAwkFn(int max)`（`BEGIN{nmax=30;n=0}` + `adgod_put` 30 槽插入排序）。
  - `cacheTopScan`：`| sort -rn | awk …` 改为 `| awk -F'\t' '<topCacheInsertAwkFn(30) + 过滤>1024 + 格式化 TOP30>'`。
  - `scanListScript("cachetop")`：`sort -rn "$T/top" | head -30 | awk …` 改为单 `awk -F'\t' '<topCacheInsertAwkFn(30)>' "$T/top"`，输出 `ADGOD_ITEM_B64\t<size>\t<b64path>` 顺序与旧版一致（降序，仅 TOP30）。
- `tools/test_cleanup_perf.py`：新增 `test_round316_cachetop_top30_single_awk_no_sort_head`：40 个 cache 目录（假 du 返回 2000+10*i KB），断言报告只输出 TOP30（com.app40 首、com.app11 尾、不含 com.app10），勾选扫描只输出后 30 项且 size 降序、`2400*1024..2110*1024`；报告/扫描均断言 sort=0、head=0、awk=1（旧实现报告 sort+awk=2，扫描 sort+head+awk=3）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 215、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 317 轮候选：主题 A —— `appTopScan` 两段 `du -sk | sort -rn | awk`（20 槽插入排序合并单 awk，去掉 2 次 sort）；或 `storageScan` `sort -rn | head -30` 同样改单 awk 选择并去 `$T/sorted`；或 `videoScript` 首轮复用初始时间省一次 date；或轮换主题 B/D/F/G。

## 第 317 轮（2026-12-20）— 主题 A：apptop/storage 排行 TOP 选择统一改单次 awk

### 调研

- `appTopScan`：内部/外部两段各自 `timeout 30 du -sk … | sort -rn | awk 'NR>20{exit} {格式化}'`，每段完整排序一次，共 2 个 sort 外进程。
- `storageScan`：TOP30 仍是 `sort -rn "$T/sizes" > "$T/sorted" && head -n 30 "$T/sorted" > "$T/top"`，既启动 sort+head 又落盘中转文件 `$T/sorted`；而第 316 轮 cachetop 已有单次 awk 的 N 槽插入排序模板。
- 复用 `topInsertAwkFn(N)`（同尺寸先到先得，降序）即可：
  - apptop：每段 du 输出直接单 awk 选 TOP20 并按原 `%8.1f MB  %s` 格式输出，去掉 2 次 sort；
  - storage：单 awk 从 `$T/sizes` 选 TOP30 写 `$T/top`，去掉 sort+head 与 `$T/sorted`，脚本文具检查同步去掉不再调用的 sort/head。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `topCacheInsertAwkFn` 更名通用的 `topInsertAwkFn`。
  - `appTopScan`：两段改为 `timeout 30 du -sk … | awk '<topInsertAwkFn(20)+adgod_put(kb,line)+END 格式化>'`，无 `sort -rn`，原 `NR>20{exit}` 截断移除（awk 内部只保留 20 槽）。
  - `storageScan`：`sort -rn "$T/sizes" > "$T/sorted" && head -n 30 … > "$T/top"` 改为 `LC_ALL=C awk -F'\t' '<topInsertAwkFn(30)+adgod_put($1+0,$0)+END print l[i]>' "$T/sizes" > "$T/top"`；工具检查列表去掉 `sort head`（`timeout du base64 awk`）。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round317_apptop_and_storage_top_selection_single_awk`：静态断言 apptop 无 `sort -rn`/`NR>20{exit}` 且有 `adgod_put(kb, line)`；storage 无 `sort -rn "$T/sizes"`/`head -n 30`/`$T/sorted`，工具检查更新；行为夹具 35 个一级项假 du 递增字节，断言 TOP30 恰好 30 行且 item35 首、item6 尾、item5 被截掉，sort/head 调用 0、awk=2（TOP 选择 + 排名）。
  - 更新 round210 静态断言到 `adgod_put(kb, line)`；更新 storage round301 两个旧校验为「排名 awk 仅 1 次（带 -v dir），总 awk=2」（含 TOP 选择）；
  - 更新 round313 断言失败批仍仅 1 次带 `-v dir` 失败 awk，总 awk=3（TOP 选择+排名+失败批）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 216、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 318 轮候选：主题 A —— `videoScript` 首轮复用 deadlineInit 已取时间省一次 date；或 `bigfiles` TOP100 单 awk 选择评估（避免 sort 全量排序）；或 `logcatScript` 缓冲区清空批量评估；或轮换主题 B/D/F/G。

## 第 318 轮（2026-12-20）— 主题 A：bigfiles TOP100 选择改单次 awk 100 槽插入排序

### 调研

- `bigFiles` 当前是 `sort -rn "$T/sized" | awk -F'\t' 'NR>100{exit} {分类/格式化/累计} END{STAT}'`：`$T/sized` 含全盘所有超大文件，外部 sort 必须对全部条目完整排序，随后 awk 才截断 TOP100。
- 第 316/317 轮已把 cachetop/apptop/storage 的 TOP-N 统一为 `topInsertAwkFn(N)` 单次 awk；bigfiles 是剩余唯一仍用外部 sort 做 TOP 截断的报告链路。改为单 awk 100 槽插入排序（同尺寸先到先得），只保留 TOP100，输出格式/分类/高亮/STAT 口径不变，同时去掉 sort 外进程与全量排序。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `bigFiles`：`sort -rn "$T/sized" | awk … NR>100{exit} …` 改为 `awk -F'\t' '<topInsertAwkFn(100)> $1 ~ /^[0-9]+$/ { adgod_put($1+0, $0) } END { 遍历 l[i]，split 取路径/大小，分类与 printf 同旧，累计 k/b，print STAT }' "$T/sized"`。
- `tools/test_cleanup_perf.py`：
  - 更新 round210 静态断言：bigfiles 无 `sort -rn`/`NR>100{exit}`，含 `adgod_put($1+0, $0)`。
  - 新增 `test_round318_bigfiles_top100_single_awk_no_sort`：假 find 输出 105 个大文件，断言只输出 100 行、首行 big105、末行 big6、排除 big5，`STAT=100|5550000000`；sort=0、awk=1。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 217、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 319 轮候选：主题 A —— `videoScript` 首轮复用 deadlineInit 已取时间省一次 date；或 `dupscan` 的 `sort -n "$T/sized" > "$T/sized.n"` 与候选分组 awk 合并去中转文件；或 `logcatScript` 清空缓冲区评估；或轮换主题 B/D/F/G。

## 第 319 轮（2026-12-20）— 主题 A：videoScript 首根预算检查复用起始时间

### 调研

- `videoScript` 使用 `deadlineInit(70)` 取一次 `date +%s` 算截止时间，随后每个存在的缓存根循环开头又各取一次 `date +%s` 做预算判断：N 个存在缓存根共 N+1 次 date 外进程，而第一根检查距离起始时间仅毫秒级。
- 新增 `deadlineInitWithClock` 把起始时间存入 `adgod_deadline_now` 并用于计算 `ADGOD_DEADLINE`；dy 循环用 `adgod_vfirst` 标记，首个存在缓存根直接复用 `adgod_deadline_now`，后续存在根才重新取 `date +%s`。N 个存在根时 date 调用 N+1→N；若外部预设 `ADGOD_DEADLINE`（旧实现 0 次起始 date + N 次检查），新实现 1 次起始 + N-1 次检查仍为 N 次，不增加。预算粒度只在首根前复用毫秒内的起始时间，语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `deadlineInitWithClock(int budgetSec)`（`adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+budget))}; ...`）。
  - `videoScript` 改用 `deadlineInitWithClock(70)`；循环增加 `adgod_vfirst=1`，首根不清空、后续根才 `adgod_deadline_now=$(date +%s)`，预算判断改用 `$adgod_deadline_now`。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round319_video_reuses_initial_clock_for_first_budget_check`：4 个存在空缓存根，断言脚本含复用结构、无旧每根 date 检查；date 包装器计数 4（旧实现 5）。
  - 调整 round261_video_deadline_returns_partial_progress 的模拟时钟步长 25→40s（首根复用后日期序列为 起始→删除守卫→第二根检查），仍断言 `PARTIAL=1|100`/`STAT=1|100`/第二个根保留。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 218、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 320 轮候选：主题 A —— `dupscan` 的 `sort -n "$T/sized" > "$T/sized.n"` 与候选分组 awk 合并去中转文件；或 `scan/empty/logfiles` 首轮预算检查复用起始时间（需同步日期步长回归）；或 `logcatScript` 缓冲区清空批量评估；或轮换主题 B/D/F/G。

## 第 320 轮（2026-12-20）— 主题 A：dupscan 候选分组两遍读文件，去掉上游 sort -n 与中转文件

### 调研

- dupscan 报告与勾选两条入口都先对外部 `sort -n` 把 `大小<TAB>路径` 按大小排序，再交给 `dupCandidateAwk` 逐行相邻比较分组：报告版多 `$T/sized.n` 文件，勾选版多 `$T/sized.raw`→`$T/sized` 中转；每条路径都产生一次 sort 外进程与一次额外文件写。
- 同大小分组只需知道每个 size 出现次数：awk 在 BEGIN 里以 `getline line < ARGV[1]` 预读一遍 `$T/sized` 只统计 `cnt[$1]++`（内存仅每个尺寸一个计数），主循环第二遍输出 `cnt[$1]>1` 的记录并按原轮转写 4 个分片。候选输出顺序变为原输入顺序，但哈希产物最终仍经 `sort "$T/hashed.*"` 按哈希排序成 `hsorted`，报告/勾选最终顺序与集合不变；同时删除 `sort -n` 与 `$T/sized.n`/中转。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dupCandidateAwk`：`BEGIN` 建立 4 个 cand 分片并预读 `ARGV[1]` 统计 `cnt[a[1]]++`；正文 `{ if(cnt[$1] > 1){ print; cn++; print > (d "/cand." (cn%4)) } }`。
  - `dupScan`：删除 `sort -n "$T/sized" > "$T/sized.n"`，直接 `dupCandidateGroupSh("$T/sized", ...)`。
  - `scanListScript("dupscan")`：选择 worker 直接写 `$T/sized`（原 `sized.raw`），删除 `sort -n "$T/sized.raw" > "$T/sized"`。
- `tools/test_cleanup_perf.py`：新增 `test_round320_dupscan_grouping_unsorted_without_size_sort`：假 find 输出交错顺序 5 个文件（a1/b1/a2/b2/u，两组同内容同大小），断言报告 `STAT=2|2300000`、输出含 a1/b2 不含 u；勾选扫描 2 候选且属于两组；静态无 `sort -n`/`sized.n`/两遍读和 `cnt[$1] > 1`；sort 仅剩哈希合并 1 次（旧实现 2 次）。
- `tools/test_core_logic.py`：更新 round295 分组 awk 前缀断言（两遍读文件）与 round299 报告输入 `$T/sized`，补充断言报告/勾选无 `sort -n "$T/sized"`/`$T/sized.raw` 且含 `while((getline line < f) > 0)`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 219、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 321 轮候选：主题 A —— `scan/empty/logfiles` 首轮预算检查复用起始时间；或 `logcatScript` 清空缓冲区命令评估；或 `src` 预扫描/回收站列表路径其他重复 sort；或轮换主题 B/D/F/G。

## 第 321 轮（2026-12-20）— 主题 A：memtrim/f2fs 固定文件读取改 shell 内建 read

### 调研

- `memTrimScript` 用两次 `awk '/MemAvailable/{print $2}' /proc/meminfo` 读取可用内存，每次执行 2 个 awk 外进程（共 2 次），随后仅做整数判断；`/proc/meminfo` 是简单的 `Key: value` 行格式，可用 shell 内建 `while read` 解析。
- `fstrimScript` 枚举 `/sys/fs/f2fs/*/dirty_segments` 时用 `dirty=$(cat "$f" 2>/dev/null)` 读一个数字，每个可读节点多一个 cat 外进程；同样可 `IFS= read -r dirty < "$f" 2>/dev/null` 重定向读取（内建）。
- 两者都只读取单个固定文件，不改任何阈值/命令/输出格式，可测地消掉每轮固定外进程。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `memTrimScript`：新增 `adgod_memkb()` 内建函数（`while read -r adgod_k adgod_v adgod_r; do [ "$adgod_k" = MemAvailable: ] && { adgod_mk=$adgod_v; break; }; done < /proc/meminfo` + 数字归零 case），两处 `awk` 命令替换改为 `adgod_memkb; before/after=$adgod_mk`。
  - `fstrimScript`：`dirty=''; for f in ...; do [ -r "$f" ] || continue; IFS= read -r dirty < "$f" 2>/dev/null || :; break; done;`，去掉 `cat` 命令替换；保持首个可读节点即停止语义。
- `tools/test_cleanup_perf.py`：新增 `test_round321_memtrim_and_f2fs_fixed_reads_use_shell_builtins`：静态断言 memtrim 无 meminfo awk、含 `adgod_memkb`/`/proc/meminfo` 内建读取、before/after 调用；f2fs 无 `$(cat "$f"`、含 `IFS= read -r dirty < "$f"`；动态跑 memtrim（wrapper awk/cat），输出匹配 `可用内存 \d+MB -> \d+MB`、`STAT=0|0`，awk/cat 调用均为 0（旧 memtrim awk=2）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 220、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 322 轮候选：主题 A —— `storageScan` `df` 两分区命令评估合并；或 `corpseScan` / `oldfiles` 根合并；或 `logcatScript` 清空缓冲区；或轮换主题 B/D/F/G。

## 第 322 轮（2026-12-20）— 主题 A：oldfile 勾选扫描合并两个同谓词截图根为单次 find

### 调研

- `scanListScript("oldfile")` 对 `Download`（`-size +10M -mtime +dlDays`）与 `DCIM/Screenshots`、`Pictures/Screenshots`（均为 `-mtime +shotDays`）分别调用 `selectionFind`，固定 3 次 find（若根存在）。两张截图根谓词完全相同，只是根路径不同，却各起一次 find；文件多时多一次遍历启动与参数装配。
- 新增 `selectionFindAny(roots, predicate, append)`：Shell 先筛选存在目录到位置参数，再 `find "$@" <predicate> ...` 一次执行；缺失根不传入、不报错，与旧 `if [ -d root ]` 跳过等价；支持 `-printf` 快路径与 `-print0` 回退、沿用 trash 排除与 `|| exit 1` 错误口径。oldfile 勾选扫描用其合并两个截图根，Download 谓词不同仍单独扫描。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：新增 `selectionFindAny`；`scanListScript("oldfile")` 的 `DCIM/Screenshots` 与 `Pictures/Screenshots` 两处 `selectionFind` 合并为一次 `selectionFindAny`。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_selection_probe_is_cached_across_multiple_roots`：find 总数 4→3（1 probe + Download + 合并截图根），并断言合并 find 同时包含两个截图根。
  - 新增 `test_round322_oldfile_merges_screenshot_roots_and_skips_missing`：只存在 DCIM 截图根时仍扫到旧截图且只 1 次截图 find；删除该根后无 Screenshots find（单根缺失/全缺失均跳过不报错）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 221、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 323 轮候选：主题 A —— `storageScan` df 两分区命令评估合并；或 `corpseScan`/`logfiles` 剩余 find 合并；或 `logcatScript` 清空缓冲区命令评估；或轮换主题 B/D/F/G。

## 第 323 轮（2026-12-20）— 主题 A：logcat 缓冲区清空合并单次多 -b 命令并保留回退

### 调研

- `logcatScript` 执行版对 7 个 logcat 缓冲区逐个执行 `adgod_timeout 10 logcat -c -b "$lb"`，再执行一次 `adgod_timeout 10 logcat -c`：每次成功全部 8 个 `logcat` + 8 个 `timeout` 外进程；Android logcat CLI 支持多个 `-b` 参数同时指定多个 ring buffer（官方帮助：Multiple -b parameters are allowed）。
- 改为先尝试一次 `adgod_timeout 10 logcat -b main -b system -b radio -b events -b kernel -b crash -b default -c`；成功则 `bn=7`，仅需 1 logcat + 1 timeout；若设备不支持/缺 buffer/权限失败则回退旧的逐 buffer 循环（保持逐项部分成功计数，再执行单独 `logcat -c` 计数），不牺牲兼容性。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `logcatScript`：执行清空段改为「组合多 -b 命令 → 成功 bn=7；失败回退 7 个逐 buffer 循环；最后仍执行 `logcat -c`」。
- `tools/test_cleanup_perf.py`：新增 `test_round323_logcat_batches_buffer_clears_with_fallback`：静态断言含组合命令与旧回退循环；假 logcat 成功路径断言 `清空缓冲区 8 个`/`STAT=8|0`、logcat=2、logcat timeout=2（总 timeout=4 含 2 次 find 超时包装；旧实现 logcat 8、logcat timeout 8）；回退路径假 logcat 拒绝多 `-b` 命令，断言仍 `清空缓冲区 8 个`、logcat=9（1 失败组合 + 7 逐 buffer + 1 单独）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 222、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 324 轮候选：主题 A —— `corpse` 包列表校验去掉外部 grep（并入 packageIndexSh 内建计数）；或 `storageScan` df 两分区合并评估；或 `trashListScript` 大索引 `tr` 外部进程评估；或轮换主题 B/D/F/G。

## 第 324 轮（2026-12-20）— 主题 A：corpse 包名索引内建计数替代外部 grep 守卫

### 调研

- corpse 报告与 corpse 勾选扫描在读取 `pm list packages --user 0` 输出后，先外部 `grep -q '^package:' "$T/packages"` 守卫，再调用纯 shell 的 `adgod_pkg_index` 去前缀/CR 建立 `|pkg|pkg|` 索引；每次运行多 1 个 grep 外进程。
- 将合法 `package:` 行数统计并入 `adgod_pkg_index` 的行循环（`case "$adgod_pl" in package:*)` 自增），调用方用 `ADGOD_PKG_COUNT` 判断结果是否为空；保留原有「每行仍按旧口径去前缀加入索引」行为，仅去掉外部 grep。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`packageIndexSh()` 新增 `adgod_pgn=0` 与 `case` 统计并导出 `ADGOD_PKG_COUNT`；`corpseScan()` 改为 pm 成功后调用索引（失败时 `ADGOD_PKG_COUNT=0`），`< 1` 时输出原失败提示与 `STAT=0|0`；`scanListScript("corpse")` 去掉 `grep -q '^package:'`，改 `[ "${ADGOD_PKG_COUNT:-0}" -ge 1 ] || exit 1`。
- `tools/test_cleanup_perf.py`：新增 `test_round324_corpse_package_list_guard_without_grep`（含警告行的 pm 输出仍匹配、grep 调用 0；只有非 package 行时报告/勾选均失败且不生成结论或候选）；同步更新 3 个旧 corpse 断言（grep 计数 1→0，且无调用时日志文件缺失安全读取）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 223、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 325 轮候选：主题 A —— `trashListScript` 大索引批处理 worker 路径改用 `/proc/$$/exe` 去掉启动 `readlink`；或 `storageScan` df 两分区合并评估；或轮换主题 B/D/F/G。

## 第 325 轮（2026-12-20）— 主题 A：回收站列表批处理 worker 直接用 /proc/$$/exe 省 readlink

### 调研

- `trashListScript` 启动时执行 `adgod_self=$(readlink -f "/proc/$$/exe" 2>/dev/null)`，再用解析出的 shell 路径作为大索引（>=64 条）批处理 `xargs -0 -n 256 "$adgod_self" -c ...` 的可执行程序；每次回收站列表多 1 个 `readlink` 外进程。
- Linux `/proc/$$/exe` 可直接被 exec 跟随到当前 shell 二进制；父 shell 在整个 xargs 等待期间存活，路径稳定。改为直接赋值 `adgod_self=/proc/$$/exe`，保留 `[ -x "$adgod_self" ]` 可用性检查，不可读/不可执行时仍走旧逐条回退路径。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `trashListScript`：去掉 `readlink -f` 命令替换，`adgod_self=/proc/$$/exe`，条件去掉必然非空的 `-n` 检查。
- `tools/test_cleanup_perf.py`：新增 `test_round325_trashlist_uses_proc_self_exe_without_readlink`（静态断言 `/proc/$$/exe` 与无 readlink 替换；64 条 V2 回收记录大索引快路径仍完整输出 64 条 `ADGOD_ITEM_B64`、`STAT=0|0`，readlink 调用 0 次）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 224、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。（全量在合并最终树状态下运行通过；随后仅拆分提交，未再改源码。）
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 326 轮候选：主题 A —— `storageScan` df 两分区合并评估；或 `trashSelectedScript` 非快路径勾选检查去外部 grep；或 `dupscan` 哈希合并统计 evaluate；或轮换主题 B/D/F/G。

## 第 326 轮（2026-12-20）— 主题 A：storageScan 两分区 df 合并单次外进程并保留回退

### 调研

- `storageScan` 对共享存储根与 `/data` 分别执行一次 `timeout 5 df -h "$adgod_partition"`，正常路径固定 2 个 df 外进程（每次还各带一次 timeout 包装），输出两遍表头。
- 改为先执行一次 `timeout 5 df -h "$adgod_storage_root" /data`：成功则只 1 个 df 外进程、输出一次表头两行；失败（任一参数不可读/超时等）则丢弃合并输出，回退旧的逐分区循环重跑，保留逐分区 `adgod_df_failed` 计数与原失败提示，兼容性不降级。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `storageScan`：df 段改为「合并两分区单次命令 → rc=0 直接输出；否则逐分区回退重跑并逐项计数」。
- `tools/test_cleanup_perf.py`：新增 `test_round326_storage_df_merges_partitions_with_fallback`：静态断言合并命令与回退循环存在；合并成功路径断言仅 1 次 df 调用（参数为共享存储根与 `/data`）且输出两行结果；合并失败回退路径断言 3 次 df 调用（1 合并失败 + 2 逐分区）且无失败提示；回退中 `/data` 失败时断言原失败提示、`部分结果`、`分区容量失败 1 处` 与 `STAT=0|0`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 225、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 74、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 327 轮候选：主题 A —— `trashSelectedScript` 非快路径勾选检查去外部 grep；或 `dupscan` 哈希合并统计 evaluate；或 `selectionFind`/其余任务 find 合并；或轮换主题 B/D/F/G。

## 第 327 轮（2026-12-20）— 主题 A：勾选键一次载入 Shell 变量，回退匹配去外部 grep

### 调研

- `trashSelectedScript` 生成的 `adgod_selected` 每次调用都执行外部 `grep -Fxq -- "$1" "$ADGOD_SEL_CHOSEN"`；正常快路径由 awk 预扫描处理，但预扫描失败/回退慢路径时索引每条记录都要 fork 多次 grep（勾选早退检查 + 解析后键检查）。
- 勾选键文件已经由同一脚本写出，改为写完后用纯 Shell `while read` 一次载入 `ADGOD_SEL_KEYS`（以 `ADGOD_LF` 换行分隔），`adgod_selected` 用 `case "$ADGOD_SEL_KEYS$ADGOD_LF" in *"$ADGOD_LF$1$ADGOD_LF"*)` 做整行精确匹配，无外进程且保持旧的前缀/子串不命中语义。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `trashSelectedScript`：写入 chosen 后一次读取键表到 `ADGOD_SEL_KEYS`；`adgod_selected` 改为换行界定 case 精确匹配，删除 `grep -Fxq --`。
- `tools/test_core_logic.py`：
  - 更新 `test_round248_trash_selected_precomputes_awk_index_marks` 断言：无 `grep -Fxq --`，含 `ADGOD_SEL_KEYS='';` 与纯 Shell case 匹配函数。
  - 新增 `test_round327_trashselected_fallback_matches_keys_without_grep`：让带 `marksf=` 的预扫描 awk 主动失败强制慢速回退，30 条记录勾选 10 条恢复，断言结果/索引保留正确、逐条匹配只命中勾选键、grep 调用 0 次、无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 225、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 328 轮候选：主题 A —— `dupscan` 哈希合并统计 evaluate；或 `selectionFind`/其余任务 find 合并；或 `oldfile`/`bigfiles` 报告内建循环优化；或轮换主题 B/D/F/G。

## 第 328 轮（2026-12-20）— 主题 A：oldfile 报告把 Download 与截图根合并为单次 find

### 调研

- `oldFile` 报告对 Download（`-size +10M -mtime +dlDays`）与 `DCIM/Screenshots`、`Pictures/Screenshots`（`-mtime +shotDays`）分别调用 `collectSizes`，固定 2 次 find（各带一次 timeout 包装；`-printf` 不可用时各 1 次 find + xargs）。两段根路径互不重叠，只是谓词不同。
- GNU/BSD find 支持多个起始路径统一遍历，再用 `-path` 区分各自谓词；把 3 个根放在一条 find 的起始位置、用分组 OR 谓词匹配各自规则，即可一次遍历输出全部旧文件，缺失根仍由 find 报 stderr 后继续其余根。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `oldFile`：删除 `downloadArgs`/`shotArgs` 两次 `collectSizes`，改为 `mergedArgs`（3 根 + `\( \( -path Download/* ... \) -o \( \( -path DCIM/* -o -path Pictures/* \) ... \) \)`）一次 `collectSizes`；输出顺序/统计/回退路径保持一致。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_oldfile_report_uses_inline_sizes_and_fallback`：find 总数 3→2（探测 + 合并 find），并断言合并 find 同时含下载与两截图根。
  - 新增 `test_round328_oldfile_report_merges_download_and_screenshot_find`：只存在 Download 与一个截图根（另一截图根缺失）仍产出正确 `STAT=2|总字节`，find 仅 2 次且合并 find 含两个谓词的 `-size +10M -mtime +90`、`-mtime +180` 与 `-o`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 226、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 329 轮候选：主题 A —— oldfile 勾选扫描同样用跨谓词单次 find 合并 Download 与截图根（再少 1 次 find）；或 `dupscan` 哈希合并统计；或 `bigfiles`/`oldfile` 内建循环优化；或轮换主题 B/D/F/G。

## 第 329 轮（2026-12-20）— 主题 A：oldfile 勾选扫描跨谓词三根合并为单次 find

### 调研

- 上一轮合并了 oldfile 报告的两次 find；勾选扫描 `scanListScript("oldfile")` 仍是 Download 一次 `selectionFind` + 截图两合并根一次 `selectionFindAny`，加探测固定 3 次 find（每段各一次 timeout 包装）。
- 复用第 322 轮扩展的 `selectionFindAny`，把 Download 与两个截图根一起传入，用 `-path` 区分各自谓词的分组 OR，存在根筛选逻辑不变；正常路径 find 3→2（探测 + 合并 find）。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `scanListScript("oldfile")`：删除单独 `selectionFind(SD/Download, ...)` 与截图 `selectionFindAny`，改为单个 `selectionFindAny`（三根 + `oldPred`：Download `-path` 分支 `-type f -size +10M -mtime +dlDays`、两截图 `-path` 分支 `-type f -mtime +shotDays`）。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_selection_probe_is_cached_across_multiple_roots`：find 总数 3→2，合并 find 含 Download 与两截图根。
  - 新增 `test_round329_oldfile_selection_merges_download_and_screenshot_find`：Download+一个截图根共存时正确列出两类旧文件、find 仅 2 次且合并 find 含两谓词；删除 Download 只剩截图根时仍命中且缺失 Download 不出现在起始路径。
  - 既有第 322 轮测试继续通过（只存在/全缺失截图根跳过行为不变）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 227、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 330 轮候选：主题 A —— `bigfiles`/`oldfile` 报告与小任务内建循环优化；或 `dupscan` 哈希合并统计；或 `brokenlink` / `logfiles` find 复用评估；或轮换主题 B/D/F/G。

## 第 330 轮（2026-12-20）— 主题 A：system/logcat 把 /data/log 合并进主 find

### 调研

- `systemCacheScript` 先对 5 个缓存/崩溃根做一次合并 find，再执行 `LOG_FIND`（/data/log 只取 `-mtime +0`）与 `TMP_LOG_FIND`，共 3 次 find（各一次 timeout）；`logcatScript` 同理（3 个崩溃根 find + `LOG_FIND` + `TMP_LOG_FIND`）。
- 把 `/data/log` 直接加入主 find 的起始根，用 `\( ! -path '/data/log/*' -o -mtime +0 \)` 仅对 /data/log 下文件应用 mtime 条件（其它根文件不过滤），两次任务各少 1 次 find + timeout 外进程（3→2）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`LOG_FIND` 常量替换为共享 `LOG_ROOT_FILTER`；`logcatScript` 崩溃根与 `/data/log` 一次 find；`systemCacheScript` 基础目录与 `/data/log` 一次 find；`TMP_LOG_FIND` 保留。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_system_merged_finds` 与 `test_logcat_merged_finds`：find 调用数 3→2。
  - 新增 `test_round330_system_and_logcat_merge_datalog_find`：两任务分别准备旧/新 `/data/log` 与其它根文件，断言 find=2、旧日志被清理、新日志保留、统计分别为 `STAT=5|5`（system）/`STAT=4|4`（logcat）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 228、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 331 轮候选：主题 A —— `dupscan` hashShards 仅启动非空分片 worker；或 `apptop` 两段 du/awk 合并评估；或 `scan` 首轮预算检查复用起始时间；或轮换主题 B/D/F/G。

## 第 331 轮（2026-12-20）— 主题 A：dupscan hashShards 只为非空分片启动 worker

### 调研

- `hashShards` 在候选表非空时无条件启动 4 个后台 worker（`for k in 0 1 2 3`），即使某分片 `cand.$k` 为空也照常起子 shell、执行校验循环与临时文件创建/清理；只剩 2 个候选（最小重复组）时仅 cand.1/cand.2 非空，一半 worker 是空转。
- 空分片的 `hashed.$k` 已在外层预先 `: >` 建好，可直接跳过对应 worker；sort 仍读取 4 个分片文件，输出与错误语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `hashShards`：worker 启动循环加 `if [ -s "$candFile.$k" ]; then ... fi`，仅非空分片派生后台子 shell。
- `tools/test_cleanup_perf.py`：新增 `test_round331_dupscan_spawns_workers_only_for_nonempty_shards`：2 个同内容候选时注入 worker 启动标记，断言仅 `worker 1`/`worker 2` 各 1 次（共 2 个 worker，旧实现 4 个），且仍正确输出 1 个勾选候选与 `ADGOD_SCAN_DONE`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 229、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 332 轮候选：主题 A —— `scan` 首轮预算检查复用起始时间（省一次 date）；或 `apptop` 两段 du/awk 合并评估；或 `dupscan` 最终 sort/分组评估；或轮换主题 B/D/F/G。

## 第 332 轮（2026-12-20）— 主题 A：apptop 合并两段 du 与 awk 为单次命令

### 调研

- `appTopScan` 分别执行 `timeout 30 du -sk /data/data/*` 与 `timeout 30 du -sk "$SD/Android/data"/*`，各自接一次 awk 选 TOP20：固定 2 个 du、2 个 awk、2 个 timeout 外进程。
- 两个根集合互不重叠且输出路径前缀可区分（内部路径不以 `$SD/Android/data/` 开头，外部路径以此为前缀）；合并为一次 `timeout 30 du -sk /data/data/* "$SD/Android/data"/*`，再用单个 awk 以 `sec` 维度的插入排序槽位分别维护内部/外部 TOP20，END 按原顺序输出两节标题、条目与 `STAT=0|0`。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `appTopScan`：单次 du 管道单次 awk；新增 `adgod_put2(sec,kb,line)` 按 sec（0 内部 / 1 外部）独立 20 槽插入排序与 `n0/n1` 计数；保留原 MB 格式、分类前缀与统计行。
- `tools/test_cleanup_perf.py`：
  - 更新旧静态断言：`adgod_put(kb, line)` → `adgod_put2(sec,kb,line)`；round210 夹具输出内部/外部各 25 行并断言两节各留 20、总计 40 行。
  - 新增 `test_round332_apptop_merges_two_du_and_awk_into_one`：静态断言单 du/单 awk；假 du 输出内部 25 项与外部 25 项，断言两节标题各 1 次、共 40 行、各自 TOP20 降序保留 25 与截断 5、du=1/awk=1、`STAT=0|0`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 230、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 333 轮候选：主题 A —— `cachetop` find|xargs du|awk 管道评估；或 `scan` 首轮预算检查复用起始时间；或 `dupscan` 最终 sort/分组评估；或轮换主题 B/D/F/G。

## 第 333 轮（2026-12-20）— 主题 A：scan 首轮预算检查复用起始时间

### 调研

- `scanScript` 用 `deadlineInit(70)` 取一次 `date +%s` 设置 `ADGOD_DEADLINE`，紧接着公共目录首轮检查又执行一次 `$(date +%s)`；两次相隔仅 Shell 内建语句，等于重复 fork date。
- 改用第 319 轮已引入的 `deadlineInitWithClock(70)`（把起始时间写入 `adgod_deadline_now`），首轮检查直接比较 `$adgod_deadline_now` 与 `$ADGOD_DEADLINE`，每次 scan 少 1 个 date 外进程，预算口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `scanScript`：`deadlineInit(70)` → `deadlineInitWithClock(70)`；首轮公共目录检查 `$(date +%s)` → `$adgod_deadline_now`（androidDataCacheBatches 的后续检查仍实际取时）。
- `tools/test_cleanup_perf.py`：
  - 更新 `test_round261_scan_deadline_returns_partial_progress`：步长 25→35，保持第一段删除后第三段检查恰好到期。
  - 新增 `test_round333_scan_reuses_initial_clock_for_first_budget_check`：静态断言起始时钟赋值与首轮复用；两批删除夹具用 date 包装器记录，date 调用 5→4（init、两批 rm 守卫日期、android 检查）且 `STAT=2|30`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 231、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 334 轮候选：主题 A —— `dupscan` 最终 sort/分组评估；或 `cachetop` 并行 du 评估；或 `trashListScript` 索引扫描外进程评估；或轮换主题 B/D/F/G。

## 第 334 轮（2026-12-20）— 主题 A：dupscan 最终分组去掉外部 sort 与 hsorted 中转

### 调研

- dupscan 报告与勾选扫描在 4 个 hash worker 写完后，一直执行外部 `sort "$T/hashed.0..3" > "$T/hsorted"`，再让最终 awk 读取 `$T/hsorted`：多 1 个 sort 外进程、1 份全量临时文件写入与 1 次额外全量读。
- 最终 awk 改为直接两遍读 4 个 hashed 分片：报告第一遍统计哈希次数、第二遍只为重复哈希收集 `sz/路径` 与首次出现顺序，END 按组成组输出（仍保持组头+重复行结构）；勾选扫描第一遍计数、第二遍按分片顺序跳过每组首条并输出其余 `ADGOD_ITEM_B64`，内存只保留哈希计数集合。空候选分支改为建好 4 个空 hashed 分片，语义一致。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `hashShards`：删除 `sort ... > "$T/hsorted"`；空候选直接 `: > "$T/hashed.$k"`（0..3）。`dupScan` 与 `scanListScript("dupscan")`：最终 awk 以 `dir` 指向 `$T`，用 `getline` 两遍直读 4 个分片完成分组/输出。
- `tools/test_cleanup_perf.py`：
  - 更新第 320 轮动态断言：sort 调用 1→0，并断言两入口脚本不再含 `$T/hsorted`。
  - 新增 `test_round334_dupscan_final_grouping_reads_shards_without_sort`：两组重复文件（3 份 1.1MB、4 份 1.2MB 跨分片），报告输出 2 个组头、5 条重复、`STAT=5|5900000`；勾选扫描输出 5 项 + `ADGOD_SCAN_DONE`；sort 包装器记录 0 次。
- `tools/test_core_logic.py`：更新第 295/296 轮静态断言（空候选建 4 个空 hashed；无 hsorted、无 sort，最终 awk 直读 `dir "/hashed." k`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 232、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 335 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `trashListScript` 快路径临时文件/外进程评估；或 `brokenlink` 批处理/显示评估；或轮换主题 B/D/F/G。

## 第 335 轮（2026-12-20）— 主题 A：trashlist 有项计数并入 .tl.m 生成，去掉一次 wc -l 全量读

### 调研

- `trashListScript` 快路径先由 awk 读 `.tl.st` + `.tl.all` 生成 `.tl.m`（仅存在的项），随后通用段又 `adgod_line_count "$adgod_tl.m"`（`wc -l < 文件`）统计一次项数再与 du 行数对齐；慢速回退路径同样逐条写 `.tl.m` 后再 `wc -l` 读一遍。对 1000 项列表这是额外一次外进程 + 一次全量文件读。
- 快路径生成 `.tl.m` 的同一次 awk 顺手统计输出行数并写入 `$T/.tl.n`；慢速回退循环在写入 `.tl.m` 时累计 `adgod_tl_n`，循环结束写同一计数文件。通用段优先 `IFS= read -r` 读 `.tl.n`，仅在文件缺失/非数字时回退 `adgod_line_count`，兼容异常环境；`.tl.n` 纳入 `cleanupWorkFn` 清理清单。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListScript`：awk 增加 `-v nf="$adgod_tl.n"`、输出行 `c++` 并于 END 写 `print c+0 > nf`；回退循环累计并写 `.tl.n`；通用计数改读 `.tl.n` 并保留非数字回退 `adgod_line_count`。
  - `cleanupWorkFn` 的 list 清单加入 `.work.$$.tl.n`。
- `tools/test_cleanup_perf.py`：
  - 更新第 241 轮静态断言（`.tl.n`、`-v nf`、`print c+0 > nf`、`IFS= read`）与动态 wc 次数 2→1。
  - 新增 `test_round335_trashlist_counts_existing_items_without_wc_on_m`：70 条 V2 索引，分别测快路径与混入 legacy 行的慢速回退路径，均 70 项大小/顺序一致、`wc -l` 仅 1 次、无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 233、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 336 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `trashListScript` 快路径临时文件/外进程评估；或 `brokenlink` 批处理/显示评估；或轮换主题 B/D/F/G。

## 第 336 轮（2026-12-20）— 主题 A：logfiles 报告与勾选扫描把 Download 并入缓存批次单次 find

### 调研

- `logFilesScript` 报告先单独 `adgod_timeout 10 find Download ...`，再走 `androidDataCacheBatches` 每 16 根一批扫描 Android/data 缓存目录；`scanListScript("logfiles")` 同样先 `selectionFind(Download)` 再 `selectionAndroidDataCacheScan`。两处谓词/深度/输出格式完全一致，只是静态根与动态缓存根分两次 find（典型 <=15 个缓存目录时固定 2 次 find+timeout）。
- 给 `androidDataCacheBatches` 与 `selectionAndroidDataCacheScan` 增加可选 `preRoot`：先把存在的 Download 加入位置参数 `$@`，再追加动态缓存目录；批次上限仍为 16，Download 参与同一批 find 与 scan_flush；只有 Download 或无缓存目录时仍正常扫描。正常路径 find 2→1。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `androidDataCacheBatches` / `selectionAndroidDataCacheScan` 增加带 `preRoot` 的重载（旧 3/1 参调用委托 null，scan/empty 行为不变）；selection 版去掉 Android/data 外层 if、改为始终遍历（缺失时 `[ -d ]` 自动跳过），保证只有 Download 时也能扫描。
  - `logFilesScript` 删除 Download 单独 find，调用 `androidDataCacheBatches(..., SD + "/Download")`；`scanListScript("logfiles")` 改调 `selectionAndroidDataCacheScan(predicate, SD + "/Download")`。
- `tools/test_cleanup_perf.py`：
  - 更新第 263/268 轮动态断言：logfiles 报告 find 2→1、勾选扫描（除探测外）find 2→1，且合并 find 含 Download 与 cache 根。
  - 新增 `test_round336_logfiles_merges_download_with_cache_batches`：Download+3 个 cache 目录，报告/勾选各 1 次 find、命中 4 项（`STAT=4|50`/items 一致）；删除全部 cache 后只剩 Download 仍 1 次 find 命中 `STAT=1|11`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 234、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 337 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `trashListScript` 快路径临时文件/外进程继续压缩；或 `brokenlink` 批处理/显示评估；或轮换主题 B/D/F/G。

## 第 337 轮（2026-12-20）— 主题 A：trashlist 快路径去掉 .tl.all 元数据中转文件

### 调研

- `trashListScript` 快路径预扫描 awk 除生成 `.tl.b64` 解码流外，还把每条原始规范 `d\to` 另写一份 `.tl.all`；随后状态过滤 awk 再读 `.tl.all` 生成 `.tl.m`。快路径进入前已校验索引全部为规范 V2 且持锁不变，过滤 awk 可直接按行锁步读索引文件取 `$2/$3`，省掉每条记录一次额外文件写入、一份临时文件与额外打开/清理。
- 回退路径本来就直接写 `.tl.m`，不受影响；预扫描仍保留全部 V2/规范校验与 `.tl.b64` 输出，失败回退语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListPreAwkScript` 删除 `printf ... > all`，只输出解码流。
  - `trashListScript` 启动条件与 `adgod_fast_n` awk 去掉 `-v all`；状态过滤 awk 增加 `-F"$ADGOD_TAB"`，直接读 `"$ADGOD_tl.st" "$ADGOD_INDEX_FILE"`，对状态 1 且行结构 `ADGOD_TRASH_V2`/NF=3 的行输出 `$2\t$3` 到 `.tl.m`（并保留计数写 `.tl.n`）。
  - `cleanupWorkFn` 的 list 清单移除未再产生的 `.work.$$.tl.all`。
- `tools/test_cleanup_perf.py`：
  - 更新第 245/250/255 轮静态断言：不再含 `> all`/`.tl.all`，含直读 `$ADGOD_INDEX_FILE > "$adgod_tl.m"`。
  - 新增 `test_round337_trashlist_reads_validated_index_without_tl_all`：70 条 V2 索引输出顺序/大小一致、awk 调用参数含索引路径且无 `.tl.all`、无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 235、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 338 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `trashListScript` 快路径临时文件继续压缩；或轮换主题 B/D/F/G。

## 第 338 轮（2026-12-20）— 主题 A：empty 文件阶段把公共目录并入缓存批次单次 find

### 调研

- `emptyScript` 文件阶段先单独 `adgod_timeout 10 find COMMON_SCAN_DIRS -mindepth 1 -maxdepth 4 -type f -empty ...`，再调用 `androidDataCacheBatches` 扫 Android/data 缓存目录；两者谓词、深度、输出重定向完全相同，典型缓存根 <=15 时固定 2 次 find。
- 给 `androidDataCacheBatches` 增加多静态根重载（单根沿用第 336 轮简洁形式，多根用 `for adgod_pr in ...` 循环加入存在的目录到位置参数 `$@`，保持脚本体积）；empty 文件阶段传入 `COMMON_SCAN_DIRS`，与动态缓存根合并为同一批 find（阈值 16/尾批逻辑不变），空目录阶段仍因 maxdepth 4 vs 6 分开。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `androidDataCacheBatches` 增加 `String[] preRoots` 重载（单个根保持旧单行形式，多根生成 for 循环预加载存在目录；旧 3 参委托空数组）；4 参 null 调用显式转 `(String) null` 避免重载歧义。
  - `emptyScript` 删除公共目录单独 find，改调 `androidDataCacheBatches(..., COMMON_SCAN_DIRS)`。
- `tools/test_cleanup_perf.py`：新增 `test_round338_empty_merges_common_dirs_into_file_batch_find`：静态断言多根预加载循环、maxdepth4 文件谓词只剩 2 处（批次阈值+尾批）；动态 fixture 命中公共 + 缓存空文件/空目录 `STAT=4|0`，总 find 4→3 且唯一文件阶段 find 同时包含公共与缓存根。第 286 轮体积上限（<9700）继续通过。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 236、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 339 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `trashListScript` 快路径临时文件继续压缩；或轮换主题 B/D/F/G。

## 第 339 轮（2026-12-20）— 主题 A：scan 公共目录并入缓存批次单次 find 并复用起始时钟

### 调研

- `scanScript` 先对 `COMMON_SCAN_DIRS` 单独一次 `timeout 10 find` + `adgod_scan_flush`，再调用 `androidDataCacheBatches` 扫 Android/data 缓存根；两处谓词/深度/重定向完全相同，公共 7 根 + 缓存根通常 <16，固定 2 次 find、2 次 timeout、2 轮删除 worker（各一次 date），第 333 轮还留有一次独立公共目录预算检查。
- `androidDataCacheBatches` 支持多静态根合并（第 338 轮）但没有复用 `deadlineInitWithClock` 留下的时间；直接合并会让公共根后那次 date 又回来。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `androidDataCacheBatches` 增加 `boolean reuseInitialClock` 重载：为 true 时生成 `adgod_ad_now=${adgod_deadline_now:-$(date +%s)};`，首轮批检查/末批检查读 `$adgod_ad_now`，真正跑过一批 find 后刷新 `adgod_ad_now=$(date +%s);`（保留 16 根有界分批与超时语义）；非复用任务脚本保持原输出。
  - `scanScript` 去掉公共目录独立 find/预算检查，改调 `androidDataCacheBatches(..., COMMON_SCAN_DIRS, true)`，公共与缓存根同批一次 find。
- `tools/test_cleanup_perf.py`：新增 `test_round339_scan_merges_common_roots_into_cache_batch_and_reuses_clock`（静态多项根循环/时钟复用/批后刷新；动态 find 1 次含公共+缓存根、date 2 次、STAT=2|33）；更新 round261/round333 与既有 scan 合并测试断言（find 2→1、date 4→2；partial 测试用 15 个空 app cache 凑满 16 根首批，仍验证 PARTIAL=1）。
- `tools/test_core_logic.py`：更新 round297 scan 批次/末批预算检查使用 `$adgod_ad_now`，并断言批后刷新日期；empty/logfiles 仍用 `$(date +%s)`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 237、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 340 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `trashListScript` 快路径临时文件继续压缩；或轮换主题 B/D/F/G。

## 第 340 轮（2026-12-20）— 主题 A：trashlist 快路径去掉 .tl.bin 全量中转并管道流式解码

### 调研

- `trashListScript` 的 >=64 条快路径原本先把全部 base64 解码写入 `.tl.bin`，确认成功后再次读 `.tl.bin` 经 `tr` + `xargs` 执行 worker；整个索引体积要落盘再读，且 base64 解码与 worker 校验完全串行。
- 退出码可用独立 FD 9 写入小状态文件 `.tl.brc`，不污染 stdout 管道，从而保留“base64 失败则回退旧路径”的语义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListScript` 快路径删除 `.tl.bin` 创建与两次重定向；改为 `exec 9>> "$adgod_tl.brc"`，管道为 `{ base64 -d < "$adgod_tl.b64"; printf '%s\n' "$?" >&9; } 2>/dev/null | tr -s '\000' '\000' | xargs ...`，管道结束后关闭 FD9、读 `.tl.brc`，非 0 则 `adgod_fast_ok=0` 走旧回退；worker/du/计数/列出流程不变。
  - `cleanupWorkFn(list)` 清理名单移除 `.tl.bin`、新增 `.tl.brc`。
- `tools/test_cleanup_perf.py`：更新第 245 轮静态断言（断言不再生成/清理 `.tl.bin`，检查 FD9 状态与管道）；新增 `test_round340_trashlist_streams_base64_without_tl_bin_and_falls_back_on_failure`（65 条 V2 索引 + 假 base64 -d 失败：仍回退成功列出全部记录、只调用一次 base64 -d、工作文件清理干净）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 238、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 341 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `trashListScript` 快路径 `.tl.out`/`cat` 中转继续压缩；或轮换主题 B/D/F/G。

## 第 341 轮（2026-12-20）— 主题 A：trashlist 行数比对并入格式 awk，去掉 .tl.s wc -l

### 调研

- `trashListScript` 列表阶段先用 `xargs du -sb > .tl.s`，再 `adgod_line_count`（fork `wc -l` 全量读 .tl.s）比对行数；若不一致跑逐项 du worker 再 awk 格式输出；最后输出时格式 awk 又把 .tl.s 全量读入 `sz` 数组，.tl.s 实际被读了两遍。
- `.tl.n` 缺失时的兜底也调用 `adgod_line_count`，导致列表脚本一直携带 `adgod_line_count` 辅助函数。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListScript` 不再前置 `lineCountSh()`（全脚本无 `adgod_line_count`/`wc -l`）；`.tl.n` 缺失时用 shell read 循环统计 `.tl.m` 行数。
  - 定义 `adgod_tl_fmt()` 包装最终格式 awk，新增 `-v nrec="$1"`，BEGIN 读 `.tl.s` 时比较 `ns != nrec` 并以 exit 3 报告行数不齐；首次 `adgod_tl_fmt "$adgod_tn"` 成功直接 `cat .tl.out`，exit 3 时跑逐项 du worker 后 `adgod_tl_fmt 0` 重试（不做行数闸门），其他失败仍走旧 shell 格式化回退。
- `tools/test_cleanup_perf.py`：更新 round205/round241/round257/round290/round335 静态与动态断言（无 `adgod_line_count`、无 `wc -l` 调用、awk nrec/exit 3 协议）；新增 `test_round341_trashlist_checks_du_line_count_inside_format_awk_without_wc` 验证 70 项正常路径 0 次 wc、awk 带 `-v nrec=` 输出一致且工作文件清理干净。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 239、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 342 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `trashListScript` 快路径 `.tl.out`/`cat` 中转继续压缩；或轮换主题 B/D/F/G。

## 第 342 轮（2026-12-20）— 主题 A：trashlist 格式 awk 直写 stdout，去掉 .tl.out 与 cat

### 调研

- 第 341 轮的 `adgod_tl_fmt` 仍把全部 `ADGOD_ITEM_B64` 输出写入 `.tl.out`，成功后由 `cat` 再读一遍写到 stdout；列表 70+ 条时整份输出多一次落盘写与读，且多一个 cat 外进程。
- 行数校验已在 awk BEGIN 输出前完成（exit 3），awk 失败前不产生输出；直接写 stdout 时 shell 回退结果不会重复。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `adgod_tl_fmt` 去掉 `> "$adgod_tl.out"`，awk 直接写 stdout；成功路径不再 `cat`；仅 `adgod_frc != 0` 时进入旧 shell 格式化回退。
  - `cleanupWorkFn(list)` 清理名单移除 `.work.$$.tl.out`。
- `tools/test_cleanup_perf.py`：更新 round257/round341 静态断言（无 `.tl.out`/无 cat、格式 awk 直写）；新增 `test_round342_trashlist_format_awk_streams_stdout_without_tl_out_or_cat`，用 `-v sfile=` 失败的 awk wrapper 验证回退到 shell 拼装仍只输出 70 条正确结果且工作文件清理干净。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 240、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 343 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `corpse` 勾选/报告优化；或轮换主题 B/D/F/G。

## 第 343 轮（2026-12-20）— 主题 A：app/dex2 的 pm 包列表流式管道解析，去掉原始临时文件

### 调研

- `appCacheScript` 与 `dex2Script`（执行+预估）都先 `pm list packages -3 > pkgs.raw/pmraw`，再由 `adgod_pkg_lines` 读取整个文件写 PK；多一次全量落盘写与读。
- `adgod_pkg_lines` 只被这两个任务使用，可改为直接从管道 stdin 读取；修正为在管道右端读到 EOF，避免误用 `"$1"` 导致空输出并触发 app 的 ls 回退。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `packageLinesSh()` 改为无参数从 stdin 读取行，去掉文件参数重定向。
  - `appCacheScript`：`adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines > "$PK"`。
  - `dex2Script` 执行与预估：同样改为 `... | adgod_pkg_lines > "$T/pkgs"`，去掉 `pmraw` 临时文件。
- `tools/test_cleanup_perf.py`：新增 `test_round343_package_list_streams_pm_output_without_raw_temp_files`：静态断言 app/dex2/dex2-estimate 管道且无 `pkgs.raw`/`pmraw`；动态 fake pm + ls 探针验证 app 直接由管道得到包名（未触发 ls 回退）并清理缓存，dex2 预估输出 1 个可编译应用。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 241、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 344 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `corpse` 勾选/报告优化；或轮换主题 B/D/F/G。

## 第 344 轮（2026-12-20）— 主题 A：logfiles 预算检查复用起始时钟，去掉末轮 date 外进程

### 调研

- `logFilesScript` 原先使用 `deadlineInit(180)`，起始时间只用于计算 `ADGOD_DEADLINE`，未留存；`androidDataCacheBatches` 未启用第 339 轮的 `reuseInitialClock`，每次批前/末批检查都直接 fork `date +%s`，单批场景固定比 scan 多一次末轮 date。
- `deadlineInitWithClock` 与 `androidDataCacheBatches(..., boolean reuseInitialClock)` 已在前轮落地；logfiles 与 scan 同为单个 helper 调用，可安全复用起始时钟，跑过一批 find 后刷新，预算口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `logFilesScript` 由 `deadlineInit(180)` 改为 `deadlineInitWithClock(180)`；`androidDataCacheBatches` 传入 `new String[]{SD + "/Download"}` 与 `reuseInitialClock=true`，首轮/末批复用 `$adgod_ad_now`，跑过批后刷新 `adgod_ad_now=$(date +%s)`。
- `tools/test_cleanup_perf.py`：新增 `test_round344_logfiles_reuses_initial_clock_and_refreshes_after_batch`，静态断言起始时钟/复用/批后刷新、不再有 `$(date +%s)` 末轮检查；动态 4 根单批与 19 根两批场景验证 STAT（4|46、19|61）、find 1/2 次、date 2/4 次（含 worker 守卫，旧实现分别 3/5 次）。
- `tools/test_core_logic.py`：更新 round297 静态断言，logfiles 与 scan 一样使用 `$adgod_ad_now` 批检查与末轮检查，并断言起始时钟与批后刷新；empty 保持原 `$(date +%s)`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 242、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 345 轮候选：主题 A —— `cachetop` 管道/并行 du 评估；或 `brokenlink` 批处理/显示评估；或 `corpse` 勾选/报告优化；或轮换主题 B/D/F/G。

## 第 345 轮（2026-12-20）— 主题 A：cachetop 勾选扫描 worker 输出直通 TOP30 awk，去掉 .top 中转

### 调研

- `scanListScript("cachetop")` 在找到 cache 目录后先 `: > "$T/top"`，把 xargs worker 产出的全部 `大小<TAB>base64路径` 行落盘，再启动 awk 读取 `$T/top` 做 30 槽插入排序；每个 cache 目录多一次全量写与读及一个中转文件。
- 报告版 `cacheTopScan` 已是 `find | xargs du | awk` 直通管道；勾选扫描可把 `xargs sh -c worker` 的 stdout 直接管道给同一个 TOP30 awk。管道中 xargs 退出码会被 awk 掩盖，失败时在 `$T/tfail` 落标记，管道结束后检查并 `exit 1`，保持失败不完整语义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `scanListScript("cachetop")` 去掉 `: > "$T/top"` 与 `>> "$T/top"`；改为 `{ xargs ... sh "$T" < "$T/dirs" || : > "$T/tfail"; } | awk ...`，awk 直接输出 `ADGOD_ITEM_B64`；结束后 `[ ! -e "$T/tfail" ] || exit 1`。
- `tools/test_cleanup_perf.py`：新增 `test_round345_cachetop_scan_streams_worker_output_into_top_awk_without_top_temp`：静态断言无 `$T/top`、worker→awk 直通管道与 tfail 协议；动态 35 个 cache 目录验证 TOP30 输出、awk 次数 1；base64 probe 后全部失败 + du 假值触发 worker 失败，验证非 0 退出、无 `ADGOD_SCAN_DONE`、临时目录清理干净。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 243、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 346 轮候选：主题 A —— `brokenlink` 批处理/显示优化；或 `corpse` 勾选/报告优化；或 `cachetop` 报告/勾选剩余外进程评估；或轮换主题 B/D/F/G。

## 第 346 轮（2026-12-20）— 主题 A：brokenlink 计数与显示上限合并为单状态文件

### 调研

- `brokenLinkScan` 每个 `find -exec sh -c worker {} +` 批次分别读写 `$T/n`（总数）与 `$T/shown`（已显示数）：启动两次 `: >` 建文件，每批次 2 次 read 重定向与 2 次 printf 写文件，结束时再多一次读取 `$T/n`。
- 两个整数可存为 `$T/state` 单行 `"total shown"`：每批次少一次文件创建、一次读取与一次写入，结束 `read -r n adgod_bl_shown < "$T/state"` 一次取回；畸形/空状态仍按 0 兜底，跨批次 50 条显示上限与 total 计数语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `brokenLinkScan` 去掉 `$T/n` 与 `$T/shown`，改单一 `$T/state`；worker 一次 `read -r total shown`、一次 `printf '%s %s\n' ... > "$state"`；find -exec 只传 `"$T/state"`；收尾一次 read 取 `n`。
- `tools/test_cleanup_perf.py`：更新 round213 静态断言为新单状态文件传参；新增 `test_round346_brokenlink_report_merges_counters_into_single_state_file`：静态断言单状态文件/无旧两文件；假 find 分两批调用 worker（含一个有效链接），验证跨批共 60 条失效、只显示 50 条、STAT=60|0。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 244、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 347 轮候选：主题 A —— `corpse` 批处理/报告优化；或 `storage` 整批编码/中转文件评估；或 `trashlist` 快路径继续压缩；或轮换主题 B/D/F/G。

## 第 347 轮（2026-12-20）— 主题 A：thumbclean 首轮预算检查复用起始时钟

### 调研

- `thumbClean` 用 `deadlineInit(70)` 起始时钟只算 deadline 未留存；枚举 Android/data 应用目录时每 64 个检查一次 `$(date +%s)`，循环后末轮再检查一次。少于 64 个应用目录（常见）时起始 date + 末轮 date 共 2 次；>=64 时再加循环检查。
- 与第 333/339/344 轮模式一致：改用 `deadlineInitWithClock(70)` 把起始时钟存入 `adgod_deadline_now`，`adgod_img_first` 标记首个预算检查复用 `adgod_img_now=${adgod_deadline_now:-$(date +%s)}`，之后每次检查再 `date +%s` 刷新，预算语义与检查频率不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `thumbClean` 改用 `deadlineInitWithClock(70)`，初始化 `adgod_img_first=1; adgod_img_now=${adgod_deadline_now:-$(date +%s)};`；64 目录循环检查与末轮检查首个复用、后续刷新 `adgod_img_now`；find 仍 `adgod_timeout 15`。
- `tools/test_cleanup_perf.py`：新增 `test_round347_thumbclean_reuses_initial_clock_for_first_budget_check`：静态断言起始时钟/复用/刷新；动态 1 目录与 64 目录场景断言 date 次数 2/2（含 rm worker 守卫；旧实现 3/3）。
- `tools/test_core_logic.py`：更新 round297 thumbclean 静态断言为新首轮复用与末轮刷新结构。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 245、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 348 轮候选：主题 A —— `corpse` 批处理/报告优化；或 `storage` 整批编码/中转文件评估；或 `trashlist` 快路径继续压缩；或轮换主题 B/D/F/G。

## 第 348 轮（2026-12-20）— 主题 A：storage df 输出经命令替换直接 printf，去掉临时文件与 cat

### 调研

- `storageScan` 的 df 阶段把每次 `timeout 5 df -h ...` 输出与未使用的 stderr 落盘到 `$T/df`、`$T/dferr`，成功后再 `cat "$T/df"` 输出；合并成功路径与回退路径每段都多一个临时文件写+读和 1 个 cat 外进程（回退成功两项时 cat 2 次）。
- df 输出可直接用命令替换保存在变量中：成功且非空时用 shell 内建 `printf '%s\n'` 输出，失败返回原退出码供回退计数；stderr 原文件从未被读取，改为 `2>/dev/null`，空输出保持“成功但无输出”。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `storageScan` 新增 `adgod_storage_df()` 封装 `adgod_df_out=$(timeout 5 df -h "$@" 2>/dev/null); adgod_rc=$?`，失败 `return $adgod_rc`，成功直接 `printf '%s\n'`（空则只 return 0）；合并 df 与回退循环改调用该函数；删除 `$T/df`、`$T/dferr` 与全部 `cat "$T/df"`。
- `tools/test_cleanup_perf.py`：新增 `test_round348_storage_df_streams_via_command_substitution_without_temp_or_cat`（静态无 `$T/df`/`$T/dferr`/cat，函数与调用断言；动态合并成功与回退各跑，df 1/3 次、cat 0 次、输出与失败提示不变）；更新 round326 静态断言为新函数调用结构。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 246、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 349 轮候选：主题 A —— `empty` 首轮预算检查复用起始时钟（文件阶段）；或 `storage` 整批编码/中转文件评估；或 `trashlist` 快路径继续压缩；或轮换主题 B/D/F/G。

## 第 349 轮（2026-12-20）— 主题 A：empty 文件阶段首轮预算检查复用起始时钟

### 调研

- `emptyScript` 文件阶段调用 `androidDataCacheBatches(..., COMMON_SCAN_DIRS)` 但用 `deadlineInit(70)` 且未启用 `reuseInitialClock`：即使只有 4 个公共根（<16），末批前仍 `date +%s` 检查一次，与起始 `deadlineInit` 的 date 各 1 次。
- 与 scan/logfiles 一致改为 `deadlineInitWithClock(70)` 并把文件阶段 helper 的 `reuseInitialClock=true`：首轮/末批复用 `$adgod_an`（起始时钟），跑过批后再刷新；空目录阶段保持原实时检查。同时把 helper 复用时钟初始化简化为 `adgod_an=$adgod_deadline_now;`（所有复用调用方都经 `deadlineInitWithClock`），并将 helper 内变量缩短为 `adgod_an`/`adgod_as`，使 empty 脚本体积保持在 9.7KB 上限内。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `androidDataCacheBatches(..., reuseInitialClock)`：复用变量改 `adgod_an`/`adgod_as`，clockInit 改为直接赋值 `adgod_an=$adgod_deadline_now;`（去掉多余的 `:-$(date +%s)` 兜底）。
  - `emptyScript`：`deadlineInitWithClock(70)`；文件阶段 `androidDataCacheBatches(..., COMMON_SCAN_DIRS, true)`；空目录阶段保持原行为。
- `tools/test_cleanup_perf.py`：新增 `test_round349_empty_file_phase_reuses_initial_clock`（静态起始时钟断言；动态有/无空文件场景 date 2/1 次，旧实现 3/2 次，空文件被删、STAT 正确）；同步 round333/339/344 复用断言中的变量名与初始化形式。
- `tools/test_core_logic.py`：同步 round297/新断言中 `adgod_an`/`adgod_as` 名称与 empty 文件阶段复用断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 247、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 350 轮候选：主题 A —— `storage` 整批编码/中转文件评估；或 `trashlist` 快路径继续压缩；或 `corpse` 报告/勾选优化；或轮换主题 B/D/F/G。

## 第 350 轮（2026-12-20）— 主题 A：storage 批量编码还原直通 TOP30 awk，去掉 sizes.joined 与 mv

### 调研

- `storageScan` 批量路径先 `base64 -w 4 < enc.in > enc.raw`，再逐条按组数还原写 `$T/sizes.joined`，`mv -f` 覆盖 `$T/sizes`，最后 TOP30 awk 再全量读 `$T/sizes`；多一次完整中间文件写+读、一次 mv 与临时文件。
- 还原流可直接管道给 TOP30 awk 写入 `$T/top`：把 TOP30 awk 封装成 shell 函数 `adgod_storage_top()`，批量路径 `{ while ...; } | adgod_storage_top > "$T/top"`，非批量路径 `adgod_storage_top < "$T/sizes" > "$T/top"`；解码中途读失败用 `$T/tfail` 标记（管道子壳无法回传变量），结束后检查仍输出原“路径编码失败”并以 STAT=0|0 退出。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `storageScan` 新增 `adgod_storage_top()`（内含原 30 槽插入排序 awk）；删除 `$T/sizes.joined` 写入与 `mv -f`；批量路径在 `adgod_jok != 1` 时立即报路径编码失败，成功时还原循环管道给 `adgod_storage_top`，读失败落 `$T/tfail` 并在 `exec 5<&-` 后检查；非批量路径同样经函数跑 TOP30。
- `tools/test_cleanup_perf.py`：新增 `test_round350_storage_streams_decoded_sizes_into_top_awk_without_joined_temp`：静态无 sizes.joined/mv、断言函数与两条路径；动态 4 个含空格/换行路径验证排名输出、mv 0 次、awk 2 次；假 `base64 -w 4` 输出行数不齐验证原错误提示与 STAT=0|0。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 248、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 351 轮候选：主题 A —— `trashlist` 快路径继续压缩；或 `corpse` 报告/勾选优化；或 `storage` 余下临时文件评估；或轮换主题 B/D/F/G。

## 第 351 轮（2026-12-20）— 主题 A：trashlist 快路径去掉 .tl.cnt 计数文件与 shell 求和

### 调研

- `trashListScript` 的 >=64 条快路径让 worker 每批把 `$#` 写入 `.tl.cnt`，随后 shell 逐行累加并与 `fast_n*2` 比对；worker 已逐条写 `.tl.st` 状态，且紧随其后的过滤 awk 对 `.tl.st` 行数与 `fast_n` 做严格比对（`ns!=nrec||na!=nrec` 则 exit 1 回退），xargs/worker 退出码也由管道 `|| adgod_fast_ok=0` 捕获。
- `.tl.cnt` 因此是每批一次额外文件写入 + 启动建文件 + shell 读取求和循环 + 清理名单一项；删除后仍能检测 worker 被截断/少处理（状态行数不足触发回退）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListWorkerSh()` 去掉 `$adgod_cf` 参数与 `printf '%s\n' "$#" >> cnt`；签名改为 `adgod_st=$1; adgod_dl=$2; shift 2;`。
  - `trashListScript()` 快速路径去掉 `: > "$adgod_tl.cnt"`、xargs worker 末尾 `.cnt` 参数、`adgod_fast_sum` 求和循环；`cleanupWorkFn(list)` 清理名单移除 `.work.$$.tl.cnt`。
- `tools/test_cleanup_perf.py`：更新 round245 静态断言（无 `.tl.cnt`，初始化只建 `.tl.st`）；新增 `test_round351_trashlist_fast_path_drops_tl_cnt_and_detects_incomplete_worker`：静态无 `.tl.cnt`/`adgod_fast_sum`；假 xargs 对 `-c` worker 直接返回 0 不吃输入，验证 `.tl.st` 行数比对失败后回退旧路径仍完整输出 70 条；正常路径同样 70 条且无 `.work.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 249、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 352 轮候选：主题 A —— `corpse` 报告/勾选优化；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `storage` 余下临时文件评估；或轮换主题 B/D/F/G。

## 第 352 轮（2026-12-20）— 主题 A：storage du 输出经命令替换解析，去掉每项 du 临时文件

### 调研

- `storageScan` 对每个一级项目执行 `timeout "$adgod_limit" du -sb "$d" > "$T/du" 2> "$T/duerr"`，随后 `read -r sz ... < "$T/du"` 取大小；每个项目都多一对临时文件创建/写入/回读，且 `$T/duerr` 从未被读取。
- du 输出可直接保存在命令替换变量中：`adgod_du_out=$(timeout ... du -sb "$d" 2>/dev/null)`，取首空白前数字作为大小（`sz=${adgod_du_out%%[[:space:]]*}`），与原 `read` 首字段口径一致；超时/失败退出码判断与无效大小回退不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `storageScan` 删除 `$T/du`/`$T/duerr` 重定向，改为命令替换保存 du 输出并 `2>/dev/null`；大小解析改为 `sz=${adgod_du_out%%[[:space:]]*}`；其余超时/失败/无效大小分支保持原样。
- `tools/test_cleanup_perf.py`：新增 `test_round352_storage_du_uses_command_substitution_without_du_temp_files`（静态无 `$T/du`/`$T/duerr`，断言命令替换与大小解析；动态正常项与失败项混合验证排名输出、失败原因与 STAT=0|0，du 调用 2 次）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 250、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 353 轮候选：主题 A —— `corpse` 报告/勾选优化；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `storage` 余下临时文件评估；或轮换主题 B/D/F/G。

## 第 353 轮（2026-12-20）— 主题 A：brokenlink 最小化临时初始化并懒创建状态文件

### 调研

- `brokenLinkScan` 通过 `tmpInit()` 预建 `$T/lst`、`$T/res` 两个文件并赋值 `L/R/L2`，但整个失效链接扫描只用 `$T/state` 一个状态文件；脚本还额外 `: > "$T/state"`。无失效链接时也要先创建 3 个空文件。
- 改为最小临时目录初始化 `T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$;` 并去掉 `: > "$T/state"`：worker 首次处理批次时才写状态文件，收尾读取前已有 `[ -r "$T/state" ]` 守卫（无文件时 n=0），语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `brokenLinkScan` 去掉 `tmpInit()` 与 `: > "$T/state"`，改最小 `T` 目录初始化；worker/find/收尾逻辑不变。
- `tools/test_cleanup_perf.py`：更新 round346 静态断言（不再预建 state、断言最小临时初始化）；新增 `test_round353_brokenlink_lazy_state_and_minimal_temp_init`：静态无 `: > "$T/state"`/`: > "$L"`/`: > "$R"`；假 find 检查运行时 `$T` 已建且 state/lst/res 均未预创建，无失效链接输出 STAT=0|0；有 3 条失效链接时 worker 懒写状态并正确输出 STAT=3|0。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 251、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 354 轮候选：主题 A —— `corpse` 报告/勾选优化；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `storage` 余下临时文件评估；或轮换主题 B/D/F/G。

## 第 354 轮（2026-12-20）— 主题 A：corpse 包列表命令替换直读解析，去掉 packages 临时文件

### 调研

- `corpseScan` 报告与 `scanListScript("corpse")` 都先 `pm list packages --user 0 > "$T/packages"` 落盘完整包列表，再由 `adgod_pkg_index "$T/packages"` 重新读取解析；每次多一份列表文件写+读。
- 改为 `adgod_praw=$(pm list packages --user 0 2>/dev/null); adgod_pmrc=$?;` 保存 pm 输出与原退出码，管道 `printf '%s\n' "$adgod_praw" | adgod_pkg_index` 让只读 stdin 的解析器输出 `count\n|pkg|...|`，再由 `adgod_pkg_set` 用 shell 参数展开回填 `ADGOD_PKG_COUNT`/`ADGOD_PKGS`；pm 非 0 即使有 package 行也按失败处理，口径不变。换行变量用 `adgod_pkgnl=$(printf '\nx'); adgod_pkgnl=${adgod_pkgnl%x}` 避免命令替换吞掉换行。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `packageIndexSh()`：`adgod_pkg_index()` 改读 stdin 并 `printf` 计数+索引；新增 `adgod_pkg_set()` 解析该输出并设置全局变量；保留 `adgod_pgn=0` 与 `package:*` 统计。
  - `corpseScan()` 与 `scanListScript("corpse")` 改为命令替换保存 pm 输出 + 管道解析 + `adgod_pkg_set`，删除 `$T/packages` 重定向与文件参数；pm 失败/空结果分支保持原提示与退出码。
- `tools/test_cleanup_perf.py`：新增 `test_round354_corpse_streams_package_list_without_packages_temp`（静态无 `$T/packages`、断言命令替换/解析回填；动态含噪声行仍正确匹配并输出残留/候选；`pm` 退出 1 即使输出 package 行仍按失败处理）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 252、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 355 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `storage` 余下临时文件评估；或 `emptyDir` 批处理临时文件评估；或轮换主题 B/D/F/G。

## 第 355 轮（2026-12-20）— 主题 A：bigfiles/oldfile 大小流直通 awk，去掉 sized/psz 中转

### 调研

- `bigFiles` 与 `oldFile` 报告都经 `collectSizes(..., "$T/sized")` 先落盘大小清单，再由最终 awk 读取；find 无 `-printf` 时还先写 `$T/psz` 再交给 stat worker。两个报告都不再需要清单文件，多出一次（或两次）全量写+读。
- 新增 `collectSizesAnalyze(findArgs, awkCmd)`：把最终 awk 包成 shell 函数 `adgod_sz_awk()`，`-printf` 路径 `{ find -printf; rcMark; } | adgod_sz_awk`，回退路径 `{ find -print0; rcMark; } | xargs stat worker | adgod_sz_awk`；find 超时 124 写入 `$T/fexp` 标记，管道结束后统一预算提示并清 `$T`，不再生成 `$T/sized`/`$T/psz`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `collectSizesAnalyze`，复用 `collectSizesBatchBody` 回退 worker，find 超时标记 `$T/fexp`。
  - `bigFiles` 与 `oldFile` 改用 `collectSizesAnalyze`；删除 oldFile 的 `: > "$T/sized"`、两处按文件读取的 awk 输入及各自预算提示（helper 内统一一次）。
- `tools/test_cleanup_perf.py`：新增 `test_round355_bigfiles_oldfile_stream_sizes_into_awk_without_sized_temp`：静态无 `$T/sized`/`$T/psz`、断言 `adgod_sz_awk` 管道与 `$T/fexp`；动态 bigfiles 快/回退输出逐字节一致，oldfile 正常，假 timeout 124 仍输出预算提示与 STAT=0|0 且无临时残留。
- `tools/test_core_logic.py`：round302 的 `budgetNoticeSh(` 调用数断言由 21 调整为 20（两报告合并到 helper 后净少一处）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 253、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 356 轮候选：主题 A —— `dupscan` 大小流/中转评估；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批处理临时文件评估；或轮换主题 B/D/F/G。

## 第 356 轮（2026-12-20）— 主题 A：brokenlink 勾选扫描跳过大小探测与裸路径 stat

### 调研

- `scanListScript("brokenlink")` 走通用 `selectionFind(SD, "-type l")`：先 `adgod_pf` 探测一次 `find / -maxdepth 0 -printf`，支持时输出 `S大小	路径`；但 brokenlink 的 body 固定输出大小 0，完全不需要大小字段。快路径多 1 次探测 find；不回退 `-printf` 设备还会走裸路径，通用 worker 再批量 `xargs stat`（同样大小无用）。
- 新增 `selectionFindBare()`：直接对根 `find -type l -print0` 写 `$L`，不探测 `-printf`；`selectionRecordSplit` 增加 `ADGOD_REC_NOSZ=1` 分支使裸路径 `sz=0` 且不调用 stat；`selectionWorker` 在 NOSZ 时关掉裸记录收集/批量 stat；`scanListScript` 对 brokenlink 不再注入 `ensureSizeProbe` 的 `adgod_pf` 定义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `selectionFindBare(root, predicate, append)`。
  - `selectionRecordSplit()`：`ADGOD_REC_NOSZ=1` 时裸路径直接 `sz=0`；否则保留逐条 stat 回退。
  - `selectionWorker()`：`ADGOD_REC_NOSZ=1` 时 `adgod_rec_bok=0`，跳过裸路径收集与 `xargs stat` 批处理。
  - `scanListScript` brokenlink 分支：导出 `ADGOD_REC_NOSZ=1`、使用 `selectionFindBare`；返回处 brokenlink 不再注入 `ensureSizeProbe`。
- `tools/test_cleanup_perf.py`：新增 `test_round356_brokenlink_selection_skips_size_probe_and_stat`：静态无探测 find/`adgod_pf()`，含 NOSZ 分支；动态 3 条失效链接+1 条有效链接，仅输出 3 条失效链接，find 1 次、stat 0 次。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 254、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过（bench brokenlink:scanlist find 2→1）；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 357 轮候选：主题 A —— `dupscan` 大小流/中转评估；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批处理临时文件评估；或轮换主题 B/D/F/G。

## 第 357 轮（2026-12-20）— 主题 A：storage 批量解码去掉 wc -l 预读，改由 read 边界检测

### 调研

- `storageScan` 批量编码后先 `adgod_eline=$(wc -l < "$T/enc.raw")`，整份预读校对各分项组数，再由还原循环逐条读同一文件；多一次 wc 外进程与一次完整文件预读。
- 还原循环本就需要按 `adgod_enc_groups` 逐行读 FD5：组数不足时 `read <&5` 已失败并写 `$T/tfail`；只需在循环结束后再 `IFS= read -r adgod_rextra <&5`，若还能读到一行说明多出编码组，同样写 `$T/tfail`；两向校验都在 shell 内建完成，无额外外部进程。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `storageScan` 删除 `wc -l < "$T/enc.raw"` 与行数比对；`base64 -w 4` 成功即 `adgod_jok=1`，失败报原“路径编码失败”；还原子壳循环后增加 `if [ ! -e "$T/tfail" ] && IFS= read -r adgod_rextra <&5; then : > "$T/tfail"; fi`。
- `tools/test_cleanup_perf.py`：新增 `test_round357_storage_drops_wc_linecount_and_detects_extra_base64_lines`：静态无 `wc -l`、断言成功分支与多读检测；动态正常路径 wc 调用 0、输出排名与 STAT=0|0；假 base64 -w 4 追加多余行时判“路径编码失败”且不输出排名。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 255、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 358 轮候选：主题 A —— `dupscan` 大小流/中转评估；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批处理临时文件评估；或轮换主题 B/D/F/G。

## 第 358 轮（2026-12-20）— 主题 A：dupscan 候选分组不再另写整份 $T/cand

### 调研

- `dupCandidateGroupSh` 的 awk 在写 4 个哈希分片 `cand.0..3` 的同时，还把每条重复候选打印到 stdout 重定向为完整副本 `$T/cand`；随后仅用于 `hashShards` 判空（`[ ! -s "$T/cand" ]`）和旧调试，没有任何后续读取。候选量大时等于把全部重复路径多写一份磁盘文件。
- 第 331 轮已改为按非空分片启动 worker；空候选时 4 个 `cand.0..3` 已由 awk 预创建，直接检查四分片全空即可保留原空候选分支语义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dupCandidateAwk()` 删除 `print;`，只写 `cand.(cn%4)` 分片。
  - `dupCandidateGroupSh()` 去掉 `> "$T/cand"` 重定向。
  - `hashShards()` 空候选判断改为四分片均 `! -s` 时直接生成空 `hashed.0..3`。
- `tools/test_core_logic.py`：同步 round295/round320 断言（去掉 `print;`、改为四分片判空、`"$T/sized" || ...`）。
- `tools/test_cleanup_perf.py`：新增 `test_round358_dupscan_groups_candidates_into_shards_without_cand_copy`：两入口均无 `print; cn++`/`> "$T/cand"`，含四分片判空；动态测试 2 个同内容+1 个同大小异内容 1.2MB 文件，勾选输出 1 项且正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 256、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 359 轮候选：主题 A —— `dupscan` 大小流/暂存评估；或 `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批处理临时文件评估；或轮换主题 B/D/F/G。

## 第 359 轮（2026-12-20）— 主题 A：emptyDir/trash1 批次计数改命令替换累加，去掉 cnt 临时文件

### 调研

- `emptyDirScript` 执行版与 `trash1` 空目录爬升版每轮把 xargs worker 输出重定向到 `$T/cnt.$$`，循环结束后再 `adgod_sum_count "$T/cnt.$$"` 读取求和；worker 每批实际只输出“删除数 0”两列，批次数量很少，落盘临时文件没有收益。
- 改为让 worker 只输出批次删除数，父脚本用命令替换捕获本轮 xargs 输出到变量，再用纯 Shell `for` + `case` 数字校验直接累加；去掉计数临时文件的创建、重定向与结束读取，保留原有轮数上限、父目录爬升与汇总口径。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashDirClimbWorker()` / `emptyDirWorkerSh()` 计数行由 `"%s 0"` 改为只输出 `"%s"`。
  - `trash1` 执行段与 `emptyDirScript` 执行段去掉 `: > "$T/cnt.$$"`、`>> "$T/cnt.$$"` 与 `adgod_sum_count`，改为 `adgod_tout=$(...)` / `adgod_rout=$(...)` + `for ... in $var` 内建累加。
- `tools/test_cleanup_perf.py`：新增 `test_round359_emptydir_and_trash1_accumulate_worker_counts_without_cnt_file`：静态断言两入口都使用命令替换捕获且无计数临时重定向；动态验证 emptydir 嵌套上爬/保护目录与 trash1 根下空目录计数正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 257、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 360 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次输出/去重评估；或 `dupscan` 哈希合并/大小暂存评估；或轮换主题 B/D/F/G。

## 第 360 轮（2026-12-20）— 主题 A：corpse 报告 finding 时自增计数，去掉 found 全量再读

### 调研

- `corpseScan` 报告路径先把未匹配目录逐行写入 `$T/found`，写完后再执行 `adgod_line_count "$T/found"`（内部 `wc -l < found`）统计目录数；found 清单在残留较多时是整份重复读取。
- found 的每条记录都来自同一层 shell 循环且每次写入成功后才继续，直接在写成功分支 `adgod_nf=$((adgod_nf+1))` 即可，去掉一次全量读与 wc 外进程；`mt`/`szs` 来自外部批量 stat/du 输出，行数无法在写入时得知，保留原单次 wc 校验。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`corpseScan` 初始化 `adgod_nf=0`，写 `$T/found` 成功后自增，删除 `adgod_line_count "$T/found"; adgod_nf=$ADGOD_LINE_COUNT;`。
- `tools/test_cleanup_perf.py`：新增 `test_round360_corpse_report_counts_found_dirs_while_writing`：静态断言增量计数与无 found 计数调用，动态 fixture 结果与最后修改显示不变；同步 round229 写入行断言、round241（wc 调用 3→2 并断言 found 不再计数）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 258、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 361 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `storage` 排名临时文件评估；或轮换主题 B/D/F/G。

## 第 361 轮（2026-12-20）— 主题 A：empty 空目录阶段复用 adgod_an，末批预算检查不再 fork date

### 调研

- 第 349 轮只让 `empty` 文件阶段复用起始时钟；空目录阶段第二次调用 `androidDataCacheBatches` 仍 `reuseInitialClock=false`，末批预算检查通过 `$(date +%s)` 另 fork 一次 date。文件阶段结束时 `adgod_an` 已是起始时间或最近一次批间刷新时间，可直接沿用。
- `androidDataCacheBatches` 增加 6 参重载支持 `reuseExistingClock`：跳过 clockInit（沿用现有 `adgod_an`），nowExpr 用 `"$adgod_an"`；为守住 `script empty < 9700B` 体积上限，第二调用不写额外赋值，净省 1 字节（末批日期表达式缩短）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `androidDataCacheBatches(..., boolean reuseInitialClock, boolean reuseExistingClock)`；5 参重载委托 6 参 false；`reuseExistingClock` 时不生成 `adgod_an` 初始化。
  - `emptyScript` 空目录阶段 Android/data 批次改传 `(String[]) null, true, true`。
- `tools/test_cleanup_perf.py`：新增 `test_round361_empty_dir_phase_reuses_existing_clock_without_date`：静态断言两处 `if [ "$adgod_an" -ge "$ADGOD_DEADLINE" ]` 且无直接 `$(date +%s)` 比较；动态公共+缓存空目录清理计数正确，date 调用 2 次（起始+rmdir worker，旧实现 3 次）。
- `tools/test_core_logic.py`：round297 的 `reused` 集合加入 `empty`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 259、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 362 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `storage` 排名临时文件评估；或轮换主题 B/D/F/G。

## 第 362 轮（2026-12-20）— 主题 A：dbVacuum 预估去掉临时/时钟初始化，执行版最小化临时目录

### 调研

- `dbVacuum(false)` 只访问 `/data/data/*/databases/*.db` 并调用 sqlite3/stat，从未读写 `$L/$R`；但沿用 `tmpInit()` 建临时目录与 `$L/$R` 两个空文件，收尾再 `rm -rf`。
- 预估版（`dbVacuum(true)`）连预算检查都没有：不调用 `adgod_deadline_hit`/`rm_list`，却仍 `tmpInit() + deadlineInit(200)` 并 fork 一次 date、建/删临时目录与两个文件。
- 执行版预算守卫 `adgod_deadline_hit` 与预算提示需要 `$T/stop` 路径，不能完全没有 `$T`；改为只 mkdir 的最小初始化（同 brokenlink 口径：优先 /data/local/tmp，失败回退 /tmp），省掉 `$L/$R` 创建；预估版完全去掉 `tmpInit/deadlineInit/rm`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dbVacuum(true)`：删除 `tmpInit()`、`deadlineInit(200)` 与两处 `rm -rf "$T"`。
  - `dbVacuum(false)`：`tmpInit()` 改为 `T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; `，保留 `deadlineInit(200)` 与收尾 `rm -rf "$T"`。
- `tools/test_cleanup_perf.py`：新增 `test_round362_dbvacuum_removes_unused_tmp_and_estimate_deadline`：静态断言预估无 T/mkdir/date/rm，执行无 L/R 文件但保留最小 T 与 rm；动态预估数据库计数正确且 date/mkdir/rm 包装调用均为 0。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 260、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留及测试意外触发的 /stop 标记；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 363 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `storage` 排名临时文件评估；或轮换主题 B/D/F/G。

## 第 363 轮（2026-12-20）— 主题 A：dex2 预估版流式计数，去掉临时目录/pkgs 文件与未使用时钟

### 调研

- `dex2Script(true)` 预估分支只需要按 `编译应用` 配置通配统计 pm 包名数量，却仍沿用执行版 `tmpInit() + deadlineInit(200)` 并写 `$T/pkgs`：建临时目录、L/R 与 pkgs 三个文件、fork 一次 date、结尾 rm -rf，之后 Shell 再读 pkgs 文件循环计数。
- 预估分支不做 `adgod_deadline_hit`/批处理 worker，不需要 deadline/stop；pm 输出可以直接经 `adgod_pkg_lines` 管道给命令替换内的计数子壳，只输出一个数字，无需任何临时文件。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dex2Script(true)` 在公共 sb 拼接前单独返回：`head + packageLinesSh + cmd 存在检查 + c=$(pm ... | adgod_pkg_lines | { c=0; while read p; do selfSkip patternCase c++; done; printf count; }); echo 预估/STAT`，不再调用 tmpInit/deadlineInit、不写 `$T/pkgs`、无 rm。
  - `dex2Script(false)` 保持不变（仍用 tmpInit/deadline/pkg 文件）。
- `tools/test_cleanup_perf.py`：新增 `test_round363_dex2_estimate_streams_package_count_without_temp_or_clock`：静态断言预估无 T/pkgs/date/mkdir/rm 且含管道计数子壳；动态 pm 混合包名+通配配置，计数正确且 date/mkdir/rm 包装 0 次；同步 round343 断言（执行版仍写 `$T/pkgs`，预估走流式计数）。
- `tools/test_code_quality.py`：同步 `pmListLoop` 引用 2→1、`packageLinesSh()` 3→4、`append(selfSkip)` 2→1。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 261、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 364 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `sjk` 预估/执行临时文件评估；或轮换主题 B/D/F/G。

## 第 364 轮（2026-12-20）— 主题 A：sjk 预估版去掉临时文件与 deadline，NUL 计数直通管道

### 调研

- `dbScript(true)`（任务 sjk 预估）只需统计各应用库文件数量，却沿用执行版 `deadlineInit(200)`（fork date）并建 `$T/db` 空文件、find 追加写文件、`adgod_countv` 读文件、`rm -rf "$T"`；预估没有 deadline 检查/worker，临时文件纯属中转。
- 改为预估分支不初始化 deadline/不建 `$T`：`find ... -print0 2>/dev/null | tr -cd ' ' | wc -c` 直接在命令替换里统计 NUL 数，再做 `${total##* }` 与数字校验兜底；执行版仍保留 T/L 文件与 adgod_countv 批处理。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dbScript(est)` 重构：公共 SQLITE 探测与 APP_DATA_BASES 沿用；`deadlineInit(200)` 仅执行版添加。
  - 预估分支改为 `total=0; if [ -n "$adgod_bases" ]; then total=$(adgod_timeout 30 find ... -print0 2>/dev/null | tr -cd ' ' | wc -c); total=${total##* }; case ...; fi;`，直接输出预估与 STAT；执行版保留 T/L/adgod_countv/worker/rm。
- `tools/test_cleanup_perf.py`：新增 `test_round364_sjk_estimate_counts_nul_pipeline_without_tmp_or_deadline`：静态断言预估无 T/$T/db/date/rm/adgod_countv 且含管道计数；动态两库计数 2 且 date/mkdir/rm 包装 0 次。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 262、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 365 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `app`/`sort`/`emptydir` 预估分支临时文件评估；或轮换主题 B/D/F/G。

## 第 365 轮（2026-12-20）— 主题 A：guilei/mover 预估版流式计数，去掉临时文件/deadline 与 mv_list 注入

### 调研

- `sortScript(..., est=true)`（guilei/mover 预估）只统计每条规则源目录文件数/源单文件是否存在，却沿用执行版 `tmpInit + deadlineInit(150)`，每条目录规则 `find -print0 > $L2` 再调用 `adgod_mv_list`（预估版内部 `adgod_countv` 读 L2），结尾还检查 `$T/stop` 并 `rm -rf "$T"`；预估版从不触发预算/stop，也没有移动 worker，临时文件与 mv 辅助定义都无必要。
- 改为预估版：不初始化临时目录/deadline/stop 检查/rm；规则目录直接 `adgod_fcnt ns`（find -print0 管道 `tr -cd ' ' | wc -c`，`${##* }` 与数字校验兜底）累加，单文件仍 `[ -f ns ] && moved++`；执行版路径与预算/移动逻辑保持不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `sortScript` 起始按 est 分支：预估版 `head + adgod_fcnt() + moved=0`（无 tmpInit/deadlineInit）；执行版维持原 `tmpInit + deadlineInit(150) + moved=0`。
  - 规则循环：预估版直接输出 `if [ -e ns ]; then if [ -d ns ]; then adgod_fcnt ns; moved=$((moved+adgod_fc)); else [ -f ns ] && moved=$((moved+1)); fi; fi;`；执行版原字符串序列保持。
  - 收尾：预估版直接输出归档/STAT 并返回；执行版保留 budgetNoticeSh + rm -rf。
- `tools/test_cleanup_perf.py`：新增 `test_round365_guilei_mover_estimate_streams_find_count_without_tmp_or_clock`（静态无 T/stop/date/mkdir/rm/mv_list/countv 且含 fcnt 管道；动态 3 文件计数正确、不移动、date/mkdir/rm 调用 0）；同步 round278 对 mv_tasks 预估脚本断言（不再含 est_mv，改为含 adgod_fcnt 且无 mv_list 定义）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 263、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 366 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `empty`/`emptydir` 预估版临时文件/时钟评估；或轮换主题 B/D/F/G。

## 第 366 轮（2026-12-20）— 主题 A：emptyDir 去掉未使用的 $L/$R 临时空文件

### 调研

- `emptyDirScript` 执行/预估都调用 `tmpInit()`，预建 `$L=$T/lst` 与 `$R=$T/res` 两个空文件；但该任务只用 `$L2` 保存初始空目录列表，以及 `$T/stop`、`$T/e.next`（执行版），从未读写 L/R，两个空文件创建纯浪费。
- 改为最小临时初始化（同 brokenlink 口径）：只 `T=/data/local/tmp/.adgod.$$; mkdir -p ... || T=/tmp/.adgod.$$; L2="$T/lst2";`，不再 `: > "$L"`/`: > "$R"`；保留 deadlineInit 与收尾 rm。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`emptyDirScript` 用最小 T+L2 初始化替换 `tmpInit()`。
- `tools/test_cleanup_perf.py`：新增 `test_round366_emptydir_skips_unused_l_r_temp_files`：静态断言 script/estimate 都无 `L="$T/lst"`/`R="$T/res"`/`: > "$L"`/`: > "$R"` 且含最小 T+L2 初始化；动态执行/预估计数与保护目录行为不变。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 264、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 367 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `thumbclean` 无静态目录时跳过 find；或轮换主题 B/D/F/G。

## 第 367 轮（2026-12-20）— 主题 A：dupscan/bigfiles/oldfile 改用最小临时初始化，去掉未使用 L/R

### 调研

- `dupScan`、`bigFiles`、`oldFile` 都调用 `tmpInit()`，预建 `$L/$R` 两个空文件；实际三者的扫描输出要么直接流式进 awk（bigfiles/oldfile），要么写自己的 `$T/sized`/`$T/cand.*`/`$T/hashed.*`（dupscan），从未读写 L/R。
- 抽取 `tmpDirInit()` 最小初始化（T 目录 + `/tmp` 回退，同 brokenlink/dbVacuum/emptyDir 口径）；三者改用它，仍保留 deadlineInit 与收尾 `rm -rf "$T"`。同时把 dbVacuum/emptyDir/brokenlink 已有的同款字面量收敛到 helper（生成脚本逐字节不变）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `tmpDirInit()`；`tmpInit()` 改为调用它再拼 `L/R/L2` 与 `: > L/R`。
  - `dupScan`、`bigFiles`、`oldFile` 改用 `tmpDirInit()`；`dbVacuum(false)`、`emptyDirScript`、`brokenLinkScan` 复用同一 helper。
- `tools/test_cleanup_perf.py`：新增 `test_round367_reports_skip_unused_l_r_temp_files_via_tmpdir_helper`：静态断言三报告脚本无 L/R 赋值/空文件创建且含最小 T 初始化；动态 bigfiles 2MB 文件输出与 STAT 正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 265、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、ui_details 98、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、module_installer `--check` 通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 368 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `thumbclean` 无静态目录时跳过 find；或轮换主题 B/D/F/G。

## 第 368 轮（2026-12-20）— 主题 A：thumbclean 静态缩略图目录全不存在时跳过静态 find

### 调研

- `thumbClean` 每次都先 `adgod_timeout 10 find` 扫三个静态缩略图目录（`/.thumbnails`、`/DCIM/.thumbnails`、`/Pictures/.thumbnails`），再枚举 `Android/data/*/image_manager_disk_cache` 做缓存 find；多数设备三个静态目录并不存在（或为空），这次 find 纯属空跑外进程。
- 改为先用 shell 内建 `[ -d ]` 探测三个目录，全不存在时直接不启动该 find；任一存在时仍保持原来一次 find 合并扫描，深度/参数语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`thumbClean()` 增加 `adgod_th=0; for adgod_tr in ...; do [ -d "$adgod_tr" ] && adgod_th=1; done;` 与 `if [ "$adgod_th" = 1 ]; then adgod_timeout 10 find ... >> "$L"; fi;` 条件包裹。
- `tools/test_cleanup_perf.py`：新增 `test_round368_thumbclean_skips_static_find_when_roots_absent`（静态断言条件探测；动态无静态目录 find 仅 1 次且缓存清理/STAT 正确，存在静态目录恢复 2 次）；同步旧 thumbclean 缓存批处理测试夹具断言（无静态目录时 find 2→1）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 266、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 369 轮候选：主题 A —— `trashlist` 慢速回退/格式 awk 继续压缩；或 `emptyDir` 批次去重评估；或 `emptydir` 静态根缺失时跳过 find 类同款；或轮换主题 B/D/F/G。

## 第 369 轮（2026-12-20）— 主题 A：emptydir find 改为 -prune 跳过受保护子树

### 调研

- `emptyDirScript` 的初始 find 用 `-depth -mindepth 2 ... ! -path` 事后过滤，仍会完整深入遍历 `Android/data`、`.adgod-trash`、`DCIM/Pictures/Movies/Music` 等大树后再丢弃结果，移动端共享存储上这些子树往往占绝大多数条目。
- 改为 find 表达式在匹配排除路径时直接 `-prune`（不再下降），深度 >=2 约束从 `-mindepth 2` 改为等价 `-path 'SD/*/*'`；去掉 `-depth`（扫描期间不删除，空前状态快照相同；执行版多轮爬升不依赖输出顺序）。输出集合与计数口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`emptyDirScript` 的 find 改为 `\( -path '*/.adgod-trash*' -o -path SD/Android -o -path '*/DCIM*' -o -path '*/Pictures*' -o -path '*/Movies*' -o -path '*/Music*' \) -prune -o -path 'SD/*/*' -type d -empty -print0`。
- `tools/test_cleanup_perf.py`：新增 `test_round369_emptydir_prunes_protected_subtrees_instead_of_postfilter`：静态断言脚本/预估均含 prune 且无 `-depth -mindepth 2` / 旧 `! -path`；动态构造受保护子树深层空目录与顶层空目录不进入候选/不被删，普通嵌套空目录照常清理，find 参数含 `-prune` 无 `-depth`，STAT 与预估一致。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 267、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1 --baseline-ref HEAD` emptydir 输出哈希不变（d1891c247ebe）、find=1；宿主中位耗时 14.1ms→13.0ms。`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 370 轮候选：主题 A —— `trashList` 小索引路径跳过无用的预扫描/编码写入；或 crash 根（logcat/system）全缺失时跳过 find；或 `apptop`/`cachetop` 等主题轮换。

## 第 370 轮（2026-12-20）— 主题 A：整盘扫描 find 用 -prune 跳过回收站子树

### 调研

- dupscan/bigfiles 报告与勾选扫描、oldfile/brokenlink 勾选扫描在整盘 find 后用 `! -path '*/.adgod-trash*'` 事后过滤，仍会深入遍历回收站目录；回收站可能存放大量待恢复文件（含大文件/重复文件），白白消耗遍历与 stat/哈希前的路径展开。
- 新增 `trashPrune()` 片段 `\( -path '*/.adgod-trash' -type d -prune \) -o `，让 find 在回收站目录处直接停止下降（仅匹配目录且仅精确 `.adgod-trash`，保留同名普通文件旧口径）；输出集合与计数不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 新增 `trashPrune()`。
  - `dupScan`、`bigFiles` 的 findArgs 改用 prune；`selectionFind`、`selectionFindBare`、`selectionFindAny` 改为 `trashPrune` + `\( predicate \)`，去掉旧 `! -path` 双条件。
- `tools/test_cleanup_perf.py`：新增 `test_round370_whole_tree_scans_prune_trash_subtree`：静态断言 5 个报告/勾选脚本均含 prune 且无旧 `! -path '*/.adgod-trash'`；动态在回收站放大文件/重复文件/失效链接，dupscan 报告 STAT=0|0、bigfiles 只统计外部大文件、brokenlink 勾选不产出回收站链接，find 调用均带 `-prune`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 268、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1 --baseline-ref HEAD` 所有任务输出哈希一致；dupscan:script 宿主中位耗时 97.3ms→40.8ms。`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 371 轮候选：主题 A —— `trashList` 小索引路径跳过无用的预扫描/编码写入；或 crash 根（logcat/system）全缺失时跳过 find；或 `brokenlink`/`emptydir` 等再压缩外进程。

## 第 371 轮（2026-12-20）— 主题 A：brokenlink 报告 find 用 -prune 跳过回收站子树

### 调研

- 第 370 轮把 dupscan/bigfiles/勾选扫描的整盘 find 改为 prune 回收站，但 `brokenLinkScan`（失效链接报告）仍是 `find SD -type l -exec ...` 全盘遍历，回收站里已移入的失效链接也被 find 展开后进入 sh 批处理再丢弃（虽然 `-e` 判断为假而计入统计？实际旧实现未排除回收站，报告会把回收站里的失效链接也计数/显示）。
- 补上 `trashPrune()`：`\( -path '*/.adgod-trash' -type d -prune \) -o -type l -exec ...`，find 在回收站目录处停止下降，后续 `-exec` 只处理非回收站路径。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`brokenLinkScan` 的 find 参数插入 `trashPrune()`。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round371_brokenlink_report_prunes_trash_subtree`：静态断言 prune 表达式；动态在回收站放失效链接 + 外部失效链接，报告 STAT 只计外部 1 个且 find 参数含 `-prune`。
  - 同步 round346 假 find 测试夹具按 `-c` 参数位置动态解析 worker/state（适配新参数序列，验证口径不变）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 269、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 372 轮候选：主题 A —— logcat/system 的 crash 根全缺失时跳过 find；或 `apkClean` 缺 Download 目录跳过 find；或 `trashList` 小索引路径继续评估；或轮换主题 B/D/F/G。

## 第 372 轮（2026-12-20）— 主题 A：logcat/system 将 /data/local/tmp 日志 find 合并进主 find

### 调研

- `logcatScript` 与 `systemCacheScript` 先跑一次崩溃/缓存根 find，再用 `TMP_LOG_FIND` 在 `/data/local/tmp` 存在时另起一次 `find -maxdepth 2` 找 `*.log`/`*.tmp`/`logcat*`；标准设备 `/data/local/tmp` 恒存在，因此两任务每次都是 2 次 find + 2 次 timeout 包装。
- 两个 find 根不重叠、谓词不同，可用 find 表达式按路径分组合并：`/data/local/tmp/*` 分支用 `! -path '/data/local/tmp/*/*/*'` 等价限制 `-maxdepth 2`，其余根分支沿用 `LOG_ROOT_FILTER`（/data/log 仅收 mtime+0），一次 find 产出同一 NUL 清单，顺序语义不影响后续 rm_list/sumv。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 移除 `TMP_LOG_FIND` 命令常量，新增 `LOG_FIND_TMP_PREDICATE` 与 `LOG_FIND_TAIL`（合并谓词表达式）。
  - `logcatScript`、`systemCacheScript` 主 find 根追加 `/data/local/tmp` 并使用 `LOG_FIND_TAIL`，删除第二次 TMP find。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_round372_logcat_system_merge_tmp_log_find_into_main_find`：静态断言合并表达式与无独立 TMP find；动态覆盖 depth1/depth2 命中、深度 3/非后缀/.adgod 不命中、崩溃根仍命中，两任务 find 各 1 次且 STAT=4|7。
  - 同步既有 find 计数断言（system/logcat merged、round320? 实为 round330、round323 timeout 包装 4→3）。
- `tools/test_code_quality.py`：token 守卫从 `TMP_LOG_FIND` >=3 改为 `LOG_FIND_TMP_PREDICATE` >=2（仍锁定合并谓词 token，未弱化 su 参数检查等其它断言）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 270、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 373 轮候选：主题 A —— `wx`/`qq` 无存在候选缓存目录时跳过 find（只把存在路径传给 find）；或 `empty` 公共空目录 find 全缺失时跳过；或轮换主题 B/D/F/G。

## 第 373 轮（2026-12-20）— 主题 A：wx/qq 只把存在的缓存目录交给 find，全缺失时跳过 find

### 调研

- `imScript`（wx/qq）把所有候选缓存目录（外部 Android/data + /data/user/0、/data/user_de/0 的 cache/code_cache）拼进 `adgod_dirs` 后无条件 `find $adgod_dirs`；应用未安装或缓存目录不存在时仍启动 find/timeout 并传入多段缺失路径。
- 改为先用 shell 内建 `[ -d ]` 过滤 `adgod_dirs` 仅保留真实存在的目录；一个都不存在时用 `[ -n "$adgod_dirs" ]` 跳过 find。存在目录、文件谓词、超时与删除/统计口径不变；MicroMsg 子树 find 仍保留原有 `[ -d ]` 守卫。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`imScript` 在 `appendPackageCacheDirs` 后插入存在目录过滤，并把 find 改为 `[ -n "$adgod_dirs" ] && adgod_timeout 20 find $adgod_dirs ...`。
- `tools/test_cleanup_perf.py`：新增 `test_round373_im_wx_qq_filters_missing_cache_dirs_and_skips_empty_find`：静态断言过滤片段；动态 wx/qq 无目录时 find 调用 0 次且 STAT=0|0，仅建 wx cache 后 find 1 次、参数只含存在路径且 STAT=1|3。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 271、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 374 轮候选：主题 A —— `app` 应用缓存 find 同样过滤只保留存在的 cache/code_cache 目录；或 `empty` 空目录阶段静态根全缺失时跳过 find；或轮换主题 B/D/F/G。

## 第 374 轮（2026-12-20）— 主题 A：app 缓存清理过滤不存在的候选目录，空 base 跳过 find

### 调研

- `appCacheScript` 对每个 base 用 pm 包名拼出所有包的 `cache`/`code_cache` 路径后无条件 `find $adgod_dirs`；同 base 下大量应用只有其中一个缓存目录存在，甚至全部不存在，缺失路径仍进入 find 参数由 find 逐个报错丢弃。
- 改为每个 base 在 find 前用 shell 内建 `[ -d ]` 过滤 `adgod_dirs` 只保留真实存在目录；一个都不存在时 `[ -n "$adgod_dirs" ] && find ...` 直接跳过 find，删除与 STAT 口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`appCacheScript` 在构建 `adgod_dirs` 后插入存在目录过滤，并把 find 改为 `[ -n "$adgod_dirs" ] && adgod_timeout 45 find $adgod_dirs ...`。
- `tools/test_cleanup_perf.py`：新增 `test_round374_app_cache_filters_missing_dirs_and_skips_empty_find`：静态断言过滤片段；动态 pm 列两包但无缓存目录时 find 0 次且 STAT=0|0，只在 user0/com.a.app/cache 放文件后 find 1 次、参数只含该存在路径（不含缺失包/ code_cache / user_de）且 STAT=1|5。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 272、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 375 轮候选：主题 A —— `scan`/`empty` 公共目录 find 全缺失时跳过；或 `trashList` 小索引路径继续评估（避免给大索引加外进程）；或轮换主题 B/D/F/G（玻璃/UI/体积/电池）。

## 第 375 轮（2026-12-20）— 主题 A：dex2 与 guilei/mover 执行版去掉未使用的 L/R 临时空文件

### 调研

- `dex2Script` 执行版只需要 `$T` 与 `$T/pkgs` 文件；`sortScript`（guilei/mover）执行版只用 `$T/stop` 与 `$L2`（find 列表/mv_list 输入）；两者却仍调用 `tmpInit()` 预建未读写的 `$L`/`$R` 两个空文件。
- 按第 366/367 轮同口径改用 `tmpDirInit()` 最小临时初始化：dex2 不再预建任何清单文件；guilei/mover 仅保留 `L2="$T/lst2"` 变量定义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`dex2Script`、`sortScript` 执行分支由 `tmpInit()` 改为 `tmpDirInit()`（sortScript 补 `L2="$T/lst2"; `）。
- `tools/test_cleanup_perf.py`：新增 `test_round375_dex2_and_guilei_mover_skip_unused_l_r_temp_files`：静态断言 dex2/guilei/mover 脚本均无 L/R 赋值或空文件创建且含最小 T 初始化，dex2 无 L2、guilei 保留 L2 变量；动态归档 2 文件 STAT=2|0 且目标正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 273、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 376 轮候选：主题 A —— `scan`/`empty` 公共目录空目录阶段 find 前置存在性判断；或 brokenlink 勾选扫描去临时清单直通 xargs；或轮换主题 B/D/F/G。

## 第 376 轮（2026-12-20）— 主题 A：回收站空索引时列表/恢复/清空直接短路

### 调研

- `trashListScript` 在索引为空时仍创建 `.work.$$.tl.d/.tl.m`、`.tl.b64` 并跑预扫描 awk / 回退循环；`adgod_consume_index`（恢复/清空/勾选消费）即使索引为空也建 `mktemp` next 文件、delete 模式建 `.purge.*` 三个临时文件并跑预扫描 awk，最后才提交替换空索引。
- 索引缺失或 0 字节时本来没有任何条目可列出/恢复/删除：`adgod_lock_index` 已完成旧索引迁移或建立空索引，因此在 lock 之后立即判断 `[ ! -s "$ADGOD_INDEX_FILE" ]`，解锁并输出与原收尾一致的空结果（列表只输出 STAT=0|0；消费输出「处理 0 项」+ STAT=0|0）即可。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListScript`：lock 后空索引直接 `adgod_unlock_index; echo 'STAT=0|0'; exit 0`，不再建 .work/.tl.* 或跑 awk/du/xargs。
  - `trashConsumeCore`：lock 后空索引直接解锁输出 `处理 0 项` / `STAT=0|0` 并 return 0，不再建 next/purge 临时文件或预扫描。
- `tools/test_cleanup_perf.py`：新增 `test_round376_empty_trash_index_short_circuits_list_restore_empty`：空索引文件下三个入口均 STAT=0|0 且无 awk/xargs/du/mktemp 调用、无 .work 残留；索引缺失时 lock_index 建空索引后同样短路且不跑 awk/xargs/du。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 274、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 377 轮候选：主题 A —— `trashList` 小索引路径（避免给大索引增加外进程）；或 `empty` 空目录阶段 find 前置存在性判断；或轮换主题 B/D/F/G。

## 第 377 轮（2026-12-20）— 主题 A：emptydir find 额外 prune .stfolder / .trash-storage

### 调研

- `emptyDirWorkerSh` 的 `adgod_ep` 与预估版 `rmdir_list` 的 `RMDIR_SKIP_CASE` 都保护 Syncthing 标记 `.stfolder` 与 `.trash-storage` 目录，但 `emptyDirScript` 初始 find 只 prune 了回收站/Android/相册类目录，仍会深入遍历这两个受保护子树后再被 worker 丢弃。
- 在第 369 轮的 prune 表达式追加 `-path '*/.stfolder'` 与 `-path '*/.trash-storage'`；find 在匹配目录处停止下降，候选集合等价（两者本就不允许删除），计数/预估口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`emptyDirScript` 的 find prune 条件增加 `.stfolder` 与 `.trash-storage`。
- `tools/test_cleanup_perf.py`：新增 `test_round377_emptydir_prunes_syncthing_stfolder_and_trash_storage`：静态断言执行/预估脚本均含两个新 prune；动态在 `.stfolder`/`.trash-storage` 内建深层空目录并保留，普通嵌套空目录照常清理（STAT=2|0），find 参数含两个模式且仅 1 次调用，再跑预估 STAT=0|0。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 275、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 378 轮候选：主题 A —— `empty` 空目录阶段 find 存在性/范围压缩；或 `trashList` 小索引路径（避免给大索引加外进程）；或轮换主题 B/D/F/G。

## 第 378 轮（2026-12-20）— 主题 A：dupscan 报告版流式分组，去掉 $T/sized 临时文件

### 调研

- dupscan 报告版之前用 `collectSizes` 把全盘 `find -printf`/stat 输出写入 `$T/sized`，再由候选分组 awk 两遍读取该文件（第一遍统计同大小、第二遍写出 4 个分片）；`$T/sized` 写入与两遍读取都是额外磁盘 IO，且 `collectSizes` 仅此一处使用。
- 改为把 find/stat 大小流直接管道入分组 awk：awk 单遍把原始行缓存到内存数组并统计大小次数，END 时按原顺序为 count>1 的行写出 `$T/cand.0..3` 分片（分片归属/输出顺序不变）；find 超时 124 仍经 `$T/fexp` 标记提示。删除不再使用的 `collectSizes` 两个方法。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 删除仅被报告版 dupscan 使用的 `collectSizes` 两重载。
  - 新增 `dupCandidateStreamAwk()`（BEGIN 清空四分片；主规则缓存行并统计；END 按原顺序写分片）；`dupScan` 改用 `adgod_cand_awk` 管道（-printf 快路径与 stat 回退路径均直通），保留 `$T/fexp` 超时提示与 `hashShards`。
- `tools/test_cleanup_perf.py`：新增 `test_round378_dupscan_report_streams_sizes_without_sized_temp`：静态断言报告版无 `$T/sized`/`$T/psz`、含流式 awk 与管道/超时标记；动态校验快路径与 `ADGOD_PF=0` stat 回退均输出 STAT=2|2400000 且内容一致。同步 round320/round358 断言区分报告版流式与勾选版文件分组两种等价实现。
- `tools/test_core_logic.py`：同步 round295/round299 单源断言（报告版流式 awk 与勾选版 `dupCandidateAwk` 各一份，dupCandidateGroupSh 调用数 3→2，报告版无 `$T/sized`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 276、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`--baseline-ref HEAD` dupscan:script 输出哈希一致（fa9d741e1849）、候选分组仍 4 分片。`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 379 轮候选：主题 A —— 勾选版 dupscan 也流式分组（避免 $T/sized 写入）；或 `trashList` 小索引/格式 awk 压缩；或轮换主题 B/D/F/G。

## 第 379 轮（2026-12-20）— 主题 A：dupscan 勾选扫描也流式分组，统一双入口分组实现

### 调研

- 第 378 轮报告版已流式分组，但 dupscan 勾选扫描仍把 selectionWorker 输出重定向到 `$T/sized` 再交由文件版 `dupCandidateGroupSh`/`dupCandidateAwk` 分组；两个入口保留两套分组实现且勾选版多一份临时文件 IO。
- 改为勾选版同样把 selectionWorker 输出直接管道入 `dupCandidateStreamAwk`：worker 失败在管道子壳写 `$T/cf` 标记（默认 selectionWorker 行为保持不变），管道 awk 结束后检查标记并 `exit 1`，不把不完整扫描当成功；随后删除不再使用的 `dupCandidateAwk`/`dupCandidateGroupSh`，报告/勾选共用同一流式分组函数，并压缩流式 awk 文本避免脚本体积回归。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 删除 `dupCandidateAwk()`、`dupCandidateGroupSh()`。
  - `selectionWorker` 增加带 failCmd 的重载（默认分支仍生成 `|| exit 1; ` 不变）；dupscan 勾选 body 改为 `{ selectionWorker(...) } | awk -v d="$T" '<stream awk>' || exit 1; [ ! -e "$T/cf" ]||exit 1;`。
  - `dupCandidateStreamAwk()` 文本压缩（去多余空白），数量/分片/输出顺序语义不变。
- `tools/test_cleanup_perf.py`：新增 `test_round379_dupscan_selection_streams_grouping_and_fails_on_worker_error`：静态断言勾选脚本无 `$T/sized`、含流式 awk 与 `$T/cf` 失败标记校验；动态验证 3 个同大小文件产出 2 个候选；注入失败 xargs 时脚本非零退出且不输出 `ADGOD_SCAN_DONE`。同步 round320/358 断言。
- `tools/test_core_logic.py`：同步 round295/299 单源断言（分组函数仅剩一份流式 awk、双入口共用；报告/勾选均无 `$T/sized`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 277、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 380 轮候选：主题 A —— `trashList` 小索引/格式 awk 压缩；或 `empty` 空目录阶段 find 范围/存在性；或轮换主题 B/D/F/G。

## 第 380 轮（2026-12-20）— 主题 A：scanlist 去掉未使用的 $R 空文件，trashlist 去掉多余初始 .tl.m

### 调研

- `selectionTmpInit`（所有 scanlist 入口共用）预建 `L="$T/lst"` 与 `R="$T/res"` 两个空文件，但 scanlist 的任务体/worker 只使用 `$L`，`$R` 从未读写，纯属每次扫描多一次建空文件。
- `trashListScript` 起始无条件 `: > "$adgod_tl.m"`，但快路径状态过滤 awk 用 `> .tl.m` 重建、回退分支也会再次截断 `.tl.m`，起始这次创建是多余的（`.tl.d` 仍需为快路径 worker 追加前截断）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `selectionTmpInit` 去掉 `R="$T/res"` 定义与 `: > "$R"`，只保留 `$L` 创建。
  - `trashListScript` 去掉 lock 后初始的 `: > "$adgod_tl.m"` 截断，保留 `.tl.d` 截断与回退分支的 `.tl.m` 重建。
- `tools/test_cleanup_perf.py`：新增 `test_round380_scanlist_skips_unused_r_and_trashlist_skips_initial_tl_m`：静态断言 7 个 scanlist 任务均无 `R="$T/res"`/`: > "$R"` 且有 `$L` 初始化；trashlist `.tl.m` 截断仅剩回退 1 处、`.tl.d` 保留 2 处且起始序列无多余 `.tl.m`；动态小索引回退列表输出/清理正常。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 278、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 381 轮候选：主题 A —— `trashList` 小索引免预扫描评估；或 `empty` 空目录阶段 find 存在性/范围；或轮换主题 B/D/F/G。

## 第 381 轮（2026-12-20）— 主题 A：回收站列表快路径计数直传变量，去掉 .tl.n 临时文件

### 调研

- 第 335 轮把 `.tl.m` 行数计数并入状态过滤 awk，但计数仍写入 `.work.$$.tl.n` 临时文件，随后 shell 再 `read` 回 `adgod_tl_n`；快路径每次列表都多一次临时文件创建/写入/回读，回退路径同样写 `.tl.n` 后立即回读（明明循环内已有 shell 变量）。
- 状态过滤 awk 本来就需要输出 `.tl.m`；改为 awk 直接用 `-v mf=".tl.m"` 写文件，把最终计数 `print c+0` 打到 stdout，由 `adgod_fast_c=$(awk ...)` 命令替换直接捕获到 `adgod_tn`；回退循环直接令 `adgod_tn=$adgod_tl_n`，彻底删除 `.tl.n` 及其清理清单条目。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashListScript` 起始增加 `adgod_tn=0`；快路径状态过滤 awk 改为 `if adgod_fast_c=$(awk ... -v mf="$adgod_tl.m" '... print ($2 "\t" $3) > mf; c++ ... END{...; print c+0}' "$adgod_tl.st" "$ADGOD_INDEX_FILE"); then case ... in ''|*[!0-9]*) adgod_fast_ok=0;; *) adgod_tn=$adgod_fast_c;; esac; else adgod_fast_ok=0; fi;`。
  - 回退分支去掉 `printf ... > "$adgod_tl.n"`，循环后直接 `adgod_tn=$adgod_tl_n`；后续不再回读/重数 `.tl.n`。
  - `cleanupWorkFn` 的 list 清单移除 `.work.$$.tl.n`。
- `tools/test_cleanup_perf.py`：新增 `test_round381_trashlist_fast_count_avoids_tl_n_temp_file`（静态断言无 `.tl.n`、含命令替换计数/回退赋值；动态 70 项快路径输出与清理正常）；同步更新 round245/250/335/337 中旧 `awk ... > "$adgod_tl.m"` 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 279、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`--repeat 3 --baseline-ref HEAD` 对比 trashlist median 40.5→27.8ms、best 29.3→27.2ms，输出哈希一致；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 382 轮候选：主题 A —— `empty` 空目录阶段 find 存在性/范围压缩；或还原/清空快速路径小项阈值与非临时文件 IO；或轮换主题 B/D/F/G。

## 第 382 轮（2026-12-20）— 主题 A：勾选扫描 find 直接管道入 worker，去掉 $L 中转与预建

### 调研

- 单次 find 的勾选扫描（apkclean / oldfile / dupscan / brokenlink）此前都先把 NUL/`S大小<TAB>路径` 候选完整写入 `$L` 临时文件，再启动 `xargs ... < "$L"` worker 二次读取；find 与 worker 串行且多一次全量磁盘写入/读取，大目录下首项处理要等 find 结束。
- 改为 find 组直接管道入 worker（dupscan 为 find→worker→分组 awk 三级管道），find 失败写 `$T/ff` 标记、worker 失败沿用 `$T/cf` 标记，管道结束后统一校验并 `exit 1`，不把不完整结果当成功；只有仍需多批 find 的 logfiles 保留 `$L`，`selectionTmpInit(boolean needL)` 对其它任务不再预建空 `$L`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `selectionFind`/`selectionFindBare`/`selectionFindAny` 去掉 `$L` 重定向与 append 参数，find 失败写 `$T/ff` 标记并退出上游子壳。
  - `selectionWorker` 增加 `piped` 内部重载与 `selectionWorkerPiped(...)` 包装；管道版去掉 `< "$L"`，直接读取上游 stdout；dupscan 用 `{ find } | { worker } | awk ... || exit 1; [ ! -e "$T/ff" ]&&[ ! -e "$T/cf" ]||exit 1;`。
  - apkclean/oldfile/brokenlink 改为 `{ find } | worker; [ ! -e "$T/ff" ]||exit 1;`。
  - `selectionTmpInit(boolean needL)` 仅 logfiles 创建 `L="$T/lst"`；其余 scanlist 任务不再预建空 `$L`。
- `tools/test_cleanup_perf.py`：新增 `test_382_stream_selection_find_directly_into_worker`（静态断言 4 个单 find 任务无 `$L`/有管道与 `$T/ff` 校验；动态 apkclean 流式正常输出；注入 find 扫描失败时非零退出且无 `ADGOD_SCAN_DONE`）；同步 round379/380 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 280、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`--repeat 3 --baseline-ref HEAD` 对比 dupscan:scanlist median 111.0→101.1ms、best 101.5→90.6ms，brokenlink:scanlist best 18.0→16.8ms，输出哈希逐轮一致；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 383 轮候选：主题 A —— `selectionAndroidDataCacheScan`/cachetop/corpse 的 dirs/$L 中转进一步流式化；或 `empty` 空目录 find/worker 临时文件；或轮换主题 B/D/F/G。

## 第 383 轮（2026-12-20）— 主题 A：logfiles 批次 find 流式入 worker，scanlist 全面去掉 $L

### 调研

- 第 382 轮把 4 个单 find 勾选任务改为流式后，只剩 logfiles 的 `selectionAndroidDataCacheScan` 仍把每批 Android/data 缓存 find 追加到 `$L`，等所有批次跑完才启动 worker；`selectionTmpInit(boolean needL)` 仍为它保留 `$L` 预建。
- 改为批次循环整体作为上游组直接管道入 worker（`{ 批次 find... } | worker`），find 输出实时被 worker 消费，批次间与 worker 重叠执行；find 失败/超时写 `$T/ff` 标记，管道后统一校验退出；`selectionTmpInit` 不再创建 `$L`，scanlist 所有 7 个任务均无 `$L` 临时清单。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `selectionAndroidDataCacheScan` 的 `pfTail`/`bareTail` 去掉 `>> "$L"`，find 失败改为 `|| { : > "$T/ff"; exit 1; };`。
  - logfiles 勾选 body 改为 `{ selectionAndroidDataCacheScan(...) } | selectionWorkerPiped(regular) + "[ ! -e \"$T/ff\" ]||exit 1; "`。
  - `selectionTmpInit` 恢复无参版本，删除 `needL` 分支与 `$L` 创建；调用点改回 `selectionTmpInit()`。
- `tools/test_cleanup_perf.py`：新增 `test_383_logfiles_selection_streams_cache_batches_into_worker`（静态断言无 `$L`/有管道与 `$T/ff`；动态 Download 旧日志流式命中；注入 find 失败时非零退出且无 `ADGOD_SCAN_DONE`）；round380 断言扩展为所有 scanlist 任务均无 `$L`/`sh < "$L"`。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 281、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过（输出哈希与上轮一致）；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 384 轮候选：主题 A —— cachetop/corpse 的 `$T/dirs` 清单流式化（边枚举边喂 xargs）；或 `empty` 空目录 worker 临时文件；或轮换主题 B/D/F/G。

## 第 384 轮（2026-12-20）— 主题 A：cachetop 勾选扫描 find→xargs→awk 三级流式，去掉 $T/dirs

### 调研

- cachetop 勾选扫描此前先用 `find ... -print0 > "$T/dirs"` 把全部 cache/code_cache 目录写盘，再 `if [ -s "$T/dirs" ]` 后 `xargs ... < "$T/dirs" | awk` 二次读取；目录枚举与 du/base64 worker 串行且多一份临时清单 IO。
- 改为 `{ find 目录枚举; } | { xargs worker || : > "$T/tfail"; } | top30 awk || exit 1;`，find 发现目录即流式交给 worker，再接 TOP30 插入排序 awk；worker 失败仍经 `$T/tfail` 标记在管道后退出，不完整结果不输出完成标记。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`scanListScript` 的 cachetop 分支去掉 `$T/dirs` 重定向与 `if [ -s ]` 包装，改为三级流式管道；保留 `$T/tfail` 失败标记并在管道后校验。
- `tools/test_cleanup_perf.py`：新增 `test_384_cachetop_selection_streams_find_dirs_into_worker`（静态无 `$T/dirs`/含三级管道与 <10000 字节；动态 1.5MB cache 目录正确输出）；同步 round345 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 282、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 385 轮候选：主题 A —— corpse 的 `$T/dirs` 枚举流式入 xargs；或 `empty` 空目录 worker 临时文件；或轮换主题 B/D/F/G。

## 第 385 轮（2026-12-20）— 主题 A：corpse 枚举目录流式入 xargs，去掉最后一个 $T/dirs 清单

### 调研

- corpse 勾选扫描先 `: > "$T/dirs"` + FD 6 把残留目录逐行写入临时清单，再 `if [ -s "$T/dirs" ]` 后 `xargs ... < "$T/dirs"`；枚举与 du/base64 worker 串行，且多一次临时文件写入/读取。
- 改为把 `pm` 查询、包名索引、残留目录枚举整体放入上游组 `{ ...; } | xargs -n 256 sh -c ...`，枚举输出直接作为 xargs 输入流；pm 失败/无包/枚举写失败写 `$T/ff` 标记并退出上游子壳，管道结束后统一校验 `[ ! -e "$T/ff" ]||exit 1;`；worker 失败仍由 xargs 退出码 `|| exit 1` 捕获。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`scanListScript` 的 corpse 分支去掉 `$T/dirs`/FD 6 写入与 `< "$T/dirs"` 读取，改为上游组管道；保留包名校验与 `$T/ff` 失败标记。
- `tools/test_cleanup_perf.py`：新增 `test_385_corpse_selection_streams_enumerated_dirs_into_xargs`（静态无 `$T/dirs`/含管道与 `$T/ff`；动态正常候选输出；注入 pm 失败时非零退出且无 `ADGOD_SCAN_DONE`）；同步 round229 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 283、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 386 轮候选：主题 A —— `empty` 空目录 worker 临时文件或 `trashList` 小索引；或轮换主题 B/D/F/G。

## 第 386 轮（2026-12-20）— 主题 A：emptydir worker 去 .eb 临时清单，过滤后直接管道 xargs -r rmdir

### 调研

- 空文件夹执行 worker 每批（最多 256 项）先创建 `.eb.$$`、FD 6 写入通过保护判定且仍存在的 NUL 候选，再 `xargs rmdir < .eb` 回读删除并 `rm -f`；大目录树会产生大量临时文件写入/回读/删除。
- 改为第一趟过滤循环直接作为上游组输出 NUL 到 `xargs -r -0 -n 256 rmdir --`（`-r` 保证空输入不启动 rmdir，GNU/toybox 均支持）；不再创建 `.eb.$$`、不再需要写失败保护分支；第二趟仍按已不存在统计本轮删除数并写父目录到 `$ADGOD_EB_NEXT`，嵌套上爬/保护边界不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`emptyDirWorkerSh` 去掉 `adgod_eb` 创建/FD 6 写入/`if [ -s ]`/`rm`，改为过滤循环组管道到 `xargs -r -0 -n 256 rmdir -- 2>/dev/null;`。
- `tools/test_cleanup_perf.py`：新增 `test_386_emptydir_worker_streams_filtered_candidates_without_eb_temp`（静态无 `$adgod_eb`/`.eb.$$`、含管道与 `xargs -r`；动态嵌套空目录逐级删除且 DCIM 受保护、临时目录无残留）；同步 round309 emptydir 断言（trash1 独立 climb worker 暂保持旧口径）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 284、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 387 轮候选：主题 A —— 把同一 `.eb` 流式化用于 trash1 的 `trashDirClimbWorker`（复用 xargs -r rmdir）；或轮换主题 B/D/F/G。

## 第 387 轮（2026-12-20）— 主题 A：trash1 目录上爬 worker 去 .eb 临时清单，直接管道 xargs -r rmdir

### 调研

- 第 386 轮只改了 `emptyDirWorkerSh`；规则垃圾（trash1）的 `trashDirClimbWorker` 仍保留同构的 `.eb.$$` 建文件、FD 6 写入、`xargs < .eb` 回读与删除流程，大目录批次同样产生可观的临时文件 IO。
- 改为第一趟 `adgod_tok`/存在性过滤后直接输出 NUL 到 `xargs -r -0 -n 256 rmdir --`；去掉 `.eb.$$` 创建/写入/回读与 rm；第二趟计删除数并写父目录到 `$ADGOD_EB_NEXT` 的逻辑不变，保护边界、嵌套根与白名单语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`trashDirClimbWorker` 去掉 `adgod_eb` 临时清单，改为过滤循环组管道到 `xargs -r -0 -n 256 rmdir -- 2>/dev/null;`。
- `tools/test_cleanup_perf.py`：新增 `test_387_trash1_climb_worker_streams_candidates_without_eb_temp`（静态无 `$adgod_eb`/`.eb.$$`、含管道与 `xargs -r`；动态 `.thumbnails` 下嵌套空目录逐级删除且计数正确、临时目录无残留）；同步 round311 与 round288 batch/estimate 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 285、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 388 轮候选：主题 A —— trashList 小索引免预扫描评估或 `adgod_rmdir_list`/`adgod_rm_list` 临时文件进一步压缩；或轮换主题 B/D/F/G。


## 第 388 轮（2026-12-20）— 主题 A：回收站列表小索引纯 shell 预判，跳过预扫描 awk 与 .tl.b64

### 调研

- `trashListScript` 对任意非空索引都先创建 `.tl.b64`、跑一遍预扫描 awk 写全量 Base64 字段，再检查 `fast_n -ge 64`；<64 条的小索引永远不会走批量快路径，这次 awk 全量扫描、`.tl.b64` 写入与起始 `.tl.d` 截断都是纯开销（输出列表时随后只走逐条回退循环）。
- 改为先纯 shell 用 FD 3 读至多 64 行（到 64 行即停，无外进程）判断大小索引：<64 条直接标记 `adgod_tl_small=1`，不创建 `.tl.b64`、不跑预扫描 awk，直接进入逐条回退；`>=64` 条路径与原有批量流水线完全一致。`.tl.d` 的起始截断移入快路径分支内与 `.tl.st/.tl.brc` 同一行按需执行，回退分支仍保留自身兜底截断。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`trashListScript` 增加 64 行纯 shell 预判（`adgod_tl_small`），快路径资格增加 `[ "$adgod_tl_small" != 1 ]`，去掉起始无条件 `.tl.d` 截断并把而改到快路径分支内 `: > "$adgod_tl.d" && : > "$adgod_tl.st" && exec 9>> ...`。
- `tools/test_cleanup_perf.py`：新增 `test_round388_trashlist_small_index_skips_prescan_and_tl_b64`（静态断言 64 行预判/资格分支/快路径截断顺序；动态 63 条仅 1 次格式 awk 且无 `.tl.b64` 调用，64 条走快路径 3 次 awk 且有 `.tl.b64`/`base64 -d`）；同步 round380 中 `.tl.d` 截断位置断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 286、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 389 轮候选：主题 A —— `adgod_rmdir_list` 执行 worker 的 rd/rdm 临时清单流式化，或 `adgod_rm_list` 删除批次临时文件压缩；或轮换主题 B/D/F/G。


## 第 389 轮（2026-12-20）— 主题 A：回收站恢复/清空小索引跳过预扫描 awk 与 .fb64/.marks

### 调研

- `trashConsumeCore`（恢复/清空/勾选删除）对任意非空索引都先创建 `.fb64`（勾选还创建 `.marks`）、跑一遍全量 `consumeDecodeAwkScript` 预扫描并写出 Base64 解码流，之后才按 `fast_n -ge 32` 决定是否走批量快路径；<32 条的小索引永远走逐条回退循环，这次全量 awk 解码与临时文件写入纯属开销（清空模式还会额外创建三个 purge 临时文件但回退分支本来就需要它们）。
- 改为在空索引短路后先用一次 `wc -l` 判定小索引：`<32` 条标记 `adgod_cs=1`，跳过预扫描 awk、`.fb64` 与勾选 `.marks` 创建，直接进入原有逐条回退；`>=32` 条保持原批量快路径（恢复分片/删除 purge 流程不变）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`trashConsumeCore` 增加 `adgod_cs` 小索引判定（`wc -l` 一次），`adgod_jok` 预扫描资格在小索引时短路，保留后续 all/selected 分支与回退循环语义。
- `tools/test_cleanup_perf.py`：新增 `test_round389_trash_consume_small_index_skips_prescan_and_fb64`（静态断言小索引判定与预扫描短路；动态 3 条小索引恢复无 awk/无 .fb64，3 条清空仅剩 purge 汇总 awk 且无预扫描/第二遍/ fb64；32 条边界走快路径 2 次 awk + base64 -d）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 287、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 390 轮候选：主题 A —— `adgod_rmdir_list` 执行 worker 的 rd/rdm 临时清单流式化，或 `adgod_rm_list` 删除批次 pf 临时文件流式化；或轮换主题 B/D/F/G。


## 第 390 轮（2026-12-20）— 主题 A：rmdir_list 执行 worker 去 rd.$$ 路径清单，候选流式管道入 xargs -r rmdir

### 调研

- `adgod_rmdir_list` 执行 worker 每批（最多 256 项）先创建 `rd.$$`（NUL 候选路径）与 `rdm.$$`（候选序号）两个临时文件，过滤循环写完后再 `xargs rmdir < rd.$$` 二次读取，并删除两个文件；路径清单的创建/写入/回读/删除是额外磁盘 IO。
- 改为保留 `rdm.$$` 用于第二趟按序号去重计数（重复路径只计一次、被替换为文件不计），过滤后的候选路径直接由上游组输出 NUL 管道入 `xargs -r -0 -n 256 rmdir --`；索引写入失败的极少数分支仍直接 rmdir 并把计数行追加到结果文件，所有临时文件失败兜底与 `rdm.$$` 不存在时的逐项回退保持原语义。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`adgod_rmdir_list` 执行分支去掉 `adgod_rd`/`rd.$$` 创建、FD 6 写入与回读，改为 `{ 过滤循环输出 NUL } | xargs -r -0 -n 256 rmdir --`；保留 `rdm.$$` 索引清单、第二趟去重计数与失败回退。
- `tools/test_cleanup_perf.py`：新增 `test_390_rmdir_list_worker_streams_candidates_without_rd_temp`（静态无 `rd.$$`/含流式管道与 `rdm.$$` 保留；动态 40 目录仍单次批量 rmdir、保护目录留存、无临时残留）；同步 round221 与 empty xargs 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 288、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 391 轮候选：主题 A —— `adgod_rm_list` 删除批次 pf 临时清单流式化，或 trashList 回退路径去掉 `.tl.d` 中间清单；或轮换主题 B/D/F/G。

## 第 391 轮（2026-12-20）— 主题 A：rm_list 删除 worker 去 rm 临时路径清单，候选流式管道入 xargs -r rm

### 调研

- `adgod_rm_list` 删除 worker 每批（最多 256 项）先创建 `rm.$$`（NUL 候选路径）与 `meta.$$`（序号+大小）两个临时文件，过滤循环写完后再 `xargs rm < rm.$$` 二次读取并删除两个文件；路径清单的创建/写入/回读/删除是额外磁盘 IO。
- 改为保留 `meta.$$` 用于批量计数与 xargs 失败时的逐项回退，过滤后的候选直接由上游组输出 NUL 管道入 `xargs -r -0 -n 256 rm -f --`，以管道退出码判定是否需要 meta 回退；元数据写入失败的极少数分支直接 rm 并把计数行追加结果文件，批量 stat 失配仍走原逐文件 stat 回退。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`rmListDeleteBody` 去掉 `adgod_pf`/`rm.$$` 创建、FD 6 写入与回读，改为 `{ 过滤循环输出 NUL } | xargs -r -0 -n 256 rm -f --`，保留 `meta.$$` 批量计数、xargs 失败逐项回退与批量 stat 失配回退。
- `tools/test_cleanup_perf.py`：新增 `test_391_rm_list_delete_streams_candidates_without_rm_temp`（静态无 `rm.$$`/含流式管道与 `rm -f "$adgod_sf" "$adgod_mf"`；动态 70 文件计数正确全删，内层 xargs 失败时按 meta 回退逐项删除且计数一致）；同步 round220 与 round280 执行 worker 标记断言。
- `tools/test_core_logic.py`：同步 round302 删除 worker 批量 stat 前奏的脚本文本断言（改为 `sz.$$` + `meta.$$`）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 289、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 392 轮候选：主题 A —— trashList 回退路径去掉 `.tl.d` 中间清单（元数据与 du 输入合一），或 `adgod_rm_list` 预估批次 `sz.$$` 临时文件压缩；或轮换主题 B/D/F/G。

## 第 392 轮（2026-12-20）— 主题 A：mv_list 快速移动流式管道入 xargs，去掉 mvfast.$$ 清单与计数文件

### 调研

- `adgod_mv_list` 执行 worker 每批先创建 `mvfast.$$` 把非冲突候选写成 NUL 清单，再 `xargs sh -c ... < mvfast.$$ > mvfast.$$.c` 批量 mv，并额外创建计数输出文件回读求和；两份临时文件都只为一个批次服务，且在候选 <=3 时整段快速路径被跳过（小批量也逐文件 fork mv）。
- 改为把过滤后的非冲突候选以 NUL 流直接管道入内层 `xargs -r -0 -n 256 sh -c`（内层 worker 只输出成功移动的计数到一个数字行），外层用命令替换直接读入 `adgod_fc_out` 并求和；删除 `mvfast.$$` 与计数临时文件，小批量也走批量 mv。冲突/失败回退、deadline 守卫与 PARTIAL 输出口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`adgod_mv_list` 执行 worker 去掉 `adgod_fast`/`mvfast.$$`/`adgod_fast.c` 创建、写入与删除，改为流式管道 + 命令替换计数。
- `tools/test_cleanup_perf.py`：新增 `test_392_mv_list_fast_path_streams_candidates_without_mvfast_temp`（静态无 `mvfast.$$`/`adgod_fast.c`、含流式管道与命令替换；动态 2 文件单次批量 mv 且无临时残留）；同步 round223 断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 290、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 393 轮候选：主题 A —— trashList 回退路径去掉 `.tl.d`/`.tl.m` 中间清单或 `adgod_rm_list` 预估批次 `sz.$$` 压缩；或轮换主题 B/D/F/G。

## 第 393 轮（2026-12-20）— 主题 A：rm_list 预估批去掉 sz.$$ 临时文件，stat 大小流管道直读配对

### 调研

- `adgod_rm_list` 预估 worker 每批（最多 256 项）先用 `rmBatchStatHeadSh` 把 `stat -c %s -- "$@"` 写入 `$ADGOD_RM_TMP/sz.$$`，Shell 再逐行数一遍确认行数，随后 body 再从 `sz.$$` 回读第二遍并按序 shift 参数累计；一次批量预估产生一份临时文件写入、两遍读取和一次删除，且预估与删除共用前奏。
- 改为预估 body 直接用 `adgod_szall=$(stat -c %s -- "$@" 2>/dev/null)` 取得大小流（stat 失败即回退），管道内子壳按序 `shift` 原始参数逐项过滤并累计，输出「行数 项数 字节」三元组回传，父壳校验字段均为数字且行数等于参数个数后采用；不齐/非法仍走原逐文件 `stat`/`wc -c` 回退。删除 body 继续使用原有 `sz.$$` 批量 stat 前奏（xargs 失败回退需要保留大小）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`rmListBatchBody` 预估分支去掉 `rmBatchStatHeadSh` 与 `sz.$$` 创建/回读/删除，改为命令替换 stat 流 + 管道子壳配对累计 + 三元组校验，保留逐文件回退与 PARTIAL 结果写出；同步 `rmBatchStatHeadSh` 注释。
- `tools/test_cleanup_perf.py`：新增 `test_393_rm_list_estimate_streams_stat_sizes_without_sf_temp`（静态预估脚本无 `sz.$$`/`adgod_sf`、含 stat 流与子壳配对；动态 70 文件一次批量 stat、STAT 正确且无临时残留，`stat --` 失败时回退 70 次逐文件 stat 且统计一致）；同步 round275/round278 预估分支标记断言。
- `tools/test_core_logic.py`：同步 round302 的 `rmBatchStatHeadSh(` 单一来源计数（3→2）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 291、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 394 轮候选：主题 A —— trashList 回退路径 `.tl.d`/`.tl.m` 合并或流式 du；或回收站 worker 临时文件进一步压缩；或轮换主题 B/D/F/G。

## 第 394 轮（2026-12-20）— 主题 A：cachetop/corpse du 批处理去 du.$$ 临时文件，输出存变量 here-doc 读两遍

### 调研

- `duBatchBodySh`（cachetop/corpse 共用）每批先把 `du -sk "$@"` 重定向写入 `$adgod_tmp/du.$$`，再用 Shell `while read` 从文件数一遍行数、再读第二遍按位消费，最后 `rm -f du.$$`；每批多一份临时文件写入、两遍磁盘读与删除。
- 改为 `adgod_dup=$(du -sk "$@" 2>/dev/null)` 直接捕获 du 输出到变量，用 unquoted here-doc 在当前 shell 两遍读取（先数行确认与参数数对齐，再按位消费保留 `adgod_b64_batch_next` 的预编码状态）；空输出/行数不齐仍走逐目录 du 回退，批编码开闭与临时目录清理不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`duBatchBodySh` 去掉 `adgod_dup="$adgod_tmp/du.$$"`、`> "$adgod_dup"`、`< "$adgod_dup"` 与 `rm -f du.$$`，改为变量捕获 + here-doc 两遍读取；同步方法注释。
- `tools/test_cleanup_perf.py`：新增 `test_394_cachetop_corpse_du_batch_uses_var_heredoc_without_du_temp`（静态两任务脚本均无 `du.$$`/含变量捕获与 here-doc 两遍读；动态 cachetop 命中 1.5MB 缓存目录）；同步 round300 骨架断言。
- `tools/test_core_logic.py`：同步 round300 `duBatchBodySh` 单一来源与脚本骨架断言（去掉 du.$$ 与 rm 断言，改为变量/here-doc 断言）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 292、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 395 轮候选：主题 A —— trashList 快路径 `.tl.d`/`.tl.m` 或 trashList 回退路径合并；或回收站 worker 临时输出文件再压缩；或轮换主题 B/D/F/G。

## 第 395 轮（2026-12-20）— 主题 A：勾选 worker 批量 stat/base64 输出变量化 here-doc 注入 FD3/FD4，去掉 .rsz/.b64raw 临时文件

### 调研

- `selectionWorker`（apkclean/oldfile/dupscan/brokenlink/logfiles 共用）在裸路径回退时把 `xargs stat -c %s -- < bare` 写入 `$ADGOD_SEL_TMP/.rsz.$$`，再数行确认对齐后 `exec 3<` 回读消费；预编码路径把 `base64 -w 4 < enc_in` 写入 `.rsz.$$.b64raw` 再 `exec 4<` 消费；每个 worker 批都多两份临时文件写入/回读/删除。
- 改为命令替换直接捕获 stat 大小流与 base64 输出到 `adgod_rec_sz`/`adgod_enc_out`，用 here-doc 在当前 shell 注入 FD3/FD4（`exec 3<<EOF` / `exec 4<<EOF`），行数对齐校验与按位消费逻辑不变，批编码状态仍在当前 shell；裸路径清单 `bare` 与预编码输入 `enc_in` 保留（短命名 `.sel.$$`），移除 `.rsz.$$` 与 `.b64raw` 文件创建/删除。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`selectionWorker` 去掉 `adgod_rec_szf`/`adgod_enc_raw` 临时文件，改为 stat/base64 命令替换 + here-doc 注入 FD3/FD4；临时基名改为 `.sel.$$`，清理行只删 bare/enc_in。
- `tools/test_cleanup_perf.py`：新增 `test_395_selection_worker_var_heredoc_for_stat_and_base64_without_temp`（静态 5 个勾选任务脚本无 `.rsz.$$`/`adgod_rec_szf`/`adgod_enc_raw`、含 stat/base64 命令替换与 FD here-doc；动态 find 无 -printf 裸路径 70 文件 batch stat 1 次、base64 -w 4 1 次、输出完整且临时目录清空）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 293、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 396 轮候选：主题 A —— `adgod_b64_batch_open`（cachetop/corpse 共用批编码）`.b64raw.$$` 文件变量化/here-doc；或 trashList `.tl.d`/`.tl.m` 合并；或轮换主题 B/D/F/G。

## 第 396 轮（2026-12-20）— 主题 A：勾选批编码预计算 .b64raw.$$ 变量化 here-doc 注入 FD5

### 调研

- `adgod_b64_batch_open`（cachetop/corpse 共用）先写 `.b64in.$$` 输入批，再 `base64 -w 4 < .b64in.$$ > .b64raw.$$`，随后 `exec 5< .b64raw.$$` 消费；每批多一份 `.b64raw` 临时文件写入、回读与删除。
- 改为命令替换 `adgod_b64_batch_raw=$(base64 -w 4 < "$adgod_b64_batch_in" 2>/dev/null)` 捕获输出，用 here-doc `exec 5<<EOF` 注入 FD5；批编码读取按 4 字符行消费与失败回退逻辑不变，关闭函数只清理 `.b64in.$$`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`selectionProtocolFunctions` 中 `adgod_b64_batch_open` 去掉 `.b64raw.$$` 路径/写入/重定向，改为变量捕获 + here-doc FD5；`adgod_b64_batch_close` 只删除 `.b64in.$$`。
- `tools/test_cleanup_perf.py`：新增 `test_396_b64_batch_open_var_heredoc_without_b64raw_file`（静态 cachetop/corpse 无 `.b64raw`、含变量捕获/FD5 here-doc/关闭清理；动态 1.6MB cache 目录命中且无 selection 临时残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 294、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 397 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或回收站 worker 临时文件压缩；或轮换主题 B/D/F/G。

## Round 397：selection `adgod_b64_enc_fill` 管道化并去掉 `.b64.$sw.in/.out` 临时文件

### 调研

- `selectionProtocolFunctions` 的 `adgod_b64_enc_fill` 在每个 worker 私有目录写 `.b64.$adgod_sw.in` 和 `.b64.$adgod_sw.out`，再调用 `base64` 读文件；单文件/逐项编码路径（批预编码未启用或回退）每次编码都产生两次文件写入、回读与残留风险。
- 原分支为避开 `tr` 去换行在 shell 内逐行读 `.out`，但 `-w 0` 分支其实只需命令替换，非 `-w` 分支可用 here-doc 在当前 shell 聚合去换行。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`adgod_b64_enc_fill` 去掉 `ADGOD_SEL_TMP` 文件分支、`adgod_sbin`/`adgod_sbout` 与 `.b64.$adgod_sw.in/.out`；`ADGOD_B64W=1` 直接 `printf '%s' "$1" | base64 -w 0` 命令替换，否则 `printf '%s' "$1" | base64` 捕获到变量后用 here-doc `while IFS= read -r adgod_sln` 聚合去 `\r`/换行，不再调用 `tr`。
- `tools/test_cleanup_perf.py`：更新 file-backed 与 round240 静态断言；新增 `test_397_selection_base64_enc_fill_pipes_without_private_tmp_files`（apkclean/cachetop/corpse 无 `.b64.$adgod_sw`/`adgod_sbin`/`adgod_sbout`；含 TAB/换行路径单文件逐项编码动态通过、无 `tr` 调用、无 `.adgod-selection.*` 残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 295、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 398 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或回收站 worker 临时文件压缩；或轮换主题 B/D/F/G。

## Round 398：`adgod_decode_item` 命令替换取回解码结果，去掉 `.dec.$sw.out` 临时文件

### 调研

- `selectionProtocolFunctions` 的 `adgod_decode_item` 先 `adgod_b64_dec "$1" "$ADGOD_SEL_TMP/.dec.$sw.out" 1` 写临时文件，再 `adgod_read_var` 读回；无临时目录时回退 `printf | base64 -d` 外部进程。
- 实际 `adgod_b64_dec` 已把完整路径存在 `$adgod_out` 变量，只差输出端；模式 1 会追加 `.` 哨兵保留尾随换行并写到给定路径，写自身 `/proc/self/fd/1` 即可直接进入命令替换，无需任何临时文件或外部 `base64 -d`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`selectionProtocolFunctions` 的 `adgod_decode_item` 改为 `ADGOD_DECODED=$(adgod_b64_dec "$1" /proc/self/fd/1 1) || return 1;` 后再剥掉末尾哨兵点；删除 `adgod_sdout`、`.dec.$adgod_sw.out` 和 `base64 -d` 回退；纯 shell 解码始终可用，编码器本体未改，trashrestore 脚本长度保持 31360 内。
- `tools/test_core_logic.py`：round232 静态断言改为新 `/proc/self/fd/1` 调用并确认无 `adgod_sdout`。
- `tools/test_cleanup_perf.py`：新增 `test_398_decode_item_returns_var_without_dec_tmp_or_base64_process`（7 个勾选任务无 `adgod_sdout`/`.dec.`、含新调用；重复勾选扫描经 encoded hash worker 解码含 TAB/换行路径正确、base64 wrapper 无 `-d` 调用、无 selection 临时残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 296、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 399 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或回收站 worker 临时文件压缩；或轮换主题 B/D/F/G。

## Round 399：回收站编码/配对/解码管道化，去掉 `.work.$$.in/.out/.dec.out` 临时文件

### 调研

- `trashCoreFunctions` 的 `adgod_b64_fill`、`adgod_pair_b64` 与 `adgod_decode_path` 在每个路径编码/配对/解码时写 `.work.$$.in`、`.work.$$.out`、`.work.$$.dec.out`，再读回；`adgod_cleanup_work` 也因此无条件列出四个基础临时名。
- 目录锁已保证私有写权限，但路径编码完全可以用 `printf | base64` + 命令替换/here-doc 聚合；配对编码的 NUL 补齐可用 `printf` 格式串（`%s\000%s`）直接管道；解码可复用第 398 轮的 `/proc/self/fd/1` + `.` 哨兵命令替换。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 去掉已不再生成的 `.work.$$.in/.out/.dec/.dec.out` 四个基础名；无其他文件名时不再输出空 `rm -f`。
  - `adgod_b64_fill` 去掉文件读写分支，`-w 0` 用 `printf | base64 -w 0` 命令替换，非 wrap 用变量捕获 + here-doc shell 聚合去 `\r`/换行（不再依赖 `tr`）。
  - `adgod_pair_b64` 去掉 `adgod_pin`/`adgod_pout` 文件路径，按 `adgod_prem` 生成 `%s%s`/`%s\000%s`/`%s\000\000%s` 格式串，单次 `printf | base64` 管道编码后再按块切分；`-w 0`/非 wrap 行为与单次编码语义一致。
  - `adgod_decode_path` 改为 `ADGOD_DECODED=$(adgod_b64_dec "$1" /proc/self/fd/1 1) || return 1` 后剥哨兵点，去掉 `.dec.out` 与 `adgod_read_var` 及外部 `base64 -d` 回退。
- `tools/test_cleanup_perf.py`：更新 round228/round240/round290 静态断言；新增 `test_399_trash_b64_pipe_without_work_temp_files`（四个回收站入口无 `.work.$$.in/.out/.dec.out`/`adgod_pin`/pair `adgod_pout`、含新格式串和 `/proc/self/fd/1` 调用；动态移入再恢复 3 个文件成功且无 `.work.*` 残留）。
- `tools/test_core_logic.py`：更新 round232 与 `test_trash_base64_uses_pipes_without_work_files_and_cleans_up_on_unlock` 断言，保留长路径/无 `-w` 恢复与无 `.work.*` 残留验证。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 297、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 400 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或回收站 purge/worker 临时文件压缩；或轮换主题 B/D/F/G。

## Round 400：回收站批量移动去掉 `.work.$$.tb.raw`，base64 输出变量化 + here-doc FD5

### 调研

- `trashMoveBatchBody` 的批量移动把 dest/source 两个 b64 配对流写入 `.tb.in`，再 `base64 -w 4 < .tb.in > .tb.raw`，随后 `adgod_line_count` 读文件数行、`exec 5< .tb.raw` 逐块消费，最后清理三份 `.tb.*`。
- 与 round 395/396 相同，raw 输出可放变量并用 here-doc 注入 FD5；行数可用 here-doc shell 循环统计，省去 `.tb.raw` 写入/回读/删除及对应 `wc -l` 进程。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 的 move 组去掉 `.work.$$.tb.raw`，只保留 `.tb.in`/`.tb.mk`。
  - `trashMoveBatchBody` 用 `adgod_tb_raw=$(base64 -w 4 < "$adgod_tb.in" 2>/dev/null)` 捕获输出；非空时 here-doc `while IFS= read -r adgod_tbrl` 数行并与 `adgod_groups` 对齐；成功时 `exec 5<<EOF` 注入 raw 到 FD5；结束只 `rm -f` `.tb.in`/`.tb.mk`。
- `tools/test_cleanup_perf.py`：更新 round241/round290 断言；新增 `test_400_trash_move_batch_drops_tb_raw_with_var_heredoc`（静态无 `.tb.raw`、含变量捕获/here-doc 计数/FD5/清理；动态 20 个批量移动候选后索引与恢复均正确、无 `.work.*` 残留）。
- `tools/test_core_logic.py`：round184 清理清单断言改为 `.tb.in`/`.tb.mk` 且确认无 `.tb.raw`，动态清理验证同步。

### 验证

- 串行全部 `tools/test_*.py` 通过：cleanup_perf 298、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、battery_background 14、security_safety 12、trash_legacy 13、size_startup 3、ui_details 98、module_installer 7（含 build_module `--check`）通过、glass_render ALL PASS。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理 `__pycache__`、/tmp 测试残留；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 401 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或 `rmListDeleteBody` xargs 早退 SIGPIPE 导致 meta/回退不完整的可靠性修复；或轮换主题 B/D/F/G。


## Round 401：rm/rmdir/mv worker 候选流在 xargs 早退时不再 exit 0，保留完整 meta/回退

### 调研

- `rmListDeleteBody`、`rmdirList` 执行分支与 `mvList` 快速移动的候选循环都先写索引/结果文件（FD3/FD7 或 `cnt.$$`），再把 NUL 候选 `printf '%s\0'` 通过管道喂给 `xargs`。
- 管道下游 `xargs rm/rmdir/mv` 一旦提前退出（失败、提前关闭输入），上游 `printf` 会收到 SIGPIPE；shell 默认直接终止管道组，即使写了 `|| exit 0` 也只是显式提前退出。结果是后续索引行未写入、失败回退计数/候选流不完整。
- 修正方向：管道上游子 shell 内 `trap '' PIPE` 忽略 SIGPIPE，`printf` 失败仅 `|| :` 继续循环；同时保留下游非零时不吞掉结果语义。su 脚本仍经 stdin 喂入，参数长度不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `rmListDeleteBody` 执行 worker：`{ for f in "$@"; ... }` 改为 `{ trap '' PIPE; for f in "$@"; ... }`，候选 `printf '%s\0' "$f" ... || exit 0` 改为 `|| :`，其余单文件删除/结果追加逻辑不变。
  - `rmdirList` 执行 worker：同样加 `trap '' PIPE` 与 `|| :`，保证 `rdm.$$` 索引写全用于第二趟计数。
  - `mvList` 快速移动过滤阶段：`adgod_fc_out=$( { ... } | xargs ...)` 内加 `trap '' PIPE`，候选 `printf ... || exit 0` 改为 `|| :`，避免下游 `mv` 早退导致候选清单截断。
- `tools/test_cleanup_perf.py`：更新 round 相关静态断言；新增 `test_401_worker_candidate_streams_do_not_exit_on_xargs_pipe_close`（静态检查三个任务无 `|| exit 0` 且有 `trap '' PIPE`/`|| :`；动态用立即失败的 xargs wrapper 验证 5 个文件仍全部回退删除并输出 `STAT=5|总字节`，无残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 299、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 402 轮候选：主题 A —— trashList `.tl.d`/`.tl.m` 合并或 trashList 回退流式 du；或回收站 purge/worker 临时文件压缩；或轮换主题 B/D/F/G。


## Round 402：trashList 大小统计流式入格式 awk，去掉 `.tl.s` 临时文件

### 调研

- `trashListScript` 的最终格式阶段先把 `xargs ... du -sb < .tl.d` 写入 `.work.$$.tl.s`，再让格式 awk 用 `getline` 读大小文件，失败回退时还要再写同一 `.tl.s`；`cleanupWorkFn` 相应列出 `.tl.s`。
- 大小输出天然是一行一数字的顺序流，格式 awk 只需把大小流当标准输入、把 `.tl.m` 元数据在 BEGIN 读入内存，END 先比对行数（nrec>0）再统一输出；失败（exit 3 或其它）时可根据错误码回退 worker 或 shell，不需要落盘。第 394/400 轮已用相同流式/变量思路去掉 du/raw 临时文件。
- 该改动不削弱任何校验：行数严格比对失败仍回退逐项 du worker；awk 完全失败仍走 shell 回退，且输出不重复。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 的 list 组去掉 `.work.$$.tl.s`。
  - `trashListScript`：`adgod_tl_fmt` 改为 `awk -F"$ADGOD_TAB" -v nrec="$1" -v mf="$adgod_tl.m"`，BEGIN 读入 meta、标准输入收集大小、END 校验 `ns != nrec` 后输出；初始 `du -sb` 与 worker 回退都直接管道入 `adgod_tl_fmt`，不再重定向到 `.tl.s`；awk 失败后的 shell 回退用 `worker | { exec 4<&0; ... done < "$adgod_tl.m"; }` 从 FD4 读大小流，仍输出完整 `ADGOD_ITEM_B64`。
- `tools/test_cleanup_perf.py`：更新 round205/257/342 等相关静态断言（新函数头、BEGIN/END 结构、流式管道、无 sfile）；新增 `test_402_trash_list_streams_du_sizes_into_format_awk_without_tl_s`（静态确认无 `.tl.s` 与对应重定向；动态验证正常 70 项、批量 du 行数不符触发 worker 回退、awk 完全失败触发 shell 回退三种路径输出一致且无 `.work.*` 残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 300、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 403 轮候选：主题 A —— 回收站列表快路径 `.tl.d`/`.tl.m`/`.tl.st` 进一步合并或预扫描 `.tl.b64` 管道化；或回收站 purge/restore worker 临时文件压缩；或轮换主题 B/D/F/G。


## Round 403：trashList 预扫描滚流直连 base64 -d，去掉 `.tl.b64` 临时文件

### 调研

- 回收站列表快路径先用预扫描 awk 把每条记录拼成 `dAAAAoAAAA` 写入 `.work.$$.tl.b64`，再用第二个进程 `base64 -d < .tl.b64` 解码，最后 `tr`/`xargs` 交给 worker；`.tl.b64` 同时出现在 cleanup 清单。
- 预扫描 awk 原本还要把记录数打印到 stdout 供 `adgod_fast_n` 使用，因此不能直接把解码串写 stdout。改为流式管道后，预扫描 awk 直接输出解码串，`,` 与 `base64 -d` 的退出码各写一行到 `.tl.brc`（两行都须为 0）；状态过滤 awk 不再依赖计数，改为严格比较状态行数 `ns` 与索引行数 `na`（且 `na>=64`），同样能发现 worker 截断/预扫描失败并回退。
- 失败语义不变：任何一行校验失败、base64 失败或行数不齐都回退逐条路径；输出不重复。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 的 list 组去掉 `.work.$$.tl.b64`。
  - `trashListPreAwkScript` 去掉 `-v b64` 文件输出与 `n++/print n`，改为直接 stdout `printf "%sAAAA%sAAAA", d, o`。
  - `trashListScript` 快路径改为 `{ awk ...; printf '%s\n' "$?" >&9; } | { base64 -d; printf '%s\n' "$?" >&9; } | tr ... | xargs ...`，预创建并截断 `.tl.brc`；读取两行退出码且必须都为 0；状态 awk 改为 `END{if(bad||ns!=na||na<64) exit 1; print c+0}`，`adgod_fast_n` 不再使用。
- `tools/test_cleanup_perf.py`：更新 round245/250/255/340/351/380/381/388 的静态与计数断言；新增 `test_403_trash_list_pipes_prescan_directly_without_tl_b64`（静态确认无 `.tl.b64`/`-v b64`、直连管道与双行 brc；动态 70 项确认 1 次 base64 -d、3 次 awk、无 `.work.*` 残留）。
- `tools/test_core_logic.py`：round307 单源断言同步为 `awkV2EmitB64` 3 处与 trashlist stdout 输出。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 301、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 404 轮候选：主题 A —— trashList 快路径 `.tl.d`/`.tl.m`/`.tl.st` 合并；或回收站恢复/清空 worker 临时文件压缩；或轮换主题 B/D/F/G。


## Round 404：回收站 purge 大小统计变量化 + here-doc FD3，去掉 `.purge.s` 临时文件

### 调研

- 回收站清空/删除的 purge 阶段把 `xargs du -sb < .purge.d` 写入 `.work.$$.purge.s`，再用两次 `wc -l` 核对行数，然后 purge awk 用 `getline < sfile` 读回，shell 回退分支也各自 `exec 3< .purge.s`；cleanup 清单还保留该文件名。
- 与第 394/400/402 轮相同，du 输出是一行一数字流：命令替换存入变量，shell here-doc 循环计数（去掉对 `.purge.s` 的 `wc -l`），purge awk 与两个 shell 回退分支通过 FD3 here-doc（`/proc/self/fd/3`）读取同一变量即可，无需落盘。
- 语义保持不变：行数与 `.purge.m` 不符仍走 `purgeSizeWorker` 逐项 du 回退；awk 失败仍走 shell 逐项输出回退；rm 失败仍保留索引。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 的 consume 组去掉 `.work.$$.purge.s`。
  - `trashConsumeCore` purge 段：`adgod_ps_raw=$(xargs -0 -n 256 du -sb < "$adgod_pw.d" 2>/dev/null)`，用 `while read ... done <<EOF` here-doc 数行；行数不符时 worker 输出同样存入变量并计数；purge awk 改用 `-v sfile="/proc/self/fd/3"` 并以 `3<<EOF` 注入；awk 失败回退 `done 3<<EOF < "$adgod_pw.m"`；rm 失败回退 `done 3<<EOF` 读大小、FD4/FD5 读 meta/索引。
- `tools/test_cleanup_perf.py`：更新 round398 相关断言；round259 预期 sfile 改为 `/proc/self/fd/3`；新增 `test_404_trash_empty_purge_streams_sizes_without_purge_s`（静态确认无 `.purge.s`/`$adgod_pw.s`、变量 du 与 FD3 here-doc；动态 40 项正常路径 + awk 失败回退路径输出/统计一致且无 `.work.*` 残留）。
- `tools/test_core_logic.py`：round206 静态断言改为变量 du 且确认无 `adgod_pw.s`。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 302、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 405 轮候选：主题 A —— 回收站恢复第二遍 `.fout/.ferr/.fnext` 合并或 `.fres` 改动；或 trashList `/tmp` 压缩；或轮换主题 B/D/F/G。


## Round 405：回收站恢复/清空小索引阈值判断改纯 shell 读取，去掉 `wc -l` 外进程

### 调研

- `adgod_consume_index` 第 389 轮起用 `adgod_cs=1;[ "$(wc -l < "$ADGOD_INDEX_FILE" 2>/dev/null||echo 0)" -ge 32 ]&&adgod_cs=0;` 判定小索引；每次恢复/清空/勾选都会 fork 一次 `wc` 和命令替换子 shell。
- 判定只关心“是否至少 32 行”：与第 388 轮 trashList 小索引判定一致，用 shell 内建 `read` 逐行读到第 32 行即停，读完关闭 FD3，无外进程且大索引只读前 32 行；阈值语义（<32 小索引、>=32 快路径）保持不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`trashConsumeCore` 的 `adgod_cs` 判定改为 `if [ -r "$ADGOD_INDEX_FILE" ]; then if exec 3< "$ADGOD_INDEX_FILE"; then adgod_cs_ln=0; while [ "$adgod_cs_ln" -lt 32 ]; do ... read ...; done; exec 3<&-; [ "$adgod_cs_ln" -lt 32 ] || adgod_cs=0; fi; fi;`，无 wc/命令替换。
- `tools/test_cleanup_perf.py`：更新 round389 静态断言与注释；新增 `test_405_trash_consume_small_index_check_without_wc_process`（静态确认两个脚本无 `wc -l < "$ADGOD_INDEX_FILE"` 且有新读取循环；动态 3 项恢复用 wc wrapper 确认零 wc 调用、恢复正确且无 `.work.*` 残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 303、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 406 轮候选：主题 A —— 回收站 purge/restore 行数统计去 wc 或 `.purge.m` 计数变量化；或恢复第二遍 `.fout/.ferr/.fnext` 合并；或轮换主题 B/D/F/G。


## Round 406：cleanup 清单去掉从未创建的 `.work.$$.purge.b` 死项

### 调研

- `cleanupWorkFn` 的 consume 组列出 `.work.$$.purge.b`，但全仓代码从未创建或读取该文件（purge 只用 .purge.d/.r/.m）；`grep` 全源码仅清单一处命中。
- 每个恢复/清空/勾选脚本的 EXIT trap 都会把这个不存在的路径传给 `rm -f`，既增加脚本体积也增加每次清理的无用参数。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`cleanupWorkFn` 的 consume 组去掉 `.work.$$.purge.b` 拼接，保留 `.purge.d/.r/.m` 与其余清理名。
- `tools/test_cleanup_perf.py`：新增 `test_406_cleanup_work_drops_dead_purge_b_entry`（静态确认恢复/清空脚本无 `.purge.b` 且仍保留 `.purge.d/.r/.m` 清理）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 304、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 407 轮候选：主题 A —— trashList `.tl.st` 状态文件流式变量化或恢复第二遍输出临时文件压缩；或轮换主题 B/D/F/G。


## Round 407：trashList worker 状态流式管道入状态 awk，去掉 `.tl.st` 临时文件

### 调研

- 回收站列表快路径的 `trashListWorkerSh` 把每条记录的状态 `0/1` 追加写入 `.work.$$.tl.st`，再由状态 awk 作为第一个输入文件读取；该临时文件同时出现在 cleanup 清单。
- worker 由 xargs 顺序分批执行，stdout 顺序即可对应输入顺序；让 worker 把状态直接写 stdout，管道进状态 awk（从 stdin 读状态、在 END 用 `getline` 顺序重读索引并校验 `na==ns`），即可去掉 `.tl.st` 的写入/回读/删除，且保持 xargs 早退/截断时状态行数不匹配仍回退逐条路径。
- 失败语义不变：状态 awk 在 END 中比较状态行数 `ns` 与索引行数 `na`（且 `na>=64`），仍须 `.tl.brc` 两行退出码均为 0；任何失败回退旧路径并截断 `.tl.m`。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 的 list 组去掉 `.work.$$.tl.st`。
  - `trashListWorkerSh` 去掉 `adgod_st` 文件参数与 FD6，状态行直接 `printf '1\n'`/`printf '0\n'` 到 stdout；只保留 FD7 写 dest 清单。
  - `trashListScript` 快路径 setup 去掉创建 `.tl.st`；xargs worker 后直接管道 `| awk -F"$ADGOD_TAB" -v idx="$ADGOD_INDEX_FILE" -v mf="$adgod_tl.m" 'BEGIN{c=0;bad=0} {...} END{... na++ ... if(bad||na!=ns||na<64) exit 1; print c+0 }'`，命令失败或 brc 检查失败时 `adgod_fast_ok=0` 回退。
- `tools/test_cleanup_perf.py`：更新 round241/245/250/335/337/351/380/381/388/403 的静态断言与 worker 调用串；新增 `test_407_trash_list_streams_worker_status_without_tl_st`（静态无 `.tl.st`/`$adgod_tl.st`、含 stdout worker 与状态 awk；动态 70 项确认 3 次 awk/1 次 base64 -d、输出一致且无 `.work.*` 残留）。
- `tools/test_core_logic.py`：round 列表 worker 单源断言改为 `adgod_dl=$1; shift; `。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 305、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 408 轮候选：主题 A —— 恢复第二遍 `.fout/.ferr/.fnext` 输出临时文件压缩；或回收站 purge/restore 行数统计去 wc；或轮换主题 B/D/F/G。


## Round 408：emptydir/trash1 目录上爬候选流忽略 SIGPIPE，xargs 早退不截断第一趟过滤

### 调研

- `emptyDirWorkerSh` 与 `trashDirClimbWorker` 第一趟都把合格目录 `printf '%s\000'` 管道给 `xargs -r -0 -n 256 rmdir`；与第 401 轮 rm/rmdir/mv 同类，下游 xargs 早退时上游 printf 会收到 SIGPIPE 直接终止子 shell。
- 这类 worker 删除后还有第二趟统计“已不存在目录并写父目录候选”；第一趟被 SIGPIPE 中断虽然通常不写 meta，但失去完整过滤语义且可能输出 broken pipe 干扰。统一加 `trap '' PIPE` 与 `printf ... || :`，保持与第 401 轮相同的可靠性边界。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashDirClimbWorker`：候选循环前加 `trap '' PIPE`，NUL printf 失败改为 `|| :`。
  - `emptyDirWorkerSh`：同样加 `trap '' PIPE` 与 `printf '%s\000' "$adgod_ed" || :`。
- `tools/test_cleanup_perf.py`：更新 round386/387 静态断言；新增 `test_408_emptydir_and_trash1_streams_ignore_sigpipe_on_xargs_early_exit`（静态确认两个 worker 都有 trap 与 `|| :`、无未保护 printf；动态确认 emptydir 嵌套空目录仍正确删除计数）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 306、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 409 轮候选：主题 A —— 回收站恢复/清空行数统计去 wc 或 restore 第二遍输出临时文件压缩；或轮换主题 B/D/F/G。


## Round 409：purge 元数据行数写入时自增，去掉 `.purge.m` 的 `wc -l` 外进程

### 调研

- 回收站清空/删除的 purge 阶段在 `[ -s "$adgod_pw.m" ]` 后用 `adgod_line_count "$adgod_pw.m"` 统计 meta 行数，每次 purge 多一次 wc 外进程；小索引清空（<32 项）唯一 wc 就是这里。
- `.purge.m` 的写入点只有三处：delete 第二遍 awk（写 fmadd 后 cat 到 FD4）、awk 失败后的 shell 回退循环、以及非快路径主循环。改为写入时自增 `adgod_pn`，awk 在 END 额外返回 `mc`（madd 计数），即可彻底去掉该 wc，且与 du 行数严格对齐校验保持不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - delete 分支初始化 `adgod_pn=0`；`deleteSecondPassAwkScript` BEGIN 增加 `mc=0`，写 madd 时 `mc++`，END 输出 `fi "|" nr "|" mc`。
  - 快路径解析新增第三段 `adgod_pn` 并校验数字；awk 失败回退循环先把 `adgod_pn=0` 再在每个 madd 写入成功处自增；主循环 purge 写入成功处同样自增。
  - 删除 `adgod_line_count "$adgod_pw.m"; adgod_pn=$ADGOD_LINE_COUNT`。
- `tools/test_cleanup_perf.py`：更新 round241/258 静态断言；新增 `test_409_purge_counts_metadata_while_writing_without_wc`（静态无 `adgod_line_count "$adgod_pw.m"`、含写入自增与 awk mc；动态 3 项小索引清空零 wc 调用且统计/索引正确，40 项大索引快路径 STAT/删除文案/索引正确且无 `.work.*` 残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 307、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 410 轮候选：主题 A —— restore 第二遍 `.fout/.ferr/.fnext` 输出临时文件压缩或 `.fres` 计数去 wc；或轮换主题 B/D/F/G。


## Round 410：回收站勾选删除 dest 批编码输出变量化 + here-doc FD5，去掉 `dest.raw` 临时文件

### 调研

- `deleteSelectedScript` 回收站勾选删除先循环把各目标 dest 路径（NUL 补到 3 字节倍数）写入临时 `dest.in`，再 `base64 -w 4 < dest.in > dest.raw`，用 `adgod_line_count dest.raw`（wc）核对组数，随后 `exec 5< dest.raw` 逐项读 4 字符组拼 dest base64。
- 与第 400 轮移动批 raw 变量化相同：`base64 -w 4` 输出可命令替换存变量，用 here-doc shell 循环数行（去掉 wc 外进程），组数匹配后用 here-doc 注入 FD5；`dest.in` 仍需保留（NUL 字节流无法存 shell 变量）。失败回退与逐项逻辑不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 回收站勾选删除去掉 `adgod_draw` 路径文件，改为 `adgod_draw=$(base64 -w 4 < "$adgod_din" 2>/dev/null)`；新增 here-doc `while read` 计数 `adgod_ln`，匹配 `adgod_dgroups` 后 `exec 5<<EOF` 注入变量并置 `adgod_dfd=1; adgod_dbatch=1`。
- `tools/test_cleanup_perf.py`：更新 round241 断言（静态无 dest.raw/无 adgod_line_count，含变量捕获与 here-doc；动态确认 wc 调用归零）；新增 `test_410_trash_selected_dest_batch_drops_dest_raw_temp`（5 项勾选删除：输出 STAT、索引 5 条 dest/orig 可解码、零 wc、无 dest.raw 引用）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 308、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，su 参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（含 build_module `--check`）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98 全部通过。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 已清理临时文件与 `__pycache__`；未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 411 轮候选：主题 A —— 非回收站勾选删除 `stats.out` 行数去 wc 或 SWAP；或 trashList `.tl.m`/restore `.fres` 临时文件压缩；或轮换主题 B/D/F/G。


## Round 411：非回收站勾选删除去掉 `stats.out`/`rmres` 临时文件与全部 `wc` 调用

### 调研

- 非回收站勾选删除（apkclean 等批量路径）预取大小写 `stats.out`，用 `adgod_line_count`（wc）核对行数后 `exec 7< stats.out`；批次验证写 `rmres` 再用两次 `adgod_line_count` 分别数 `rmres` 与 `meta`。
- 与第 410 轮同思路：xargs 输出行数不多（每勾选项一行），可整体存入 shell 变量，here-doc 循环数行并注入 FD7；`meta` 行数在写入成功时自增 `adgod_meta_n`，不再读回临时文件数行。失败回退（行数不齐、解码复核）语义保持不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 去掉 `adgod_sout`/`stats.out`：`adgod_sraw=$(xargs ... stat|du ...)`；here-doc 循环计 `adgod_sl`；对齐后 `exec 7<<EOF` 注入 FD7。
  - `meta` 写入成功时 `adgod_meta_n=$((adgod_meta_n+1))`。
  - 去掉 `adgod_rmres`：验证 xargs 输出存 `adgod_rraw`；here-doc 计 `adgod_rn` 并与 `adgod_meta_n` 比较；对齐后 `exec 7<<EOF` 注入 FD7 配对输出，否则仍走逐条解码复核回退。
  - 非回收站勾选删除脚本不再引用 `adgod_line_count`，前奏自动裁剪该辅助定义。
- `tools/test_cleanup_perf.py`：更新 round241（非回收站勾选删除零 wc、无 stats.out/rmres）、round283（回收站=0 删除脚本不含 line_count 定义）、round203 断言；新增 `test_411_selected_delete_stats_and_verify_stream_without_temp_or_wc`（5 项 apk：STAT 正确、文件删净、零 wc、无临时文件引用）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 309、code_quality 11（含 SuArgLengthRegressionTest，su 脚本经 stdin 喂入，参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 完整清理收尾：删除 /tmp/reg_out.txt、/tmp/pi-bash-*.log、仓库 `__pycache__`/`*.pyc`、临时测试目录；日志 1.1M < 50M 未截断。未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 412 轮候选：主题 A —— 回收站恢复 `fres` 行数确认去 wc 或 `.fout/.ferr/.fnext` 压缩；或 trashList `.tl.m`/restore 临时文件继续压缩；或轮换主题 B/D/F/G。


## Round 412：回收站恢复行数校验并入第二遍 awk，去掉 `adgod_line_count` wc 与恢复脚本辅助定义

### 调研

- 恢复快速路径（>=32 项）在并发 worker 产出 `fres.*` 后，拼接为 `fres` 并用 `adgod_line_count "$adgod_fres"`（一次 wc 外进程）核对行数；行数相等才置 `adgod_fast=1`。
- 第二遍 `restoreSecondPassAwkScript` 本就在 BEGIN 读取整份 `fres` 到 `rs[]`；把行数比对移入同一 awk（传入 `need=$adgod_fast_n`）即可省掉 wc 外进程。若行数不一致，awk `exit 3`，shell 捕获退出码并清除快速标志 `adgod_ftry=0`，跳过快速提交直接回到现有慢速逐项回退，保持严格失败语义。
- 恢复路径是消费函数中唯一还使用 `adgod_line_count` 的分支；一并按模式裁剪掉恢复脚本里的 `lineCountSh()` 定义（约 250B）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashConsumeCore` 恢复模式不再前置 `lineCountSh()`（`delete ? lineCountSh() : ""`）。
  - 恢复快速路径拼接 `fres.*` 后直接 `adgod_fast=1`，去掉 `adgod_line_count "$adgod_fres"`。
  - 第二遍 awk 调用增加 `-v need="$adgod_fast_n"`；`restoreSecondPassAwkScript` BEGIN 读完后 `if (nr != need) exit 3`，END 同样守卫，行数不齐时不处理记录。
  - shell 捕获 awk 失败码：`adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_ftry=0; fi`；用 `adgod_ftry` 包住快速提交/状态回退，不一致时清理 fb64/fres 后走慢速逐项恢复。
- `tools/test_cleanup_perf.py`：更新 round251/round258/round290 断言（恢复脚本无 line_count、含 need/exit 3/退出码守卫）；新增 `test_412_restore_validates_fres_count_in_awk_without_wc_and_falls_back`（40 项正常恢复零 wc；模拟 worker 未产出状态行触发 exit 3 后慢速回退仍全部恢复、无临时残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 310、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 收尾清理：删除 /tmp/reg_out.txt、/tmp/pi-bash-*.log、仓库 `__pycache__`/`*.pyc`、临时测试残留；日志 1.1M < 50M 未截断。未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 413 轮候选：主题 A —— 清空/删除快速路径 `fres` 行数校验同样并入 `deleteSecondPassAwkScript`（去掉 `.fres` wc），或压缩 restore/delete 的 `.fout/.ferr/.fnext` 临时文件；或轮换主题 B/D/F/G。


## Round 413：清空/删除行数校验并入第二遍 awk，消费脚本彻底去掉 `adgod_line_count`

### 调研

- 删除/清空快速路径（>=32 项）在 worker 写入 `fres` 状态行后用 `adgod_line_count "$adgod_fres"`（wc）核对行数，不符则 skip 快速路径。
- 第二遍 `deleteSecondPassAwkScript` BEGIN 本就把 `fres` 全量读入 `rs[]`；将行数比对移入 awk（传 `need=$adgod_fp_n`）。行数不一致时 awk `exit 3`，shell 捕获退出码清 `adgod_dtry`/`adgod_del_fast`，跳过快速处理并截断 `adgod_pw.d`（清除 worker 预写的路径）后回到现有慢速逐项循环，保持与旧行为一致的严格回退语义。
- 至此恢复与清空/删除两条消费路径都不再使用 `adgod_line_count`，`trashConsumeCore` 不再前置 `lineCountSh()`（恢复/清空脚本各省约 250B）。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashConsumeCore` 去掉 `lineCountSh()` 前置。
  - 删除快速路径 worker 成功后直接 `adgod_del_fast=1`，去掉 `adgod_line_count "$adgod_fres"`。
  - 第二遍 awk 调用增加 `-v need="$adgod_fp_n"`；`deleteSecondPassAwkScript` BEGIN/END 增加 `if (nr != need) exit 3`。
  - shell 捕获 awk 退出码：`adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_dtry=0; adgod_del_fast=0; fi`；用 `adgod_dtry` 包住快速提交/状态回退，失败分支清空 `adgod_pw.d` 并清理 fb64/fres，随后慢速循环重新处理。
- `tools/test_cleanup_perf.py`：更新 round258/round290/round409 等断言（`END` 行数守卫、消费脚本无 line_count）；新增 `test_413_empty_validates_fres_count_in_awk_without_wc_and_falls_back`（40 项清空零 wc；模拟 worker 不产出状态行触发 exit 3 后慢速回退仍全部删除、体积正确、无临时残留）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 311、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 收尾清理：删除 /tmp/reg_out.txt、/tmp/pi-bash-*.log、仓库 `__pycache__`/`*.pyc`、临时测试残留；日志 1.1M < 50M 未截断。未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 414 轮候选：主题 B —— 回收站列表 `.tl.m` 临时文件压缩或 `.tl.brc` 状态传递简化；或 restore/delete `.fout/.ferr/.fnext` 临时文件继续压缩；或轮换主题 D/F/G。


## Round 414：回收站清理清单按恢复/清空模式拆分，去掉交叉多余的临时文件名与 rm 参数

### 调研

- 上轮后恢复（trashrestore）与清空（trashempty）仍共用同一份 `cleanup_work` 文件名清单：恢复脚本会无条件 `rm -f` purge.d/r/m、pout、fradd、fmadd，清空脚本会无条件 `rm -f` fout、fb64.*/fres.* 分块 glob，均为另一条路径从不创建的文件。
- 拆分 `cleanupWorkFn` 为 `consumeRestore` / `consumeDelete` 两个标志：恢复只列 chosen/marks/fout/ferr/fnext/fb64/fres 及分块 glob；清空/删除只列 purge.d/r/m/chosen/marks/ferr/fnext/fradd/fmadd/pout/fb64/fres。tb 批移动与回收站列表分组保持不变。
- 清理清单每入口减少 6 个不必要参数，缩小脚本体积并减少退出 trap 时的无效 `rm` 参数/stat 调用；动态清理能力不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashCoreFunctions` 与 `cleanupWorkFn` 签名从 `(move, consume, list)` 改为 `(move, consumeRestore, consumeDelete, list)`。
  - `cleanupWorkFn` 按恢复/清空分别生成 `.work.$$.*` 清单；`trashShellFunctions(boolean restore)` 传入 `restore, !restore`；回收站列表入口传 `false,false,false,true`。
  - `trashShellFunctions()` 测试帮助函数传 `true,true,true,true`。
- `tools/test_cleanup_perf.py`：更新 round 断言与 406 断言；新增 `test_414_cleanup_work_lists_split_between_restore_and_empty`（校验恢复/清空各自清单拆分，并动态验证恢复与清空后索引目录无 `.work.*` 残留）。
- `tools/test_common.py`：`trash_shell_helper` 正则同步新签名。
- `tools/test_core_logic.py`：round293 源码切分签名同步新签名。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 312、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 415 轮候选：主题 B —— 回收站列表 `.tl.m` 临时文件压缩或 `.tl.brc` 状态传递简化；或 restore/delete `.fout/.ferr/.fnext` 临时文件继续压缩；或轮换主题 D/F/G。


## Round 415：恢复/清空第二遍 awk 直写已打开 FD，去掉 .fnext/.fradd/.fmadd 临时文件

### 调研

- 恢复与清空快速路径的第二遍 awk 把新索引、purge 原始记录、purge 元数据分别写入 `.work.$$.fnext`、`.work.$$.fradd`、`.work.$$.fmadd`，awk 退出后再 `cat` 复制到已打开的 FD8（next）、FD7（purge.r）、FD4（purge.m），最后删除临时文件；每次快速恢复/清空多 3 次临时文件创建、写入、回读复制与 rm。
- shell 已在消费前打开这些 FD（`exec 8>> "$adgod_next"`、`exec 7>> "$adgod_pw.r"`、`exec 4>> "$adgod_pw.m"`），awk 子进程继承 FD 且可直接写 `/proc/$$/fd/N`（与现有 `/proc/self/fd` 用法一致）。
- 可靠性边界：若 awk 中途失败，直接写入已打开目标可能留下部分数据，回退前统一 `: > "$adgod_next"` / `: > "$adgod_pw.r"` / `: > "$adgod_pw.m"` 截断后再由慢速回退重建；O_APPEND FD 仍从文件末尾继续写，不丢不重。退出码 3（fres 行数不齐）在 BEGIN 就退出、未写入，仍按原路径走慢速回退。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - 恢复快速路径去掉 `adgod_fnext` 变量与预建，awk 传 `-v nextf="/proc/$$/fd/8"`；成功后不再 `cat fnext >&8`；失败回退前截断 `$adgod_next`；清理列表去掉 `.work.$$.fnext`。
  - 清空/删除快速路径去掉 `adgod_fnext/fradd/fmadd` 变量与预建，awk 传 `-v nextf="/proc/$$/fd/8" -v radd="/proc/$$/fd/7" -v madd="/proc/$$/fd/4"`；成功后仅 `cat ferr`；失败回退前截断 next/purge.r/purge.m；清理列表去掉 `.fnext/.fradd/.fmadd`。
- `tools/test_cleanup_perf.py`：更新 round258/290/414 断言；新增 `test_415_second_pass_writes_direct_to_open_fds_without_next_purge_temp`：静态确认直写 `/proc/$$/fd/4/7/8` 且无三临时文件名；动态 40 项正常恢复/清空无残留；再用 awk 包装器模拟第二遍完整写完后返回失败，验证截断后慢速回退结果不重复不丢项、输出与 STAT 正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 313、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 416 轮候选：主题 A —— 恢复/清空 `.fout/.ferr` 临时输出文件继续压缩；或 trashList `.tl.m` 临时文件/`.tl.brc` 状态传递简化；或轮换主题 B/D/F/G。


## Round 416：trashList 元数据改用 shell 变量 + FD3 heredoc，去掉 .tl.m 临时文件

### 调研

- 回收站列表快路径状态 awk 将选中项元数据逐行写入 `.work.$$.tl.m`，随后格式 awk 在 BEGIN 读回整份文件；小索引回退路径也在索引循环里写 `.tl.m`，失败回退 shell 同样再读 `.tl.m`。三处都围绕一份只为传递元数据的临时文件产生创建/写入/回读/清理开销。
- 快路径状态 awk 的命令替换本就把最终计数打到 stdout，扩展为「先输出元数据行，最后输出计数」即可由 shell 命令替换一次捕获：最后一行是计数，其余是元数据；失败（exit 1）时 shell 丢弃整段输出，语义不变。
- 回退路径在 shell 循环里直接拼接 `adgod_tl_meta` 变量；格式 awk 与 shell 格式化回退通过 `3<<EOF` here-doc 注入 FD3，并用 `/proc/self/fd/3`（与现有 purgeOutput/heredoc 用法一致）读入元数据，BEGIN 忽略空行。`.tl.m` 从 cleanup 清单移除。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn(list)` 清理名单移除 `.work.$$.tl.m`。
  - `trashListScript` 初始化 `adgod_tl_meta=''`；状态 awk 去掉 `-v mf`，改为 `print (f[2] "\t" f[3]); c++` 输出到 stdout；捕获后按 `adgod_fast_n=${adgod_fast_c##*"$ADGOD_LF"}` 分离计数与元数据（单行时元数据为空）。
  - 快路径条件从 `[ -s "$adgod_tl.m" ]` 改为 `[ "$adgod_tn" -gt 0 ]`。
  - 回退路径去掉 `: > .tl.m` 与 `exec 4>> .tl.m`，循环内把 `d64\to64` 拼入 `adgod_tl_meta`，收尾只 `exec 3>&-`。
  - `adgod_tl_fmt` 改 `-v mf="/proc/self/fd/3"`，BEGIN 忽略空行；du/worker 两处调用都加 `3<<EOF` 注入元数据；shell 回退循环改 `read -r adgod_meta <&3` 且外层 `3<<EOF`。
- `tools/test_cleanup_perf.py`：更新 round205/215/250/257/290/335/337/341/380/381/388/402/407 等断言；新增 `test_416_trash_list_meta_via_shell_var_and_fd3_without_tl_m`：70 项快路径与 2 项小索引回退均正确无残留，再用 awk 包装器只让格式 awk 失败，验证壳回退经 FD3/FD4 仍输出全部项。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 314、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 417 轮候选：主题 A —— trashList `.tl.brc` 状态文件压缩/状态传递简化；或恢复/清空 `.fout/.ferr` 输出缓冲/临时文件继续压缩；或回收站其他脚本临时文件/外进程再压缩，或轮换主题 B/D/F/G。


## Round 417：dupscan 哈希 worker 去掉 .hout 临时文件，改用变量 + FD4 here-doc

### 调研

- `dupHashWorkerSh`（dupscan 报告/勾选扫描共用，最多 4 分片）在批量哈希时把 `xargs -0 -n 256 sha256sum -- < "$adgod_hlst"` 输出重定向到 `$T/.hout.$k`，随后先读一遍校验哈希格式/行数，再 `exec 4<` 回读一次按序回填 `hashed.$k`，最后 rm；每个分片多一次临时文件创建、写入、两次回读与清理。
- 哈希输出可命令替换存 shell 变量（与第 394/404/411 轮同思路）；校验循环经 `<<EOF` 读取变量并计数，回填循环用 `{ while ...; } 4<<EOF` 把同一变量经 FD4 注入，候选表仍从 `cand.$k` 读、hmk 仍从 FD5 读；失败（xargs 非零、格式非法、行数不齐）仍回退原逐文件 sha256sum 口径，错误语义不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dupHashWorkerSh` 去掉 `adgod_hout` 变量、创建、重定向、两处回读与 rm；改为 `adgod_hraw=$(xargs ... 2>/dev/null)`；校验循环 `done <<EOF\n$adgod_hraw\nEOF`；回填用 `{ while ...; } 4<<EOF\n$adgod_hraw\nEOF` 并从 `&4` 读哈希行；成功后只清理 `.hmk/.hlst`。
- `tools/test_cleanup_perf.py`：新增 `test_417_dupscan_hash_worker_uses_var_heredoc_without_hout_temp`：静态确认两入口无 `.hout.`/`adgod_hout` 且含命令替换与 FD4 here-doc；动态 5 个同内容大文件 + 1 个唯一文件，报告 STAT=4|4800000；再用 sha256sum 包装器令带参数批量调用失败，验证逐文件回退仍检出重复，勾选扫描正常完成。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 315、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 418 轮候选：主题 A —— trashList `.tl.brc` 状态传简化；或恢复/清空 `.fout/.ferr` 输出缓冲压缩；或 dupscan `.hmk/.hlst` 临时清单再压缩/其他脚本临时文件与外进程评估；或轮换主题 B/D/F/G。


## Round 418：rm_list 删除路径批量 stat 变量化 + FD3 here-doc，去掉 sz.$$ 临时文件

### 调研

- 规则垃圾删除 worker（`rmListDeleteBody`，scan/trash1 等删除模式）通过 `rmBatchStatHeadSh` 把一次 `stat -c %s -- "$@"` 输出写到 `$ADGOD_RM_TMP/sz.$$`，Shell 读文件数行，随后成功路径 `exec 3<` 逐项消费大小，xargs rm 失败回退还要再次 `exec 3<` 重读；每批多 1 个临时文件创建/写入/两次回读/清理。
- 预估 body 第 393 轮已改成变量直读；删除 body 采用同思路：`stat` 输出经命令替换存 `adgod_sraw`（同时用 stat 退出码判定成功），here-doc 数行对齐；消费与失败回退用 `exec 3<<EOF` 注入大小流，meta.$$ 仍保留（流水线左子壳无法回传计数元数据）。批量 stat 失败或行数不齐仍走原逐文件 stat 回退。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `rmBatchStatHeadSh` 去掉 `adgod_sf`/`sz.$$`，改为 `if adgod_sraw=$(stat -c %s -- "$@" 2>/dev/null); then` + here-doc 数行；仅 stat 成功且行数等于参数数才置 `adgod_bok=1`。
  - `rmListDeleteBody` 成功路径与 xargs 失败回退都用 `exec 3<<EOF\n$adgod_sraw\nEOF\n` 注入 FD3，删除 `exec 3< "$adgod_sf"` 与 `rm -f "$adgod_sf"`，只清理 `meta.$$`。
- `tools/test_cleanup_perf.py`：更新 round391 断言（无 `sz.$$`/`$adgod_sf`，清理仅 meta）；新增 `test_418_rm_list_delete_stats_via_var_heredoc_without_sz_temp`：静态确认变量/FD3 heredoc；动态 6 文件正常删除统计正确；再用 stat 包装器让带 `--` 的批量调用失败，验证逐文件 stat 回退仍正确删除与统计。
- `tools/test_core_logic.py`：round302 源码/生成脚本断言同步新前奏与无 `sz.$$`。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 316、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 419 轮候选：主题 A —— rm_list 删除路径 `meta.$$` 传递压缩（如元数据与候选流合并评估）；或 trashList `.tl.brc`/restore `.fout/.ferr` 压缩；或 dupscan `.hmk/.hlst` 临时清单/其他脚本外进程评估；或轮换主题 B/D/F/G。


## Round 419：sjk 执行版 find 直通 worker，去掉 $T/db 临时文件与 tr/wc 计数

### 调研

- `dbScript`（sjk）执行版先用 `find ... -print0 >> "$L"` 写 `$T/db` 临时清单，再 `adgod_countv "$L"`（内部 `tr -cd '\000' | wc -c`，2 个外进程）统计扫描总数，最后 `xargs ... < "$L"` 读同一文件；一次数据库优化多 1 个临时文件创建/写入/读取/删除与 2 个外进程。
- 改法：`find -print0 2>/dev/null | ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$" xargs ... sh "$SQLITE"` 直接流式进入 worker；worker 在处理一批前记录 `adgod_nt=$#`，结束时把「本批成功数 本批扫描数」写入结果文件第二字段（`adgod_dok nt`），并保持原 `PARTIAL` 输出仅成功时打印；收尾用 shell `read` 一次累计成功数（第一字段）与扫描总数（第二字段），失败项仍计入扫描总数，输出/STAT 口径不变。
- 移除 `adgod_countv` 与 `adgod_sum_count` 在 sjk 脚本中的唯一引用后，两者随按任务裁剪从 sjk 前奏消失，脚本进一步缩小。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`dbScript` 执行版去掉 `L="$T/db"`/`: > "$L"`/`find >> "$L"`/`adgod_countv`/`adgod_sum_count`；改为 `if [ -n "$adgod_bases" ]; then adgod_timeout 30 find ... -print0 2>/dev/null | ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$" xargs ...; fi;` + 内联 `while read` 累计 ok/total；`dbWorker` 增加 `adgod_nt=$#` 与 `0 nt` 计数行（仅 `adgod_nt>0` 写）。
- `tools/test_cleanup_perf.py`：更新 round283（sjk 不再带 `adgod_countv`/`adgod_sum_count`）与 `test_prelude_sum_and_count_helpers_avoid_command_substitution`；新增 `test_419_sjk_streams_find_into_worker_without_db_temp_or_tr_wc`：静态确认无 `$T/db`/countv/sum_count、含流式管道与 `adgod_nt=$#`；动态两个 base 3 个库（其中一个 sqlite3 失败），断言「扫描 3 个库, 优化成功 2 个」/STAT=2|0、find=timeout=1、sqlite3=3、tr/wc=0、无 `.adgod.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 317、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 420 轮候选：主题 A —— trashList `.tl.brc` 状态传递简化；或恢复/清空 `.fout/.ferr` 输出缓冲压缩；或 dupscan `.hmk/.hlst`、rm_list `meta.$$` 传递压缩；或轮换主题 B/D/F/G。


## Round 420：apkclean/thumbclean 的 find 直通 adgod_rm_list stdin 模式，去掉 L 清单临时文件

### 调研

- `apkClean` 与 `thumbClean` 的 find 输出先写 `$T/lst`（L）临时清单，再 `adgod_rm_list "$L" "$R"` 读同一文件；一次清理多 1 个临时文件创建/写入/读取/删除，且 find 未结束时 rm_list 不能开始。thumbclean 还把静态缩略图 find 与缓存目录 find 串联追加写入同一清单。
- 改法：`adgod_rm_list` 在检测到脚本调用 `adgod_rm_list -` 时生成 stdin 模式——`-` 分支用 `exec 3<&0` 接管道并设 `adgod_xr=-r`（空流不启动 worker），文件路径模式仍按原 `xargs -0 -n 256` 行为不变；仅引用 stdin 的脚本才生成这一变体，其余脚本 rm_list 定义逐字节不变，避免脚本体积回归。
- `apkClean` 单次 find 直接管道入 `adgod_rm_list - "$R"`；`thumbClean` 把静态缩略图 find 与缓存目录 find 合入 `{ ...; }` 组后统一管道入 `adgod_rm_list - "$R"`；两者改用 `tmpDirInit + R="$T/res"` 不再预建/读写 L，计数与 STAT 口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `prelude` 根据 consumer 是否包含 `adgod_rm_list - ` 传 `rmStdin`；`preludeCore` 按该标志生成 stdin 支持（`adgod_xr`/FD3）或保持原定义；rm_list 三处 xargs 按标志选择 `$adgod_xr` 与 `<&3`/`< "$adgod_l"`。
  - `apkClean`、`thumbClean` 改用最小临时目录 + 仅 R 文件，find 直通 `adgod_rm_list - "$R"`，去掉 `$L` 清单与重定向。
- `tools/test_cleanup_perf.py`：更新 round211/312 静态断言为管道形式；新增 `test_420_apkclean_and_thumbclean_stream_find_into_rm_list_stdin_without_l_temp`：静态确认两脚本无 L 清单、含 stdin 分支与 `xargs $adgod_xr -0 -n 256`；动态 apkclean 空候选 xargs -r 不启动 sh worker，3 个 apk 统计正确且保持可勾选任务只统计口径；thumbclean 静态缩略图+缓存双路 find 流式进入 rm_list 并实际删除、STAT 与临时目录清理正确。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 318、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 421 轮候选：主题 A —— 其余单次/合并 find 清理任务（logcat/system/app/wx/qq/logfiles）同样直通 rm_list stdin 模式去 L；或 trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 421：logcat/system 的单次 find 直通 adgod_rm_list stdin 模式，去掉 L 临时清单

### 调研

- `logcatScript` 与 `systemCacheScript` 各自只有一次合并 find，却先 `>> "$L"` 写临时清单再 `adgod_rm_list "$L" "$R"` 读取；每次清理多 1 个临时文件创建/写入/读取/删除，且需等 find 全部结束才开始统计/删除。
- 复用第 420 轮的 rm_list stdin 模式（`adgod_rm_list - "$R"`，内部 FD3 接管道并 `xargs -r` 空流不启 worker），两脚本改用 `tmpDirInit + R="$T/res"` 不再创建/读写 L，find 后直接管道入 rm_list；logcat 清缓冲区、预算提示与 tailFiles 统计口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `logcatScript`：`tmpInit` 改 `tmpDirInit + R="$T/res"; : > "$R";`；find 末尾 `>> "$L" 2>/dev/null;` 改 `2>/dev/null | adgod_rm_list - "$R";`，去掉 `adgod_rm_list "$L" "$R"`。
  - `systemCacheScript`：同上改最小临时初始化与 stdin 管道 rm_list。
- `tools/test_cleanup_perf.py`：新增 `test_421_logcat_and_system_stream_find_into_rm_list_stdin_without_l_temp`：静态确认两脚本无 L 赋值/创建/重定向且含 `| adgod_rm_list - "$R";` 与 stdin 分支；动态 system 删除两个旧日志文件 STAT=2|12、有 worker 调用且无临时残留，再跑空候选断言 xargs -r 不启动 sh worker、STAT=0|0。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 319、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 422 轮候选：主题 A —— app/wx/qq/dy 等缓存清理组合同样直通 rm_list stdin 去 L；或 trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 422：app/wx/qq 的 find 合组直通 adgod_rm_list stdin 模式，去掉 L 临时清单

### 调研

- `appCacheScript` 与 `imScript`（wx/qq）仍把 find 输出写入 `$L` 清单再 `adgod_rm_list "$L" "$R"` 读取；app 每次清理多一次 L 文件创建与二次读写，wx/qq 同理，且 app 的两个 base 与 wx 的两路 find 都要等全部结束才开始 worker。
- 复用第 420 轮 rm_list stdin 模式（`adgod_rm_list - "$R"`，FD3 接管道 + `xargs -r` 空流不启 worker）：app 用 `{ for base ...; done; } | adgod_rm_list - "$R"`，wx/qq 用 `{ find; special-find; } | adgod_rm_list - "$R"`，改用 `tmpDirInit + R="$T/res"` 不建 L；预算/停止阈值、包名过滤与计数口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `appCacheScript`：`tmpInit` 改 `tmpDirInit + R="$T/res"; : > "$R";`，去掉 `: > "$L"` 与 `>> "$L"`，for 循环包进 `{ ...; }` 管道入 `adgod_rm_list - "$R"`。
  - `imScript`（wx/qq）：同样改最小临时初始化；包缓存 find 与 wx MicroMsg 特殊 find 合组到 `{ ...; } | adgod_rm_list - "$R"`，去掉 L 清单读写。
- `tools/test_cleanup_perf.py`：更新 round373/374 静态断言为合组管道形式并断言无 `>> "$L"`/`: > "$L"`；新增 `test_422_app_wx_qq_stream_find_into_rm_list_stdin_without_l_temp`：静态确认 app/wx/qq 无 L 清单且含 stdin 分支；动态 app 空候选 xargs -r 不启 sh worker，有缓存跨 base 合组删除 STAT=1|6；wx 普通包缓存+MicroMsg 双路 find 合组删除 STAT=2|7，均无 `.adgod.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 320、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 423 轮候选：主题 A —— dy/video 缓存多 find 循环直通 rm_list stdin 去 L；或 wheel/scan/empty 等仍用 L 的脚本；trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 423：dy 短视频缓存每根 find 直通 adgod_rm_list stdin，去掉 L 清单与 scan_flush 中转

### 调研

- `videoScript` 每个存在的缓存根执行一次有界 find，先 `>> "$L"` 写 L 清单，再 `adgod_scan_flush` 内 `adgod_rm_list "$L" "$R"` 并 `adgod_progress_flush`（额外清空 L）；每次运行多一次 L 文件创建/写入/读取/重置，且单根 find 与 rm_list 串行等待。
- 第 420 轮引入 rm_list stdin 模式（`adgod_rm_list - "$R"`，FD3 接管道 + `xargs -r` 空流不启 worker）：dy 每根 find 直接管道入 rm_list，紧接 `adgod_progress_flush`（stdin 模式下该函数不再 `: > "$L"`，只结算 R 累加 n/b）；改用 `tmpDirInit + R="$T/res"` 不再创建 L，分根预算/首根时钟复用/PARTIAL 进度口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `preludeCore`：`adgod_progress_flush` 末尾的 `: > "$L"` 仅在非 rmStdin 模式生成，rmStdin 脚本不再隐式创建 L。
  - `videoScript`：`tmpInit` 改 `tmpDirInit + R="$T/res"; : > "$R";`；每根 find 改 `-type f -print0 2>/dev/null | adgod_rm_list - "$R"; adgod_progress_flush;`，去掉 L 清单与 `adgod_scan_flush` 调用。
- `tools/test_cleanup_perf.py`：新增 `test_423_video_streams_each_root_find_into_rm_list_stdin_without_l_temp`：静态确认无 L 赋值/创建/重定向、含每根 stdin 管道与 rm_list stdin 分支、不含 `adgod_scan_flush`；动态两根缓存流式删除 STAT=2|30、PARTIAL 累计 2、无 `.adgod.*` 残留。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 321、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 424 轮候选：主题 A —— scan/logfiles 每批 find 直通 rm_list stdin 去 L/scan_flush；empty 文件阶段直通 stdin；junk 清理（含 sort 去重）改流式；或 trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 424：scan/logfiles 每批 find 直通 adgod_rm_list stdin，去掉 L 清单与 scan_flush 中转

### 调研

- `scanScript` 与 `logFilesScript` 通过 `androidDataCacheBatches` 每批（16 根有界）`find ... >> "$L"`，再由 `adgod_scan_flush` 调 `adgod_rm_list "$L" "$R"` 并 `adgod_progress_flush` 清空 L；每批多一次 L 临时文件读写与重定向，批内 find 与 rm_list 无法并行流式衔接。
- 第 420 轮 stdin 模式（`adgod_rm_list - "$R"`，FD3 管道 + `xargs -r` 空流不启 worker）：把 helper 的 redirect 改为 `2>/dev/null | adgod_rm_list - "$R"`、afterFind 改为 `adgod_progress_flush; `；两脚本改用 `tmpDirInit + R="$T/res"` 不再创建 L，进度/预算/PARTIAL 与统计口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `scanScript`：tmpInit 改 tmpDirInit + R 初始化；`androidDataCacheBatches` redirect 改 stdin 管道 rm_list，afterFind 改 `adgod_progress_flush; `，去掉 L 清单与 scan_flush。
  - `logFilesScript`：同上改最小临时初始化与每批 find 直通 rm_list stdin。
- `tools/test_cleanup_perf.py`：更新 round261/263 断言（scan/logfiles 不再含 scan_flush/`>> "$L"`，含 stdin 管道与 progress_flush）；新增 `test_424_scan_and_logfiles_stream_batches_into_rm_list_stdin_without_l_temp` 覆盖静态无 L、scan 流式删除 STAT=2|100、logfiles 通用入口只预估 STAT=2|50 文件保留且无 `.adgod.*` 残留。
- `tools/test_core_logic.py`：round297 断言同步为 `adgod_progress_flush; adgod_an=$(date +%s); set --; fi;`。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 322、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 425 轮候选：主题 A —— empty 文件阶段批次 find 直通 rm_list stdin 去 L；junk 清理（含 sort 去重）改流式；trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 425：empty 文件阶段每批 find 直通 adgod_rm_list stdin，去掉 L 清单

### 调研

- `emptyScript` 文件阶段通过 `androidDataCacheBatches` 每批 16 根有界 find 先 `>> "$L"` 累积，再统一 `adgod_rm_list "$L" "$R"`；需要额外 L 临时文件（创建/写入/读取/删除），且 find 与 rm_list 串行。
- 复用 stdin 模式（`adgod_rm_list - "$R"`，FD3 管道 + `xargs -r` 空流不启 worker）：`androidDataCacheBatches` redirect 改为 `2>/dev/null | adgod_rm_list - "$R"`，每批 find 输出直接流式进入 rm_list，R 追加统计；脚本改用 `tmpDirInit + R="$T/res"; L2="$T/lst2"` 不再创建 L，空目录阶段继续使用 L2 与 rmdir_list，预算/PARTIAL/STAT 口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `emptyScript`：初始化改 `tmpDirInit + R="$T/res"; L2="$T/lst2"; : > "$R"`；文件阶段批次 redirect 改 `2>/dev/null | adgod_rm_list - "$R"`，删除 `adgod_rm_list "$L" "$R"` 调用与 L 清单。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_425_empty_streams_file_batches_into_rm_list_stdin_without_l_temp`：静态确认无 L 赋值/创建/重定向、含 stdin 管道与 stdin 分支、保留 L2；动态两批空文件+空目录删除 STAT=4|0、保留普通文件、无 `.adgod.*` 残留。
  - 更新 `test_empty_script_merges_dir_lists_and_trims_counts_without_tr` 的 xargs 调用数预期（预估/执行各多一次 rm_list probe+worker，共 7，末级 rmdir 1 次、probe 2 次）；`test_round157_rmdir_list_does_not_count_path_replaced_by_file` 的 xargs wrapper 仅在 rmdir worker 调用时模拟目录被替换成文件，保持原验证意图并避免 file-stage probe 提前触发竞态。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 323、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 426 轮候选：主题 A —— junk 清理（junkScript）两次 find 直接管道入 rm_list stdin 并保留 sort 去重语义；trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；或轮换主题 B/D/F/G。


## Round 426：trash1 规则垃圾文件阶段合组 find 直通 rm_list stdin，流式 sort 去重

### 调研

- 规则垃圾清理（trash1）文件阶段两次 find（黑名单根 + Android/data cache glob）先 `>> "$L"` 累积；需要去重时再 `sort -z -u "$L" > lst.u && mv` 落盘中转，最后 `adgod_rm_list "$L" "$R"`；多 L/lst.u 临时文件与两次读写。
- 复用 stdin 模式（`adgod_rm_list - "$R"`）：两次 find 合组 `{ find...; find...; } | [LC_ALL=C sort -z -u |] adgod_rm_list - "$R"`，去重场景由 sort 直接从管道读、写管道，不再落盘 L/lst.u；脚本初始化改 `tmpDirInit + R="$T/res"; L2="$T/lst2"`，空目录阶段继续用 L2/rmdir_list，统计/PARTIAL 口径不变。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashScript` 文件阶段：两次 find 合组直通 stdin rm_list；`needsDedupe` 时在管道中加 `LC_ALL=C sort -z -u |`；去掉 L/lst.u 临时文件读写与 `adgod_rm_list "$L" "$R"`。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_426_trash1_streams_junk_finds_into_rm_list_stdin_without_l_temp`：静态确认无 L、含合组管道/stdin 分支、无重叠不启用 sort、嵌套黑名单流式 sort 去重（两处）；动态嵌套黑名单删除 STAT=2|7 且保留 `.nomedia`、无 `.adgod.*` 残留。
  - 适配旧测试：`test_391`/`test_401` 的 xargs wrapper 仅让内层 `-r -0 -n 256 rm -f --` 失败，验证 worker 按 meta.$$ 逐项回退（PARTIAL=5|20，空目录阶段再删空 bulk 目录共 STAT=6|20）；`test_trash_estimate_whitelist_precomputed_and_parallel` 的并行 xargs 断言改为 stdin 模式前缀 `xargs -r -0 -n 256 -P 4 `。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 324、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 427 轮候选：主题 A —— trashList `.tl.brc`、dupscan `.hmk/.hlst`、rm_list `meta.$$` 压缩；旧日志/缓存类脚本临时文件清理；或轮换主题 B/D/F/G。


## Round 427：sjk 去掉 $T/cnt.$$ 计数文件，worker 计数走 stdout 捕获 + PARTIAL 走 FD3

### 调研

- `dbScript`（sjk 数据库优化）第 419 轮已去掉 `$T/db` 清单，但 worker 仍把每批 `dok nt` 写入 `$T/cnt.$$` 文件，收尾再 `[ -r ]` 读文件逐行累计；每批多一次临时文件追加写与收尾读。
- 改法：外层先 `exec 3>&1` 保留实时输出 FD；用 `adgod_dout=$(find ... | ADGOD_RM_TMP="$T" xargs ... sh -c worker ...)` 捕获 worker 计数行（stdout 仅 `dok nt`），worker 的 `PARTIAL=%s|0` 经继承的 FD3 实时输出；命令替换结束 `exec 3>&-` 后通过 here-doc 读取 `$adgod_dout` 行累计 ok/total。`T` 只保留 `$T/stop` 预算标记职责，无 cnt 临时文件。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `dbScript` 执行版 worker 计数改 stdout，`PARTIAL` 改 `>&3`；外层用 `exec 3>&1; adgod_dout=$(...)` 捕获计数并 here-doc 累计，删除 `ADGOD_RM_RES`/`$T/cnt.$$`。
- `tools/test_cleanup_perf.py`：
  - 新增 `test_427_sjk_streams_worker_counts_without_cnt_temp`：静态断言无 `cnt.$$`/`ADGOD_RM_RES`、含 FD3 捕获结构与计数/ PARTIAL 输出；动态 3 库含 1 失败返回 STAT=2|0、PARTIAL=2|0、无 `cnt*`/`.adgod.*` 残留；预算过期不调用 sqlite3 输出 STAT=0|0。
  - 更新 round419/prelude/round270 等旧断言为无 cnt 文件的新结构（`| ADGOD_RM_TMP="$T" xargs...`、FD3 捕获、stdout 计数）。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 325、code_quality 11（含 SuArgLengthRegressionTest，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98。
- `tools/bench_cleanup.py --repeat 1` 通过；`tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 428 轮候选：主题 A —— dupscan `.hmk/.hlst`、trashList `.tl.brc/.tl.d`、rm_list `meta.$$` 压缩；旧日志/缓存类脚本临时文件清理；或轮换主题 B/D/F/G。


## Round 428: rmdir/mv worker 计数改为 stdout 捕获，去掉 cnt.$$ 临时文件

### 调研

- 参考 fdupes、rmlint 的分阶段/流式处理思路，以及 AOSP toybox `xargs` 的 `-0/-r/-n` 兼容边界；本轮聚焦清理 worker 的短数值结果，不把带 NUL 的路径塞进 shell 变量。
- `rmdir_list` 与 `mv_list` 原先每个 worker 都追加 `$T/cnt.$$`，收尾再逐行回读求和；这会产生批次临时文件和额外磁盘 I/O。
- 改为 worker stdout 只输出计数行，外层命令替换捕获并在 shell 内求和；实时 `PARTIAL` 通过继承的 FD8 输出。`rmdir` 的管道早退回退计数经 FD6 回传，保留失败回退和特殊路径安全。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：删除 `adgod_sum_count` helper；`rmdir_list`/`mv_list` 不再创建或读取 `$T/cnt.$$`，执行/估算计数统一走 stdout 捕获，`PARTIAL` 走 FD8，保留预算、批处理、回退与统计口径。
- `tools/test_cleanup_perf.py`：更新旧断言并新增第 428 轮静态/动态回归，覆盖 260 个目录/文件跨两个 xargs 批次、PARTIAL 合并、rmdir 管道回退、无 `cnt.*` 和无用临时残留。

### 验证

- `tools/test_cleanup_perf.py`：326 tests OK。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 326、code_quality 11（含 `SuArgLengthRegressionTest`，su 脚本 stdin 喂入、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 无测试且正常退出。
- `tools/bench_cleanup.py` 与 `tools/make_icon.py` 通过；`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 429 轮候选：按同一 FD/命令替换模式移除 `rmListDeleteBody` 的 `meta.$$`，保留 NUL 路径管道与逐项回退；dupscan partial hash 预筛放到后续轮次评估。


## Round 429: rm_list 数字 metadata 改走 stdout 捕获，去掉 meta.$$

### 调研

- 参考 fdupes/rmlint 的批量、分阶段处理边界，并审查当前 `rmListDeleteBody`：每个最多 256 路径的 worker 中，`meta.$$` 只保存数字索引和文件大小；路径本身已经通过 NUL 管道传给 `xargs rm`。
- 将短数字元数据留在 shell 命令替换变量中可以去掉每批临时文件写入/回读，同时不把换行、制表符等路径内容放入变量。FD6 在命令替换内部复制 stdout，避免元数据泄漏到用户输出；xargs 失败仍按索引回退逐项删除。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`rmListDeleteBody` 移除 `meta.$$` 文件，批量计数读取捕获的数字行，批量失败时用相同索引和大小逐项回退；空 metadata 不会产生虚假计数，NUL 路径流与预算/进度统计保持原语义。
- `tools/test_cleanup_perf.py`：新增第 429 轮回归，验证 260 项跨两批正常删除、两批 xargs 失败回退、特殊换行/制表符文件名、`.nomedia` 全跳过及无 metadata 临时残留；同步第 220/275/280/391/401/418 轮旧断言。
- `tools/test_core_logic.py`：同步第 302 轮生成脚本结构断言。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 327、code_quality 11（含 `SuArgLengthRegressionTest`，su 脚本 stdin 喂入且 argv 长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7（--check 通过）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 无测试且正常退出。
- `tools/bench_cleanup.py`、`tools/make_icon.py`、`git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本、不发包、不 push。

### 后续

- 第 430 轮候选：继续评估 dupscan 分阶段哈希预筛的实际 I/O/进程成本与 Android 工具兼容性；仅在基准证明净收益后采用。


## Round 430：dupscan 哈希输入改为候选流重放，去掉路径清单与命中标记临时文件

### 调研

- 精读 fdupes（MIT，Adrian Lopez，仓库提交 942e570）的重复识别流程：先按文件大小收窄候选，再以部分签名和完整签名逐级比较；这支持保留现有 size 分组与 SHA-256 正确性边界，本轮没有直接移植其实现。
- 复核 adgod 第 308/417 轮哈希 worker：.hlst.$k 保存合格 NUL 路径、.hmk.$k 保存逐候选命中标志；其后 xargs -0 -n 256 sha256sum -- 批量计算，再用行数与格式检查后按序回填。
- 位置参数累积方案会把所有候选路径塞入 shell argv，长扫描可触发 ARG_MAX，故不采用。改为先数候选行，再按候选文件原顺序流式重放：校验/解码合格路径后直接经 NUL 管道输入有界 xargs；校验失败或哈希输出错位时仍回退原逐文件路径。
- 对 88 个 1.1 MB 稀疏文件做基线/当前交替 7 次测量，dupscan 报告版中位数 181.2 ms / 134.3 ms，勾选扫描 214.6 ms / 215.8 ms。样本波动较大，不能据此宣称稳定速度提升；确认结果摘要一致，后续应在 Android 目标机复测。

### 改动

- app/src/com/adgod/app/Cleaner.java：删除 dup hash worker 的 .hmk/.hlst 两个临时文件；候选顺序重读生成 NUL 路径流，保留 xargs -n 256 限额、批量哈希输出校验、特殊换行路径处理和逐文件回退。
- tools/test_cleanup_perf.py：更新第 417 轮断言；新增第 430 轮 1,032 个大稀疏重复文件回归，覆盖 4 个哈希分片、每片跨两个 xargs 批次、输入总数/参数上限及无哈希清单临时文件。

### 验证

- 串行全部 tools/test_*.py 通过：battery_background 14、cleanup_perf 328、code_quality 11（含 SuArgLengthRegressionTest）、core_logic 75、glass_render ALL PASS、module_installer 7（--check）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；test_common.py 正常退出。
- tools/bench_cleanup.py --repeat 1 通过；tools/make_icon.py 通过；git diff --check 通过。
- fdupes 调研克隆目录和 Python 缓存已清理；未做 Android/真机验收，未改版本、不发包、不 push。

### 后续

- 第 431 轮候选：审查清理引擎的工具探测与兼容回退是否存在重复启动/多余全盘遍历；结合 bench_cleanup.py 找可复现的性能热点，不以单次噪声结果引入退化。


## Round 431：评估重复扫描部分校验和预筛，Shell 原型因进程成本未采用

### 调研

- 精读 rmlint（GPL-3.0-or-later，仓库提交 fd20430）的 duplicate hasher 与选项文档。其“unfinished checksum”与校验和缓存用于提前排除候选、支持后续复扫；实现使用 C 层缓冲读、preadv 和受限线程池，不能直接等同于逐文件启动 Android shell 工具。
- 为验证能否迁移到当前 Shell 引擎，构造 128 个同尺寸 1.1 MB 文件，首个 4 KiB 各不相同；交替测量一次 xargs 批量 sha256sum 全读与每个文件 head -c 4096 | sha256sum 的预筛路径，各 6 次。
- 全量批处理的中位数为 138.8 ms；部分读取方案为 286.2 ms。部分方案还未计入分组、原始路径对齐与重复项完整 SHA-256 的成本，因此在 Shell/Android 工具约束下没有净收益，不接入生产脚本。
- 结论：rmlint 的分阶段思想有参考价值，但其原生缓冲并行和缓存前提不适用于一次性 root shell 清理任务；保留当前有界批量 SHA-256 与完整校验。

### 改动

- 无生产代码变更；本轮为 I 调研/基准轮，避免引入已测得更慢的哈希预筛。

### 验证

- 128 文件基准结果稳定方向：全量批处理 138.8 ms，中位数；部分预筛 286.2 ms，中位数。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 328、code_quality 11（含 `SuArgLengthRegressionTest` 和 su 参数长度检查）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- 清理 rmlint 研究克隆目录和 Python 缓存；Round 431 只新增本文档记录。

### 后续

- 第 432 轮：沿清理引擎工具调用与临时状态审查，选取有端到端基准收益且不会额外增加每文件进程数的改动。


## Round 432：Android/data 清理 find 批次由 16 根调至 32 根

### 调研

- 精读 Toybox 上游（MIT，仓库提交 887dc65）的 find 实现；find_main 对多个起始路径逐个调用 dirtree 遍历，当前 Android 清理脚本的 find "$@" 多根用法与该实现匹配。
- 评估 Android/data 每 16 个 cache/code_cache/files/cache 根执行一组有界 find 与清理 worker 的启动成本。以 128 个应用、每应用 3 个缓存根（共 384 个缓存根，加 1 个公共根）构造同一 synthetic tree，16/32 两种阈值交替运行 7 次。
- 16 根批次中位数 403.5 ms、25 次 find、75 次 xargs；32 根批次中位数 222.2 ms、13 次 find、39 次 xargs；两种结果均为 STAT=384|384。32 根的中位耗时降低约 45%，批处理启动数约减半。
- 64 根批次虽更快，但每次 find 的工作量和触及 10 秒单批超时的风险更高；本轮采用更保守的 32，并保留现有单批 10 秒超时、总预算与增量结果行为。勾选扫描使用另一条实现，仍保持 16 根批次。

### 改动

- app/src/com/adgod/app/Cleaner.java：androidDataCacheBatches 以 32 个根触发有界 find，更新 scan/empty 说明；其它选择扫描批次不变。
- tools/test_cleanup_perf.py：新增第 432 轮 193 根回归，验证删除 192 个文件、7 次 find 与 21 次 xargs；更新扫描预算和 logfiles 批次边界测试。
- tools/test_core_logic.py：同步 Android/data 批次阈值结构断言。

### 验证

- 串行全部 tools/test_*.py 通过：battery_background 14、cleanup_perf 329、code_quality 11（含 SuArgLengthRegressionTest 和 su 参数长度检查）、core_logic 75、glass_render ALL PASS、module_installer 7（--check）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；test_common.py 正常退出。
- tools/bench_cleanup.py --repeat 1、tools/make_icon.py、git diff --check 通过。
- Toybox 研究克隆和 Python 缓存已清理；未做 Android/真机验证，未改版本、不发包、不 push。

### 后续

- 第 433 轮：继续用真实生成脚本的基准审查清理引擎批处理边界，优先寻找能降低调用数且保持单批响应上限的热点。


## Round 433：勾选 logfiles 扫描的缓存根批次由 16 调至 32

### 调研

- 复核 Toybox 上游（MIT，提交 887dc65）的 find/xargs 实现：find 对多个起始路径逐个遍历；xargs 的 -0 保留 NUL 路径边界，-n 限制每次 worker 收到的参数数目。现有下游 xargs 仍保持单次 -n 256 worker 输入，本轮只减少上游 find 批次数。
- 用 128 个应用、每个 3 个缓存根（384 个匹配文件，另有 Download 起始根）构造勾选 logfiles 基准，16 与 32 两种上限交替各 7 次。16 根中位数 237.2 ms、26 次 find（含一次能力探测）；32 根中位数 211.4 ms、14 次 find；两者 xargs 均一次，归一化候选输出摘要均为 079fd4bef50d。
- 32 根批次中位数降低约 11%；批后继续沿同一条记录管道进入一个 bounded xargs worker。保留每次 find 10 秒超时，避免更大批次加重单批延迟。

### 改动

- app/src/com/adgod/app/Cleaner.java：selectionAndroidDataCacheScan 每 32 个缓存根启动带超时 find；其它选择扫描和 xargs -n 256 均不变。
- tools/test_cleanup_perf.py：新增第 433 轮勾选 logfiles 回归，以 192 个缓存根验证 6 批扫描、1 次能力探测、单个下游 xargs 和完整候选输出。

### 验证

- 串行全部 tools/test_*.py 通过：battery_background 14、cleanup_perf 330、code_quality 11（含 SuArgLengthRegressionTest 与 su 参数长度检查）、core_logic 75、glass_render ALL PASS、module_installer 7（--check）、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；test_common.py 正常退出。
- tools/bench_cleanup.py --repeat 1、tools/make_icon.py、git diff --check 通过。
- Toybox 研究克隆和 Python 缓存已清理；未做 Android/真机验证，未改版本、不发包、不 push。

### 后续

- 第 434 轮：继续检查清理引擎分批扫描的截止时间与临时状态开销，先量化热点，再决定是否复用或删减状态文件。


## Round 434：多批清理扫描复用一次 xargs -P 能力探测

### 调研

- 精读 Toybox（0BSD，提交 `887dc65`）`toys/posix/xargs.c`：`-P` 是显式并行参数，默认并行数为 1；现有探测 `xargs -P 1 true` 用于判断设备实现是否接受 `-P`，应保留兼容回退，但不必在每个扫描批次重复启动。
- 第 432 轮 192 个 Android/data 候选按 32 根分 6 批；原 `adgod_rm_list` 在每批管道子 shell 中各探测一次 `xargs -P`。通过调用包装器核对，同一任务有 6 次相同能力探测；把探测移到生成脚本的父 shell 前奏后降为 1 次，删除/统计结果仍为 `STAT=192|192`，总 xargs 调用由 21 次降至 15 次。
- 继续保留 `ADGOD_XARGS_P` 环境覆盖：调用方已传入 `0`/`1` 时不再探测；默认结果导出给后续 find 管道子 shell。回收站脚本不使用该并行分支，不做额外探测。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：只有实际引用 `adgod_rm_list` 的非回收站脚本才在前奏探测并导出 `ADGOD_XARGS_P`；worker 只读取缓存结果来决定是否传 `-P 4`。
- `tools/test_cleanup_perf.py`：新增第 434 轮真实生成 scan 脚本回归，覆盖 192 项/6 批、单次探测、外部强制串行覆盖；更新第 432 轮 xargs 总调用断言 21→15。
- 调研参考 Toybox 上游实现，不复制其代码。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 331、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1` 和 `tools/make_icon.py` 通过；`git diff --check` 通过。
- Toybox 调研克隆与 Python 缓存已清理；未做 Android/真机验证，未改版本、不发包、不 push。

### 后续

- 第 435 轮：继续审查清理脚本中只依赖任务固定能力的探测/初始化，验证多任务批量脚本能否复用结果，同时检查探测失败和环境覆盖边界。


## Round 435：一键批量清理跨任务复用 xargs 能力探测

### 调研

- 复核 Toybox（0BSD，提交 `887dc65`）`toys/posix/xargs.c`：`-0` 使用 NUL 参数边界、`-n` 限定每个执行块参数数量，`-P` 明确设置并行进程数且默认值为 1；与 adgod 继续使用 NUL 输入和 `-n 256`、只缓存 `-P` 支持性探测的方案一致。
- 检查 `batchScriptFor`/`runAllScript` 的共享前奏和每任务子 shell：共享前奏导出的 `ADGOD_XARGS_P` 会传给 `scan`、`logcat` 等各任务，而在 worker 内探测会因每个任务各自运行在子 shell 中而重复。
- 为 `scan` 与 `logcat` 建立各自命中的隔离文件树。当前合并脚本确认两个任务都完成文件删除、全批只调用一次 `xargs -P 1 true`；原先按每次 `adgod_rm_list` 探测时，这两个任务分别触发探测。

### 改动

- 无生产代码变更。本轮在 `tools/test_cleanup_perf.py` 增加第 435 轮批量脚本动态回归，固定跨任务共享探测和两个任务清理结果。
- 调研参考 Toybox 上游实现，不复制代码。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 332、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1` 和 `tools/make_icon.py` 通过；Toybox 调研克隆与 Python 缓存已清理。
- 未做 Android/真机验证，未改版本、不发包、不 push。

### 后续

- 第 436 轮：基于真实脚本审查 stat/find 工具能力探测的调用边界，优先评估可跨任务复用但不会掩盖运行时工具变化的探测结果。


## Round 436：勾选日志扫描缓存根批次由 32 调至 64

### 调研

- 复核 Toybox（0BSD，提交 `887dc65`）`toys/posix/find.c` 的 `find_main()`：多个起始路径由同一次 `find` 的 root loop 依次遍历；把根目录分组增大能减少 find/timeout 启动数，但每批仍要遍历其下的全部目录项，因此保留 10 秒单批超时作为响应上限。
- 对真实生成的 `scanlist logfiles` 脚本构造 384 个 cache/code_cache/files/cache 根、每根 1 个匹配文件，交错测 16/32/64 根各 7 次。中位数分别为 272.2/201.8/160.6 ms；find 批次数分别为 24/12/6，另各有 1 次 `-printf` 能力探测，384 项输出完全相同。
- 再给每个根添加 100 个不匹配文件（总计约 38,400 个遍历文件），交错测 32/64 根各 3 次。中位数为 512.4/405.1 ms，最慢样本 543.6/462.2 ms；两者仍输出相同 384 个候选，find 批次数仍为 12/6。64 根批次的中位耗时再降约 21%。这些是宿主合成树结果，不能替代 Android/FUSE 真机测量。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`selectionAndroidDataCacheScan` 每 64 个根启动一次带 10 秒超时的 find，候选协议、单个下游有界 xargs worker 和失败标记保持不变。
- `tools/test_cleanup_perf.py`：新增第 436 轮 192 根回归，确认 64 根阈值下运行 3 批、能力探测 1 次、192 个候选无遗漏。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 332、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1` 和 `tools/make_icon.py` 通过；Toybox 调研克隆与 Python 缓存已清理。
- 未做 Android/真机验收，未改版本、不发包、不 push。

### 后续

- 第 437 轮：继续审查 Android/data 扫描中批次大小、下游 worker 和单批 deadline 的联动，重点寻找高文件数/低命中率下仍可验证的进程或目录遍历开销。


## Round 437：Android/data 清理批次由 32 根调至 64

### 调研

- 复用 Toybox（0BSD，提交 `887dc65`）`find_main()` 多 root loop 调研，并用真实生成的 `scan` 脚本测量主清理路径。构造 384 个 cache/code_cache/files/cache 根，每根 100 个不匹配 `.bin` 文件和 1 个匹配 `.tmp` 文件，16/32/64 根阈值交错各 7 次。
- 16/32/64 的中位耗时分别为 523.3/387.3/298.0 ms，最慢样本分别为 750.4/403.7/675.0 ms；每种均完整删除 `STAT=384|1536`。find/xargs 调用数分别为 25/51、13/27、7/15。64 根比 32 根少 6 次 find、12 次 xargs，中位耗时降低约 23%；最大合成样本耗时仍低于现有每次 find 10 秒超时。
- 批次更大仍会增加每次 find 的路径/目录项工作量，保留单批 10 秒超时和 70 秒总预算；合成宿主测试不能替代 Android/FUSE 真机测量。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：`androidDataCacheBatches` 按 64 根执行有界 find，应用于 scan、empty、logFiles 等共用入口；deadline 检查、批后刷新、增量统计及 stdin 清理管道不变。
- `tools/test_cleanup_perf.py`：新增第 437 轮 192 缓存根 scan 回归，验证 3 个缓存批次、共 4 次 find、9 次 xargs 与 `STAT=192|192`；同步 partial deadline 和跨批日志测试的边界 fixture。
- `tools/test_core_logic.py`：将 Android/data 批次 deadline 结构契约更新为 64 根。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 332、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1` 和 `tools/make_icon.py` 通过；Toybox 调研克隆与 Python 缓存已清理。
- 未做 Android/真机验收，未改版本、不发包、不 push。

### 后续

- 第 438 轮：在 64 根上限下继续验证高命中率目录的 worker 分块与总预算交互，评估是否需要按候选规模自适应拆批，避免单批候选过多时延迟增大。


## Round 438：高命中率下验证 Android/data 64 根批次，无需自适应拆批

### 调研

- 精读 Toybox（0BSD，提交 `887dc65`）`toys/posix/xargs.c`：`-n` 限定每个 worker 的参数数，`-P` 限定同时运行的 worker 数。上游 find 根目录分组变化不会放大每个 worker 的 256 项参数上限；高命中率时总 worker 数仍由候选文件数量决定。
- 用真实 `scan` 脚本构造 384 个缓存根、每根 100 个待删 `.tmp` 文件（38,400 个候选），交错测 32/64 根各 3 次。两者均输出 `STAT=38400|38400`；32 根中位数/最大值 3,100.9/3,398.0 ms，64 根 2,794.1/3,122.0 ms，64 根中位数约快 10%。
- 32/64 根下外层 `xargs -n 256` worker 数分别 13/7，内层 rm xargs 数分别 157/151；减少的 driver/worker 启动仍带来收益，高命中率下收益小于低命中率结果。每批 10 秒 find 超时及总预算保持有效，无需再加候选规模预扫描或自适应分支。

### 改动

- 无生产代码变更。本轮为 Toybox xargs 分块行为对照与高命中率基准，记录 64 根批次在密集命中负载下的收益和边界。
- 未复制 Toybox 代码。

### 验证

- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 332、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；Toybox 调研克隆与 Python 缓存已清理。
- 未做 Android/真机验收，未改版本、不发包、不 push。

### 后续

- 第 439 轮：检查清理 worker 在 256 项批次中的元数据/预算守卫成本，寻找能在高命中率下减少每个 worker 固定开销、又保留逐文件失败回退的改进。


## Round 439：评估 rm_list 256/512 项批次，长路径/字节上限下保留 256

### 调研

- 精读 Toybox（0BSD，提交 `887dc65`）`toys/posix/xargs.c`：默认命令字节上限按 `_SC_ARG_MAX - environ_bytes() - 4096` 计算，即使增大 `-n`，xargs 仍会先按参数字节拆批；`-n` 限的是参数数量，不能代替字节上限。
- 38,400 个短路径高命中候选上交错测外层删除批次 256/512 各 4 次：中位数 4,019.1/3,422.3 ms；外层 sh/stat/rm 批次数均由 151 降到 79，结果都是 `STAT=38400|38400`。此负载下 512 有明显收益。
- 再测 19,200 个约 439 字节长路径候选，并通过 xargs 包装器将 `-s` 压到 64 KiB，交错测 256/512 各 3 次。两种上限都被字节限制拆成相同的 168 个 worker，最大每 worker 118 项；中位数为 3,857.1/4,078.1 ms，峰值进程树 RSS 为 38,716/38,936 KiB，512 没有收益且样本略慢。
- 临时 512 原型的边界回归：520 个约 439 字节路径在 `-s 65536` 下分 4 个 worker（最多 142 项），正确得到 `STAT=520|520`；让首个大批量 stat 返回短一行后，逐文件回退正确完成（513 次包装器记录的 stat）；让两个 256 项 rm 批量命令失败后逐文件回退正确完成（2 次批量失败、0 个残留）。没有将原型写入生产或测试文件。
- 512 在短路径样本收益可观，但长路径/小字节预算环境无法减少 worker，端到端延迟与内存也没有改善。当前 256 已有完整逐项失败回退，缺少跨设备稳定收益证据，不提高参数上限。

### 改动

- 无生产代码变更；本轮只记录不同路径长度和字节预算下的批次/进程/延迟/RSS 数据及回退验证。
- 调研参考 Toybox 上游行为，不复制代码。

### 验证

- 临时 512 原型通过长路径 `ARG_MAX` 字节拆批、批量 stat 错位回退和批量 rm 失败回退检查。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 332、code_quality 11（含 `SuArgLengthRegressionTest`，脚本经 stdin 喂入 su 且参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 和 `git diff --check` 通过；Python 缓存与临时测试目录已清理。
- 未改版本、不发包、不 push。

### 后续

- 第 440 轮：基于现有 256 项 worker 审查 rm_list 的批量 stat 输出/命令替换缓冲成本，寻找能减少临时内存或 shell 回读工作且保持错位检测与逐项回退的做法。


## Round 440：删除 worker 成功路径消费汇总，跳过逐项元数据回读

### 调研

- 检查 SD Maid SE（GPL-3.0，HEAD `066df15`）的 `DirectLocalWalker` / `SwiperScanner`：目录项惰性枚举并限制并发；检查 BleachBit（GPL-3.0-or-later，HEAD `80b3291`）的扫描缓存策略：只缓存完整遍历结果。当前清理路径已经由 find/xargs 流式处理，本轮不引入树状物化或跨任务缓存，也未复制代码。
- 审查 `rmListDeleteBody` 的管道边界：路径 producer 位于 `xargs rm` 管道左侧子 shell，不能把 producer 的 shell 计数变量直接读回外层。保留逐项 `索引 大小` 元数据，并让 producer 在 FD6 末尾补一条计数/字节汇总；成功路径只解析尾部汇总，汇总缺失或不合法时改走既有逐项索引回退。
- 用最终生成的 `scan` 脚本对 4096 个 1–17 字节 `.tmp` 文件交错测量 7 次 baseline/current。全部样本输出同为 `STAT=4096|36856`、删除 4096 项且无残留；baseline 中位数 395.48 ms，current 中位数 355.99 ms（宿主合成树降低约 10%）。样本有明显波动；该结果只反映当前宿主与合成树，不代表 Android/FUSE 真机收益。

### 改动

- `Cleaner.java` `rmListDeleteBody`：producer 写逐项 metadata 时累加 worker 汇总并经 FD6 写出；成功路径直接加汇总，不再逐项 read；xargs 失败或汇总缺失/非法时都走逐项索引映射与逐文件 rm 回退。
- `tools/test_cleanup_perf.py`：更新 Round 429 元数据契约断言，增加 Round 440 的 257 项（跨 256 项 worker 边界）动态回归，并覆盖含空白、反斜线和换行的文件名。

### 验证

- 目标回归 `test_429_rm_list_captures_numeric_metadata_without_meta_temp` 与 Round 440 新测试通过；Round 429 同时验证 260 项批量 xargs 失败后逐项恢复并保持统计正确。
- 串行执行全部 `tools/*.py` 通过：battery_background 14、cleanup_perf 333、code_quality 11（含 `SuArgLengthRegressionTest` 2 项）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；bench/测试临时目录已自动清理，Python 缓存已删除。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 441 轮：继续审查清理引擎中成功路径是否仍保留失败恢复专用输出，优先测量 trash purge 与 restore 汇总输出的临时文件/回读成本；保留逐项失败恢复与 su stdin 回归。

## Round 441：恢复分片并发窗口 4 -> 8，1024 项以内单轮完成

### 调研

- 复用 round 441 半成品基准 `scratch_bench_441.py`（600 项回收站夹具，追踪 awk/cat/rm/du/xargs/base64/sh 调用计数与输出摘要）审查 `trashrestore` 与 `trashempty` 的快路径。600 项恢复 692 ms，进程计数 `awk=2 cat=7 rm=9 xargs=5 base64=6 sh=5`；清空 177 ms，`awk=3 cat=2 rm=8 du=3 xargs=3 base64=2 sh=3`。
- 逐进程包裹计时（宿主 4 核，负载约 3）：恢复的绝对大头仍是每项一次 `mv`（600 次），编排层里第二遍 awk 约 13 ms、7 次 `cat` 约 12 ms、`rm` 9 次约 15 ms；清空的 3 次 awk 约 25 ms。因此本轮先处理恢复分片调度：`chunkv=128` 决定分片数，原并发窗口固定 4 且每轮以 `wait` 作栅栏，600 项 = 5 片要跑两轮（第 2 轮只剩 88 项的尾片串行），1200 项 = 10 片要跑 4 轮（4+4+2），尾轮空转。
- 宿主交错基准（同夹具、随机交替版本、每项 512 字节以内短路径）：限制 8 相对 4，600 项中位数 991/1104 ms，1200 项 1751/1991 ms；限制 16 的 1200 项 1501 ms，但会允许最多 16 条 `base64|tr|xargs|sh` 管线同时跑，按主流 8 核设备取 8 作为参数上限。`chunkv=64`（更多更小分片）反而从 898 ms 恶化到 3310 ms，分片固定开销明显，保持 128。
- 关于上一轮遗留问题「成功路径是否还保留失败恢复专用输出」：`fout`/`ferr`/`pout` 是第 415 轮回归显式要求的失败恢复契约——注入「第二遍 awk 完整写完再返回失败」时必须丢弃已写文案、截断 next/purge 后回退且结果不重复，所以这三个临时文件不能为了少两次 `cat` 改成直写 stdout；同理 `fres` 的 `cat` 合并本轮未动，另立后续轮处理。

### 改动

- `Cleaner.java` `adgod_consume_index` 恢复快路径：分片并发窗口 `while [ "$adgod_cj" -lt 4 ]` 改为 `-lt 8`，分片大小、`xargs -0 -n 512`、worker、等待栅栏与按序 `cat` 合并均不变；仅改调度参数。
- `tools/test_cleanup_perf.py`：新增第 441 轮回归 `test_round441_restore_chunk_window_eight_runs_nine_chunks_in_order`：静态断言恢复脚本窗口为 8 且清空脚本不含 `adgod_cj`；动态跑 1025 条（9 个 128 分片，跨两个窗口、尾片 1 项）含缺失对象与中文目录，断言逐行文案顺序、索引保留、文件状态、9 次 `base64 -d` 且无 `.work.*` 残留。

### 验证

- 目标回归：第 441 轮新增测试与第 260 轮分片测试均通过（2 tests OK，4.9 s）。
- 本机交错 A/B（`HEAD` 编译基线 vs 当前 Cleaner，600 项 8 轮 / 1200 项 6 轮）：恢复中位数 1185 -> 1095 ms（-7.6%），1200 项 2852 -> 2223 ms（-22.0%）；`scratch_bench_441.py` 输出摘要与调用计数两版一致（`out=dd93be0769`）。宿主 4 核且负载 3.6-4.8，样本波动大，该结果只反映当前宿主合成夹具，不代表 Android/FUSE 真机收益。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 334、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 442 轮：恢复快路径分片结果改由第二遍 awk 直接按 `fres.0..N-1` 读取，去掉成功路径的 `cat "$adgod_fres.$i" >> "$adgod_fres"` 逐片合并（失败回退分支仍按序合并），保持第 415 轮失败不重复契约。

## Round 442：恢复第二遍 awk 直接读分片，成功路径去掉逐片 cat 合并

### 调研

- 第 441 轮测量后 `trashrestore` 600 项仍有 `cat=7`：5 次是 `cat "$adgod_fres.$adgod_ci" >> "$adgod_fres"` 把分片结果拼成整份 `fres`，随后第二遍 awk 再把整份读进内存；等于成功路径多写一遍 N 行、多读一遍 N 行，并多 N 个 cat 外进程（分片数随条目线性增长，1500 项为 12 次）。
- 第二遍 awk 已得知分片数 `adgod_chunks`，可直接按序 `getline < (fres "." c)` 读 `fres.0..N-1`；行数 `need` 校验保持不变（任一文件缺失/短行仍 `exit 3` 走完整慢速回退）。失败回退分支（awk 失败或 `awk_ok != 1`）仍需要整份 `fres` 供 shell `read`，所以合并只在回退分支执行，分片文件改在「第二遍 awk 或回退分支都结束」后的单点删除。
- 保留第 415 轮契约（第二遍 awk 完整写完再返回失败不得重复输出）与第 258/412 轮脚本断言不变；分片删除推迟到合并/读取之后，确保回退时 `fres.0..N-1` 仍完整。

### 改动

- `Cleaner.java` `adgod_consume_index` 恢复快路径：删除分片合并 `cat` 循环与提前的 `rm -f "$adgod_fb64.$i" "$adgod_fres.$i"`；`adgod_cok=1` 时直接 `adgod_fast=1`。第二遍 awk 调用追加 `-v chunks="$adgod_chunks"`；回退分支开头先按序 `cat` 合并 `fres`；分片 `rm` 循环移到 `if [ "$adgod_awk_ok" != 1 ]` 分支之后的汇合点。
- `Cleaner.java` `restoreSecondPassAwkScript()`：`BEGIN` 在 `chunks + 0 > 0` 时按 `fres "." c` 顺序读满 `rs`，否则保留读整份 `fres` 的旧分支。
- `tools/test_cleanup_perf.py`：新增第 442 轮回归 `test_round442_restore_second_pass_reads_chunks_directly_without_concat`：静态断言 `-v need=... -v chunks=...`、awk 分片读分支、合并循环只在回退分支之后出现一次；动态 300 项（3 分片）成功恢复断言 `cat` 调用恰好 2 次（fout/ferr）且无 `.fres.` 参数；再用「真 awk 跑完再 exit 1」包装器验证回退仍按序合并 3 个分片、300 行不重复且无 `.work.*` 残留。

### 验证

- 目标回归：第 442、441、260、258、415 轮测试全部通过（4 + 1 tests OK）。
- 本机 `scratch_bench` 交错对比 `HEAD`（第 441 轮）与当前编译：600 项 `cat=7 -> 2`、1500 项 `cat=14 -> 2`，其余调用计数（awk/xargs/base64/sh/rm/du）与输出摘要 `out=dd93be0769` 一致；中位数 600 项 689 -> 626 ms（-9.1%），1500 项 1932 -> 1940 ms（+0.4%，噪声内）。宿主 4 核、负载 4.5-4.8，结论只反映当前宿主合成夹具。
- 恢复脚本体积 29882 -> 30007 字节（上限 31400）；`trashempty` 未变（31181）。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 335、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 443 轮：同路径继续压缩——恢复第二遍 awk 现在读分片后仍在 BEGIN 里把整份结果读进 `rs` 数组，评估改为流式按需读取（保持 `need` 行数校验与失败回退），或转去 `trashempty` 的 `pout`/`ferr` 与 `.purge.m` 写出/回读成本（需守第 415 轮不重复契约）。

## Round 443：purge 汇总 awk 校验 du 行数，去掉两遍 shell 逐行计数循环

### 调研

- 用分段标记给 `trashempty` 600 项夹具计时（宿主 4 核，负载约 4）：锁+小索引检查+临时 fd 初始化约 9 ms，预扫描+删除 worker 约 34 ms，第二遍 awk 约 6 ms，purge 阶段约 66 ms；其中 `xargs du -sb` 约 9 ms、`xargs rm -rf` 约 18 ms、合并 awk 约 7.5 ms，而 `while IFS= read ... done <<EOF` 对 600 行 du 输出逐行计数就占了约 32 ms（dash 下 here-doc 读取逐行 fork/subshell 成本高，且条目数线性增长；2000 项时更明显）。这是第 404 轮为去掉 `.purge.s` 引入的两段计数循环（主 du 与回退 du 各一段）。
- 同类先例：`trashListScript` 第 341/416 轮已把行数校验并入格式 awk（`if (nrec > 0 && ns != nrec) exit 3` + FD3 here-doc 重试 `xargs -0 -n 256 sh -c worker`），不再由壳计数。purge 汇总 awk 本来就把 `sfile` 的 du 大小流行读入 `sz[]` 且按 `purge.m` 逐行消费，可在 `BEGIN` 里直接校验 `ns == need`（`need=adgod_pn`，即 `purge.m` 写入时自增的条目数）。
- 校验必须在批量 `rm -rf` 之前（删除后无法再算大小），因此把汇总 awk 提前到 rm 之前：awk 失败/行数不符时已写的 `pout` 丢弃，回退分支重打文案——与第 415 轮「第二遍 awk 完整写完再失败不得重复输出」的契约一致；awk 返回 3 先重跑 `purgeSizeWorker` 逐项 du 再重试一次，仍不齐则走原逐项 rm 回退；awk 其它失败（如 exit 1）按旧口径仍用已有大小流走仅输出回退。

### 改动

- `Cleaner.java` `adgod_consume_index` purge 段：删除两段 `adgod_psn` 逐行计数循环；新增 `adgod_purge_fmt()` 壳函数（与 `adgod_tl_fmt` 同写法，`-v sfile="/proc/self/fd/3" -v outf="$adgod_pout" -v need="$adgod_pn"`），经 FD3 here-doc 读大小流；`adgod_frc=3` 时用 `purgeSizeWorker` 重新 du 再重试一次；`adgod_sz_ok=1` 才在批量 rm 成功后加汇总并 `cat pout`，否则走既有逐项回退（并在两个分支都清理 `pout`）。
- `Cleaner.java` `purgeOutputAwkScript()`：`BEGIN` 读 `sfile` 后增加 `if (ns != need + 0) exit 3`。
- `tools/test_cleanup_perf.py`：更新第 241 轮对旧 `adgod_psn` 计数循环的断言为第 443 轮 awk 校验契约；新增 `test_round443_purge_validates_du_count_in_awk_and_retries_before_rm`：静态断言无 `adgod_psn`/无计数 here-doc、`adgod_purge_fmt` 带 `-v need`、awk 校验先于批量 rm；动态 40 项正常路径断言仅 1 次 `-v sfile=` 汇总 awk；再让批量 `du -sb` 丢输出（多参数调用直接 exit 0），断言汇总 awk 被调用 2 次、`du` 逐项回退 >40 次、40 项全部删除且 `STAT=40|<总大小>` 正确、无 `.work.*` 残留。

### 验证

- 目标回归：第 443、241、258、259、389、404、415 轮与相关 trash 测试通过。
- 本机交错 A/B（`HEAD` 编译基线 vs 当前，随机交替）：600 项 10 轮中位数 314 -> 233 ms（-25.8%），2000 项 5 轮 810 -> 566 ms（-30.1%）；调用计数 `awk=3 cat=2 rm=8 du=3 xargs=3 base64=2 sh=3`、输出摘要 `out=1dbc1a82c8` 与基线一致；600 项夹具 4 轮 `scratch_bench` 对比也是 `410.1 -> 260.9 ms`。宿主 4 核、负载 4-7.4，数值只代表该宿主合成夹具。
- `trashempty` 脚本体积 31181 -> 31201 字节（上限 32500）；`trashrestore` 未变（30007）。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 336、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 444 轮：同路径继续看 `trashrestore` 的 `tr` 挤压 NUL 是否必要，或 `trashempty`/`trashrestore` 第二遍 awk 的 `fres` 读取（delete 路径仍是整份 `fres` 文件 + `getline`），也可转向 `trashListScript` 或 `dupscan` 的剩余固定开销。

## Round 444：purge 输出改走命令替换变量，去掉 .pout 临时文件与 cat/rm

### 调研

- 复用 600 项回收站清空夹具分段计时：purge 阶段 `adgod_purge_fmt` 把逐项“已永久删除”文案写入 `.work.$$.pout`，随后 shell 再 `cat pout` 并 `rm -f pout`，成功路径多出临时文件创建/写入/回读/删除与两个外进程（cat、rm）；第 415 轮要求 awk 完整输出后失败不得重复打印，因此不能直写 stdout，但可以用命令替换把输出捕获到 shell 变量，仅在 awk 结果与末尾 `n|b` 汇总都合法时再 `printf` 输出，失败时整段变量丢弃。
- 用工具包装器实测 600 项清空：基线外进程计数 `cat=2 rm=8 awk=3 du=3 base64=2 tr=1`，其中一次 cat 为 `.pout`；改造后 `cat=1 rm=7` 且 cat 只剩 `.ferr`，索引目录不再创建 `.pout`。
- 交错 A/B（`HEAD` vs 当前，15 轮 600 项 / 7 轮 2000 项）：600 项中位数 188.2 -> 185.0 ms，2000 项 421.5 -> 436.5 ms；宿主负载波动明显，墙钟差异在噪声内，但外进程与临时文件名确定减少，输出摘要完全一致（600 项 `2eb4505d85`、2000 项 `2730b89c71`）。该结果只反映当前宿主合成夹具，不代表 Android/FUSE 真机收益。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `purgeOutputAwkScript`：去掉 `outf` 参数与文件写入，逐项文案与 `END` 的 `n|b` 汇总同写 stdout。
  - `adgod_consume_index` purge 段：去掉 `adgod_pout` 变量、`: > pout`、全部 `rm -f pout`；`adgod_purge_fmt` 改为 `-v sfile="/proc/self/fd/3" -v need="$adgod_pn"`；主调用与 du 重试调用都用 `if adgod_pout_all=$(...)` 捕获输出与退出码；`adgod_psum` 取最后一行，`adgod_pout_body` 取前面文案，数字校验通过且批量 rm 成功才累加统计并 `printf '%s\n' "$adgod_pout_body"`（空文案跳过）；awk 失败/输出不完整时丢弃变量，保留原 shell 回退输出路径。
  - `cleanupWorkFn` 的清空/删除清单去掉 `.work.$$.pout`。
- `tools/test_cleanup_perf.py`：
  - 更新第 259/290/404/414/443 轮静态断言（无 pout 临时文件，purge awk 标识改 `-v sfile=`）。
  - 新增 `test_round444_purge_output_via_var_without_pout_temp_or_cat`：静态确认变量捕获与拆分；动态验证正常 40 项无 `.pout` 调用/残留、awk 输出部分文案后失败不泄漏伪造文案且壳回退完整输出、awk 完整输出后 exit 1 仍只输出一次不重复。

### 验证

- 目标回归：第 444、259、404、414、415、443、290、228、399 轮测试全部通过。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 337、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；临时基准脚本、回归日志与 Python 缓存已清理。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 445 轮：沿同一路径把 `trashempty` 删除快路径的索引预扫描从“写 `.fb64` 再解码 worker”改为 awk stdout 直接流入 `base64 -d/tr/xargs deleteWorker` 的流式管道（仍保留 `.brc` 退出码与行数/回退契约），去掉整份 `.fb64` 临时文件的写入与回读。

## Round 445：删除快路径索引预扫描改为流式管道，去掉 .fb64 临时文件

### 调研

- 第 444 轮后 `trashempty` 删除快路径仍分两段：预扫描 awk 把整份索引的 base64 文本写入 `.work.$$.fb64`，随后 shell 再启动 `base64 -d < .fb64 | tr | xargs deleteWorker` 读回并生成 `fres`，第二遍 awk 再读 `fres` 与索引写 `purge.m`/`purge.r`。`.fb64` 是整份索引的临时中转文件，先写满再读回，无法让 awk 编码、base64 解码与 worker 校验流水并行，还要在成功/失败/清理清单里维护。
- 同路径先例：`trashListScript` 第 340/404 轮已把列表预扫描 awk 的 stdout 直接流入 `base64 -d/tr/xargs`。删除快路径可以复用同一形态，同时保留勾选路径（`marksf`）与慢速回退；新状态文件 `.work.$$.fbrc` 汇总 `S n|bad` 以及 awk/base64 的 `A`/`B` 退出码，任一行缺失、重复或非 0 即丢弃流式结果回退慢速逐条循环。
- 关键约束：索引锁使用 shell FD9（`exec 9>> lock` + `flock`），状态文件必须改用当时空闲的 FD5，避免覆盖 FD9 提前释放锁；慢速回退读取 `fres` 的 `exec 5<` 只发生在状态文件关闭之后，不冲突。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `trashConsumeCore` 增加 `streamDelete = delete && !restore`，仅对 `trashempty` 走新分支；`trashrestore` 保留分片 `.fb64.N` 并发路径不动。
  - 删除快路径预扫描改为 `awk ... -v out="/proc/self/fd/1" -v sumf="/proc/self/fd/5" ... | { base64 -d; printf 'B%s\n' "$?" >&5; } | tr -s '\000' '\000' | xargs -0 -n 512 deleteWorker > fres`；awk 结束后写 `A%s`，状态文件以 `exec 5>> .fbrc` 打开并由 shell 逐行校验 `S`/`A`/`B`。
  - `consumeDecodeAwkScript` 的 `END` 改为 `if (sumf != "") print "S" n "|" bad >> sumf; else print n "|" bad`，恢复路径不传 `sumf` 时仍输出到 stdout。
  - 快路径判定改为 `adgod_pre_ok=1 && adgod_dstream=1 && -s fres && n>=32`；失败时清空 `purge.d`/`fres` 走原慢速循环。
  - 工作文件清理清单、`rm -f` 列表去掉 `.fb64`，加入 `.fbrc`。
- `tools/test_cleanup_perf.py`：
  - 更新第 273/285/290/414/254 轮静态断言（无 `.fb64`，改认流式管道、`sumf` 的 `END` 与 `.fbrc`）。
  - 新增 `test_round445_streaming_delete_prescan_without_fb64`：静态断言无 `adgod_fb64`/`.fb64`、状态文件走 FD5 而非 FD9；动态覆盖正常 40 项（一次 `base64 -d`、`flock -n` 在 base64 阶段仍显示锁被父 shell 持有、无 `.work.*`）、`base64 -d` 写完返回 1 回退、预扫描 awk 写完返回 1 回退、awk 未启动导致缺 `S` 且重复 `A` 回退、awk 成功但额外重复 `A` 回退，全部输出不重复且统计正确。
- `tools/test_core_logic.py`：更新第 252 轮流式管道断言，混入旧格式行的回退场景改为允许一次被丢弃的流式预扫描 `base64 -d`，并断言不存在 `.fb64`。

### 验证

- 目标回归：第 445、254、252、259、273、285、290、291、389、404、413、414、443、444 轮测试全部通过。
- 交错 A/B（`HEAD` 第 444 轮编译基线 vs 当前，随机交替，同夹具）：600 项 15 轮中位数 84.5 -> 77.7 ms（-8.0%），2000 项 7 轮 204.8 -> 189.7 ms（-7.4%）；输出摘要一致（600 项 `bafd15990e`、2000 项 `1d44dc762d`）。工具包装器计数两版一致 `base64=2 awk=3 tr=1 cat=1 rm=7 du=3`，但 `.work.$$.fb64` 文件不再创建，`fres` 与流式解码重叠执行。宿主 4 核合成夹具结果，不代表 Android/FUSE 真机收益。
- 脚本体积：`trashrestore` 30007 -> 30057 字节（上限 31400），`trashempty` 31247 -> 32490 字节（上限 32500，仅余 10 字节，后续改动删除脚本前需先压缩/复用片段腾出余量）。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 338、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；临时基准脚本、回归日志与 Python 缓存已清理。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 446 轮：优先转 `trashrestore` 路径——第二遍 awk 仍先把全部分片读入 `rs[]` 再处理索引，评估改为按索引流式读取/按需取分片结果（保持 `need` 行数校验与失败回退），同时为 `trashempty` 寻找可复用的壳片段以恢复体积余量，之后再继续清理 `.fbrc`/`ferr` 固定开销。

## Round 446：恢复第二遍成功文案走命令替换变量，去掉 .fout 临时文件与成功路径 cat

### 调研

- 第 445 轮后 `trashrestore` 快路径的第二遍 awk 仍把逐项“已恢复 / 跳过（原位置已有文件）”文案写入 `.work.$$.fout`，错误文案写入 `.work.$$.ferr`；shell 创建两个空文件，之后无论有无错误都固定 `cat fout` + `cat ferr` 并再 `rm -f`，600 项恢复实测 `cat=2`、`rm` 调用 9 次，成功路径把 N 行结果先写盘再读回。
- 沿用第 444 轮变量捕获思路验证过“成功块 + marker + 错误块 + 汇总”单变量方案：dash 对多行 marker 的长字符串 `case`/参数模式匹配出现明显退化，600 项在宿主上 `case` 匹配单独就要 ~2 秒，完整恢复从 ~1.1 秒变成 ~6.5 秒，因此放弃跨行 marker 拆分。
- 最终方案：只把 stdout 成功文案与末尾 `n|failure` 汇总交给命令替换捕获，用单换行后缀参数展开拆出末行（600 行 ~2.6 ms），不引入 marker 搜索；错误文案继续由 awk 按需写入 `ferr`（无错误时 awk 不创建文件），仅在 `[ -s ferr ]` 时 cat；去掉预建 `fout`/`ferr` 与立即 `rm`，由 EXIT trap 清理清单统一收尾。

### 改动

- `app/src/com/adgod/app/Cleaner.java`：
  - `cleanupWorkFn` 恢复清单去掉 `.work.$$.fout`，保留按需创建的 `.work.$$.ferr`。
  - `adgod_consume_index` 恢复快路径：去掉 `adgod_fout`、`-v outf=`、`: > fout/ferr`、`cat fout` 与立即 `rm -f fout ferr`；第二遍 awk 仍传 `-v errf`；成功后用 `adgod_slast=${adgod_sum##*"$ADGOD_LF"}`、`adgod_sbody=${adgod_sum%"$ADGOD_LF"*}` 拆出正文与汇总，校验数字后 `printf '%s\n' "$adgod_sbody"`，错误块改为 `[ -s "$adgod_ferr" ] && cat "$adgod_ferr" >&2 2>/dev/null || :`。
  - `restoreSecondPassAwkScript`：`st==1` 与 `st==3` 直接 `print` 到 stdout（不再 `> outf`）；`st==2`/`st==4` 仍写 `errf`；`END` 仍输出 `n|failure`。
- `tools/test_cleanup_perf.py`：
  - 更新第 258/290/412/414/442 轮断言（恢复无 `.fout`/`adgod_fout`/`-v outf=`，保留 `.ferr`；成功路径 cat=0）。
  - 新增 `test_round446_restore_second_pass_output_via_var_without_fout_temp_or_cat`：静态确认无 fout 临时文件与条件 cat ferr；动态验证 40 项全成功时 `cat=0`、无 `.work.*` 残留，混入缺失/冲突项时仅 `cat` 一次 `ferr` 且 stdout/stderr 文案正确；再注入第二遍 awk 写完返回 1、成功返回后多打 `bad` 行、成功返回但零输出三种错误，均丢弃变量并由慢速循环重放一次不重复。

### 验证

- 目标回归：第 446、258（恢复/删除）、290、412、414、415、442 轮共 8 项通过。
- 交错 A/B（`HEAD` 第 445 轮编译基线 vs 当前，600 项恢复 10 轮，宿主负载较高）：中位数 1138.7 -> 1020.6 ms（-10.4%），两版输出摘要与行数一致；工具包装器显示 `cat` 2 -> 0，`rm` 调用 9 -> 8，正常路径不再创建 `.fout`/`.ferr` 文件；该结果只代表当前宿主合成夹具，不代表 Android/FUSE 真机。
- 脚本体积：`trashrestore` 30057 -> 29979 字节（上限 31400）；`trashempty` 保持 32490 字节（上限 32500，仍只剩 10 字节余量）。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 339、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；临时基准脚本、回归日志与 Python 缓存已清理。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 447 轮：先修 `trashListScript` 快路径状态文件 `exec 9>> "$adgod_tl.brc"` 覆盖索引锁 FD9 的缺陷（改走空闲 FD 并加锁保持回归），再评估其状态 awk 锁步读取索引或为 `trashempty` 压缩体积余量后处理删除路径 `.ferr` 固定 cat。

## Round 447：trashList 状态文件改走 FD5 保住索引锁，状态 awk 锁步读索引

### 调研

- 审查 `trashListScript` 时发现：`adgod_lock_index` 在 FD9 上打开并持有 `flock`，快路径随后执行 `exec 9>> "$adgod_tl.brc"` 把 FD9 重定向到状态文件，会关闭原锁描述符并提前释放索引锁；之后整个列表扫描、du 与提交期间均处于无锁状态。FD5 在该脚本中空闲，可直接接管 `.tl.brc` 退出码状态文件。
- 同一路径的状态 awk 先把所有状态行缓存到 `s[++ns]`，END 再打开索引逐行读取并在 `s[na]=="1"` 时输出元数据；改为主循环对每个状态行使用 `getline line < idx` 锁步读取（`na` 状态数 / `ni` 索引行数），END 再用一次 `getline` 确认索引无多余行，去掉状态数组与第二遍循环；任何状态值非法、状态/索引行数不等或少于 64 条仍 exit 1 回退。

### 改动

- `app/src/com/adgod/app/Cleaner.java` `trashListScript`：`.tl.brc` 的 `exec 5>>`、awk/base64 `printf '%s\n' "$?" >&5`、`exec 5>&-` 全部改走 FD5，保留 FD9 索引锁；状态 awk 改为 `BEGIN{c=0;bad=0;na=0;ni=0}` 锁步 `getline line < idx`，只对 `$0=="1"` 的行做 V2 结构校验并输出 `f[2]\tf[3]`，END 检查多余索引行并输出 `c+0`。
- `tools/test_cleanup_perf.py`：
  - 更新第 245/250/255/340/351/388/403/407/416 等轮静态断言为 `exec 5>>`、`>&5`、新状态 awk 与 `na!=ni`。
  - 新增 `test_round447_trashlist_status_fd_keeps_lock_and_lockstep_status_awk`：静态断言 FD5 与锁步 getline、无 `s[++ns]`；动态用 `flock -n lock` 包装器验证 base64 -d 阶段锁被父 shell 持有（`lock locked` 且无 `unlocked`），并验证 70 项列表输出与 .work 清理。

### 验证

- 目标回归：第 447、245、250、255、340、351、388、403、407 轮测试通过（共 9 项）。
- 交错 A/B（`HEAD` 第 446 轮基线 vs 当前，120/300 项回收站列表）：120 项中位数 39.7 -> 45.0 ms，300 项 47.0 -> 45.1 ms，输出摘要一致（`4e9940c272` / `7ed2173e99`）；宿主负载波动，墙钟差异在噪声内，确定性收益是锁在快路径全程不再被提前释放且状态数组/二次扫描已删除。
- `trashlist` 脚本体积 20076 -> 20104 字节。
- 串行全部 `tools/test_*.py` 通过：battery_background 14、cleanup_perf 340、code_quality 11（含 `SuArgLengthRegressionTest`，su 只经 stdin 喂脚本、参数长度检查通过）、core_logic 75、glass_render ALL PASS、module_installer 7、security_safety 12、size_startup 3、trash_legacy 13、ui_details 98；`test_common.py` 正常退出。
- `tools/bench_cleanup.py --repeat 1`、`tools/make_icon.py` 与 `git diff --check` 通过；临时基准脚本、回归日志与 Python 缓存已清理。
- 未做 Android/Kotlin 构建或真机验收；未改版本号、未发包、未 push。

### 后续

- 第 448 轮：优先处理 `trashempty` 仅剩 10 字节的脚本体积余量（提取/合并共用壳片段或精简解析），或转向 `corpseScan` 的 `$T/found`/`$T/mt`/`$T/szs` 与两次 `wc -l` 的变量化/流式改造。
