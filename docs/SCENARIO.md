# 跨街区的废物投放口语类别的操作演示

在工程根目录对新库运行 `python3 -m service --db state/demo.sqlite3 demo`。输出逐步列出结构化响应。使用 `python3 -m service actions` 获取其余操作，`find-disposal-container` 是一个可单独调用的业务入口。按下表准备前置状态后，再执行该动作。

| 步骤 | 动作 | 核对字段或状态 |
| --- | --- | --- |
| 1 | `stage-collection-vocabulary` | `packet`、`accepted`、`rejected` |
| 2 | `show-source-rejections` | `next_position`、`rejected` |
| 3 | `publish-collection-vocabulary` | `version` |
| 4 | `find-disposal-container` | `outcome`、`match_ids` |
| 5 | `capture-disposal-question` | `case`、`created` |
| 6 | `flag-evidence` | `incident_sequence` |
| 7 | `find-disposal-container` | `outcome` |
| 8 | `replay-observation` | `result_changed`、`live_outcome` |
| 9 | `review-observation` | HTTP 409 |
| 10 | `clear-evidence` | `incident_sequence` |
| 11 | `stage-collection-vocabulary` | `packet`、`accepted`、`rejected` |
| 12 | `publish-collection-vocabulary` | `version` |
| 13 | `find-disposal-container` | `outcome`、`match_ids` |
| 14 | `restore-collection-vocabulary` | `version`、`restored_from` |
| 15 | `find-disposal-container` | `outcome`、`match_ids` |
| 16 | `review-observation` | `verdict`、`ordinal` |

## 退押票演示

对新库运行 `python3 -m service --db state/deposit.sqlite3 demo --scenario fixtures/deposit-tickets.json`。
先导入东码头十二个 `tin lid` 规则，再走退押票流程；所有步骤都是真实业务动作，逐条核对如下字段。

| 步骤 | 动作 | 核对字段或状态 |
| --- | --- | --- |
| 1 | `stage-collection-vocabulary` | 12 条 `tin lid` 规则全部接收 |
| 2 | `publish-collection-vocabulary` | `version`、`record_count` |
| 3 | `find-disposal-container` | 只标出 `tin-00`，其余折叠 |
| 4 | `register-disposal-slip` | `pieces`、`remaining`、`departing` |
| 5 | `register-disposal-slip` | `register_order` |
| 6 | `read-station-float` | `balance`、`available` |
| 7 | `issue-deposit-ticket` | `payable_today`、`owed`、`policy` |
| 8 | `claim-deposit-ticket` | `paid`、`station_balance` |
| 9 | `issue-deposit-ticket` | `payable_today`、`owed`（下一户回读站款） |
| 10 | `claim-deposit-ticket` | `paid`、`owed` |
| 11 | `settle-deposit-ticket` | HTTP 409（未补款不能付欠额） |
| 12 | `top-up-station-float` | `station_balance` |
| 13 | `settle-deposit-ticket` | `paid`、`owed_remaining` |
| 14 | `settle-deposit-ticket` | `already_settled`（重试不重复付款） |
| 15 | `issue-deposit-ticket` | `returns:["lid"]` 先罐后盖的后续票 |
| 16 | `show-disposal-slip` | `status`、`remaining` |
