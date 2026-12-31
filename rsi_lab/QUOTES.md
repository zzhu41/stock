# 11 只 ETF 的独立报价采集

在仓库根目录执行。每次只处理上海时区的当前分钟，不驻留、不等待、不补历史。调度使用当地时间 14:50、14:51、14:55 和 15:05。建议调度按分钟明确传入时点，避免任务延迟到另一个有效分钟。

```bash
/usr/bin/python3.8 -B -m rsi_lab.quotes
/usr/bin/python3.8 -B -m rsi_lab.quotes --slot 14:50
/usr/bin/python3.8 -B -m rsi_lab.quotes --slot 14:51
/usr/bin/python3.8 -B -m rsi_lab.quotes --slot 14:55
/usr/bin/python3.8 -B -m rsi_lab.quotes --slot 15:05
```

第一行按当前分钟自动选时点，其余各行供相应定时任务单独调用。四个窗口均从当分钟第 0 秒起至下一分钟之前。已公布的休市日和周末直接跳过。沿用仓库交易日历，日历未知时只允许报价日期和时间戳均为当天的完整数据，并将 calendar 记为 unknown。日历未知不代表已确认开市。

## 校验和存储

- 通过 market_data.fetch_realtime(ASSETS, detailed=True) 一次拉取腾讯全池报价，复用其网络超时与重试机制。不更新日线、生产信号、实盘或虚拟账户，不发送通知。
- 全部时间均为 UTC+8。盘中报价距接收时刻不得超过 30 秒，拒绝未来时间、日期不符、缺票、开盘价、价格、除权前收或累计成交量缺失、非有限或非正。截止时刻后才返回的请求整批舍弃。研究执行价格时必须考虑真实 received_at，不得预设每条都是整分钟首笔成交。
- 15:05 仅接受当日 15:00 至接收时刻之间的供应商时间戳。盘后更新的最新价属于收盘代理，不保证等于交易所最终收盘数据，也不能视作可成交价格。
- 只在私有目录 `data/rsi_lab/quotes/YYYY-MM-DD/` 下保存 1450.json、1451.json、1455.json、1505.json 及对应的隐藏锁文件。每个时点先加非阻塞独占锁，校验后同目录临时写入、fsync、再次核对窗口、原子替换。已存在的有效快照不再拉取或覆盖。损坏的已存文件保留并报错。并发锁冲突不发起第二次网络请求。
- 顶层有 schema、date、timezone、slot、scheduled、kind、calendar、source、started_at、received_at、quotes。quotes 按六位代码索引，每项保存 date、timestamp、price、open、prev_close、volume。价格按原始报价，volume 为腾讯当日累计手数。无复权、无插值。
- 成功退出码 0，标准输出单行 JSON，status 为 saved、exists 或 closed。采集失败、超出窗口、锁冲突或无效数据返回 1，错误发往标准错误。非法命令行参数返回 2。

## 盘后人工核验与离线测试

```bash
/usr/bin/python3.8 -B -m rsi_lab.quotes --late-close
/usr/bin/python3.8 -B -m unittest rsi_lab.test_quotes -v
```

第一行只能在当日 15:06 以后手动使用，收录当日 15:00 以后且不晚于接收时刻的报价，保存为独立的 `late_close.json`，标记 scheduled=false、slot=late_close、kind=close_proxy。不得用这个文件替代缺失的定点记录。第二行只使用人工构造的临时数据和临时目录，测试结束自动清理。
