# adgod 清理引擎审查（子代理 01）

审查对象：当前工作区快照 app/src/com/adgod/app/Cleaner.java 全文（1102 行），并沿清理入口检查相关调用方和规则配置。未修改仓库文件、未执行 root 命令或清理脚本。当前工作区含未提交改动。

## P1：一键清理绕过“勾选才删”

证据：MainActivity.kt:384-398 将安装包清理 apkclean、日志文件清理 logfiles 纳入 enabledIds；:401-408 将所有 id 交给 Cleaner.runAllOnce。Cleaner.java:73-83 对每个 id 直接调 scriptFor，没有 isSelectable 分流。TASKS 对应描述在 Cleaner.java:45,50 明确写“勾选才删”；apkClean (794-798)、logFilesScript (886-891) 则直接调用 adgod_rm_list 删除候选。

触发与影响：用户启用上述开关并执行一键清理时，Download 下所有 APK/APKS/XAPK 及七天前匹配的 log/tmp/bak/old 文件会被直接处理，跳过单项扫描勾选。总确认框只确认整个批次，不展示候选。定时表不含这两项，因此问题在一键路径。

建议：逐项勾选契约的任务不能进入无人值守的一键删除；应排除并解释，或为具体候选增加确认。

验收：放置测试 APK 与七天前日志，开启开关并走一键流程；没有逐项授权时二者留存，单项勾选只能影响勾选项。

确信度：高，调用链和脚本直证。

## P1：勾选列表文本协议可伪造 root 删除路径

证据：Cleaner.java:938 等扫描器以换行加 TAB 输出 ADGOD_ITEM 与路径；路径由 NUL 安全 find 收集，却仍以文本格式序列化。MainActivity.kt:432-441 按行和 TAB 解析，仅检查类型及路径以 / 开头。删除调用在 MainActivity.kt:464-473；Cleaner.java:1007-1030 只要求绝对路径，并排除 /、共享存储根与 /data，没有按扫描任务限制路径根或类型，也不重新验证候选。

触发与影响：被扫描目录若有文件名含换行及形如 ADGOD_ITEM<TAB>0<TAB>/其他绝对路径的内容，finishScan 会把文件名尾部解析成额外候选。用户勾选后 root 脚本可处理扫描范围外路径；corpse/cachetop 使用 dirs=true，可能删除目录。是否可利用取决于共享存储允许该文件名；POSIX 名称允许换行和 TAB。

建议：候选协议使用可无歧义表达任意路径的编码或长度定界；删除端传入任务 id，在执行前限制到该任务允许根和候选类型并重新校验。

验收：用含换行/TAB 且嵌入伪造协议记录的测试文件运行 selectable 扫描；UI 不得产生伪候选。即使 payload 指向 /data 或 .adgod-trash，也必须拒绝。空格、中文路径仍可正确处理。

确信度：高，解析与执行边界缺失静态可证，未运行 root 命令。

## P1：恢复跳过或失败后回收站索引仍被删除

证据：Cleaner.java:1043-1048 的恢复全部遇到原路径已存在时跳过，移动失败时也不会计成功，但循环结束仍无条件 rm -f 索引。勾选恢复/永久删除路径 :1081-1089 对跳过、mv 失败或 rm 失败条目也无条件从索引过滤，:1091 再覆盖索引。MainActivity.kt:1069-1075 明示冲突项“会跳过”，未说明同时遗忘回收站副本。另，索引在 Cleaner.java:207-208 以 TAB 分隔原路径；有 TAB/换行的路径无法由 :1043、:1064 稳定读取。

触发与影响：回收站中有文件后在原位置新建同名文件，再点恢复全部/勾选恢复：旧副本按预期跳过，但索引被移除；副本仍在 trash 目录，却不再出现在应用列表，无法通过应用恢复。勾选永久删除遇 rm 失败也会丢失索引。

建议：只在移动/删除确认成功后移除索引；对失败和跳过项保留记录，事务式原子重写并检查提交；路径记录采用支持任意 POSIX 文件名的编码/帧格式。

验收：分别注入原路径冲突、mv 失败、rm 失败；未消费条目始终可见并可重试；中断写索引时旧索引完整。

确信度：高，控制流直证。

## P2：失效软链接进入回收站后不可列出或恢复

证据：Cleaner.java:917-923 搜索 dangling symlink；勾选删除 :1022-1027 接受 -L 并在回收站模式 mv 链接。但 trashListScript 和全量恢复分别在 :1064-1067、:1044 只用 -e 检查目标。dangling symlink 的 -e 为假，所以列表和恢复都会跳过。

影响：回收站开启时处理失效链接，会把链接移入 trash，却无法在应用内查看或恢复。

建议：对回收站对象检测同时考虑链接本身（-e 或 -L），并统一列表、恢复与永久删除的存在规则。

验收：失效链接移入回收站后显示正常，可恢复为 dangling link，也可单独永久删除。

确信度：高，分支和 shell 语义直证。

## P1：规则垃圾清理的白名单被 Android/data 广扫绕过

证据：Cleaner.java:262-266 仅对 junk 中显式路径查 isWhite；:268-275 对额外黑名单检查 isWhite/coversWhite。随后 :294-296 无条件递归追加 Android/data 下所有 cache 与 files/cache；adgod_rm_list 的 SKIP_CASE (:224-229) 不检查白名单。

触发与影响：用户将 Android/data 某包的 cache 或其后代加入 whitelist.md，执行规则垃圾清理时仍会由宽扫描加入删除清单。显式黑名单虽被过滤，后续全量扫描又绕过保护。

建议：所有发现的文件统一经过同一白名单前缀过滤；含白名单后代的目录要递归过滤，不可直接整目录删除。

验收：同一 Android/data cache 下放置一个受保护文件和一个相邻未保护文件；清理后前者留存、后者按规则处理。

确信度：高，文档用途、扫描范围和未过滤路径直证。

## P2：碎片清理把整个 Android/obb 纳入临时文件删除

证据：SCAN_EXPR 在 Cleaner.java:311-314 包括临时扩展名，也包括“小于 4096 字节且超过一天”的任意文件。scanScript 在 :327-331 对整个 Android/obb 深度 4 执行同一表达式并送删除器。任务说明仅称缓存目录中的临时/残留文件；SKIP_CASE 不排除 OBB。

触发与影响：OBB 下命中扩展名，或小于 4 KiB 且一天未改的任意文件会被无选择删除；该目录不是 cache 子树，可能包含应用维护的元数据。

建议：删除 OBB 全树扫描，或限于经过验证的缓存子树及明确临时后缀，不应把大小/时间单独当成持久文件可删条件。

验收：OBB 下符合阈值的元数据和临时文件不得被误当作普通 cache；cache 子树内的同类临时项仍可清理。

确信度：中高，范围谓词直证，实际文件语义需结合应用布局。

## P2：归档的时间戳冲突退路仍可能覆盖已有文件

证据：Cleaner.java:215-219 批量移动先用 basename，冲突时改用秒级时间戳加 basename，后续直接 mv、不再查退路是否已存在。单文件规则 :591-594 同样只尝试一次 fallback。file_sort.md 注释明确配置允许归档重名文件。

触发与影响：目标已有 basename，且时间戳退路名也已存在时，mv 可能覆盖退路文件，使已有归档内容丢失。

建议：采用无覆盖移动语义并循环生成唯一目标名；或遇到重名即跳过并报告。

验收：预置 basename 与 timestamp-basename 两个目标文件，再归档同名源文件；原有内容不变，源文件移到唯一名称或明确报告冲突。

确信度：高，命名与 mv 控制流直证。

## P2：缺少跨 UI/定时入口的统一串行执行队列

证据：UI 的 running 检查仅在 MainActivity.kt:325-337；ScheduleReceiver.java:15-20 每个广播启动新线程后直接 Cleaner.run。RootShell.java:336-346、373-405 未串行化命令执行。Cleaners 的“回收站模式串行”注释 (Cleaner.java:186) 只控制单脚本内 xargs，并不约束不同 RootShell 调用。

触发与影响：同一时刻多个闹钟或 UI 清理与闹钟可以并发。特别是恢复脚本复制、修改、替换索引时，另一清理任务可能追加 index.tsv，发生索引丢项竞争。

建议：UI、定时、回收站读写统一交给单一串行 root 执行器；回收站索引更新采用原子提交和并发保护。

验收：同时触发两个定时清理和 UI 清理；命令应串行，索引项不丢，同一路径不重复处理。

确信度：高，入口缺少共同锁直证，竞态出现时机取决于调度。

## P2：重复文件扫描的全量遍历及串行哈希可能超时

证据：dupScan 在 Cleaner.java:723-742 对共享存储全树 find、按大小排序，然后串行 SHA256 哈希同大小候选；勾选扫描 :960-973 再做一次完整 find/排序/哈希。timeoutFor 中 dupscan 为 240 秒 (:170-175)。

影响：大量同尺寸候选时完整读取字节数增长快，达到超时后候选/报告不完整；分析加勾选会重复 I/O。

建议：复用首次候选快照；先按大小分组，再对少数候选做轻量分块比较和完整 SHA-256 复核；支持进度/取消和明确的超限状态。

验收：用可控的大量同尺寸文件记录扫描时间和读取字节；完整 SHA-256 仍作为最终证据；超限明确标记不完整，取消后释放临时文件。

确信度：中高，算法与超时直证，实际耗时需设备基准。

## 审查边界与只读动作

已读：Cleaner.java 全文；MainActivity.kt 清理状态、任务选择、勾选删除、回收站与任务开关片段；RootShell.java 执行入口；ScheduleReceiver.java、AdgodScheduler.java；whitelist.md、blacklist.md、config.md、file_sort.md、USAGE.md、README.md；/home/hatch/AGENTS.md。当前项目目录未找到仓库级 AGENTS.md。

使用只读 rg、cat、nl 逐行检索与审查。未运行构建、测试、root 命令、清理脚本或真机验证。本报告没有把静态推断描述成运行结果。
# 定时、开机恢复、通知审查（子代理 03）

审查快照：当前工作区，Java 到 Kotlin/Compose 迁移未提交；未按 HEAD 推断。只读审查，无设备/root 操作、无源码修改。阅读了 /home/hatch/AGENTS.md。

## 高置信工单

### P1 — 清理脚本在 BroadcastReceiver 生命周期内运行 90–240 秒

**源码证据：** app/src/com/adgod/app/ScheduleReceiver.java:15-37 调用 goAsync() 后起裸线程，并在 Cleaner.run() 完成后才 pending.finish()；Cleaner.java:170-175 给单项设置 90–240 秒超时。RootShell.java:45,391 默认单命令超时 30 秒（调度任务使用 Cleaner 覆盖值）。

**触发与影响：** 任一定时脚本超过系统广播处理期限；这是正常可达到的时长，不是异常边界。广播执行限时到期可能 ANR、杀进程或延迟其它广播，root 子进程及通知结果不再有可靠生命周期保障。闹钟虽然已在工作前续排，下一次仍会到点，但本次任务可能中断、部分执行或失去结果反馈。

**建议：** Receiver 只验证任务并投递持久任务（JobScheduler/WorkManager 等），立即 finish()；后台执行使用一个受控执行器，并依据长任务运行时长设计允许的前台执行与进度通知路径。不要以延长 goAsync、加唤醒锁作为替代的持久执行机制。保留现有非精确闹钟作为时间触发器是合适的，长工作交给系统任务 API。

**验收：** 在 API 26、31+、目标 SDK 36 设备/模拟器上分别以 90 秒以上任务触发；验证 receiver 迅速结束、job 可跨进程回收继续/明确重试、无 receiver ANR、无静默半执行；Doze、电池优化、进程回收和通知授权/拒绝都验证结果路径。

**证据等级：** 静态确定。Android 官方 BroadcastReceiver.goAsync() 参考写明广播时间限制仍适用，通常 10 秒，非前台广播最长约 30 秒；超过限制的后续工作应移交 JobScheduler。setAndAllowWhileIdle 仅提供约 10 秒临时电源豁免；清理超时明显超出该窗口。

### P1 — 单次配置读取或 AlarmManager 排程失败会永久丢掉该任务的日常续排

**源码证据：** AdgodScheduler.java:48-55 的 onAlarm() 先调用 RootEnv.readForTask()；读取失败会抛异常。RootEnv.java:206-213 明确在文件缺失/为空时抛 IllegalStateException。ScheduleReceiver.java:31-33 只记录该异常，不恢复闹钟或提示用户。另，AdgodScheduler.java:51-53 忽略 schedule() 的布尔结果，单凭 at > 0 宣称本次任务可运行；但 schedule() 在 setAndAllowWhileIdle RuntimeException 时返回 false（64-78）。当前这一发仍会清理，后续闹钟却没有安排。

**触发与影响：** 任务到点时配置文件暂时不可读/被清空，或系统闹钟服务设置失败；这两种情况都能把一次性 alarm 消耗掉并停止该任务今后的自动运行。配置恢复后若用户没打开应用点保存或手动重排，界面不会显示已停排。

**建议：** 把“任务当前仍启用”“配置有效”“下一次 alarm 已成功提交”“本次任务执行”拆成可判别的结果，不以一个 boolean 混合。读取/提交失败时采用有上限的可恢复重试或持久任务调度，并向用户暴露具体失败/停排状态；配置不可读时继续拒绝破坏性任务。由一个重排入口统一管理下一次触发和重试。

**验收：** 在 alarm 到点前删除/清空配置文件、注入 read 失败和 AlarmManager set 失败；确认不执行未经配置授权的清理；失败向用户可见；修复配置/服务后自动恢复排程；保证每种失败下不会静默永久停掉，也不会重复执行已完成任务。

**证据等级：** 静态确定；故障注入待实现后验证。

### P2 — 闹钟只在启动及配置保存时按新的本地时间重算

**源码证据：** AdgodScheduler.java:89-110 用当前默认 Calendar 把 H:mm 变成绝对 RTC 时间戳；schedule() 使用 AlarmManager.RTC_WAKEUP（64-74）。唯一系统恢复 receiver 是 BootReceiver，manifest 只订阅 BOOT_COMPLETED（AndroidManifest.xml:37-43）；配置保存会重排（MainActivity.kt:601-609），但没有时区/系统时钟/日期变更或本应用更新事件处理。

**触发与影响：** 用户旅行时系统时区改变后，已保存的 epoch 闹钟仍落在旧时区对应的绝对时刻；例如原定本地 02:30 的任务可能在新时区 23:30 执行，之后才按新时区续排。系统时钟跳变时也可能提前触发或偏离预期。更新后的闹钟是否保留取决于系统/包替换行为，当前没有显式重排保证。

**建议：** 明确配置的 H:mm 是设备本地时间；为 TIMEZONE_CHANGED、TIME_SET/日期变化以及 MY_PACKAGE_REPLACED 做幂等重排；变更事件不应执行清理，只更新未来闹钟。对包更新保留行为按受支持 Android 版本实测后记录。

**验收：** 用模拟时区跨越数个时区、手动前后调钟、跨日期和应用升级测试；重排后下一次预计时刻符合新设备本地 H:mm，变更时不立即启动清理，每个任务仍只有一个 PendingIntent 闹钟。

**证据等级：** 设备本地时区变化与 epoch 计算关系可由静态代码确认；特定厂商对时间变更及 APK 替换后已登记 alarm 的具体投递行为须设备矩阵验证。

### P2 — 多个定时任务和手动任务没有共享串行/去重保护

**源码证据：** ScheduleReceiver.java:15-37 每次广播都 new 一个线程并直接 Cleaner.run()；MainActivity.kt:325-342,412-424 的 running 只是 UI 状态检查，不被 Receiver 共享；RootShell.java:310-327 的 SU_LOCK 仅保护 su 路径缓存，并不保护 run()/进程执行（340-342）。

**触发与影响：** 用户把多个任务设为同一时间或近邻时间，系统批量/延迟投递时会并发起多个 root shell；用户也可在定时任务期间点击手动任务。多个高 I/O 扫描/删除/缓存清理可能互相观察到瞬态状态、反复占用磁盘并拖长执行时间；应用自己的 UI busy guard 不会阻止 Receiver 路径。共享回收站索引与路径移动是尤其需要并发验证的区域。

**建议：** 建立跨 UI 和 receiver 共享的单写者任务队列/任务互斥；按任务语义决定能否合并同一时刻的多个触发，持久 worker 要使用唯一 work key/运行记录避免系统重投时重复执行。保证 UI 能显示正在运行的后台任务或告知已排队。

**验收：** 同一时刻排多个会删除的任务并同时点击 UI 任务；记录任意时刻实际 root 子进程数不超过设计上限；没有交叉删/重复执行/回收站索引丢行；进程恢复后重复触发会合并或明确重试，而非双跑。

**证据等级：** 无同步机制为静态确定；数据损伤/回收站索引损坏的具体复现尚需设备或并发压力验证。

## 中等优先工单

### P2 — 配置界面把非精确闹钟的延迟风险写得过窄，且重排计数不能区分未启用与失败

**源码证据：** AdgodScheduler.java:11-13 说省电下“延迟几分钟”；默认资产文案 app/assets/admin/config.md:30-46 也只提示几分钟；UI 说明 MainActivity.kt:578-582 写每天按时:分执行。Android target SDK 为 36（app/build.gradle.kts:12-17）。AdgodScheduler.rescheduleAll() 只返回成功排程数量（38-45），每项异常折叠成 false（64-78）；设置页因此把 n==0 报成“总开关或任务开关未开”（MainActivity.kt:1050-1057），保存页也不显示具体失败（601-609）。

**触发与影响：** Android 官方文档说明 setAndAllowWhileIdle() 是不精确 alarm，可批处理；Android 12+ 通常允许在触发时间后一小时内投递，电池节省/Doze 限制下可能更晚。当前说明给人的时间误差预期明显更小；闹钟服务出错时 UI 还会错误归因成用户没打开开关，部分任务失败则只显示不透明的数量。

**建议：** 将用户合同写为尽力而为、可能延迟一小时以上，并明确禁止把分钟值理解为准点执行；保留非精确设计，避免为后台清理强行引入 exact-alarm 权限/精确电量成本。重排返回每项结构化状态（disabled / invalid time / scheduled / failed），用 UI 显示失败条目与重试入口。

**验收：** UI/配置说明准确描述 Doze、电池策略与重排结果；未开启、时间无效、set 抛错、部分成功分别显示正确原因。Doze 设备记录实际投递延迟分布，不把预期误差限定为“几分钟”。

**证据等级：** 文案/返回值行为静态确定；延迟量具体分布因 Android 版本、Doze 和厂商策略而变，需设备实测。

## 只读范围与验证

审查了 AdgodScheduler.java、BootReceiver.java、ScheduleReceiver.java、Notifier.java、AndroidManifest.xml、MainActivity.kt 的配置保存/通知/重排路径、Cleaner.java 的任务时限、RootShell.java 的执行与同步、RootEnv.java 的任务配置读取、app/assets/admin/config.md、app/build.gradle.kts。执行了源码行号查看与调用搜索；未运行测试、build、Android 设备或 root 命令。

## 官方资料（用于当前 Android 行为依据）

- Android BroadcastReceiver API：goAsync 不改变广播执行时限；非前台广播可有约 30 秒，长任务转 JobScheduler。https://developer.android.com/reference/android/content/BroadcastReceiver
- Android “Schedule alarms”：非精确闹钟延迟说明、RTC 受系统时钟变化影响、重启后闹钟恢复，以及较长工作应从 alarm receiver 投递 JobScheduler/WorkManager。https://developer.android.com/develop/background-work/services/alarms
- Android AlarmManager API：setAndAllowWhileIdle/Doze 下行为及临时电源豁免。https://developer.android.com/reference/android/app/AlarmManager
# 构建、发布与模块安装只读审查（子代理 05）

审查日期：2026-12-15。对象为当前工作区，基准 HEAD 为 `51d4da1b14e9d9f5f91dd60515032f18e9c9d034`；当前目录包含未提交迁移改动，以下结论不能等同于该 HEAD 已提交代码的结论。

覆盖文件：`build_module.py` 全文 497 行、`tools/make_icon.py` 全文 148 行、`app/build.gradle.kts`、`liquid-dock/build.gradle.kts`、根 `build.gradle.kts`、`settings.gradle.kts`、`gradle/libs.versions.toml`、`gradle.properties`、`gradle/wrapper/gradle-wrapper.properties`、`gradlew`、`gradlew.bat`、`.github/workflows/build.yml`、`.github/workflows/release.yml`、`.gitignore`、`README.md`；交叉核对 `app/AndroidManifest.xml`。wrapper JAR 仅确认文件存在和脚本引用，不声称反编译审核其实现。

只运行文件读取、搜索、文件状态命令；未构建、未安装依赖、未运行模块安装器、未执行 root 操作、未改仓库源码。以下“已确认”均为静态调用链/配置证据；未声称设备故障已复现。

## BR-01｜P1｜覆盖安装失败会自动卸载旧应用，可能丢失全部私有数据

- **证据**：`build_module.py:149-162` 在任何 `pm install -r -d --user 0` 失败后执行 `pm uninstall "$PKG"`，随后才尝试重装；错误码全部重定向丢弃。`build_module.py:187-188` 在移除模块时同样无条件卸载应用。`app/AndroidManifest.xml:17` 还明确 `allowBackup=false`。
- **触发条件**：更新 APK 证书不匹配、空间不足、损坏、系统安装限制等任一原因导致覆盖安装失败；或用户仅移除模块，但独立 APK 仍存有规则和统计。
- **影响**：原应用的 files/admin 自定义规则、偏好、日志、统计等可能随卸载删除；若随后安装也失败，旧版可用状态和私有数据同时丢失。普通安装失败被升级为破坏性恢复路径。
- **建议**：默认保留旧应用和数据并中止升级/提供手动安装产物；解析并报告真实安装错误；需要卸载迁移时单独提供有说明、有备份与校验的明确选择。模块移除只清理由模块自身持有的文件，APK 删除交给独立操作。
- **验收**：在存在自定义 7 份规则、非零统计和日志的测试设备上，分别注入签名错误、空间不足、安装器失败、移除模块，旧应用与数据均保持可用；任何失败路径都不得隐式调用 `pm uninstall`。
- **证据等级**：A（代码直接确认卸载行为）；实际数据丢失依赖触发条件，需设备验收。

## BR-02｜P1｜正式 APK 使用 debug 签名，跨 CI 构建缺少稳定升级身份

- **证据**：`app/build.gradle.kts:20-25` 的 release 显式使用 `signingConfigs.getByName("debug")`。`build.yml:13-22,33-42` 使用新 runner，未注入受控稳定的 release keystore 或签名证书校验。
- **触发条件**：两个独立干净 runner 各自生成/使用本机 debug keystore，并用第二次产物更新第一次安装。
- **影响**：同包名 APK 可能出现不同证书，系统拒绝覆盖更新；与 BR-01 组合时会触发卸载重装并丢失数据。即使版本号更高，签名不一致仍不能正常升级。
- **建议**：建立离线保管、备份和受控 CI 注入的长期 release 签名身份；发布前 `apksigner verify --verbose --print-certs`，将证书 SHA-256 与已发布证书白名单比较；禁止 debug 证书作为正式渠道产物。先对已发布用户群设计证书迁移，再切换正式证书。
- **验收**：两个独立干净构建的证书指纹一致；以旧公开版本直接覆盖更新成功且规则/统计不变；debug 签名或非白名单证书产物不能进入发布步骤。
- **证据等级**：A（release 使用 debug 签名）；runner 自动生成证书及升级结果需按上述场景验证。

## BR-03｜P1｜APK 构建提交、模块打包提交和 Release 标签未绑定

- **证据**：`release.yml:6-13` 接受独立的 run_id 和 tag；`23-31` 总是 checkout 当前 main，却从指定 run 下载 APK；`40` 用当前 main 的脚本重新打包；`54` 创建标签时仍 `--target main`。没有核对源 run 的 head_sha、workflow、分支、conclusion 与标签提交。
- **触发条件**：main 在 APK 构建后前进，或手动填入较旧 run_id/不匹配 tag。无需恶意输入即可发生。
- **影响**：Release 标签源码不能解释 APK；模块安装器来自另一提交；相同标签重跑还能覆盖两件产物，无法可靠回溯修复、重现故障或验证用户下载内容。
- **建议**：从指定构建 run 读取并验证 repo、workflow、success、head_sha；checkout 精确 SHA；标签必须指向同 SHA；把 run_id、source_sha、APK 哈希、模块哈希、签名指纹写入机器可读发布清单。正式标签与产物一经发布保持不可变，修订用新版本。
- **验收**：main 在构建后追加提交不会改变该 run 的发布源码；输入失败 run、错误 workflow、错误提交标签时发布被拦截；从 Release 可唯一定位 APK 和模块的源提交。
- **证据等级**：A。

## BR-04｜P1/P2｜版本存在多个来源，versionCode 已发生 51 与 55 分歧

- **证据**：`app/build.gradle.kts:16-17` 为 versionCode 51 / 3.4.3；`app/AndroidManifest.xml:4-5` 为 55 / 3.3.5；`README.md:9` 标称 3.4.3 / 55；`build_module.py:45-50` module.prop 为 3.4.3 / 51。模块 README `196,211` 仍写 22 项，根 README 为 28 项。`release.yml:13,41,49-54` 又独立硬编码版本和资产名。
- **触发条件**：从文档所称 55 版本升级到按 Gradle 配置生成的 51 APK；或修改 tag 却未更新脚本内硬编码元数据。
- **影响**：普通安装可能被识别为降级；下载版本、模块元数据、应用实际版本互相矛盾。不能把 Manifest 55 当作最终产物的版本，Gradle defaultConfig 是必须核验的来源。
- **建议**：建立唯一版本定义，生成 Gradle 元数据、module.prop、产物文件名和文档版本；发布前用 `apkanalyzer manifest version-code/version-name/application-id` 从实际 APK 读取并比较，确保 versionCode 严格大于上一发布。
- **验收**：构建输出、模块、标签、Release 标题/正文、根 README 使用同版本；上一公开 APK 可直接覆盖；只修改一个版本入口即可让所有产物元数据一致；不一致时 CI 失败。
- **证据等级**：A（配置冲突）；已安装旧版的真实版本和最终合并 Manifest 未在本审查中读取，降级是条件风险。

## BR-05｜P2｜打包器只检查 APK 形状，不校验包名、版本、证书和完整安装有效性

- **证据**：`build_module.py:303-317` 仅验证 ZIP、AndroidManifest.xml、classes.dex 和非空，然后直接读取全 APK。`437-447` 的校验只面向 module.prop 字段和安装脚本文本。`release.yml:37-43` 只确认文件存在并输出哈希。
- **触发条件**：误选同名旧 artifact、将其他应用改名 adgod.apk、或 APK ZIP 中带所需条目但签名/DEX/Manifest 无效。
- **影响**：包装成正确名称的模块仍可能带错应用、错版本或不可安装 APK；后续还可能触发 BR-01 的卸载。
- **建议**：打包前验证 APK CRC、应用 ID=`com.adgod.app`、版本匹配、目标 SDK、release 证书白名单与有效签名；将打包器输入定义成含源 SHA/证书/版本/哈希的已验证构建产物。ZIP 形状检查保留作早期校验。
- **验收**：错误包名、旧版本、未签名、签名损坏和仅有空 Manifest/DEX 条目的假 APK 均不能打包；合法 APK 可通过并与 ZIP 内 APK 哈希一致。
- **证据等级**：A。

## BR-06｜P2｜正式构建只执行 assemble，缺少发布前的行为与静态质量门禁

- **证据**：`build.yml:33-43` 仅生成图标并运行 `:app:assembleRelease`；工作流只由 main push/手动触发（`3-6`），没有 pull_request 入口。当前文件清单未发现测试源文件，version catalog 中虽有 JUnit/Compose test 别名，app 构建未接入。
- **触发条件**：shell 生成器、删除边界、回收站恢复或调度逻辑出现可编译的行为回归。
- **影响**：通过构建的 root 清理器仍可能误删、丢失恢复索引或报假成功；问题直到合并 main 或用户设备才发现。这里并不声称 assemble 会失败。
- **建议**：优先加入高价值行为测试：路径授权、特殊文件名、预估无副作用、仅删除勾选项、恢复冲突保留索引、失败退出状态、统计口径；增加 lint 与测试发布门禁，并覆盖 PR；对真实 root 后端做独立设备矩阵。
- **验收**：注入越界路径、换行协议伪记录、回收站恢复冲突、子命令失败任一变体时门禁明确失败；合法场景通过；测试用隔离虚拟文件树/执行器，不在 CI 宿主真实数据路径运行删除。
- **证据等级**：A（检查缺失）；具体风险测试由对应清理引擎工单细化。

## BR-07｜P2｜构建可复现性没有覆盖图标、依赖和工具链

- **证据**：`build.yml:13` 使用 ubuntu-latest，`37` 安装未固定版本 Pillow。`tools/make_icon.py:15-20,51-55` 按宿主存在字体选择，Linux/Windows可得到不同 A 字形，缺字体时静默使用默认字体。`gradle/wrapper/gradle-wrapper.properties` 没有 distributionSha256Sum；actions 使用可变 major tag；目录中未发现依赖锁或 verification-metadata。模块 ZIP 固定时间戳和顺序的实现存在，不能据此推出整个 APK 构建可复现。
- **触发条件**：在不同 runner 镜像、字体安装环境、Pillow/zlib 版本或依赖解析环境重建相同源码。
- **影响**：图标像素和 APK/ZIP 哈希可能变化，无法把同源码不同哈希与供应链异常区分；升级排查缺少可信构建基线。
- **建议**：将字体作为经许可固定输入，固定 Python/Pillow/runner 工具链；补充 Gradle distribution 校验、依赖验证/锁定、Actions SHA。将“固定 APK 输入下模块 ZIP 可复现”和“完整源码构建可复现”分别验收。
- **验收**：两台干净环境使用同源码和固定输入生成五档同哈希图标；同 APK 输入重复打包同哈希；独立干净源码构建按约定比较 APK（若签名导致差异应明确剥离/比对规则）；依赖校验异常阻断构建。
- **证据等级**：A（非固定输入存在）；产物差异未实际构建量测，不能声称已有差异百分比。

## BR-08｜P2｜更新既有 Release 不清理旧资产，无法保证只保留一 APK 一模块

- **证据**：`release.yml:50-52` 对现存 Release 仅 edit 与 upload --clobber。--clobber 覆盖同名资产，不处理其他名字的旧资产。根 README `90` 却承诺只放一个 APK 和一个模块。
- **触发条件**：已有 Release 含旧版本 ZIP、旧 APK 名称或多余产物，再执行当前发布流程。
- **影响**：用户仍会看到旧包，可能装错版本；同一 Release 的资产集合不符合说明。
- **建议**：正式发布优先采用不可变新标签；若业务允许更新草稿，列出精确预期资产集合并在草稿中校验/移除过期资产，成功后再发布；验证资产哈希和 APK 元数据，不以命令零退出代替下载页面验收。
- **验收**：预置含旧资产的草稿，发布完成后恰有预期 APK、模块（及明确允许的校验清单），版本一致且可下载；中途上传失败时不将不完整草稿标成正式发布。
- **证据等级**：A。

## BR-09｜P2｜模块使用固定临时 APK 路径，复制失败可能继续安装旧文件

- **证据**：`build_module.py:62` 固定 `/data/local/tmp/adgod.apk`；`141` 删除的是 `adgod_*`，不包含该点号路径；`142-149` 未判断 cp 结果，只检测目标是文件，随后安装它。
- **触发条件**：临时目录残留上一版 adgod.apk，新 APK 复制失败且旧文件仍存在。
- **影响**：安装脚本可能安装残留版本并报告“安装成功”；损坏残留文件又可能触发 BR-01 的卸载。
- **建议**：用本次安装专属、权限受限的临时目录；只在复制成功且源目标哈希一致后调用 pm；失败立即回退到保留旧版的人工安装路径，清理本次专属临时目录。
- **验收**：预置可识别旧 APK 并注入 cp 失败，pm 不得被调用；并发两次安装时互不覆盖；安装输入哈希必须等于模块中 APK 哈希。
- **证据等级**：A（控制流缺少 cp 检查）；具体失败注入需模拟 shell/设备。

## 需核验、不得直接写成已确认缺陷的事项

- AGP 9.3.3、Kotlin 2.4.20、Compose BOM 2026.09.00、Gradle 9.5.0、platforms;android-37.0 的可用性/兼容性没有联网核验，也没有实际构建；不能凭既往版本记忆认定版本不存在或项目无法编译。
- KernelSU/APatch 管理器如何解释 `META-INF` 入口需按各平台实际版本验收。`UPDATE_BINARY` 依赖 `/data/adb/magisk/util_functions.sh`，但某些管理器可能采用自己的入口；不能只凭此路径认定所有 KSU/APatch 刷入失败。
- module ZIP 已有固定条目顺序、时间戳、压缩方法、CRC 自检；它们是现有优点，优化建议应补齐缺口，不应宣称完全没有校验。
- 根与 library 的 Kotlin 插件用法需结合 AGP 9 内置 Kotlin 机制核验，不能仅因 app 未显式 apply `org.jetbrains.kotlin.android` 就报编译缺陷。


## 2026-12-15 四项 P1 修复回填

原文为修复前审查快照。本次按当前工作区补齐一键防误触、勾选协议与任务授权、规则白名单、回收站索引四项；具体行为、验收命令与设备验证边界见 [P1_SAFETY_FIX.md](docs/P1_SAFETY_FIX.md)。未执行构建，其他调度/构建发布工单保留原审查状态。

# 2026-12-16 同类项目调研与 adgod 优化工单

## 调研结论

| 项目 | 官方资料中值得借鉴的部分 | 对 adgod 的取舍 |
| --- | --- | --- |
| SD Maid SE | StorageAnalyzer 按 App / 用户文件 / 系统数据分类、支持大小排序和历史趋势；CorpseFinder 说明公共文件归属不确定性，风险选项默认关闭。 | 报告中解释路径、类别和判断依据；公共目录只作为线索，不把“未匹配到应用”写成可安全删除。 |
| ClearBox | 自定义规则、NCDU 存储分析历史；发行记录修复过 `.nomedia` 保护并加入 F2FS GC 条件。 | 借鉴规则透明度与分析历史；保留媒体标记保护。GC 和自动周期清理不作为本轮分析功能。 |
| AutoPurge Pro | 提供后台任务、统计、分类日志、规则、扫描/归档；其清理预览只展示 Shell 管理候选项，不代表所有清理器的完整预览。 | 借鉴明确的任务范围与可追溯日志；不把局部候选预览描述成完整估算。 |
| BasicCleaner | 周期配置与操作日志；项目提示清理周期过短可能引起应用问题。 | 只借鉴可追溯日志，不照搬自动清缓存或额外 ART/GC 操作。 |

官方来源： [SD Maid SE README](https://github.com/d4rken-org/sdmaid-se/blob/main/README.md)、[StorageAnalyzer](https://sdmse.darken.eu/storageanalyzer)、[CorpseFinder 说明](https://sdmse.darken.eu/corpsefinder)；[ClearBox README](https://github.com/FLYCOM-E/ClearBox/blob/main/README.md)、[发行记录](https://github.com/FLYCOM-E/ClearBox/releases)；[AutoPurge Pro README](https://github.com/yunyu614/AutoPurge-Pro/blob/main/README.md)；[BasicCleaner README](https://github.com/WeirdMidas/BasicCleaner/blob/main/README.md)。调研依据为上述官方项目资料，未将用户评价或宣传排名当作功能证据。

## 工单

### ADG-UX-01｜P2｜勾选列表支持路径筛选和大小排序（已实施）

**问题：** 安装包、旧文件、缓存排行等扫描可能产生较长候选清单，逐行滚动不便定位。

**实现：** 扫描选择弹窗新增路径筛选和大小降序视图，默认保留扫描原序与全未勾选状态。筛选隐藏已勾选项时显示数量；处理仍使用原始候选集合、任务授权、二次确认和删除前复扫。列表继续使用 `LazyColumn`。

**验收：** 搜索只改变可见行；切换顺序不丢勾选；清空筛选可还原所有候选；筛选隐藏的勾选项会出现在完整二次确认清单中；实际处理仍只接受本任务原扫描中的勾选路径。

### ADG-OBS-01｜P2｜持久执行记录包含单调耗时（已实施）

**问题：** 首页只显示易失的“上次耗时”；日志有开始/结束时间，但无法稳定比较任务用时，系统时钟调整也可能干扰墙钟差值。

**实现：** 任务完成和候选扫描摘要写入单调时钟耗时；首页复用同一格式显示上次耗时。开始/结束日志时间继续保留，便于查看发生时间。

**验收：** 清理、分析、候选扫描和失败任务均记录非负耗时；低于一分钟显示秒，较长任务显示分/小时；墙钟调整不影响耗时计算；分析只报告、不产生删除统计。

### ADG-AN-01｜P2｜存储分析报告覆盖率与未完成原因（已实施）

**问题：** 当前一级目录 `du` 有单目录超时限制并隐藏错误；超时或权限错误的目录会从 TOP 列表消失，报告容易被理解为完整结果。

**建议：** 为每个预期扫描目录记录成功、超时、不可读或无效大小状态；汇总“已完成/总数”，明确列出漏扫路径。有效目录仍可参与 TOP 排名；部分结果不得标成完整。此工单只影响只读分析。

**验收：** 注入一个成功、一个超时和一个不可读目录；有效目录数据保留，失败原因与路径可见，并明确标记部分扫描；任何情况下不执行删除。

**本轮实现：** 读取 `du` 的真实退出状态，统计成功/可枚举一级项目数并保留部分 TOP30；包含隐藏项、排除回收站，单项最多 10 秒、单调计时总预算 210 秒。超时、无效大小、命令失败及预算未扫描路径逐项说明；分区容量失败同样标为部分结果。内部排名路径编码、显示控制字符转义，分析统计固定 `STAT=0|0`。8 项源码导出 shell 的隔离回归通过，未构建及设备验证。

### ADG-AN-02｜P2｜存储和残留报告显示归属证据及不确定性（部分实施：存储与残留）

**问题：** 路径和大小能定位占用，但不能单独证明该目录属于哪个应用或是否可安全清理，特别是共享存储与残留候选。

**建议：** 对可由已安装包名或标准缓存路径验证的项目展示归属及判定依据；无法验证时标为“归属未知/仅疑似”。未知结果继续只报告，不因报告分类而增加删除入口。

**验收：** 已安装包名、标准 cache 子目录和不匹配/无权限目录分别呈现正确证据等级；分析运行和查看结果不会修改候选文件。

**本轮实现：** 存储 TOP30 按标准路径标注用途和判断依据，其余标“归属未知”，链接只计自身。残留报告改为主用户包名精确比对，逐项说明“疑似、归属未确认”，查询失败即停止；大小未知不虚报为测量成功的 0 字节。报告与勾选候选同步严格包名规则，防异常名称伪造记录或使整批失效。缓存排行逐包归属与证据展示仍待续。7 项残留报告隔离回归通过，候选回归扩至 9 项；未构建及设备验证。

### ADG-AN-03｜P3｜保存只读空间快照并显示趋势（待办）

**问题：** 当前日志能回看单次输出，但没有按类别比较空间变化的历史视图。

**建议：** 对存储目录、应用缓存等聚合结果保存本地时间序列快照；优先保存类别、总量和完整性状态，不默认长期留存完整个人路径。显示本次相对上次的增减并允许清除历史。

**验收：** 两次分析可比较同一类别的空间变化；部分扫描结果单独标记、不与完整快照混算；快照写入失败不影响分析报告；该功能不创建任何删除候选或删除操作。

### ADG-UX-02｜P2｜最终确认展示完整勾选清单（已实施）

**实现：** 修复超过 20 项截断及筛选隐藏项无法完整复核的问题；最终确认新增 `LazyColumn`，展示全部勾选路径、精确字节合计和隐藏数量。“返回检查”保留筛选/排序/勾选；确认代次、扫描批次身份及实际勾选内容仍须一致。切页或取消使旧确认失效。原六处 `LazyColumn` 保留，现共七处。仅完成源码交叉审查，未构建或进行设备交互、视觉验证。

### ADG-SAFE-02｜P2｜批量清理入口排除只读分析（已实施）

**实现：** `runAllOnce` 在引擎层同时排除 `isAnalysisTask` 和逐项勾选任务，避免未来调用方将分析报告的 `STAT` 混入清理累计；分析入口仍完整保留，UI 分析继续 `countStats=false`。本轮详细交付、验证与限制见 [续跑报告](docs/RESEARCH_CONTINUATION_2026-12-16.md)。
