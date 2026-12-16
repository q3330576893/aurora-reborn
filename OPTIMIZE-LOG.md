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
