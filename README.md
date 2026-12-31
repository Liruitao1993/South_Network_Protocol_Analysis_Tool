# 电力通信报文解析工具

[![Release](https://img.shields.io/github/v/release/Liruitao1993/South_Network_Protocol_Analysis_Tool?label=release&color=2ea44f)](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/releases/latest) [![CI](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/actions/workflows/ci.yml/badge.svg)](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/actions/workflows/ci.yml) [![Downloads](https://img.shields.io/github/downloads/Liruitao1993/South_Network_Protocol_Analysis_Tool/total?label=downloads&color=orange)](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/releases) [![Stars](https://img.shields.io/github/stars/Liruitao1993/South_Network_Protocol_Analysis_Tool?label=stars&color=yellow)](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/stargazers) [![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.8%2B-brightgreen)]() [![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-lightgrey)]() [![Protocols](https://img.shields.io/badge/protocols-16-blue)]() [English](README.en.md)

**把电力通信报文从「看不懂的一串十六进制」变成「逐字段讲清楚的一张表」。**

面向电力通信**现场调试、联调测试、协议开发与检测验证**的一站式桌面工具：支持 **16 种电力通信协议**，在同一个窗口里走完 **解析 → 校验 → 组帧 → 串口 / 蓝牙收发 → 批量分析 → 时序图 → 测试报告** 全流程。**Windows 双击即用，无需安装 Python、无需联网。**

![单帧解析：698.45 报文逐字段解析](docs/images/readme-single-frame.png)

## 下载

**Windows 免安装版**：单文件 exe，双击即用，目标机器不需要 Python、不需要联网。

👉 **[下载最新版](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/releases/latest)**

| 项目 | 说明 |
| --- | --- |
| 系统要求 | Windows 10 / 11（64 位） |
| 体积 | 约 100 MB（单文件，已内含 Python 运行时） |
| 首次启动 | 单文件 exe 需先解压到临时目录，**首次启动明显比之后慢**，属正常现象 |
| 可选依赖 | 「TCP 监控」需另装 [npcap](https://npcap.com/)；其余功能开箱可用 |
| 安装包 | 需要写注册表 / 建快捷方式时，用 `南网解析工具.iss`（Inno Setup）生成的安装版 |

> 国内访问 GitHub 下载慢或失败？见 [`docs/推广/06-Gitee镜像与国内分发.md`](docs/推广/06-Gitee镜像与国内分发.md)。
> 杀毒软件报毒？见下方[常见问题](#常见问题)。

## 30 秒上手

1. **打开程序** → 左侧选择协议（默认「南网协议」）。
2. **粘贴报文** → 输入框里贴入十六进制，如 `68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16`，按 `Ctrl+Enter`。
3. **看结果** → 解析结果按「层 → 字段 → 原始值 → 解析值 → 说明」列出；**点任意解析行，输入框里对应的字节会反向高亮**。

命令行也能用：

```bash
# 直接解析一帧
python main_gui.py --parse "68 0E 00 00 00 00 01 00 01 E8 00 05 EF 16" --protocol 0

# 解析日志文件里的所有报文
python main_gui.py --file sample.log --protocol 国网新一代

# 读剪贴板里的报文并直接弹结果 / 启动后最小化到托盘
python main_gui.py --clipboard
python main_gui.py --minimized
```

## 为什么值得用

| 现场的常见问题 | 这个工具怎么做 |
| --- | --- |
| 报文看不懂，翻几百页协议文档逐字节对 | **16 种协议分层解析到字段级**（含 A-XDR / BER-TLV / 位域 / 日期时间），解析行与输入字节**双向高亮联动** |
| 抓包日志几百行，靠人眼一条条挑 | **批量解析**：文件 / 剪贴板 / pcap 导入，自动从混杂文本里提取完整帧；类型过滤、搜索、Excel / CSV / JSON 导出；点摘要行**回跳原始日志位置** |
| 校验和总对不上，组帧怕写错字节 | 内置**协议校验**（起始符 / 长度域 / 校验和 / CRC 逐项给结论）+ **组帧模板**；「**仿照报文**」粘一帧现成报文即可回填全部参数，并逐字节重建校验 |
| 串口、蓝牙、抓包工具来回切 | 串口 + **BLE 蓝牙**收发、**蓝牙 ⇄ 串口虚拟透传**、**TCP 抓包流重组**、实时监控器，全在一个程序里 |
| 要按用例反复发命令、留证据 | **测试方案**（增删改 / 顺序发送 / 超时匹配 / 结果记录）+ **Lua 脚本**（分支、循环、变量共享），结果一键导出 Excel 报告 |
| 结论要讲给别人听 | **通信时序图**（CCO ⇄ STA 一键成图、导出 PNG）、**报文对比**（字节 / 字段级 diff + 人话解读）、**频谱图**（光标读数 / MARK / Δ 测量） |

> 现场设备不等人，所以每一步都给**人话结论**：这条帧为什么不合格、DAR 是什么、第几包没确认、重试到第几次 —— 而不是只丢一堆十六进制。

## 支持协议

工具支持 16 种电力通信协议，下拉框索引即协议编号（0–15，共 16 项）：

| 索引 | 协议 | 标准号 | 字节序 | 校验 |
| --- | --- | --- | --- | --- |
| 0 | 南网协议 | Q/CSG1209021-2019 | 小端 | 8 位位组算术和 |
| 1 | PLC RF 协议（万胜海外） | 万胜 V1_04 | 大端 | 累加和 & 0xFF |
| 2 | HDLC/国网DLMS | IEC 62056-46 | 大端 | CRC-16/FCS（CCITT） |
| 3 | DLMS-APDU（国网） | IEC 62056-46 | 大端 | 无 |
| 4 | DLMS Wrapper 裸报文 | IEC 62056-46 | 大端 | 无 |
| 5 | DLMS-APDU 裸报文 | IEC 62056-46 | 大端 | 无 |
| 6 | DLT645-2007 电表协议 | DL/T 645-2007 | BCD，低字节在前 | 累加和 & 0xFF |
| 7 | 国网协议 | Q/GDW 10376.2-2024（含福建增补 AFN 50H~56H） | 小端 | 8 位位组算术和 |
| 8 | 698.45 协议 | DL/T 698.45-2017 | 小端（链路层）/ **大端（A-XDR 数据）** | CRC-16（crcmod `x-25`） |
| 9 | 新一代载波协议（通感一体化） | 通感一体化宽带载波通信规约 | 小端 | CRC-32（MAC 帧）+ CRC-24（PBCS） |
| 10 | 国网新一代双模通信互联互通 | 国网新一代双模通信互联互通技术规范 | 小端 | CRC-32（MAC 帧） |
| 11 | HDC 1.0 双模互联互通 | Q/GDW 12087.42-2020 | 小端（MAC 地址大端） | CRC-24（FC/PB）+ CRC-32（MAC） |
| 12 | 模组化终端功能模块接口 | Q/GDW 模组化终端功能模块接口协议 | 小端（链路层）/ **大端（A-XDR 数据）** | CRC-16/PPP FCS（x-25） |
| 13 | 依瓦定制645 | 依瓦定制645协议 V1.0 | 地址域高字节在前 / 数据域逐字节 | 8 位位组算术和（数据域 ±0x33） |
| 14 | 南网上行通信规约 | Q/CSG 11109004-2013 | 小端（长度 L / 地址域 / 多字节字段）；DI 低字节在前 | 8 位位组算术和（控制域 + 地址域 + 链路用户数据） |
| 15 | Modbus 协议（RTU/TCP） | Modbus Application Protocol V1.1b3 | 大端（寄存器内可配字节序 / 字序） | CRC-16（多项式 0xA001，RTU）；TCP 用 MBAP 长度域 |

> Web 版（Reflex）支持索引 0–11 与 13（依瓦定制645）；**模组化终端功能模块接口（12）、南网上行通信规约（14）与 Modbus（15）仅 PySide6 桌面端支持**。桌面端为功能全集；Web 没有实时监控器、档案、拓扑、协议测试、虚拟表等页，组帧页虽在但协议 9/10/11/13 不支持（协议13 会明确提示改用桌面版）。

## 功能一览

| 模块 | 一句话 |
| --- | --- |
| 单帧解析 | 16 种协议分层解析到字段级，解析行 ⇄ 输入字节双向高亮 |
| 批量解析 | 文件 / 剪贴板 / pcap 导入，自动提帧，导出 Excel / CSV / JSON，可回跳原文；**详情表双击嵌套报文自动识别协议并弹该协议详细解析**；摘要末尾自动带上内层报文的数据项标识（645 `DI` / 698 `OAD`） |
| 协议校验 | 起始符、长度域、校验和、CRC 逐项给「通过 / 失败 / 警告」结论 |
| 组帧 | 南网、645、国网、698.45、模组化、依瓦645、南网上行模板；协议9 五层折叠组帧；支持「仿照报文」反解回填 |
| 预设命令 | 一键发送常用帧；**粘贴报文直接建按钮**；按当前协议**一键批量替换地址**并重算校验 |
| 协议测试 | 698 按 OAD 分类的预置测试库；645 按 DI 大类分类的命令树 + 读/写通信地址 + 特殊命令；国网按 AFN/Fn 分类的命令树 + 文档流程用例（静默观察 / 并发抄表测上限 / STA 域观测）+ EB 扩展；三页均支持**串口 / 蓝牙**发送通道 |
| 南网协议测试 | 协议0 本地通信模块接口一致性与互换性：37 条数据驱动用例（AFN 分组 / 搜索 / 勾选按序运行）、分层断言（帧合法 / 确认否认 / SEQ / AFN / DI / 字段）、主动上报与时间应答、参数档、HTML+JSON 报告；复用共享串口 |
| 生产测试架 | 类串口助手：5 条发送配置（各自 HEX/ASCII + checksum8）+ 49 项参数的测试架参数帧，改动即生成整帧 |
| 收发机控制 | 协议9 发射机（PLC2.0 ED..EE）/ 接收机（96..16）双串口 + JSON 用例流程 + 浮动收发日志窗 |
| 串口通信 | 收发 + 实时解析；4 个断帧超时可调；按协议**批量替换通信地址**并重算校验 |
| 蓝牙通信 | BLE 扫描连接、特征码自动优选、蓝牙 ⇄ 串口虚拟透传 |
| 虚拟表 | 698.45 从站模拟器；645 离线应答 / 档案 / 串口从站 |
| 光伏升级 | 698.45 文件传输分包下发；传完先校验传输块状态字再执行升级；升级前后自动读版本并判定成功 / 失败 / 无法判定 |
| 通信时序图 | 协议 9/10/11 批量结果一键生成 CCO ⇄ STA 序列图，导出 PNG |
| 测试方案 + Lua | 测试项 CRUD、顺序发送、超时匹配、Excel 报告；Lua 可写分支 / 循环 |
| 报文对比 | 字节级 / 字段级 diff + 人话解读 + 报告导出 |
| 报文工具 | ASCII/HEX、DLT645 偏移、字节逆序、Pn/Fn、CRC/校验和、按协议地址替换 |
| 频谱图 | 仪器式网格频谱图，光标读数 / MARK / 两点 Δ 测量，导出 PNG |
| 实时监控 / TCP 监控 | 南网与国网新一代串口实时监控；scapy 抓包 + 流重组自动识别 |
| 查询与档案 | DI、AFN、645 DI、依瓦 DI、OBIS、PLC RF 命令字、Modbus 寄存器、南网上行 DI、新一代业务标识、HDC 报文 ID、拓扑组网统计；档案页按点抄 / 并发抄表 + 可选抄读数据项（645 DI / 698 OAD / STA 模块） |
| 系统集成 | 托盘、全局热键、剪贴板自动识别、单实例、右键菜单、开机自启、自动更新 |
| 多端 | PySide6 桌面端（功能全集）、Reflex Web（在线工具 + 产品首页，索引 0–11、13） |
| MCP 接入 | 自带 MCP 服务器（`mcp_server.py`，stdio / SSE / Streamable HTTP），AI Agent 可直接调用报文解析、组帧、校验、帧提取、地址替换、字典查询、串口列端口/开关/发送等待/读取、长帧 `parse_ref` 分页、测试方案读写与离线判决等 54 个工具；编译版 exe 加 `--mcp` 即 MCP 服务器（用户无需 Python），`scripts/install_mcp.py` 可一键写入开发机客户端配置；内置技能 [SKILL.md](.agents/skills/nanwang-mcp/SKILL.md) 教 Agent 安装与使用，见 [docs/MCP接入说明.md](docs/MCP接入说明.md) |

完整清单与逐模块用法见 **[docs/使用说明.md](docs/使用说明.md)**。

## AI 助手

桌面端内置「AI 助手」标签页（`agent_chat_widget.py` + `agent_core/`），在「配置 → 模型API管理」中配置任意 OpenAI 兼容模型即可使用：

- **对话式操作**：流式回复按 30fps 合并渲染，并按条目增量更新已有气泡/工具卡片（不整表重建，避免交互闪烁），内容递增时页面平滑向上滚动；**运行态有旋转图标 + 已用时**（对话区思考占位气泡、底部状态栏与工具卡片同步动效，工具完成/失败/拒绝切换勾/叉/禁用图标）；消息使用真实圆角气泡 / 卡片（右侧绿色用户气泡、左侧白色 AI 气泡、圆角工具调用卡片、错误卡片与圆角提示胶囊，均带圆形文字头像），不再是 Qt 富文本中无效的 `border-radius`；字体紧凑、单屏信息更多；工具调用卡片默认折叠，点击卡片展开参数与结果；支持 Markdown 表格与代码块；当前协议与串口状态等界面上下文自动注入提示词。
- **串口控制**：Agent 可直接调用 `serial_list_ports` / `serial_status` / `serial_open` / `serial_send` / `serial_read` / `serial_close`，完成「打开 COM16 9600 E 校验读取国网 CCO 详细版本」这类操作；桌面端复用主窗口共享串口并同步顶栏，发送时按协议长度域收全长帧，默认解析响应并返回 `parse_ref`，长字段表可分页读完。
- **版本命令与长帧**：`list_frame_commands` / `lookup_dictionary` 支持中英自然语言关键词与别名，国网 CCO 详细版本 `240:62` 一次命中，`generate_frame(7, "240:62")` 直接生成 17 字节模板帧；工具结果超长时仍返回合法 JSON 并保留 `parse_ref` / `next_row_offset` 分页信息。
- **图标化输入区**：输入框全宽在最上方（文本从最左开始，无图标占位）；模型选择/模型管理、上下文估算/进度/协议摘要、附件（回形针）、思考（大脑）、等级、权限下拉、发送（纸飞机）/停止（方块）位于输入框容器底部工具条；状态显示在输入框下方。
- **持久化交互日志**：用户消息、助手回复、工具调用/结果、报错与斜杠命令自动追加到数据目录 `agent_chat_log.jsonl`（JSONL，带时间戳）；标题栏日志图标可打开，上下文详情显示日志路径。
- **上下文与思考**：输入框底部显示 token 估算 / 模型窗口 / 占用进度 / 当前协议与报文摘要，点击仪表盘图标查看模型、系统提示词与历史规模；「思考」图标开关 + 低/中/高等级通过 `reasoning_effort` 传给支持该参数的模型。
- **模型管理显示上下文窗口**：`配置 → 模型API管理` 表格新增「上下文窗口」列（按模型名自动估算 128K / 200K / 1M 等，鼠标悬停显示精确 tokens）；编辑配置可填写自定义 `context_window` 覆盖，agent 上下文进度条同步使用该值，模型下拉 tooltip 也显示窗口大小。
- **权限控制**：询问写操作（默认弹窗确认）/ 自动允许 / 只读模式（禁止一切写工具），可在上下文栏或「AI 助手 → 设置…」切换。
- **斜杠命令**：输入 `/` 弹出候选（↑/↓ 选择、Enter/Tab 确认、Esc 关闭），支持 `/help` `/context` `/model` `/think` `/permission` `/file` `/skill` `/tool` `/new` `/stop`。
- **附件与文件引用**：选择附件、拖入输入框或 `/file <路径>` 可加载文本/日志（UTF-8/GBK，单文件上限约 256KB，二进制拒绝），随消息注入模型上下文。
- **工具/技能指定调用**：`/skill list|<名称> [问题]` 指定内置技能；`/tool list|<名称> [JSON]|--schema` 直接调用工具（仍受权限模式与写确认约束）。
- **桌面端专属**：所有模型与工具调用在后台线程执行，不阻塞界面；关闭程序时自动停止并回收。

详细接口与扩展方式见 [docs/Agent助手说明.md](docs/Agent助手说明.md)。

## 截图

**单帧解析**：698.45 读取请求逐字段展开，HCS / FCS 直接给结论，OAD 说成人话：

![单帧解析：698.45 报文逐字段解析](docs/images/readme-single-frame.png)

**批量解析**：混杂日志自动提取完整帧，左侧摘要 + 右侧选中帧详情双向联动：

![批量解析：自动提取完整帧 + 摘要与详情联动](docs/images/readme-batch.png)

> 这两张图由 `tools/capture_readme_shots.py` 直接驱动真实界面生成，可以自行复现。

## 常见问题

**杀毒软件报毒 / 打不开？**
PyInstaller 单文件打包的程序常被启发式误报（不是本工具特有）。三种处理：加入杀软白名单；从源码 `pyinstaller 南网协议解析工具.spec` 自行打包；或使用安装版。校验下载完整性可对照 Release 页说明。

**为什么启动要几秒？**
单文件 exe 每次启动需自解压到临时目录，属正常现象。想要秒开可从源码运行，或使用 `--onedir` 方式自行打包。

**报文明明对，校验却是「⚠ 未填充」？**
台体 / 模拟器日志里 FCCS、PBCS、ICV 常被留空为全 0（由硬件发射时填充）。工具对这种情形给「未填充」而不是「校验失败」，属于设计行为。

**会联网上传我的报文吗？**
默认不上传。只有你主动点「帮助 → 问题反馈」「帮助 → 提交问题到 GitHub」或在单帧解析页点「分享此帧」时才会提交内容；自动更新只在检查版本时访问 Release 列表。「提交问题到 GitHub」的令牌只存在你自己的电脑上（config.json，诊断包会自动脱敏），不会随程序分发给别人。

**程序内更新下载很慢？**
1.23.95 起改为**多线程分段下载**（HTTP Range 分段 + 最多 32 线程并发 + 断点续传），实测比原来的单流快约 60 倍（本机到 GitHub 链路：单流 0.005 MB/s → 16 线程 0.33 MB/s）。下载面板是**非模态**的，下载期间可以继续用主程序，也支持**暂停 / 继续 / 取消并清理缓存**。若仍觉得慢，可在「配置 → 更新设置 → 下载线程」调到 32 线程，或直接用下面「下载」小节的离线安装包。

1.23.96 起这套下载又做了**四批次加固**：关掉面板（点 X）会转入后台继续、可从「配置 → 下载进度」叫回来；重新点下载不会起第二个任务抢同一个临时文件；退出程序时取消下载但**保留**已下载分片（下次接着下）；服务端不认 Range 时自动回落单流，绝不会拼出「大小对、内容错」的安装包；磁盘满给的也是中文提示。

**能加新协议 / 新台体吗？**
可以，见 [参与与反馈](#参与与反馈)。带 hex 样本的 issue 最快。

## 参与与反馈

- **点个 ⭐ Star** —— 让更多做电力通信的同行能搜到这个工具；Star 也是别人第一眼判断「这东西靠不靠谱」的信号。
- **遇到问题 / 想加协议 / 想支持新台体** —— 直接开 [Issue](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/issues/new/choose)，附上报文 hex 与协议名（能复现就能修）。
- **用法交流 / 报文求助** —— 不确定是不是 bug 时，发到 [Discussions](https://github.com/Liruitao1993/South_Network_Protocol_Analysis_Tool/discussions)。
- **程序内反馈** —— 「帮助 → 问题反馈」提交到服务端（自动带客户端环境信息）；有价值的命令帧可用「**分享此帧**」共享到报文分享库。
- **直接提 issue 到 GitHub** —— 「帮助 → 提交问题到 GitHub」把现场整理成一条 issue：自动带入当前协议、最近一次解析的报文 hex 与运行环境。填了 GitHub 令牌就点「直接提交到 GitHub」，issue **立刻出现在本仓库**；没令牌就点「在浏览器中提交」，同样按表单预填好，点一次即可。程序崩溃时弹框里也有「提交到 GitHub」，可把完整 traceback 一并发出。
- **贡献代码** —— 提交前跑一次 `python release_check.py`（版本一致性 + 核心测试）；架构、字节序与校验约定见 [`AGENTS.md`](AGENTS.md)。

> 用着顺手的话，欢迎把它转给还在逐个字节数报文的同事。

### 关于这个仓库

这是一个**个人维护**的小众工具，不追功能数量，优先解决「现场真的会卡住」的问题：

- 每个 issue 都会回（带 hex 的优先，能复现就修）
- 新增协议跟着真实设备/台体走，不为凑数
- 反直觉的设计（如「⚠ 未填充」）会在 README 里写清楚原因，而不是让你去猜

## 文档

| 文档 | 内容 |
| --- | --- |
| [docs/使用说明.md](docs/使用说明.md) | 完整功能清单 + 逐模块使用说明（含截图） |
| [CHANGELOG.md](CHANGELOG.md) | 版本更新记录 |
| [docs/开发与测试.md](docs/开发与测试.md) | 项目结构、测试脚本、开发文档 |
| [docs/MCP接入说明.md](docs/MCP接入说明.md) | MCP 服务器接入：客户端配置、54 个工具、桌面 GUI 自动化/档案管理页操作、串口控制、组帧参数速查、测试方案读写与离线判决（让 AI Agent 解析/组帧/操作串口/核对测试方案） |
| [.agents/skills/nanwang-mcp/SKILL.md](.agents/skills/nanwang-mcp/SKILL.md) | Agent 技能：MCP 安装/客户端配置、54 个工具速查、解析/组帧/串口/测试方案工作流 |
| [docs/Lua脚本使用说明.md](docs/Lua脚本使用说明.md) | Lua 脚本 API 参考 |
| [docs/Web版局域网部署教程.md](docs/Web版局域网部署教程.md) | Web 版零安装部署 |
| [docs/推广/00-推广总案与30天节奏.md](docs/推广/00-推广总案与30天节奏.md) | 传播渠道与内容节奏（含素材规范） |
| [AGENTS.md](AGENTS.md) | 架构、协议映射、字节序与校验约定（贡献者必读） |

## 许可证

[MIT](LICENSE) © 2026 Liruitao
