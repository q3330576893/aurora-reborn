# ============================================================
# 黑名单 —— 额外要清理的路径
# 一行一条，目录会删除其中所有文件，文件直接删除
# 注意：白名单优先级更高
# ============================================================

/storage/emulated/0/Android/data/com.tencent.mm/cache
/storage/emulated/0/Android/data/com.tencent.mobileqq/cache
/storage/emulated/0/Android/data/com.xingin.xhs/cache
/storage/emulated/0/Android/data/com.ss.android.ugc.aweme/cache
/storage/emulated/0/Android/data/com.smile.gifmaker/cache
/storage/emulated/0/.thumbnails
/storage/emulated/0/.trash
/storage/emulated/0/LOST.DIR

# 说明：
# 1) 这里列的都是"缓存/临时"目录，删除不影响账号与聊天记录
# 2) 不要把 /data/data 下的目录写进来，可能导致应用异常
# 3) 想加自己的目录，直接追加一行完整路径
