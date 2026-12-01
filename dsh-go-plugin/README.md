# 我的云盘 · dsh-go 插件

给 DSH App 加一个原生入口：

- 输入框上方状态条：「云盘 v1.6.x 运行中」（服务没起来显示「云盘未运行」）
- 点状态条打开面板：状态 / 版本 / 存储 / 端口、一键复制访问地址、公网地址打开、刷新
- 加号面板里也有「云盘」工具入口

数据来自手机本机云盘服务 `http://127.0.0.1:8899`，按 30 秒自动刷新。

## 安装

把本目录放到手机上的 `~/.dsh/dsh-go/plugins/local-homecloud`（或直接从仓库路径安装）：

```sh
dsh plugin --profile web add ./dsh-go-plugin
```

装上即生效；改了 `lib/` 里的代码后，去 App 的「引擎」页重启一次引擎。

卸载：`dsh plugin --profile web remove local-homecloud`，再删目录。
