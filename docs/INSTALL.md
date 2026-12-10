# 安装与运行

## 环境与路径

- Python 3.10+、Git 2.31+；无需 pip/npm 依赖。
- 首版正式验证环境为 Linux / POSIX。macOS 未实测；Windows 的 stdio 启动器使用的 pipe selector 尚未适配，不能宣称 Windows 已支持。数据层不依赖桌面宿主，后续可替换启动器。
- 仓库路径属于**执行 Git 的主机**。浏览器只接收 HTTP JSON 和文本，不读取本机文件路径。不要把容器路径或远端 Linux 路径转换成桌面路径后传给 Git。
- 相同主机的重复进程可共享 `--state-dir` 的读取，但首版不支持多个服务同时写同一个状态目录；每个活跃工作区请使用各自的状态目录。

## 独立启动（立即可用）

解压交付包并进入 `multi-repo-review` 目录：

```bash
python3 review.py serve --root /path/to/workspace
```

多工作区、多扫描根可重复 `--root`。未指定端口时，系统分配空闲 loopback 端口。只监听 `127.0.0.1`，不开放局域网。输出的一行 JSON 包含 `url`、进程号、主机及工作区身份。

把完整 `url` 在 Codex 当前聊天的内置浏览器中打开。页面会移除地址栏中的临时令牌，并在当前浏览器会话中保留它。不要只复制去掉 `#` 后内容的地址给新浏览器。服务重启后使用新的完整链接。

可固定端口及状态目录：

```bash
python3 review.py serve --root /path/to/workspace --port 8765 --state-dir /path/to/plugin-state
```

默认状态目录为宿主提供的 `PLUGIN_DATA`，否则为用户目录下的 `.local/state/multi-repo-review`。仅保存扫描策略、手动路径及每个 worktree 的比较偏好，不保存业务 diff。工作区身份绑定主机及规范化扫描根路径集合；更换根集合使用另一套配置。

停止：页面底部“停止本次查看服务”，或在运行终端按 Ctrl+C。MCP 启动的面板为独立进程，stdio 工具进程退出不会自动关闭面板。

## 安装为 Codex 本地插件

本包已包含官方 portable 布局的 `plugin.json`、`mcp.json`、`skills/` 和本地 marketplace。

```bash
codex plugin marketplace add /absolute/path/to/multi-repo-review
codex plugin add multi-repo-review@multi-repo-review-local --json
```

这是受支持的 marketplace 安装命令，不修改桌面程序安装包。也可在桌面插件目录中选择已配置的 `Multi Repo Review Local` 来源安装。桌面来源发现、安装及热加载能力以当前客户端为准；安装后通常需要刷新客户端并开始新聊天，才能获得新工具和技能。不要为加载插件强行中断正在工作的聊天。

安装成功与 UI 成功是两项检查：安装返回成功后，仍要在新会话中调用 `open_workspace`，打开返回链接，并查看实际页面内容。本次交付的两项验证程度分别记录在 [宿主报告](HOST-CAPABILITIES.md) 和 [验收报告](VALIDATION.md)。

## 使用

1. 扫描设置中填写 Git 主机上的根路径，每行一项；可手动补充根路径之外的已知仓库。排除规则是目录名称或相对路径 glob，不采用父仓库 `.gitignore` 来裁剪发现。
2. 查看顶部覆盖状态。达到预算、深度、无权限、链接跳过或取消时，覆盖详情解释原因。已登记但本次未发现的路径保留“未覆盖或失效”提示，不自动当作删除。
3. 从仓库组选择工作目录；路径和分支帮助区别同名仓库和 worktree。状态概览的未跟踪数量使用 Git normal 模式，目录可能合并计数；文件清单会展开，因此两者数量可能不同。
4. 选择比较范围。指定提交相对第一父提交；基准模式为 `base → HEAD` 直接比较。每个 worktree 单独记忆引用。界面显示解析后的 SHA 和比较方向。
5. 搜索路径、过滤状态，点击文件载入 diff。单文件先读 200 KB，可增加至 2 MB；仍超限就显示截断提示。每次渲染先展示 1500 行，可继续加载。文件树超过 500 个匹配项时提示继续搜索。
6. “刷新工作区”重新扫描、读取状态及文件清单；“刷新此文件”只重读所选范围。索引和工作目录是读取时实时状态，提交两端则固定为已解析的 SHA。

错误处理：引用不存在则在该仓库更正引用；失效/移动路径需重新扫描或补充新位置；Git 不可访问需处理目录权限或 safe.directory 信任后再试。插件不会自动修改 Git 信任设置。浅克隆缺少第一父提交时会明确报错，不伪装成根提交。

## 远程主机与容器

当前验证的是此聊天的内置浏览器可访问 Git 执行主机的 loopback 服务。不同主机不自动成立。插件不负责建立 SSH 连接或隐式映射端口。

如果 Git 在远端，先在远端用 `--port PORT` 启动，再由用户已有的 SSH 配置做**同端口**转发：

```bash
ssh -N -L 127.0.0.1:PORT:127.0.0.1:PORT your-git-host
```

浏览器使用相同端口的 `http://127.0.0.1:PORT/#TOKEN`。同端口是当前 Host/Origin 校验的要求；端口冲突时应换一个两端都空闲的端口重新启动。不要改成 `0.0.0.0`。SSH、容器转发、异机桌面本次未实测。

## 更新

先停止旧查看服务。替换**源码 marketplace 指向的插件目录**，执行：

```bash
codex plugin add multi-repo-review@multi-repo-review-local --json
```

本次实测重复执行 `plugin add` 会刷新本地缓存，已按字节核对与源码一致。`plugin marketplace upgrade` 只用于 Git marketplace，对本包的本地目录来源会报“不属于 Git marketplace”，因此不用于本地更新。

桌面本地安装会使用缓存副本；替换源码文件并不保证活跃聊天立刻更新。刷新客户端/新建会话后核对插件版本。比较偏好可保留在原 `--state-dir`；首版状态结构未来升级会需要迁移策略。

## 卸载

先停止已启动的查看服务，再执行：

```bash
codex plugin remove multi-repo-review@multi-repo-review-local
codex plugin marketplace remove multi-repo-review-local
```

插件安装器管理安装缓存；源码交付目录和偏好文件独立保留。若不再需要，可由用户删除该插件自己的状态目录与源码目录；不需操作任何业务仓库。没有后台系统服务、客户端注入、仓库 hook 或计划任务。
