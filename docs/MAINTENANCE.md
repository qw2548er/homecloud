# HomeCloud 维护说明

## 定位与原则

- 私人/家庭局域网云盘 + 图库，保持轻量、单进程、易在手机上运行。
- 不引入数据库、Redis、多实例或前端构建链；前端继续使用原生 HTML/CSS/JS。
- 后端运行时只用 Python 标准库；缩略图接口可选使用 Pillow，缺失时自动回退原图。

## 本地测试

在项目根目录执行：

```bash
python3 -m py_compile server.py syspanel.py tests/*.py tools/backup.py
node --check static/app.js
node tests/ui_share_dialog_test.mjs
node tests/ui_gallery_helpers_test.mjs
python3 tests/cloud_safety_test.py
python3 tests/features_test.py
python3 tests/v4_test.py
```

完整的服务端测试与冒烟测试由 `.github/workflows/ci.yml` 在临时端口/临时数据目录运行；测试脚本会自行创建临时目录，不应指向真实的 `/sdcard/我的云盘`。

## 数据与备份

- 整盘备份入口：系统设置 → 应用 → 云盘整盘备份（管理员）。
- 导出包为 ZIP，包含 `manifest.json`、`config.json`（名称与外观）以及 `files/` 下的用户文件。
- 不包含：回收站 `.trash`、历史版本 `.hc-versions`、分享/收藏/最近记录（`.shares.json` 等）。
- 恢复采用**覆盖合并**：备份里同名文件覆盖当前文件，备份里没有的当前文件保留；覆盖前会备份旧文件到临时回滚目录，中途失败自动回滚。
- 恢复前校验备份格式版本、ZIP 路径安全（禁止绝对路径、`..`、符号链接）和大小上限。
- 不备份账号密码、登录会话与本地认证 token；恢复不会修改登录凭据。

## 权限约定

- 云盘整盘导出/恢复、系统设置、用户管理等接口要求管理员。
- 文件写入/删除/移动等接口要求可写账号；只读账号会被 `require_write` 拦截。
- 新增后端路由时沿用现有的 `authorized()`、`require_admin()`、`require_write()` 校验。

## 发布检查

1. 更新 `server.py` 的 `VERSION` 与 `CHANGELOG.md`（必要时更新 `README.md`）。
2. 跑上面的本地测试；确认全部通过。
3. 提交并推送；创建对应 tag/release；确认 GitHub Actions 绿色。
4. 重启运行中的云盘服务并确认 `/api/ping` 返回新版本。

## 已知限制

- 缩略图生成依赖环境里可导入的 Pillow；没有 Pillow 时接口返回原图，界面仍可用但更耗流量。
- 恢复是覆盖合并，不会删除当前云盘里多出来的文件；需要完全还原到旧状态时请在恢复前核对。
- 单进程内存缓存（缩略图解析结果、用量统计等）在重启后失效，属预期行为。
