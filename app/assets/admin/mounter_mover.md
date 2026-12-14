# ============================================================
# MounterMover —— 聊天软件接收文件的归档
# 每行一条：源路径|目标目录
# ============================================================

# QQ / TIM 接收文件
/storage/emulated/0/tencent/QQfile_recv|/storage/emulated/0/Download/QQ
/storage/emulated/0/tencent/Timfile_recv|/storage/emulated/0/Download/QQ

# 微信下载
/storage/emulated/0/tencent/MicroMsg/Download|/storage/emulated/0/Download/WeChat

# Telegram
/storage/emulated/0/Telegram|/storage/emulated/0/Download/Telegram

# 应用宝
/storage/emulated/0/tencent/yingyongbao|/storage/emulated/0/Download/应用宝

# 说明：
# 1) 该任务只移动文件，不删除
# 2) 移动后聊天软件里"打开文件"仍可用（路径变更由系统媒体库重建）
# 3) 默认全部开启，若不想动某个目录，把对应行前加 #
