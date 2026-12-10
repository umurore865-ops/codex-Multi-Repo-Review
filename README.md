# Multi Repo Review 0.1.0

在一个 Codex 聊天旁统一查看多个独立 Git 仓库的只读差异。无需改造业务目录，也无需把每个仓库分别建成项目。

本版是**本地插件包（skill + stdio MCP）与独立浏览器面板**。不是原生 Changes provider，也没有假冒注册的 MCP App。已在当前 Linux 桌面客户端的内置浏览器实际展示真实子仓库提交差异。

- 根仓库、嵌套仓库、父仓库忽略的独立仓库、子模块及 linked worktree 的发现。
- 多扫描根路径、手动补充、预算、排除目录、取消与明确的覆盖说明。
- 未暂存（含未跟踪）、已暂存、指定提交、指定基准到 HEAD 四种比较。
- 按仓库分组的文件树、搜索、状态过滤、逐行统一 diff、二进制说明和大 diff 按需读取。
- 各 worktree 的比较配置独立保存；不按修改时间推断聊天归属。

## 快速启动

需要 Python 3.10+、Git 2.31+。本版在 Linux 验证；其他系统的支持边界见安装说明。运行时不安装第三方包、不联网。

在本插件目录运行，路径替换为 **Git 所在主机**上的实际工作区：

```bash
python3 review.py serve --root /path/to/workspace --root /another/workspace
```

进程会输出一行 JSON，其中 `url` 是本次会话链接。保持进程运行，将完整链接在当前聊天的内置浏览器打开。可以把这条操作直接交给 Codex。第一次页面加载会自动扫描；通过“扫描设置”控制范围。

插件安装后可说：“用 Multi Repo Review 打开当前工作区的多仓库变更面板”。工具返回链接后仍需打开并确认页面显示。

## 交付文档

- [安装、启动、使用、更新与卸载](docs/INSTALL.md)
- [目标审视、模型及范围取舍](docs/DESIGN.md)
- [宿主能力实测与限制](docs/HOST-CAPABILITIES.md)
- [验收结果与未覆盖场景](docs/VALIDATION.md)
实际业务工作区的详细验收数据仅保存在原本地交付目录，不包含在此源码仓库中。

## 结构与检查

`multirepo/core.py` 是独立 Git 数据层；`server.py` 是 loopback HTTP 适配；`mcp.py` 是 stdio 工具适配；`ui/` 是无框架界面。没有业务仓库写操作。插件源码、测试、状态文件均无需放入业务产品仓库。

```bash
python3 -m unittest discover -s tests -v
node tests/test_diff.mjs
python3 tests/http_smoke.py
```

最后一项需要允许监听本机 loopback 端口。无需 Node 运行产品；Node 只用于前端纯函数检查。
