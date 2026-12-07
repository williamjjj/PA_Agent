---
name: pa-agent
description: 调用本机 PA Agent 获取价格行为分析、查询数据源和资讯、导出已保存的分析报告。适用于用户要求使用 PA Agent 分析已收盘行情或 OHLCV 文件，不用于实盘下单。
---

使用此技能目录中 `location.json` 记录的本机入口和工作目录。没有记录时，在 Windows 中查找 `%LOCALAPPDATA%\Programs\PA Agent\pa-agent-cli.exe`；源码环境使用项目 Python 运行 `-m pa_agent.cli`。先运行 `doctor`，核实程序和 harness 入口；安装路径存在不能证明登录可用。Windows 的执行限制可能要求使用工作区内的绿色版入口，此时先从绿色版运行 `integrate --target all` 更新记录，不修改 harness 的全局权限。

常用命令：

```text
pa-agent-cli.exe doctor
pa-agent-cli.exe analyze --source tradingview --symbol XAUUSD --exchange OANDA --timeframe 15m --backend codex --output analysis.json
pa-agent-cli.exe analyze --input bars.csv --symbol BTCUSD --timeframe 1h --backend hermes --output analysis.json
pa-agent-cli.exe sources
pa-agent-cli.exe sources --id custom:news --query "近期市场新闻" --output news.json
pa-agent-cli.exe export --record analysis.json --output analysis.html
```

`--backend` 可选 codex、workbuddy、hermes、dsh（DeepSeek Harness）、trae（TRAE CLI）、api。本地方式使用各自已安装 CLI 的登录或模型配置，PA Agent 不要求复制 Key。默认使用保存的分析方式；指定模型时用 `--model`，否则保持 harness 默认。如果用户没有指定，选择已通过真实应答测试的后端。认证失败时让用户在该 harness 完成登录，不读取登录文件或输出密钥。

行情可以直接使用 PA Agent 数据源、已保存快照，或导入 CSV。CSV 为 time,open,high,low,close,volume 六列、50–500 根已收盘 K 线；时间按升序排列。使用行情数据源时，分析数量默认沿用保存的设置，也可以通过 `--bars` 指定 2–5000 根。`--market-kind` 支持 continuous_spot、stock、futures、forex。自定义数据源 ID 从 `sources` 输出中读取，资讯可通过 `--information news.json` 附加到本次分析。

读取返回的 `ok`、异常、数据来源、时间、数据指纹及实际保存文件。分析结果的 `record` 包含价格行为判断和决策过程，`dataset` 保留本次行情快照。保留原始行情与分析记录，供复核和导出；通过返回的异常状态判断分析是否完成。

PA Agent 子进程中的 `PA_AGENT_HARNESS_CHILD=1` 表示正在响应模型请求，此时只输出请求的答案，禁止递归调用 PA Agent。工具不执行实盘交易。
