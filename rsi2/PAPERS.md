# RSI 2.0 的论文检索与研究线索

在项目根目录运行。默认使用已核验的 24 小时缓存，过期时联网，结果写入私有目录 `data/rsi2/papers.json`。研究计划在生成候选前另行封存当时的论文快照，避免未来新论文更改历史提案。模块不读交易账本，不将本地策略、数据或账户信息发送给第三方。

```bash
python3.8 -B -m rsi2.papers
python3.8 -B -m rsi2.papers --offline
python3.8 -B -m rsi2.papers --refresh
python3.8 -B -m unittest rsi2.test_papers
```

## 数据与证据边界

- 从 [arXiv 公开 API](https://info.arxiv.org/help/api/user-manual.html) 按量化金融类别及题名关键词取最近至多 40 条记录。每次刷新最多请求一次。预印本可能没有同行评议。
- 从 [Crossref REST API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-filters) 分五个研究方向按标题匹配检索含摘要的题录。每个方向至多 20 条，广度至多 30 条。串行读取，间隔至少 1.1 秒。只访问固定主机和路径，不跟随跳转，单次响应上限 2 MiB。请求失败停止请求该来源。
- 从题录与摘要中保留金融相关、题名与摘要主题相符、未标未来日期的结果，按 DOI 或 arXiv 标识及标准化题名去重。优先权益或组合主题，其次按年份与看到的日期排序。每族最多保留四篇检索结果和一篇人工核对的种子。跨语言题名、不同版本、同义词改写仍可能造成漏检或重复。题录来源标明检索渠道，与同行评议状态无关。
- 只把有限词典中的标签和信号名称交给受限的公式生成器。新题录的中文摘要说明仅描述文本中出现的概念；研究假设来自本地预设的五组问题。没有阅读远程全文，也没有从摘要自动判断因果关系、预测方向、统计显著性或收益。原始摘要仅用于提取和计算摘要指纹，不写入公开页面。每条持久记录保留原题、年份、跳转链接、主题和来源。
- 各族 `themes[family].terms` 按已保留文献中映射的信号出现次数排序，再附可用的同族词项。候选的论文编号用于追溯灵感来源。排名和术语不能直接覆盖风险规则、执行限制或验收边界。
- 任一来源异常时保留可用缓存和本地种子。状态 `partial` 表示部分来源或主题覆盖不完整，`offline` 表示当前未获得在线题录。离线命令若已有有效缓存，直接读取原状态。题录按实际采集时点用于之后的提案；早于提案的行情回测只用于开发。

## 离线种子

| 族别 | 经核对的文献 | 本地待检验问题 |
|---|---|---|
| 趋势 | [Momentum turning points](https://doi.org/10.1016/j.jfineco.2023.05.007) | 快慢趋势分歧时是否过早退出 |
| 反转 | [Short-Term Moving Average Distance and the Cross-Section of Stock Returns](https://doi.org/10.1080/0015198X.2025.2533099) | 短期价格冲击与长期偏离如何分别影响仓位 |
| 波动 | [Volatility Managed Portfolios](https://www.nber.org/papers/w22208) | 风险管理能否胜过相近平均仓位的对照 |
| 广度 | [Herding for profits](https://doi.org/10.1016/j.econmod.2020.04.006) | 市场广度恶化而外部资产仍强时，清仓有什么代价 |
| 流动性 | [Reversals and the Returns to Liquidity Provision](https://doi.org/10.1080/0015198X.2023.2292534) | 放量下跌和缩量回落是否需要不同的处理 |

2026/12/31 首次完整核验获得 19 条联网题录，含 16 条 Crossref 和 3 条 arXiv 记录。加上 5 篇种子，共 24 条，五个方向均有检索命中。每日结果随来源更新。即使论文有效，仍要独立检验股票和 ETF 之间的差异、交易时差与成本。
