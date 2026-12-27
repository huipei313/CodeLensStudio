# CodeLens Studio 项目规范

面向嵌入式与系统代码的深度学习与剖析软件（C / C++ / Python / 启动汇编）。已完成 M1 确定性静态引擎、M2 寄存器/汇编/内存/PDF 手册联读、M3 结构化 AI 切片精读与令牌鉴权，以及 v0.5.0 原生 WebView2 桌面窗口、全文搜索、工作台重构与 Windows 安装包打包。

## 红线（不可违反）

1. **外部目录只读**：被打开的项目目录一律只读扫描，不写入、不删除、不在其中生成缓存。`D:\01_学习与项目资料\` 下的任何文件严禁修改、写入或删除，只允许在验收演示时只读打开。
2. **隐私**：源码、测试夹具、文档中不得出现个人姓名、邮箱、手机号、本机用户名路径，也不得硬编码 API Key。
3. **不绑定板卡**：解析引擎不得写死任何具体板卡、芯片型号或某个真实工程的参数与路径。厂商库约定（如 HAL 回调命名）只能以通用规则形式出现。
4. **测试自足**：所有单元测试只使用 `backend/tests/fixtures/` 下的自建合成夹具，不依赖网络和本机其他目录。
5. **不推远端**：除非用户明确要求，不执行 `git push`。

## 环境与工具链

- Windows + PowerShell 5.1。不支持 `&&`，用 `;` 分隔并检查 `$LASTEXITCODE`。
- 后端 `backend/`：用 uv 锁定 Python 3.12（`.python-version` = `3.12`）。不要用系统的 Python 3.14，tree-sitter / pymupdf 可能没有对应的预编译 wheel。
- 前端 `frontend/`：React 19 + TypeScript + Vite 8 + Monaco Editor + PDF.js。生产模式由 FastAPI 静态托管 `frontend/dist`，单端口启动。
- 运行数据（SQLite、克隆缓存、笔记、手册、SVD、汇编缓存、窗口状态、日志）写入 `CODELENS_HOME`，默认是用户目录下的 `.codelens-studio`，不写进仓库。

## 常用命令（PowerShell）

```powershell
.\start.ps1                                                    # 构建并以单端口/桌面窗口启动
.\start.ps1 -Dev                                               # 前后端热更新
.\packaging\build.ps1                                          # 构建 Windows 安装包与便携包
uv sync --project backend --locked
uv run --project backend --offline --locked pytest backend/tests
uv run --project backend --offline --locked ruff check backend packaging
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run typecheck
npm.cmd --prefix frontend run build
```

## 后端结构

| 模块 | 职责 |
| --- | --- |
| `codelens/scanner.py` | 只读遍历目录、编码识别、语言判定 |
| `codelens/parsing/` | tree-sitter 事实抽取，每个文件独立、可缓存 |
| `codelens/noise.py` | 可配置降噪规则 |
| `codelens/graph.py` | 跨文件符号解析、调用图、入口发现、执行上下文 |
| `codelens/slicer.py` | 执行切片 |
| `codelens/audit.py` | 中断安全审计 |
| `codelens/text_search.py` | 项目全文搜索（正则走受限并发的子进程超时隔离） |
| `codelens/store.py` | SQLite 与笔记 JSON |
| `codelens/svd.py`、`svd_parser.py` | SVD 索引、离线缓存、继承与数组解析 |
| `codelens/compiler.py` | 工具链探测、片段编译与反汇编行号 |
| `codelens/memory.py`、`memory_tools.py` | MAP、ELF、结构体布局与位级转换 |
| `codelens/manuals.py` | 手册副本、PyMuPDF 页索引与 SQLite 锚点 |
| `codelens/llm.py` | OpenAI 兼容端点配置、凭据管理与结构化调用 |
| `codelens/lessons.py`、`lesson_context.py`、`lesson_schema.py` | AI 切片精读、上下文重构、严格引用校验与缓存 |
| `codelens/report.py` | Markdown 学习报告导出 |
| `codelens/gitclone.py` | GitHub 地址解析、浅克隆、超时与安全缓存替换 |
| `codelens/workspace.py` | 导入任务、项目加载、缓存复用、多进程解析 |
| `codelens/views.py` | 把分析结果整理成接口返回的数据 |
| `codelens/access.py` | 本机/回环校验、局域网令牌会话鉴权与本机控制令牌 |
| `codelens/desktop.py` | WebView2 原生桌面窗口、主题同步、目录选择与状态持久化 |
| `codelens/system.py`、`updater.py` | 桌面系统集成与 GitHub Releases 更新检查、校验及手动覆盖启动 |
| `codelens/paths.py`、`process.py` | 源码/打包双模式路径解析与子进程凭据剥离 |
| `codelens/api.py` | FastAPI 接口与静态托管 |
| `codelens/errors.py` | 可以直接展示给用户的错误 |
| `codelens/__main__.py` | 命令行与单实例桌面/服务启动入口 |
| `packaging/` | PyInstaller 规格、许可证收集、`build.ps1` 与 C# 安装/卸载程序 |

## 前端结构

| 位置 | 职责 |
| --- | --- |
| `src/App.tsx` | 项目加载、连接探测、导航历史、多标签、切片与面板编排 |
| `src/api.ts`、`src/types.ts` | 接口封装与返回类型，须与 `views.py` 及后端接口保持一致 |
| `src/commands.ts`、`src/prefs.ts` | 全局命令注册、菜单布局、快捷键与偏好/会话持久化 |
| `src/inline.ts`、`components/InlineCallee.tsx`、`ZonePortal.tsx` | 在 Monaco 行间原地展开被调函数 |
| `src/components/CodeEditor.tsx` | 按需懒加载的 Monaco 只读代码编辑器（含注册表/锚点/展开交互） |
| `src/components/EditorTabs.tsx`、`MenuBar.tsx`、`StatusBar.tsx`、`Palette.tsx` | 工作台多标签、主菜单、状态栏与命令/符号快速跳转面板 |
| `src/components/SearchPanel.tsx`、`NotesPanel.tsx`、`SettingsDialog.tsx` | 全文搜索、笔记总览与分类设置对话框 |
| `src/components/Overlays.tsx`、`ErrorBoundary.tsx` | 顶层 Toast/确认弹窗/右键菜单与 React 错误边界 |
| `src/components/` 其余组件 | 入口、文件树、审计、上下文、AI 精读、寄存器、汇编、内存、手册与导入弹窗 |

## 约定

- 修改了事实抽取的输出时，必须递增 `parsing/__init__.py` 中的 `PARSER_VERSION`，否则会读到旧缓存。
- 静态分析推断出来的关系（函数指针、弱回调桥接、宏展开）必须带标记，界面上不能与直接调用混为一谈。
- `start.ps1` 与 `packaging/build.ps1` 只写 ASCII：PowerShell 5.1 会把无 BOM 的 UTF-8 脚本按本地编码读取。
- `packaging/installer/*.cs` 使用 Windows 自带的 C# 5 编译器（`.NET Framework 4.x`），不要使用 C# 6+ 语法。
- 服务默认只监听 `127.0.0.1`；局域网模式必须提供强随机 `CODELENS_ACCESS_TOKEN`，且系统操作与 AI 设置仅限服务本机回环地址。
- 文件读取接口只能访问已扫描的项目内文件；`Delete` 项目保留笔记、手册、锚点和学习缓存，不删除本地源目录。
- 每次推送到 `main` 由 `.github/workflows/release.yml` 自动发布 GitHub Releases；软件启动静默检查新版本（可关），下载覆盖需用户手动确认并校验 SHA-256。本仓库以 GNU AGPL-3.0 开源（见根目录 `LICENSE`）。
