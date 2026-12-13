# Aurora Reborn 3.0.1

> 纯本地 Android 深度清理工具 —— 无服务器、无账号、无激活码、无联网权限。

Aurora Reborn 是一个完全离线的 Android 清理应用：所有清理逻辑都通过 root 权限调用系统自带 shell（toybox / busybox）在手机本地执行，不连接任何服务器，不上传任何数据，APK 未申请 `INTERNET` 权限（物理上无法联网）。

- **包名**：`com.aurora.reborn`
- **版本**：3.0.1（versionCode 31）
- **兼容**：Android 7.0–15（minSdk 24 / targetSdk 35）
- **体积**：APK ≈ 150 KB
- **签名证书 SHA-256**：`0b591d4022b019ab183b69a7a7855f88b233859760d7f00fc2242178149e6841`

---

## 下载

| 文件 | 说明 |
|---|---|
| [`release/Aurora_Reborn_v3.0.1.zip`](release/Aurora_Reborn_v3.0.1.zip) | Magisk / KernelSU / APatch 模块包（刷入后自动安装 APK） |
| [`release/Aurora3.apk`](release/Aurora3.apk) | 独立 APK，可直接安装 |
| [`source/Aurora_Reborn_3.0.1_source.zip`](source/Aurora_Reborn_3.0.1_source.zip) | 完整源码快照（Java + assets + 构建脚本） |
| [`docs/USAGE.md`](docs/USAGE.md) | 详细使用说明 |

SHA-256：

```
Aurora_Reborn_v3.0.1.zip （见 Release 页面 / 仓库文件）
Aurora3.apk              （见 Release 页面 / 仓库文件）
```

---

## 功能：17 项清理能力

### 基础清理
- **规则垃圾清理**：缩略图缓存、应用 cache、日志、临时文件、空目录
- **碎片文件清理**：安全目录下小于 4 KB 的孤立碎片
- **空文件清理**：0 字节文件与空目录
- **日志缓存清理**：/data/log、tombstones、anr、dropbox、local/tmp
- **脏块整理**：f2fs GC / fstrim（内核不支持则自动跳过）

### 缓存清理
- **应用缓存**：`/data/data/*/cache`、`/data/user/0/*/cache`（不碰数据库与 SharedPreferences）
- **系统缓存**：`/cache`、`/data/cache`、dropbox、tombstones、anr
- **微信清理**：微信 cache / 表情缓存（绝不触碰聊天数据库）
- **QQ / TIM 清理**：同上
- **短视频清理**：抖音、快手、小红书缓存

### 深度优化
- **Dex2oat 预编译**：`cmd package compile`（默认关闭）
- **数据库优化**：SQLite `PRAGMA optimize`（可选 VACUUM）
- **文件归类**：按扩展名把下载目录文件移动到分类目录
- **MounterMover**：QQ / 微信 / Telegram 接收目录归档

### 系统压制
- **进程压制**：按白名单冻结（SIGSTOP）/ force-stop / AppOps 限制后台
- **内存压制**：drop_caches + `am kill-all`
- **解冻全部进程**：一键恢复所有被进程压制冻结的应用（压制前也会自动解冻上一轮）

---

## 安装

### 方式 A：刷模块（推荐）

1. 下载 `Aurora_Reborn_v3.0.1.zip`。
2. Magisk / KernelSU / APatch → 模块 → 从本地安装 → 选择该 ZIP。
3. 重启手机。模块会在开机时安装 APK。
4. 桌面出现 **Aurora Reborn**，首次打开授予 root。

> 若桌面无图标，到 `/sdcard/Download/Aurora3.apk` 手动安装。

### 方式 B：只装 APK

直接安装 `Aurora3.apk` 并授予 root。功能与模块版一致。

> 覆盖安装若提示签名不一致，请先卸载旧版；卸载会清空配置。

---

## 配置

「设置 → 编辑配置文件」可修改 8 个文件：

| 文件 | 作用 |
|---|---|
| 配置文件.md | 各任务开关、执行时间、阈值 |
| 进程压制.md | 进程压制开关 / 白名单 / 压制方式 |
| 内存压制.md | 内存压制开关 / 极速唤醒 |
| Dex2oat.md | 预编译模式与范围 |
| 文件归类.md | 扩展名 → 目录映射 |
| MounterMover.md | 挂载 / 迁移规则 |
| 白名单.md | 永不清理 / 永不压制的路径 |
| 黑名单.md | 强制清理目标 |

格式：一行一个 `键=值`，`#` 开头为注释。改完保存即生效，无需重启。

应用内置「规则说明与模板」，每份配置都有逐字段解释和一键复制的模板。

---

## 从源码构建

环境要求：

- JDK 17
- Android SDK build-tools 35.0.0（aapt2 / d8 / zipalign / apksigner）
- Android SDK platform android-35（android.jar）
- Python 3.10+

```bash
cd new_app
python build.py            # 产出 out/Aurora3.apk
cd ..
python build_module.py     # 产出 Aurora_Reborn_v3.0.1.zip
python verify_final.py     # 65 项静态验收
```

构建是确定性的：ZIP 条目顺序、时间戳（2026-01-01 00:00:00）、压缩级别、权限位全部固定，重复构建 SHA-256 一致。

### 目录结构

```
new_app/
  AndroidManifest.xml
  build.py                 # aapt2 → javac → d8 → zipalign → apksigner
  make_icon.py             # 生成 5 档密度启动图标
  src/com/aurora/reborn/
    MainActivity.java      # 四页签 UI（清理/优化/压制/设置）
    Cleaner.java           # 16 项清理任务脚本生成
    RootShell.java         # su 执行层（超时/排空/输出上限）
    RootEnv.java           # 配置文件读写（原子写）
    RuleDoc.java           # 配置说明与模板
    Blur / GlassCard / GlassBar / GlassBackdrop / Ring / IOSToggle
  assets/admin/*.md        # 8 个默认配置模板
  res/mipmap-*/ic_launcher.png
build_module.py            # 模块 ZIP 打包
verify_final.py            # 65 项验收
```

---

## 安全边界

- 不触碰 `DCIM`、`Pictures`、`Movies`、`Music` 根目录
- 不触碰任何 `*.db` / `databases` / `shared_prefs`
- 所有 `find` 使用 `-print0` + `xargs -0`，文件名含空格/中文/换行不会误删
- 只有 `rm` 成功才计入清理字节数，统计不虚报
- 无网络权限，无法上传任何数据

---

## License

仅供个人设备使用与研究。使用前请自行备份重要数据。
