# 宿主能力核查与最小实验

核查日期：2026-12-10（Asia/Singapore）。当前安装包 `chatgpt 26.1120.41243`；本机 `codex-cli 0.172.0`、Git 2.50.1、Python 3.10.12、Linux。CLI 版本仅作为命令行安装器证据，不作为桌面 UI 扩展能力的证明。

## 原生 Changes / Review

官方[代码审查说明](https://learn.chatgpt.com/docs/code-review)已经描述多文件夹项目的多仓库切换，以及 Unstaged / Staged / Commit / Branch / Last turn 范围。因此“原生绝对不支持多个仓库”这个假设不成立。

本会话公开工具 `open_in_codex` 接受 `target.type=review`、单一路径及 `unstaged/staged/branch/last-turn` 范围；分支视图支持 `baseBranch`。这是**打开已有原生 Review 的接口**。本次检查到的公开插件清单、MCP 接口和文档中，没有发现“注册多个仓库为 Changes provider”或“向原生 Changes 注入差异数据”的公开能力。这个结论限于本次可查公开接口，不声称所有内部实现都不存在。

最小原生实验：对真实子仓库传入明确路径与父提交基准调用打开工具。响应为 `status=queued`。可用的 UI 自动化库存仅提供内置浏览器和 MCP Apps 表面，未能观察原生 Review。因此记录为**已发出、已排队，展示未验证**；不将其作为阶段 1 成功证据。

## 独立差异面板

先创建一个只接受仓库路径和指定 SHA 的临时 HTTP 实验，在 Git 主机监听随机 `127.0.0.1` 端口。实验使用真实子仓库中的完整提交 SHA，Git 返回 5460 字节补丁；业务仓库的提交号保留在本地验收记录中。内置浏览器实际显示主机名、目标路径、该 SHA 和补丁；DOM 与截图均观察到内容。

随后完整插件面板也在同一聊天的内置浏览器实际运行，验证了仓库列表、切换到子仓库、设置指定提交、选择文件、带旧/新行号的着色 diff。真实工作区取消扫描时观察到 partial 和 cancelled。**不是仅凭打开请求判断成功。**

这里是 Codex 支持的浏览器 tab 面板，不是原生 Changes，也不是注册过的 MCP App iframe。[官方 MCP UI 文档](https://developers.openai.com/plugins/build/chatgpt-ui)说明 MCP Apps 资源及 iframe 机制，但其描述不足以证明任意本地插件在当前 Codex 表面一定支持该 UI。首版不注册虚构的 `.app.json` 服务 ID，不声称验证了 MCP Apps UI。

## 执行位置与路径

本地 Git、Python HTTP 服务与 stdio MCP 都在验收执行主机的 Linux 环境运行。内置浏览器可访问该主机的 loopback 服务，页面返回的主机与仓库路径和终端读取一致。未读取客户端内部进程信息来推测浏览器进程位置；验证的是当前可达性。

所有仓库路径只由 Git 主机解析。浏览器通过带临时令牌的本地接口拿到文件清单和补丁文本，不执行 Git、不自行读取桌面文件系统。异机、SSH 和容器场景需要明确转发；当前没有自动路径映射或隧道功能。

## 插件 SDK 与安装

[官方插件打包文档](https://developers.openai.com/plugins/build/plugins)规定 portable `plugin.json`、`mcp.json`、技能及本地 marketplace 布局；[本地执行说明](https://developers.openai.com/plugins/deploy/desktop-only)给出了 stdio 与 `${PLUGIN_ROOT}` 启动方式。交付包遵循这一路径，不改桌面客户端文件。

MCP 适配器通过[公开 stdio 协议](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports)提供工具；已验证 JSON-RPC 初始化、工具列表、真实比较，以及通过工具启动面板后 stdio 进程退出面板仍可工作。HTTP 适配与 MCP 分离，没有把 CLI review 的文本结果冒充桌面扩展。

本地 marketplace 的注册/安装结果及新会话激活边界，以 [验收记录](VALIDATION.md) 为准。没有发布到公开插件目录。公开分发本地执行插件还有独立审核要求，不属于本次本地交付。
