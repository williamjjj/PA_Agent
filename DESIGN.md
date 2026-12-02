---
name: PA Agent Desktop
description: 原生 Windows 图表研究工作台，以真实行情和可追溯 AI 分析为中心。
colors:
  canvas: "#101318"
  panel: "#181d26"
  raised: "#202733"
  surface-3: "#2a3443"
  border: "#303a49"
  text: "#e6edf5"
  muted: "#9caabd"
  text-disabled: "#7f8b9d"
  accent: "#f4b45f"
  on-accent: "#080b10"
  accent-hover: "#ffcb89"
  accent-pressed: "#daa052"
  up: "#26c49a"
  down: "#ef6172"
  blue: "#79b7f4"
  chart-grid: "#252e3a"
  selected-bg: "#3c3022"
  selected-border: "#756044"
  green-bg: "#14372f"
  green-border: "#2d6658"
  red-bg: "#38232d"
  red-border: "#77404e"
  blue-bg: "#1f3047"
  blue-border: "#3e5c80"
typography:
  brand:
    fontFamily: '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    fontSize: "18px"
    fontWeight: 600
  title:
    fontFamily: '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    fontSize: "16px"
    fontWeight: 600
  stage:
    fontFamily: '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    fontSize: "14px"
    fontWeight: 600
  body:
    fontFamily: '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    fontSize: "13px"
  label:
    fontFamily: '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    fontSize: "12px"
  code:
    fontFamily: '"Cascadia Mono", "Consolas", monospace'
rounded:
  control: "4px"
  group: "5px"
  indicator: "3px"
spacing:
  base: "8px"
  control-gap: "6px"
  section-inset: "12px"
  pane-divider: "3px"
components:
  button:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "5px 10px"
    typography: "{typography.body}"
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "5px 10px"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
    textColor: "{colors.on-accent}"
  button-primary-pressed:
    backgroundColor: "{colors.accent-pressed}"
    textColor: "{colors.on-accent}"
  button-checked:
    backgroundColor: "{colors.selected-bg}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    padding: "5px 10px"
  input:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "5px 8px"
  navigation-current:
    backgroundColor: "{colors.selected-bg}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    padding: "8px 10px"
  pill-amber:
    backgroundColor: "{colors.selected-bg}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    padding: "2px 7px"
  turn-card:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
  tab-selected:
    backgroundColor: "{colors.raised}"
    textColor: "{colors.accent}"
    padding: "4px 10px"
  flow-bar:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    height: "36px"
    padding: "2px 8px"
  summary-strip:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    height: "48px"
---

# Design System: PA Agent Desktop

## Overview

**Creative North Star: "图表优先的研究终端"**

PA Agent 采用用户指定的 Webull / 富途牛牛交易工作台语言：炭黑画布、石墨工具区、清晰分隔线和克制的琥珀操作色。中文信息密度服务于长时间看图、核对来源和阅读 AI 分析；界面的注意力落在价格走势、当前数据状态及正在进行的分析上。

这是现有 **PyQt6 + pyqtgraph 原生 Windows 桌面**的设计系统。来源是实际实现与 2026-12-02 的原生渲染，未套用 catalog world，未新增图片素材；Webull / 富途提供视觉和交互参考，PA Agent 保留自己的名称与功能。用户已选定单图和多图可切换、真实多周期获取、固定且不可折叠的侧栏。既有配置、模型行为、数据语义及用户字号继续生效。

规范色值首先维护于 `pa_agent/gui/theme/tokens.py`，`dark.qss` 为 Qt 可直接解析的字面量镜像；本文件前置 token 是供设计工具读取的提取结果，不能替代运行时代码。组件行为以 `main_window.py`、`chart_workspace.py`、`chart_widget.py`、`workbench_navigation.py` 和 `ai_sidebar.py` 为依据。此文档记录本轮已构建状态；完成评审后的修正应同步更新本文件与 sidecar。

**Key Characteristics:**

- 图表占中央主要面积，固定导航和 AI 分析区保持可见。
- 琥珀表示操作与选择，方向色和状态文字表达行情及任务进度。
- 紧凑矩形控件、细分隔线和色阶构成层次。
- 每个图表显示品种、周期、实际根数和更新时间。
- 鼠标、键盘、滚动视口与后台取数配合长时间桌面使用。

## Colors

炭黑和石墨提供连续工作面，偏暖琥珀突出可执行动作；浅灰正文和灰蓝辅助文字保持信息层级。

### Primary

- **琥珀操作色**（`accent`）：提交分析、当前导航、选中的布局与标签页、键盘焦点边框。主按钮使用 `on-accent` 深色文字，悬停与按下分别读取对应状态 token。
- **琥珀选择底色**（`selected-bg` / `selected-border`）：已选布局、导航、列表行与琥珀状态标签的低亮度底色，不将整块工作区填成强调色。

### Secondary

- **上涨绿**（`up`）：上涨趋势、成交量上涨柱、MACD 正柱；流程标记也用它表示完成，始终搭配文字。
- **下跌红**（`down`）：下跌趋势、成交量下跌柱、MACD 负柱和明确失败状态。
- **信息蓝**（`blue`）：信息状态及既有图形语义。图表多条线另有局部顺序色表，线名和数值必须同时出现。
- **语义标签底色**（`green-bg`、`red-bg`、`blue-bg` 及对应 border）：只用于相应状态的小面积标签。

### Neutral

- **炭黑画布**（`canvas`）：主窗口、图表与输入内容区。
- **石墨面板**（`panel`）：菜单、AI 分析区、流程条和汇总条。
- **抬高工具面**（`raised` / `surface-3`）：按钮、选中标签页、悬停区域；靠色阶表达层级。
- **分隔线**（`border`）：控件轮廓、表格和工作区边界；`chart-grid` 用于数据网格。
- **正文 / 辅助 / 禁用文字**（`text` / `muted` / `text-disabled`）：正文、说明与元数据、不可用操作分别使用对应角色。

**The Semantic Color Rule.** 方向、完成和失败必须同时具有文字或图形上下文；颜色不得成为识别数据状态的唯一线索。

## Typography

**Body Font:** Segoe UI，中文由 Microsoft YaHei UI 等可用回退字体显示。原生 Qt 负责字体解析与缩放。普通 AI 输出继续使用 UI 字体和用户设置的字号。

**Label/Mono Font:** 原始输入输出、调试代码区域采用 Cascadia Mono / Consolas；不把整篇 AI 中文分析改为等宽体。

**Character:** 紧凑、清楚、面向数据阅读。系统没有营销式 display 标题，也没有为装饰添加的英文眉题。前置 typography 只记录实际复用的字体角色，没有编造行高、字距或网页字体加载规则。

### Hierarchy

- **Brand**：仅固定导航内的 PA Agent 名称使用 `brand`。
- **Title**：AI 分析等区域标题使用 `title`。
- **Stage**：分析阶段标题使用 `stage`。
- **Body**：标签、工具按钮、输入框和普通正文的默认角色为 `body`。
- **Label**：数据状态、时间、辅助说明使用 `label`；流程名称可增加 600 字重。

**The Reading Continuity Rule.** AI 正文保留用户字号；长内容在本区域换行或滚动，不能通过压缩字体来容纳。

## Layout

主窗口初始请求尺寸为 1440×900；这不是限制用户调整窗口的断点。整体是原生水平布局：左侧导航固定 132 个 Qt 逻辑像素，右侧工作区伸展。导航内边距为左/上/右/下 10/18/10/12，按钮间距 6，按钮最小高 40。常用工作入口在上方，数据源、模型与通用设置在底部。

工作区外边距为 12/10/12/8，行间距 8。第一行承载来源、交易所、品种、周期、价格和获取数据；第二行承载分析开关与提交/取消操作；数据根数和刷新状态位于其下。已有结果时才出现 48 高的五列汇总条。中央图表与右侧分析区由不可折叠的水平 QSplitter 分开，初始请求尺寸为 1000/380、伸展权重为 3:1，分隔柄仍可调整两区宽度。

AI 外层分析区最小宽 320。`AISidebar` 独立控件最小宽为 320，主窗口嵌入后将其最小宽覆盖为 300；外层另有左边距 12。侧栏没有最大宽度限制，内容填满用户分配给右侧的区域。因此“固定侧栏”指保持显示且不可折叠，不应误写成两个侧栏都绝对定宽。

单图与 2×2 多图由显式按钮选择，不按窗口宽度自动切换。多图使用等行等列、间隔 3；保留同一个主图对象，另外三图按需创建。辅助图默认周期为 15m / 1h / 1d，可逐图选择其他周期。单图最多显示两个副图，多图每格显示所选副图中的第一个；返回单图恢复先前选择。

每格从上到下为品种与数据状态、指标与工具菜单、行情读数、价格图及指标副图。单图读数保留 OHLCV 与最多六项可见主图指标；多图读数压缩为时间、收盘和成交量，完整信息保留在提示中。主图最小高 80；副图最小高在单图为 96、多图为 72。主副图以 3 宽不可折叠分隔柄连接，时间轴只在最底部显示，左侧价格轴初始宽 65 并对齐。副图刻度数量随字体实际高度和可用高度调整，刻度间保留 8 的附加间距；成交量轴以 K/M 缩写大数，避免多图浅副图的数字重叠。

已查看的原生截图覆盖 1920×1080 单图、多图、已填充决策，以及 1366×768 单图。窄窗口中侧栏标签通过横向滚动按钮访问，复杂决策页通过 QScrollArea 滚动，实时页正文独立滚动；输入区仅在可以追问时显示于下部。没有实现网页 media query 或移动端折叠菜单。大屏/DPI 与完整验收结果由本轮运行记录承接。

**The Persistent Workbench Rule.** 切换单图/多图保持主图与固定侧栏；工具就近放置，结果页在自己的视口滚动。

## Elevation & Depth

已实现的工作区主题不使用阴影、光晕、渐变或装饰性循环动画。背景、面板、工具面的明度差与一像素边框形成层级；分隔柄直接表达可调整的区域边界。悬停改变填充与边框，焦点使用清晰的琥珀轮廓，状态变化立即反馈。图表鼠标追踪与数据重绘频率属于性能控制，不是动效 token。

**The Tonal Depth Rule.** 用既有表面色阶与边界组织工作区，保持图表和文字的视觉优先级。

## Shapes

常规按钮、输入、列表、分析卡片与小状态标签采用 `control` 圆角；分组框使用 `group`；复选框、进度条和流程点采用小尺寸 `indicator` 圆角。大工作面保持矩形，工具不采用大型胶囊形。单线边框常态宽 1，选中标签页底边宽 2。滚动条厚 10、滑块最短 28，提供可见的抓取目标。

导航图标由 `QPainter` 几何图形绘制，逻辑尺寸 20×20、线宽 1.5、圆端点/圆连接，生成 1×与2×版本。它们是随控件绘制的原生图标，没有新增栅格资产、图标字体或品牌素材。

## Components

### Buttons

紧凑、明确、与当前任务相邻。普通按钮使用 raised 面、单线 border 与共享 padding；QSS 的最小内容高为 22，最终高度含内边距和边框。主按钮琥珀填充、深色字、600 字重；获取数据保留普通按钮外观并加强边框。选中布局按钮使用低亮琥珀底与琥珀文字/边框。悬停加亮背景，按下使用 canvas，焦点突出琥珀边框；禁用采用 panel 和禁用文字，主按钮另有专门禁用样式。

### Inputs / Fields

炭黑输入面、细边界和统一圆角。悬停增强边界，焦点转为琥珀；禁用显示 panel 与禁用文字。原生下拉菜单继承工作区色系和低亮琥珀选项。数据源和品种、周期仍由现有控件与数据逻辑管理，输入错误使用具体文本反馈。

### Navigation

固定左栏保留八个既有入口：行情图表、AlphaGPT、资讯 / MCP、增量复盘、导出分析、数据源、模型设置、通用设置。文本与几何图标共同构成目标，原生 tooltip 和 accessible name 保留完整名称。行情图表项显示当前状态；其余入口打开现有对话框或操作，并未实现一套虚构的页面路由。

### Tabs, Chips and Containers

AI 分析标签完整命名为实时、决策树、决策树可视化、决策、未来走势预期、原始、调试；选中项使用 raised 面与琥珀底线。禁止为容纳标签而把有意义的名称截断；超宽标签条采用原生滚动按钮。小状态标签以 semantic 文本/边框/底色配对，保留 4 圆角。分析轮次与思考内容容器采用 panel 面和细 border，不逐层堆叠装饰卡片。

### Chart Workspace

每一格保留品种、周期、实际已收盘根数与快照时间。辅助图通过独立来源请求取得真实周期快照；正常源最多两个并发 worker，MT5 最多一个。读取、失败、取消与历史数量受限均有明确状态；有旧快照时，失败状态显示上次时间。切回单图、隐藏或关闭工作区会取消辅助取数，已过期请求结果以代次检查丢弃。辅助图为独立获取的快照，不宣称持续直播订阅。

2026-12-02 的主窗口实际获取记录覆盖 `MainWindow → 多图 → request_data → 主数据源及辅助 worker`：QQQ 的 5m / 15m / 1h / 1d 四格均为 3000 根已收盘 K 线、各自 3000 个唯一时间戳，该轮耗时 3.859 秒。来源为 `.local/ui-redesign-20261202/main-fetch-receipt.json`；这是该次数据源和运行条件下的验证记录，不是全来源响应时限。

| 位置 | 已实现指标 | 当前默认与口径 |
| --- | --- | --- |
| 主图 | MA、EMA、BOLL、VWAP | 显示 EMA 12/20/60，初建与恢复部分偏好时使用同一面板默认；显式保存的用户参数继续生效。MA 为 5/10/20/60；BOLL 为 20、2 倍总体标准差；VWAP 从当前加载窗口起点累计。 |
| 副图 | VOL、MACD、RSI、KDJ、ATR | 单图默认 VOL + MACD；VOL 带 MA5/MA10；MACD 12/26/9，柱为 2×(DIF−DEA)；RSI14 使用 Wilder 平滑；KDJ 9/3/3；ATR14。 |

指标随当前快照进行因果计算，显示设置不修改分析引擎的 EMA20 / ATR14，也不改变已冻结 AI 输入。均线周期可设 1–1000、每组最多 8 个；BOLL、RSI、KDJ、ATR 的周期与 BOLL 倍数在原生参数对话框修改。面板默认集中于 `_PANE_PARAMETERS`，初建、恢复和无效参数回退共享同一配置。

十字光标吸附最近蜡烛，读数显示时间和 OHLCV；主副图共享 X 轴，多周期格间按时间戳同步检查位置，各格保留独立 Y 轴。滚轮/拖动缩放平移；`+` / `-` 缩放时间轴、`Home` 重置、`End` 回到最新。工具菜单还提供适配可见价格、序号开关、可拖动水平线/趋势线、清除手动画线及此图连同指标的 PNG 导出。

默认分析目标继续为 3000 根已收盘 K 线，来源可用量不足时遵循 `auto_history_limit` 设置，明确显示实际数量与目标。性能边界由现有原生实现维持：蜡烛按 128 根 QPicture 分块，只重建变化块、绘制可见块；可见序号最多 150；鼠标事件限频 30 次/秒；图表定时器间隔 33 ms，只有 dirty frame 才重绘，隐藏时停止定时器。完整历史仍保留。以上为源码中的策略，长期资源稳定性和端到端耗时以单独测试记录为准。

### Analysis State and Summary

实时页把状态、模型信息、统计和用量保持为单行；空间不足时只省略绘制文字，完整文本和详细用量保留在 tooltip。正文按可用空间伸展、换行和独立滚动。未启用追问时隐藏整块输入区；启用后显示输入与发送，发送过程中仍能操作停止。清空按钮位于正文标题旁，可独立清空输出；主窗口分析区底部统一显示说明，实时页不再重复占位。历史记录回放明确标注“历史回放”、实际根数、“历史只读”和“回放完成”，回放用时与原始模型运行时间分开表达。

五阶段流程条高度 36，依次为数据、快照、诊断、决策、追问。每阶段使用 7×7 状态点、名称与字幕，辅助技术和 tooltip 同步完整状态；完成用 up、进行中用 accent、失败用 down、等待用中性色，无光晕动画。

结果汇总条高度 48，当前趋势、当前市场周期、下一个市场周期、支撑区、阻力区分为五个等宽且不套卡片的列。全空时隐藏；只有真实结果填入才显示。方向明确的趋势文字应用 up/down，中性趋势保留正文颜色。完整长值可在 tooltip 查看。

## Do's and Don'ts

### Do:

- **Do** 从现有 Qt token 和组件提取、扩展规则，并同步 QSS 字面量镜像。
- **Do** 保留固定侧栏、显式单图/多图选择、每格真实周期和数据状态。
- **Do** 把实际根数、目标根数、快照时间、加载与失败信息放在对应图表附近。
- **Do** 保留可键盘操作的控件、完整标签、焦点边界和局部滚动区域。
- **Do** 保留完整行情历史与现有绘制优化，以实际测试核对性能变化。

### Don't:

- **Don't** 增加未连接真实行为的交易、持仓、账户、新闻或工具入口。
- **Don't** 把源历史不足掩盖为完整 3000 根，也不以复制同一周期数据填满多图。
- **Don't** 用装饰性光晕、循环动画或大面积强调色抢占图表注意力。
- **Don't** 为采用网页组件而引入 WebEngine、CSS 框架或浏览器运行时。
- **Don't** 把旧局部样式差异提升为新组件的默认规则。

未规范化项：`filled-decision.png` 中既有决策组件仍保留部分亮黄/紫色与较大圆角，`main_window.py` 部分旧告警仍有内联色值，蜡烛与指标线也有局部历史色表。这些是当前构建的差异，未写成可继承的主题规则；是否调整由本轮评审与授权范围决定。此文档未宣称这些差异已修复。`.impeccable/design.json` 的 HTML/CSS 只用于设计面板展示现有 Qt 控件的外观；不是产品实现，也不是新增的网页组件库。其八阶 tonalRamp 是由实际颜色合成的设计面板色阶预览，未作为运行时色值或新的规范 token 引入产品。
