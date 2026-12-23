# 审核并迁移草稿集合

请先在授权的 Windows 帐户下创建并验证集合备份，并将备份、源 ZIP、预检报告、编号映射和导入回执保存在私有位置。若集合由计划任务中的服务帐户运行，请在有相应权限的既有帐户下执行所需操作。

先通过 **Settings → Restore a collection from a backup** 恢复到单独的演练目录。在目标集合设置中启用需要的语言、文档类型及自定义字段。通过原稿 PDF 检查图纸及中文版本，并确认普通文章可编辑。请参阅[英文操作说明](reviewed-transfer.md)，其中包含完整的 Windows PowerShell 演练命令。

用 `python -m kbforge transfer SOURCE export ARCHIVE` 导出验证过的草稿 ZIP。用 `python -m kbforge transfer DESTINATION preview ARCHIVE PLAN` 审核整个批次的兼容性及编号映射。目标编号从当前格式中已使用、停用、保留或存在历史记录的最高序号之后分配。用 `python -m kbforge transfer DESTINATION apply ARCHIVE PLAN --approve DIGEST` 应用审核过的计划。申请写入锁后会再次校验源 ZIP 和目标集合。若中途退出，请停止工作区并以同一计划运行 `python -m kbforge transfer DESTINATION recover PLAN`。已有草稿和发布内容可分别核对。

源目录可就地扫描、筛选、审核和创建草稿。以原稿呈现的 PDF 在导出时保留原始字节。原页支持缩放、键盘操作及手形拖动。源修订日期可保留年、月或日精度，证据保存在本地源目录。另存为发布 PDF 时，文件名包含修订版，云端同步由操作人员单独核对。AI 资格审核与源目录的展示和排除状态分别管理。
