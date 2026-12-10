# 废物投放口语与禁投条件

东码头环卫咨询点接收居民用方言称呼的生活废物。纸袋清运规范可能因街区不同而改变，同一称呼也可能遇到覆膜、有残渣或拆件后处理的情形。来稿由各街区的整理员导入，咨询员需要解释哪些分类容器适用，以及还缺哪些观察条件。

`stage-collection-vocabulary` 导入物件表述、街区、容器、正反规则与条件，通过 `publish-collection-vocabulary` 生效。`find-disposal-container` 接收 `material`、`region` 和 `conditions`。服务按词位置匹配短语，比较完整词长、街区适用性与条件具体程度。同一容器的最高优先级规则冲突时按禁投处理。`compare-collection-districts` 比较两地的规则变化，`preview-material-evidence` 显示还需向居民询问的条件。

运行 `python3 -m service demo` 可复现东码头 `chippy paper` 的咨询。初版将其导向纸袋，下午收到覆膜容器禁投补丁后，对相同居民请求改为拒投。失配观察保存于柜台复核流水中。同一份数据可从 `fixtures/east-quay-terms.json` 重复试导。

## 边界与退化

- 词组要求连续位置，面向句子的规范词匹配不会把材料词的子串当独立材料。
- 街区适用的规则和跨区规则通过不同键召回。
- 同优先级的禁投覆盖接受结果。
- 禁投规则需要尚未确认的物理条件时，先请咨询员补查条件。
- 材料同时标记已冲洗与带食物残留属于矛盾输入。
- 多个容器都合规时显示选项，保留各自来源。
- 补丁发布引起的变化可获得逐条差异，引发复核的旧咨询单照常保留。
- 旧版本恢复后仍会应用正在生效的纠正事件。

## 退押票

投放咨询只标出头一条规则：同一街区连报十二个 `tin lid` 规则时，`find-disposal-container`
仅把首条记入 `match_ids`，其余以 `collapsed_match_ids` 引用，避免把重复来源当成多个容器。
咨询结果确认后即可开退押票：居民拿投放单登记，每件退押两元，站里只余两元。

- `register-disposal-slip` 登记投放单：`slip`、`household`、`region`、`material`、
  `composition`（`whole` 整退一件或 `split` 拆退罐和盖）、`departing`（今天搬走）、
  `claim_today`。登记单按街区排队，`next-disposal-slip` 读队首。
- `issue-deposit-ticket` 按投放单开票，`returns` 列出本次交回的件。拆退必须
  `returns:["can"]` 先退罐，再 `returns:["lid"]` 交整件；只兑还能拼回原单的件，
  已兑过的件不再重复计价（`reassembly_impossible`）。
- 开票时服务决定当天兑付：默认首户（`departing`）保当天全兑（`guarantee_first`），
  其余户留一件押金给下一户当天领（`reserve_next`）。票面 `payable_today`、`owed`、
  `station_balance`、`station_available` 写明当天能领多少与站里余额；下一张票回读剩余站款。
- `claim-deposit-ticket` 付当天额，`top-up-station-float` 补款，`settle-deposit-ticket`
  凭原票付足欠额。每次只记一笔 `claim`/`settle`，重试返回 `already_claimed` /
  `already_settled` 且不重复付款；同一幂等键的重放同样不重复付款。
- `read-station-float`、`show-disposal-slip`、`show-deposit-ticket`、
  `browse-deposit-tickets` 为只读查询。任何写入都受站款上限约束，不会透支。
