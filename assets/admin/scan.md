# 扫描规则 3.2

## 安全原则
- 重复/大文件/残留/存储四项只报告不删除（dry-run）。
- 同大小不等于同内容，删除前必须哈希校验与人工确认。
- 残留判定：Android/data 与 obb 目录包名不在已安装列表。
- 白名单：DCIM、Pictures、Documents、Download 中用户文件默认不自动清理。
- 路径必须位于 /storage/emulated/0 内，禁止 .. 穿越与符号链接跟随。
