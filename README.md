# PA Agent — AI K线分析辅助工具（桌面端）

**交流 QQ 群：922829084**

---

面向主观交易者的 **价格行为（Price Action）** AI 辅助决策工具。从 **MT5 / TradingView / yfinance / AkShare** 读取 K 线，将结构化 K 线数据与预计算特征送入大模型做**两阶段分析**（市场诊断 → 交易决策），**不是**截图识图，**不连接券商、不执行下单**。

---

## 主要功能

- 📈 **多数据源**：MT5（Windows）、TradingView（全平台）、yfinance（期货/加密货币）、AkShare（A 股）
- 🧠 **两阶段 AI 分析**：市场诊断 → 策略路由 → 交易决策（限价/突破/市价或不下单）
- 🔄 **增量分析与持续跟踪**：新增 K 线时复用上次结论；开启 `keep_analysis` 后新 K 线收盘自动触发新一轮分析
- 🌳 **决策树可视化**：赛博科幻风格可交互流程图，自动播放闸门→策略路径动画
- 🔮 **未来走势预期**：AI 预测下一根 K 线方向和下一个市场周期位置
- 💬 **分析后自由追问**：完整对话会话管理器，实时推理流 + Token 进度条，对话历史持久化
- 📚 **经验库**：按周期位置检索历史案例供分析参考
- 📝 **完整落盘**：Prompt、原始响应、诊断/决策 JSON、Token 用量、追问记录
- 🛡️ **可配置校验体系**：JSON 校验、一致性检查、语义校验、截断修复、失败自动重试
- 🔒 **模型设置** 保存在本机配置目录；本地 harness 模式不需要向 PA Agent 提供 API Key

---

## 本地增强版（1.70.0）

本分支属于 **williamjjj/PA_Agent 桌面版**；`main` 继续用于 Vercel 网页生产。桌面分支关闭 Vercel 自动部署。

- **主页总览与自选**：比较各标的最新分析、实际走势、可评分方向准确率、订单情景胜率、模拟毛收益和耗时。自选保存来源、交易所、品种和周期。
- **同步多周期分析**：选择 1–6 个周期，各周期并发执行独立诊断与决策，再汇总一致与冲突。默认每周期 3000 根已收盘 K 线，实际历史不足时明确显示可用范围。
- **模型连接**：本地 Codex、WorkBuddy、Hermes、DeepSeek Harness、TRAE CLI；官方 OpenAI、Google、DeepSeek、GLM、MiniMax、Qwen、OpenRouter 和自定义 API。推理、速度与上下文预算按实际能力配置。
- **AI 辅助 MCP**：粘贴官方接入说明、文档地址或配置，发现全部工具与资源后自动配置常用用途。金十和妙想已进行真实服务与 AI 接入验证。当前标的资讯自动刷新并按来源、时间加入分析。
- **经验反馈**：连续十次有效复盘按市场和周期隔离；适用经验进入诊断与决策两个阶段，保存经验 ID 与文本哈希。修复旧版无资讯时阶段二漏传经验的问题。
- **图表与外观**：单图／多图、常用指标、独立网格设置、预测箭头和未执行的交易建议；浅色、深色、跟随系统；固定侧栏取代重复菜单。
- **精简与帮助**：移除 AlphaGPT 和飞书通知组件，保留用户历史文件。17 个离线帮助主题支持 F1、搜索、内部跳转、字号调整和复制。
- **完整导出**：结果、过程、资讯、提示词、逐次模型响应及用量可以导出 ZIP、HTML、Markdown、JSON，各周期记录分别可导出。

[下载安装版与绿色版](https://github.com/williamjjj/PA_Agent/releases/tag/desktop-1.70.0-20261208) · [完整使用指南](docs/desktop-user-guide.md) · [本次变更与验证](docs/desktop-terminal-1.70.0.md)

安装版运行 `PA-Agent-1.70.0-Setup-x64.exe`，之后使用桌面快捷方式；绿色版解压 `PA-Agent-1.70.0-Portable-x64.zip`，双击 `PA-Agent.exe`。两者均包含 Python 运行时与依赖。

安装版数据保存在 `%LOCALAPPDATA%\PA Agent`；绿色版保存在程序旁的 `data`。`PA_AGENT_DATA_DIR` 可指定数据目录。更新保留历史记录与经验，发布包不含个人账户、行情记录或密钥。

在已有 Codex、WorkBuddy、Hermes 中调用 PA Agent，可运行 `pa-agent-cli.exe integrate --target all` 安装调用技能。命令行支持 `doctor / analyze / sources / export`，本地分析后端也支持 `dsh / trae`。TRAE 需要官方 CLI，不能用桌面应用启动程序代替。详见 [PA Agent 调用技能](integrations/pa-agent/SKILL.md)。

旧版本验证报告保留在 `docs` 中供历史追溯；当前操作以新版指南为准。

## 环境要求

| 项目     | 要求                                                                    |
| -------- | ----------------------------------------------------------------------- |
| 操作系统 | Windows 10 / 11（主支持）、macOS 12+（TradingView 数据源）              |
| Python   | 3.11+                                                                    |
| 数据源   | MT5 / TradingView / yfinance / AkShare **至少配置一种**                  |
| 网络     | 可访问所配置的 AI API（所选官方 API 或本地 Harness 的模型服务）                        |

---

## 详细说明

当前桌面操作与常见问题见 [桌面使用指南](docs/desktop-user-guide.md)，详细机制见 [`PA_Agent使用文档.md`](PA_Agent使用文档.md)，配置字段说明见 [`config/README.md`](config/README.md)。

---

**免责声明**：本工具仅供学习与研究，不构成投资建议。交易有风险，决策后果自负。

本项目采用 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 发布。

---

## 群友反馈榜单

感谢群友的使用反馈与鼓励，以下为群友评价截图（按时间从早到晚排列）：

<p align="center">
  <img src="qunyou/BD58CB2D6E4F45CC17CF832C506A982C.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/653EC872A0D6883A34B7B37B692C8B1D.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260619-205140.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260619-235505.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260620-150714.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260620-150833.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260620-220824.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260623-125929.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/91003065F07407E92B50964AE7F8A944.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260624-191001.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260628-014043.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260628-213700.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260629-163821.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ20260701-212522.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/BB4AE8110A7011426BD29D5CE8B5F73B.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/F383D366F2254692418DB18AAA617ACE.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/AD48DF6289CB6A9D51FE0B8EE2EC38C2.jpg" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/F61C8DCDB67924B64B33403D20047E0B.png" alt="群友反馈" width="480" />
</p>
<p align="center">
  <img src="qunyou/QQ_1783089951396.png" alt="群友反馈" width="480" />
</p>

---

## 打赏与支持

如果你觉得这个程序对你有帮助的话，可以打赏激励作者继续优化程序，感谢你的支持和鼓励！

（作者会优先解决打赏人的问题，因为人太多了！回复不过来！）

<p align="center">
  <img src="赞助码.jpeg" alt="打赏二维码" width="420" />
</p>
