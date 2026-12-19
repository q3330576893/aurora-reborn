# adgod

> 极致 root 清理软件 —— 纯本地、无服务器、无账号、无激活码、无联网权限。

adgod 是完全离线的 Android root 清理应用：所有清理通过 root shell（toybox / busybox）在本机执行，不连接任何服务器，不上传数据，APK 未申请 `INTERNET` 权限。

- **包名**：`com.adgod.app`
- **模块 ID**：`adgod`
- **版本**：3.5.0（versionCode 53）
- **兼容**：Android 8.0+（minSdk 26 / targetSdk 36）
- **界面**：Jetpack Compose + mochi-compose 液态玻璃 + LiquidDock 跟手折射底栏（均为 Apache-2.0），黑金配色，分析单独一页

---

## 下载

到 [Releases](../../releases) 下载最新版，二选一：

| 文件 | 说明 |
|---|---|
| `adgod.apk` | 独立 APK，直接安装 |
| `adgod_v3.5.0.zip` | Magisk / KernelSU / APatch 模块，刷入后自动安装 APK |

> 从旧版升级：包名已改为 `com.adgod.app`，是新应用，请先卸载旧版再装；旧模块也请先移除。

---

## 功能：28 项（20 清理/优化 + 8 分析）

### 基础清理
规则垃圾、碎片文件、空文件、日志缓存、脏块整理（脏段低于阈值自动跳过 GC）

### 缓存清理
应用缓存、系统缓存、微信、QQ/TIM、短视频（只清 cache，不碰聊天记录与照片）

### 深度优化
Dex2oat 编译、数据库优化、文件归类、MounterMover、安装包勾选清理、缩略图清理、数据库瘦身（WAL 合并 + integrity_check 通过才 VACUUM）、内存整理（drop_caches + 结束后台）、空文件夹深度清理、日志/临时文件勾选清理

### 空间分析（只报告）
重复文件（SHA256 验真）、大文件 TOP100、残留扫描（比对已安装包名）、存储分析、旧文件报告、应用缓存排行 TOP30、应用占用排行、失效链接扫描。重复/残留/旧文件/缓存排行/失效链接可点「处理」**勾选删除**，勾什么删什么。

存储分析包含隐藏一级项目、排除回收站，展示测量覆盖率和未完成路径，区分超时、不可读与无效大小；有效的部分结果继续参与 TOP30。目录分类注明依据，残留仅表示未匹配到主用户已安装包名，不能证明可安全删除；包名查询失败时停止推断。勾选处理的最终确认可滚动复查全部已选路径，包含筛选隐藏项与精确大小合计。

### 全部做实，没有空按钮
- **定时任务**：配置文件设 `定时任务=1` + 每项时间，到点自动执行，开机自动恢复排程（默认关）
- **完成通知**：`通知=1` 且授予通知权限后，清理/定时完成发系统通知
- **回收站**：`回收站=1` 时删除先移入 `/storage/emulated/0/.adgod-trash`，设置里可一键恢复全部或清空
- **累计统计**：跨会话保存，`统计清零=1` 一次性清零
- **液态玻璃**：始终开启；页签动效开关真生效
- **日志**：可展开上下滑动查看全部上下文，复制/清空都有真实动作
- 每个按钮都有真实动作与结果日志；分析按钮只报告，绝不偷删

本轮源码交付与隔离验收见 [同类项目调研优化续跑报告](docs/RESEARCH_CONTINUATION_2026-12-16.md)；官方资料及本轮网络核验范围见 [调研来源](docs/RESEARCH_SOURCES_2026-12-16.md)。

---

## 配置：7 份规则文件

「设置 → 编辑配置文件」，改完保存即生效：

| 文件 | 作用 |
|---|---|
| 配置文件.md | 一键开关、定时任务与时间、通知、回收站、统计清零、脏段阈值 |
| Dex2oat.md | 编译模式/范围/强制重新编译/加速编译 |
| 文件归类.md | 源\|目标 移动规则（同名不覆盖） |
| MounterMover.md | 聊天接收文件归档规则 |
| 白名单.md | 永不删除路径（前缀匹配，优先级最高） |
| 黑名单.md | 额外垃圾路径（安全边界自动拒绝相册等整目录） |
| 扫描规则.md | 分析阈值：重复最小MB/大文件阈值MB/旧文件天数/截图天数 |

应用内置「规则说明与模板」，逐字段解释每个键。

---

## 安装

**刷模块（推荐）**：Magisk / KernelSU / APatch → 模块 → 从本地安装 → 选 `adgod_v3.5.0.zip` → 重启。自动安装失败时 APK 在 `/sdcard/Download/adgod.apk`，手动点装。

**只装 APK**：直接安装 `adgod.apk`，首次打开授予 root。

---

## 从源码构建

环境：JDK 17、Android SDK platform 37 / build-tools 36、Python 3 + Pillow（生成图标）。

```bash
python3 tools/make_icon.py   # 生成五档黑金图标 app/res/mipmap-*/ic_launcher.png
./gradlew :app:assembleRelease   # 产出 app/build/outputs/apk/release/app-release.apk
cp app/build/outputs/apk/release/app-release.apk adgod.apk
python3 build_module.py          # 产出 adgod_v3.5.0.zip
```

GitHub Actions（`.github/workflows/build.yml`）在每次 push 到 main 时自动生成图标并构建 APK；`release.yml` 把指定 run 的 APK 打成模块并发布 Release（只放一个 APK + 一个模块 zip）。

### 目录结构

```
settings.gradle.kts / build.gradle.kts / gradle/
app/
  AndroidManifest.xml
  assets/admin/*.md               # 7 份默认规则
  src/com/adgod/app/
    MainActivity.kt               # Compose 四页签 UI（清理/优化/分析/设置）
    Cleaner.java                  # 28 项任务脚本 + 勾选处理 + 回收站
    RootShell.java                # su 执行层
    RootEnv.java                  # 7 份配置原子读写
    RuleDoc.java                  # 规则说明与模板
    AdgodScheduler / ScheduleReceiver / BootReceiver / Notifier
liquid-dock/                      # LiquidDock 源码模块（Apache-2.0，见其 LICENSE/NOTICE）
build_module.py                   # 模块打包（可复现）
tools/make_icon.py                # 黑金图标生成器
app/res/mipmap-*/ic_launcher.png  # 构建时生成，不入仓库
```

---

## 安全边界

- 不碰 `DCIM`、`Pictures`、`Movies`、`Music` 用户文件（`.thumbnails` 缓存除外）
- 不删 `*.db` / `databases` / `shared_prefs`；数据库只优化不删除
- `find -print0` + `xargs -0`，文件名含空格/中文/换行不误删
- 只有真正删掉/移走的文件才计入统计，不虚报
- 无网络权限，无法上传任何数据

## License

仅供个人设备使用与研究。使用前请自行备份重要数据。
界面库 mochi-compose 与 LiquidDock 为 Apache-2.0，版权归各自作者。
