# CodeLens Studio

在同一个窗口里沿调用链阅读 C、C++ 和 Python 工程。M2 在 M1 的静态分析、执行切片、审计和笔记之上加入寄存器、汇编、内存和手册四个面板，无需 AI Key。

## 启动

从仓库根目录运行，适用于 Windows PowerShell 5.1。需要 [uv](https://docs.astral.sh/uv/) 和 Node.js 22.13 或更高版本（含 npm）。uv 按 `backend/.python-version` 准备 Python 3.12。导入 GitHub 项目还需 Git。首次安装依赖需要联网或已有完整的包缓存。

### 构建后单端口运行

```powershell
.\start.ps1
```

脚本根据锁文件准备依赖、构建前端并打开 <http://127.0.0.1:8765>。FastAPI 同时提供页面、PDF.js 资源和 API。可加 `-Port 9000` 更换端口，或 `-NoBrowser` 禁止自动打开浏览器。按 `Ctrl+C` 结束。

### 开发模式

```powershell
.\start.ps1 -Dev
```

在 <http://127.0.0.1:5173> 使用 Vite 热更新，`/api` 代理到本机 8765 端口。两种模式均仅监听回环地址。

## M2 快速体验

点击“打开本地目录”，选择仓库内的 [backend/tests/fixtures/m2](backend/tests/fixtures/m2/)。左侧切到“文件”，右侧选择工具。拖动分隔线可以调整宽度，窗口较窄时工具移到代码下方。

### 寄存器与快照

1. 在“寄存器”中导入 [device.svd](backend/tests/fixtures/m2/device.svd)，打开 [timer.c](backend/tests/fixtures/m2/timer.c) 并点击第 10 行 `TIMER0->CTRL`。也可以选中符号或手动切换外设和寄存器。
2. 面板显示基址、偏移、实际地址、复位值和掩码、读写属性及位域。展开枚举定义查看含义。`W1C` 表示写 1 清零。
3. 输入正常值 `0x0000A31C` 与故障值 `0x00002319`。第 15、2、0 位和相关字段标红。改动正常值的任一位、十进制字段或枚举，十六进制数随之更新。操作只修改调试快照。

可在“芯片型号”中输入关键词并查询 [CMSIS-SVD 公开索引](https://github.com/cmsis-svd/cmsis-svd-data)。关键词在本机匹配，选中后才下载对应定义。索引缓存 24 小时，网络超时和服务端错误最多尝试三次。断网时可继续使用已缓存的索引和设备，或导入本地 XML。每个项目保留当前设备。支持命名空间、`derivedFrom`、寄存器簇、数组和枚举。厂商头文件别名与 SVD 命名不一致时，请用下拉框定位。单个 SVD 上限 32 MiB。

### 汇编对照

打开 [compare.c](backend/tests/fixtures/m2/compare.c)，选中第 1–5 行完整函数，在“汇编”选择编译器和优化等级，点击“编译”。点源码行可高亮相关指令，点指令会返回源码行。点击“设为对比基准”，再选择第 7–11 行定点实现，保持相同目标和选项重新编译即可比较字节数。也可比较 HAL 与 LL 的独立实现。

- 支持 `-O0`、`-O1`、`-O2`、`-Os`。Arm 目标使用 Thumb、Armv7E-M。`soft` 使用软件浮点，`softfp` 与 `hard` 使用 FPv4-SP-D16，参数传递约定不同。
- 本地只编译目标文件，不执行程序。GNU `objdump` 从 DWARF 行号关联指令，统计带 CODE 标志的段，包含对齐填充。优化、内联和常量折叠会合并或移除源码行。比较结果反映当前片段，最终链接体积以 MAP 或 ELF 为准。
- 仅编译可信且能独立编译的片段。可切换到当前函数、整个文件或独立片段。默认包含 `stdint.h` 和 `stddef.h`，允许常用标准头文件，不读取工程私有头文件，不接受内联汇编和自定义命令行。缺少依赖时可复制到片段并补齐声明。上限 10 万字符，每个本地工具步骤限时 15 秒。
- 默认使用本机 GCC，本地结果按片段、选项和工具版本标记缓存。只有显式选择在线 Godbolt 并逐次确认后，才向公开服务发送本次代码和选项。可填编译器 ID，远程大小按返回的指令字节统计。不要发送私有代码。

### 内存与数值

在“内存”导入 [memory.map](backend/tests/fixtures/m2/memory.map) 或 [memory.elf](backend/tests/fixtures/m2/memory.elf)，单个文件上限 64 MiB。展开分区查看段地址和字节数，切换模块或函数排行。两个示例文件分别合成，布局不同。

- GNU ld MAP 优先采用 `Memory Configuration` 中的名称与容量。函数大小由输入段和相邻符号估算。可在自己的链接选项中添加 `-Wl,-Map,firmware.map` 生成文件。
- ELF 读取段表、加载地址和符号表，自动调用可用的 `size`、`objdump`、`nm` 补充信息。缺少容量时按段属性推断区域，仅展示已用字节。初始化数据可能同时占用 FLASH 加载副本和 RAM 运行区。剥离符号后可能没有函数排行，源模块归属依赖调试行号。
- 在 [memory.c](backend/tests/fixtures/m2/memory.c) 选中 `Packet` 声明，进入“结构体”点击“使用选区”。自然对齐下大小为 16 B，含 5 B 填充。改为 `pack(1)` 后为 11 B。支持基础类型、定宽整数、指针与定长数组及 ILP32、LP64、LLP64，特殊对齐和位域请用目标编译器核对。
- “位级解析”可双向转换 IEEE-754 单精度、双精度及有符号 Q15、Q31。可直接翻转位。`0.5` 对应 Q15 的 `0x4000` 和 Q31 的 `0x40000000`。

### PDF 手册和锚点

1. 选择一行代码，在“手册”点击“挂载 PDF”，可多选参考手册、数据表、勘误和论文。首次挂载时 PyMuPDF 按页提取文字并建立本地索引，PDF.js 使用本地工作线程和字体资源渲染原页。
2. 在 [manual.pdf](backend/tests/fixtures/m2/manual.pdf) 搜索 `CTRL`，点击命中项进入第 2 页。可沿用搜索高亮，也可在原页拖动框选，填写说明或留空自动摘录。点击“关联高亮”。取消框选后可直接关联整页。
3. 点击 Monaco 行尾的手册标签可返回对应手册和页码，点击原页高亮、页边行号或列表中的文件位置会跳回代码。锚点按项目、相对路径和行号保存，源码增删行后需重新核对位置。

仅支持未加密的 PDF，每份最多 256 MiB、8000 万个提取字符。无文字层的扫描页可以查看、框选和手填说明，全文搜索不含 OCR。手册保留挂载时的副本，卸载会清除该手册副本、索引及其锚点，原文件不受影响。

## 环境变量与本地数据

在启动前设置环境变量，更改后重启服务。

| 变量 | 用途 |
| --- | --- |
| `CODELENS_HOME` | 本机数据根目录，默认为用户目录下的 `.codelens-studio`。请放在被分析工程之外。 |
| `CODELENS_ARM_GCC` | 指向 `arm-none-eabi-gcc.exe` 的完整绝对路径，优先于 PATH 和自动探测。 |
| `CODELENS_CUBEIDE` | 可选的 CubeIDE 安装根目录。未指定时搜索 `D:\STM32CubeIDE_*`、`C:\STM32CubeIDE_*` 和 `C:\ST\STM32CubeIDE_*`。 |
| `PATH` | 用于发现 `gcc`、`arm-none-eabi-gcc` 和配套 binutils。C++ 还需相应的 C++ 前端。 |

例如可为当前 PowerShell 窗口设置安装目录。

```powershell
$env:CODELENS_CUBEIDE = 'D:\Tools\STM32CubeIDE'
```

`codelens.db` 存储项目、文件缓存、手册索引和锚点。`notes/` 保存 JSON 笔记，`repos/` 保存公开仓库克隆，`svd/`、`assembly/` 和 `manuals/` 分别保存设备定义、编译结果和手册副本。从最近项目移除项目会保留笔记和手册，便于按原路径重新打开。解析器、编辑器和锚点都不写入目标工程。

## M1 读码与审计

- **打开工程**：只读扫描本地目录，或浅克隆公开的 GitHub 仓库。支持 C、C++、Python，识别 UTF-8、GB18030 等编码；汇编启动文件用于读取中断向量表。结果按文件缓存，再次打开只解析改动过的文件。
- **执行主干**：自动发现 `main`、中断服务函数、HAL 回调、RTOS 任务和 Python 入口，为每个入口生成按调用顺序排列的切片。可以调整深度、折叠分支，每一步都标出进入条件。
- **逐步阅读**：编辑器聚焦当前函数，被调函数可以在调用处原地展开。右栏显示调用者、被调函数、运行上下文和全局变量的读写情况。
- **降噪**：默认隐藏厂商驱动、中间件、初始化样板、生成产物、测试和标准库，可以一键显示，也可以自定义规则。
- **中断安全审计**：检查四类问题，见下表。
- **读码笔记**：绑定到文件、函数和行号，可以导入导出 JSON。

| 审计规则 | 检查内容 |
| --- | --- |
| 缺少 volatile | 中断与主循环共享的变量没有声明 `volatile` |
| 读改写缺少临界区 | 主循环对中断也会写入的变量做读改写，没有关中断保护 |
| 64 位访问不完整 | 64 位变量被两侧访问，32 位内核上可能读到新旧各半的值 |
| 中断内调用不安全接口 | 从中断可达的延时、堆分配、标准输入输出、轮询外设和非 `FromISR` 的 RTOS 接口 |

| 快捷键 | 作用 |
| --- | --- |
| `[` `]` | 上一步、下一步 |
| `Ctrl+K` | 搜索函数、类型、宏、变量、文件 |
| `Ctrl+点击` | 跳转到定义 |
| `Alt+←` `Alt+→` | 后退、前进 |

## 运行边界

启动后的本地分析不需要联网。只有导入 GitHub、主动查询或下载 SVD 和确认使用 Godbolt 才涉及外部服务。写入请求需与本地服务同源，源码读取仅限已扫描的文件，手册接口按项目和已挂载的文档 ID 取回副本。

静态分析不会执行工程代码，审计结果需结合实际时序核实。

- 函数指针、弱回调等推断出来的关系标有“推断”。多个外设共用同一种回调时，可能多列出实际不会触发的一路。
- 变量访问按函数归属，不判断状态机当前处于哪个状态。例如中断中只在初始化状态执行的写入，仍会参与“读改写”检查。
- 通过指针参数间接修改的变量只记录取地址的位置，不追踪指针去向。
- 条件编译不做求值：除 `#if 0` 会跳过外，其余 `#if` 的各个分支都会被分析。
- 单个超过 4 MB 的文件会跳过，并在项目摘要中列出。
- 不支持私有 GitHub 仓库。

## 开发与离线验收

从仓库根目录逐条运行。第一次准备依赖时如无缓存，请先联网完成安装。之后可断网运行测试，所有测试数据来自合成夹具，在线接口使用模拟响应。

```powershell
uv sync --project backend --locked
```

```powershell
npm.cmd --prefix frontend ci
```

```powershell
uv run --project backend --offline --locked pytest backend/tests
```

```powershell
uv run --project backend --offline --locked ruff check backend
```

```powershell
npm.cmd --prefix frontend run typecheck
```

```powershell
npm.cmd --prefix frontend run build
```

前端 `predev` 和 `prebuild` 从 `pdfjs-dist` 复制 CMap、标准字体、色彩配置和 WebAssembly 资源。后端使用 PyMuPDF 2.3 的文本与坐标 API。当前 uv 锁文件通过 `dependency-metadata` 只加载其原生 PDF 核心，未安装该版本元数据中列出的布局、ONNX 和 LLM 依赖。`uv pip check` 因而会报告这些缺失项。M2 没有调用这些模块。再分发前请核对 PyMuPDF 的 AGPL 或商业许可要求。

项目结构与开发约定见 [CLAUDE.md](CLAUDE.md)。
