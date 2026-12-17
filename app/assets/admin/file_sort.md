# ============================================================
# 文件归类
# 每行一条规则：源路径|目标目录
# 源可以是目录（把其中文件移走）或单个文件
# 目标目录不存在会自动创建
# ============================================================

# 截图与录屏归到一处
/storage/emulated/0/Pictures/Screenshots|/storage/emulated/0/Pictures/截图
/storage/emulated/0/DCIM/Screenshots|/storage/emulated/0/Pictures/截图

# 自己按需追加，例如：
# /storage/emulated/0/Download|/storage/emulated/0/Download/待整理

# 说明：
# 1) 只做 mv，不删除任何文件
# 2) 同名文件不会被覆盖：自动在文件名前加时间戳和序号（如 20260101020304_1_name.txt）
# 3) 默认只放保守规则，其他按需自己加
