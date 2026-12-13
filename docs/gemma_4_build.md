这是一份针对 **Aurora Reborn 3.2.0** 的构建、测试与性能审查方案。为了实现“无Gradle”构建且保持极小体积，我们将采用 Android SDK 原生工具链。

### 1. Manifest 与 MainActivity 结构审查

**审查结论：**
*   **权限合规性**：Manifest 中无 `android.permission.INTERNET`，符合纯本地要求。
*   **target35 适配**：`targetSdkVersion 35` 要求必须处理前后台服务限制和预测性回退手势。由于本应用为单 Activity 且无后台 Service，风险极低。
*   **内存风险**：`MainActivity` 中使用了大量的程序化 View 创建（`new FrameLayout`）。虽然避免了 XML 解析开销，但若在 `switchTab` 时频繁创建/销毁，会导致内存碎片。
*   **泄漏风险**：`breatheTask` 匿名内部类持有 `MainActivity` 强引用。虽然在 `onPause` 移除了回调，但在极端崩溃或快速重启场景下，`Handler` 队列中的任务可能导致 Activity 无法回收。

---

### 2. 无 Gradle 纯工具链构建脚本 (`build.sh`)

假设环境已安装 `jdk 17`，且 `ANDROID_HOME` 已配置。

```bash
#!/bin/bash
set -e

# --- 配置区 ---
APP_NAME="AuroraReborn_3.2.0"
PKG="com.aurora.reborn"
MIN_SDK=24
TARGET_SDK=35
BUILD_DIR="build"
GEN_DIR="$BUILD_DIR/gen"
BIN_DIR="$BUILD_DIR/bin"
SDK_PLATFORM="android-35"
# 工具路径
AAPT2="$ANDROID_HOME/build-tools/35.0.0/aapt2"
D8="$ANDROID_HOME/build-tools/35.0.0/d8"
APKSIGNER="$ANDROID_HOME/build-tools/35.0.0/apksigner"
JAVAC="$JAVA_HOME/bin/javac"
BOOT_CLASSPATH="$ANDROID_HOME/platforms/$SDK_PLATFORM/android.jar"

echo "🚀 Starting Build for $APP_NAME..."

# 1. 清理与创建目录
rm -rf $BUILD_DIR
mkdir -p $GEN_DIR $BIN_DIR

# 2. 资源编译 (aapt2 compile)
$AAPT2 compile --dir res -o $BUILD_DIR/res.zip

# 3. 资源链接 (aapt2 link)
# 生成 R.java 和 resources.arsc
$AAPT2 link $BUILD_DIR/res.zip \
    -I $ANDROID_HOME/platforms/$SDK_PLATFORM/android.jar \
    --manifest AndroidManifest.xml \
    --java-gen-dir $GEN_DIR \
    -o $BUILD_DIR/base.apk

# 4. Java 编译
# 将所有 .java 文件（含生成的 R.java）编译为 .class
find src -name "*.java" > sources.txt
cat sources.txt $GEN_DIR/com/aurora/reborn/R.java >> sources.txt
$JAVAC -d $BIN_DIR \
    -bootclasspath $BOOT_CLASSPATH \
    @sources.txt

# 5. DEX 转换 (d8)
# --release 优化字节码，--output 产出 dex
$D8 --release --output $BUILD_DIR \
    $(find $BIN_DIR -name "*.class")

# 6. 重新打包 APK (使用 zip 替换 aapt2 再次链接以保持体积)
cd $BUILD_DIR
zip -r base.apk assets/ # 确保 assets 被包含
cd ..

# 7. 签名
$APKSIGNER sign --ks my_keystore.jks \
    --ks-pass pass:123456 \
    --out AuroraReborn_v3.2.0.apk \
    $BUILD_DIR/base.enforce.apk

echo "✅ Build Success: AuroraReborn_v3.2.0.apk"
```

---

### 3. APK 体积优化与资源压缩

为了将 APK 保持在 2MB 以下，实施以下具体方案：

**A. 资源精简：**
*   **禁止使用 PNG**：所有图标强制使用 `VectorDrawable` (SVG $\rightarrow$ XML)。
*   **颜色常量化**：MainActivity 中已使用 `static final int` 定义颜色，避免在 `colors.xml` 中定义大量冗余条目。
*   **删除无用资源**：构建脚本中使用 `aapt2 link --no-version-vectors` 移除不必要的版本向量。

**B. 字节码优化：**
*   **D8 Release 模式**：在 `d8` 命令中加入 `--release`，它会执行基本的常量折叠和死代码剔除。
*   **手动混淆（替代 ProGuard）**：由于不使用 Gradle，建议在代码层面将 `MainActivity` 内部的私有方法重命名为单字母（如 `setupWindow` $\rightarrow$ `a`），这在单 Activity 项目中效果显著。

---

### 4. 性能瓶颈审查与修复代码

#### 瓶颈 1：Handler 内存泄漏
**风险**：`breatheTask` 是匿名类，持有 Activity 引用。
**修复方案**：使用 `static` 内部类 + `WeakReference`。

```java
// 修复后的呼吸动画任务
private static class BreatheRunnable implements Runnable {
    private final WeakReference<MainActivity> activityRef;
    public BreatheRunnable(MainActivity activity) {
        this.activityRef = new WeakReference<>(activity);
    }
    @Override
    public void run() {
        MainActivity act = activityRef.get();
        if (act == null || act.rootDot == null) return;
        
        act.breatheUp = !act.breatheUp;
        act.rootDot.animate().alpha(act.breatheUp ? 1f : 0.3f).setDuration(820).start();
        act.ui.postDelayed(this, 880);
    }
}
// 调用处：
// private final Runnable breatheTask = new BreatheRunnable(this);
```

#### 瓶颈 2：主线程 DP 计算开销
**风险**：`dp(int)` 方法在 `buildTopBar` 等方法中被调用数百次，涉及 `getResources().getDisplayMetrics()` 的频繁访问。
**修复方案**：在 `onCreate` 中缓存密度系数。

```java
private float density = 1.0f;

private void initMetrics() {
    density = getResources().getDisplayMetrics().density;
}

private int dp(float value) {
    return (int) (value * density + 0.5f); // 缓存 density，减少 API 调用
}
```

#### 瓶颈 3：Root Shell 阻塞
**风险**：如果 `Cleaner.execute()` 在主线程调用 `Runtime.getRuntime().exec()`，会导致 ANR。
**修复方案**：强制使用线程池执行并回调。

```java
public void executeCleaning() {
    new Thread(() -> {
        // 1. 执行 Root Shell
        String result = RootShell.run("rm -rf /data/cache/*"); 
        // 2. 回到 UI 线程更新
        ui.post(() -> {
            logView.append("\n" + result);
            running = false;
        });
    }).start();
}
```

---

### 5. 验证与静态检查清单

| 维度 | 验证方法 | 预期结果 |
| :--- | :--- | :--- |
| **权限检查** | `adb shell dumpsys package com.aurora.reborn \| grep INTERNET` | 输出为空（无联网权限） |
| **体积检查** | `ls -lh AuroraReborn_v3.2.0.apk` | 体积 $\le$ 1.5MB |
| **内存泄漏** | 使用 Android Studio Profiler 连续切换 Tab 50次 | Heap 曲线平稳，无 Activity 堆积 |
| **Root 权限** | `adb shell pm list packages` 检查是否请求了 `android.permission.ROOT` (非标准) | 仅通过 `su` 二进制文件交互 |
| **性能指标** | `adb shell dumpsys gfxinfo com.aurora.reborn` | 帧率 $\ge$ 55fps，无明显 Jank |

**最终交付物结构：**
```text
/project_root
  ├── AndroidManifest.xml
  ├── build.sh              # 纯javac构建脚本
  ├── my_keystore.jks       # 签名文件
  ├── src/
  │   └── com/aurora/reborn/
  │       ├── MainActivity.java
  │       ├── GlassBar.java
  │       └── ... (其他组件)
  └── assets/
      └── admin_rules.md    # 规则文档
```