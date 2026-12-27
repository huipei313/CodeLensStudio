# CodeLens Studio 项目规范

面向嵌入式与系统代码的深度学习软件。M1 提供确定性静态引擎，M2 加入寄存器、汇编、内存剖析和 PDF 手册联读，M3 待定。
当前阶段为 **M2**，不依赖任何 AI Key。

## 红线（不可违反）

1. **外部目录只读**：被打开的项目目录一律只读扫描，不写入、不删除、不在其中生成缓存。`D:\01_学习与项目资料\` 下的任何文件严禁修改、写入或删除，只允许在验收演示时只读打开。
2. **隐私**：源码、测试夹具、文档中不得出现个人姓名、邮箱、手机号、本机用户名路径，也不得硬编码 API Key。
3. **不绑定板卡**：解析引擎不得写死任何具体板卡、芯片型号或某个真实工程的参数与路径。厂商库约定（如 HAL 回调命名）只能以通用规则形式出现。
4. **测试自足**：所有单元测试只使用 `backend/tests/fixtures/` 下的自建合成夹具，不依赖网络和本机其他目录。
5. **不推远端**：除非用户明确要求，不执行 `git push`。

## 环境与工具链

- Windows + PowerShell 5.1。不支持 `&&`，用 `;` 分隔并检查 `$LASTEXITCODE`。
- 后端 `backend/`：用 uv 锁定 Python 3.12（`.python-version` = `3.12`）。不要用系统的 Python 3.14，tree-sitter / pymupdf 可能没有对应的预编译 wheel。
- 前端 `frontend/`：React + TypeScript + Vite + Monaco Editor。生产模式由 FastAPI 静态托管 `frontend/dist`，单端口启动。
- 运行数据（SQLite、克隆缓存、笔记）写入 `CODELENS_HOME`，默认是用户目录下的 `.codelens-studio`，不写进仓库。

## 常用命令（PowerShell）

```powershell
.\start.ps1          # 构建并以单端口启动
.\start.ps1 -Dev     # 前后端热更新
cd backend; uv sync
cd backend; uv run pytest
cd backend; uv run ruff check .
cd backend; uv run python -m codelens
cd frontend; npm install
cd frontend; npm run typecheck
cd frontend; npm run build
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
| `codelens/store.py` | SQLite 与笔记 JSON |
| `codelens/svd.py`、`svd_parser.py` | SVD 索引、离线缓存、继承与数组解析 |
| `codelens/compiler.py` | 工具链探测、片段编译与反汇编行号 |
| `codelens/memory.py`、`memory_tools.py` | MAP、ELF、结构体布局与位级转换 |
| `codelens/manuals.py` | 手册副本、PyMuPDF 页索引与 SQLite 锚点 |
| `codelens/gitclone.py` | GitHub 地址解析、浅克隆、超时与重试 |
| `codelens/workspace.py` | 导入任务、项目加载、缓存复用、多进程解析 |
| `codelens/views.py` | 把分析结果整理成接口返回的数据 |
| `codelens/api.py` | FastAPI 接口与静态托管 |
| `codelens/errors.py` | 可以直接展示给用户的错误 |
| `codelens/__main__.py` | 命令行启动 |

## 前端结构

| 位置 | 职责 |
| --- | --- |
| `src/App.tsx` | 项目加载、导航历史、切片与步骤状态 |
| `src/api.ts`、`src/types.ts` | 接口封装与返回类型，须与 `views.py` 保持一致 |
| `src/inline.ts`、`components/InlineCallee.tsx`、`ZonePortal.tsx` | 在 Monaco 行间原地展开被调函数 |
| `src/components/` | 各面板与对话框 |

## 约定

- 修改了事实抽取的输出时，必须递增 `parsing/__init__.py` 中的 `PARSER_VERSION`，否则会读到旧缓存。
- 静态分析推断出来的关系（函数指针、弱回调桥接、宏展开）必须带标记，界面上不能与直接调用混为一谈。
- `start.ps1` 只写 ASCII：PowerShell 5.1 会把无 BOM 的 UTF-8 脚本按本地编码读取。
- 服务只监听 `127.0.0.1`；文件读取接口只能访问已扫描的项目内文件。
