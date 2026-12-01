# 我的云盘 HomeCloud

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB.svg)
![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)

简体中文 | [English](README.en.md)

自己用的小网盘，界面按电脑版网盘客户端做（左侧导航 + 顶栏 + 文件列表）。
手机或电脑都能当存储，同一个 WiFi 下用浏览器访问，不花一分钱、不限速。

> 为什么又造一个网盘？因为「把文件放在自己手里」这件事本来就不该需要会员。
> 一个 Python 文件、零第三方依赖，扔在手机上就能当家庭网盘用，代码全部开源。

## 手机当存储（推荐：手机常年插电放家里）

1. 打开 DSH App 的终端（或者直接让我在你手机上启动）。
2. 运行：

   ```bash
   cd /root/workspace/homecloud
   python3 server.py --port 8899
   ```

3. 终端会打印局域网地址，例如 `http://192.168.1.8:8899`。
4. 家里的电脑 / 平板 / 另一台手机，用浏览器打开这个地址即可。

存储目录默认是 `/sdcard/我的云盘`，在手机「文件管理」里能直接看到，复制备份都方便。
想加访问密码：`python3 server.py --password 你的密码`。

> 手机和电脑要连在同一个局域网里才能互访：一般在同一个 WiFi 下；没有 WiFi 的话，
> 用手机开热点、电脑连这个热点，或者用数据线 USB 共享网络也可以。

停止服务：回到终端按 `Ctrl+C`；后台启动的话执行 `pkill -f "server.py --port 8899"`。

## 电脑当存储

1. 电脑装 Python 3（<https://www.python.org/downloads/>，安装时勾选 Add to PATH）。
2. 把整个 `homecloud` 文件夹拷到电脑。
3. 双击 `start-windows.bat`（或命令行运行 `python server.py`）。
4. 电脑浏览器打开 `http://127.0.0.1:8899`；手机打开服务启动时打印的局域网地址。

存储目录默认在文件夹里的 `storage/`，也可以用 `--root` 指定，比如 `--root D:\云盘`。

## 用 Docker / NAS 跑

```bash
docker compose up -d --build
```

打开 `http://宿主机IP:8899`，数据在 `./storage` 里。想加密码就取消 `docker-compose.yml`
里 `HC_PASSWORD` 的注释。家里有 NAS / 小主机的话，这是最省事的常驻方式。

## 功能

- 上传（拖拽 / 多选 / 大文件流式上传）、下载、文件夹打包下载
- **断点续传**：自动 4MB 分片上传，网络断了会重试，失败可点「重试」从断点继续
- 新建文件夹、重命名、删除 → 回收站（可还原、可清空）
- 列表 / 网格视图，按名称、大小、修改时间排序
- 图片、视频、音频、文本在线预览
- 图片 / 视频 / 文档分类，全盘搜索，一键复制下载链接
- **分享链接**：任意文件 / 文件夹一键生成免登录下载页，支持 1 天 / 7 天 / 30 天 / 永久有效期，侧栏「我的分享」里随时取消
- **分享提取码**：创建分享可加提取码和下载次数上限（1 次 = 一次性链接），对方输对提取码才能下载
- **分享访问统计**：每个分享记录访问/下载次数、最近访问记录和近 14 天趋势图（IP 只显示网段），「我的分享」里点统计图标查看，分享页底部也会显示访问次数，统计可导出 CSV
- **离线下载**：侧栏「离线下载」页把直链下载和 BT / 磁力两种方式放在一起，服务端断点续传、进度实时刷新
- **在线解压**：文件「更多」菜单里一键解压 zip / tar / 7z / rar 到同名文件夹（带路径穿越防护）
- **系统设置页**：概览 / 网络 / 账号 / 应用四个分组，服务、自启、穿透、密码、多用户、备份、入口都在页面里
- **开机自启**：登录 shell 钩子 + 守护进程，服务挂了 10 秒内自动拉起
- **内网穿透**：Cloudflare 免费快速隧道，不用账号 / 公网 IP 就给一个 https 公网地址
- **访问密码**：在「系统设置」里一键设置 / 修改 / 关闭，浏览器和 WebDAV 共用
- **云盘名称可改**：系统设置 → 概览里随时改名字（页面标题、侧栏、登录页同步更新）
- **账号头像**：侧栏顶部账号卡可上传头像（PNG/JPG/WebP/GIF，2MB 内），支持移除；账号卡置顶显示
- **外观自定义**：系统设置 → 应用里换主题色（8 个预设或自定义 #RRGGBB）和云盘图标（6 个预设），PWA 图标同步
- **多用户**：管理员密码设好后可添加普通账号，每人独立目录、可设只读；账号可改名、改密码
- **相册自动备份**：系统设置里配置来源目录和间隔，服务按间隔增量备份手机相册（SHA1 去重），保留最近 30 次备份记录，可配置排除关键词（如 Screenshots）
- **WebDAV**：`/webdav` 入口，可以把云盘映射成网络驱动器（macOS / Windows / 安卓文件管理器）
- **手机入口**：PWA「安装到桌面」+ dsh-go 插件（状态条 / 概览 / 离线下载任务 / 相册备份面板）
- 手机浏览器同样适配

## 注意

- 默认只建议在家庭局域网内用，不要直接把端口映射到公网。
- 手机当存储时，保持系统和 DSH App 在后台运行；建议插着电、关掉电池优化。
- 端口被占用就换一个：`--port 8900`。
- 数据都在存储目录里，换设备时把整个文件夹拷走即可。

## 相册备份（可选）

```bash
# 把手机相册增量备份进云盘，重复照片按 SHA1 自动跳过
python3 tools/backup_photos.py --src /sdcard/DCIM/Camera --dest /sdcard/我的云盘/手机相册
```

电脑上同理：`--src D:\Photos --dest D:\云盘\照片`。想先看看会复制哪些，加 `--dry-run`。
可以配合 cron / Windows 任务计划定时跑。

## 开机自启

侧栏「系统设置 → 开机自启」一键开关。开启后：

- 在 `~/.profile` / `~/.bashrc` 放一个启动钩子，DSH 环境里一开终端 / 登录 shell 就自动把云盘拉起来
- 同时启动守护进程 `scripts/daemon.py`，云盘进程挂了 10 秒内自动重启
- Android 真·开机还需要在系统设置里允许 DSH App 自启动

关闭开关会移除钩子并停掉守护进程。

## 内网穿透（外网访问）

侧栏「系统设置 → 内网穿透」点「开启」。用 Cloudflare 免费快速隧道，不用注册账号、也不用公网 IP，
会拿到一个 `https://xxxx.trycloudflare.com` 的公网地址：

- 首次开启自动下载 `cloudflared`（约 40MB，国内可能较慢，页面会显示进度状态）
- 重启服务后地址会变，适合临时给朋友分享、或者自己在外面看文件
- 快速隧道有频率限制（同一出口 IP 短时间建太多次会返回 429），失败就等几分钟再试；
  手机流量网是共享 IP，更容易被限流，建议在 WiFi 下开穿透
- ⚠️ 穿透后就是公网可访问，**建议启动时加访问密码**（`python3 server.py --password 你的密码`），不要放敏感文件
- 不想用随时在页面里关闭

已经装过 cloudflared 的话，可以用 `HC_CLOUDFLARED_BIN=/path/to/cloudflared` 指定，省得再下载。

## WebDAV（映射网络驱动器）

云盘自带 WebDAV 入口，地址是 `http://<手机局域网IP>:8899/webdav`（在「系统设置」页里有显示和复制按钮）。
账号密码就是「系统设置」里的访问密码；没设密码时不需要认证（建议设置一个）。

- **macOS Finder**：`⌘K` 连接服务器，输入 WebDAV 地址，用户名随便填，密码填访问密码。
- **Windows 资源管理器**：

  ```bat
  net use Z: http://192.0.2.10:8899/webdav /user:any 你的密码
  ```

  Windows 默认不允许在 HTTP 上用 Basic 认证，需要先放宽（管理员权限）：

  ```bat
  reg add HKLM\SYSTEM\CurrentControlSet\Services\WebClient\Parameters /v BasicAuthLevel /t REG_DWORD /d 2
  net stop webclient & net start webclient
  ```

- **安卓**：任意支持 WebDAV 的文件管理器（如 Solid Explorer）里添加 WebDAV 存储，填地址和密码。

配合「内网穿透」也能从外网用 WebDAV，不过公网地址重启会变，建议先开访问密码。

## 多用户（可选）

先在「系统设置 → 访问密码」设置管理员密码，再在「多用户」卡片里添加账号：

- 每个普通用户有自己的目录（默认用用户名），登录后只能看到自己的文件
- 可以勾选「只读账号」，只允许浏览和下载
- 管理员用用户名 `admin` + 访问密码登录，能看到全部文件和系统设置
- 普通用户也有自己的分享、回收站和 WebDAV（各用各的用户名密码）

## 相册自动备份

「系统设置 → 相册自动备份」里填来源目录（如 `/sdcard/DCIM/Camera`）、云盘里存的目录名和间隔，
打开开关后云盘服务会按间隔增量备份，重复照片按 SHA1 自动跳过；也可以点「立即备份」手动跑一次。
命令行版本在 `tools/backup_photos.py`。

## 离线下载（直链 / BT 磁力）

侧栏「离线下载」页里两种方式放在一起：

- **直链下载**：粘贴 http(s) 直链，服务端断点续传拉到云盘，有进度、速度和取消
- **BT / 磁力**：粘贴 `magnet:` 链接，用 aria2 下载（`apt install aria2`；支持多文件种子，下完自动停）

任务离开页面也会继续跑，进度实时刷新。

## 在线解压

文件「更多」菜单里选「解压到…」：

- zip（`.mrpack` / `.jar` / `.apk` 都是 zip）、tar / `.tar.gz` / `.tar.xz`：内置实现，无需装东西
- 7z 需要 `p7zip-full`，rar 需要 `unrar`（装了自动启用）
- 解压到同名文件夹，带路径穿越防护；进度在「离线下载」页的「解压任务」里看

## 分享提取码 / 下载次数 / 访问统计

创建分享时可以勾「需要提取码」（默认随机 4 位，可自己改）和设置下载次数上限（1 次 = 一次性链接）。
对方打开链接先输提取码，输对才能下载。

「我的分享」列表里每个分享会显示访问次数、下载次数，点统计图标能看最近 30 条访问记录；
分享页底部也会显示「已被访问 N 次 · 已下载 N 次」。

## 手机入口（两种方式）

**方式一：PWA 安装到桌面**：系统设置 → 应用 → 「安装到桌面」，手机桌面会出现一个像原生 App 的图标。

**方式二：DSH App 内插件**（`dsh-go-plugin/` 目录是插件源码）：
在手机上把插件目录装进当前引擎即可（App 的 dsh-go 原生界面会出现「云盘」状态条和面板）：

```sh
dsh plugin --profile web add ~/.dsh/dsh-go/plugins/local-homecloud
```

装好后 App 输入框上方有「云盘 v1.7.x 运行中」状态条（有传输任务时显示「云盘 · N 个任务」），
点开面板能看状态/存储/端口、复制访问地址、公网打开；还有两个面板：**离线下载任务**
（加号面板里也有「下载」入口）和 **相册自动备份**（可一键「立即备份」）。
输入框上方还有「传输」胶囊，点一下直接打开离线任务面板。没出现就去 App 的「引擎」页重启一次引擎。

## 启动参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--root` | 手机 `/sdcard/我的云盘`，电脑 `./storage` | 存储目录 |
| `--port` | `8899` | 端口 |
| `--password` | 空 | 访问口令，留空则局域网内免密 |
| `--name` | `我的云盘` | 云盘名称 |

对应环境变量：`HC_ROOT` / `HC_PORT` / `HC_HOST` / `HC_PASSWORD` / `HC_NAME`（Docker 里用）。

## 目录结构

```
homecloud/
├── server.py          后端（Python 标准库，零依赖）
├── static/            前端页面
│   ├── index.html
│   ├── style.css
│   └── app.js
├── tools/             小工具（相册增量备份）
├── scripts/           开机自启钩子 + 守护进程
├── tests/             冒烟测试（python tests/smoke_test.py）
├── .github/workflows/ CI 与 Release 自动打包
├── Dockerfile         Docker / NAS 部署
├── docker-compose.yml
├── start-phone.sh     手机 / Linux / macOS 启动脚本
├── start-windows.bat  Windows 启动脚本
├── CHANGELOG.md       更新日志
├── README.en.md       English README
├── README.md
└── LICENSE            MIT 开源协议
```

## 开源协议

本项目基于 [MIT License](LICENSE) 开源：可以随便用、随便改、随便拿去商用，保留版权声明即可。
