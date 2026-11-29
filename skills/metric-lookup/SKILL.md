---
name: metric-lookup
description: 查指标口径再写 SQL：问题提到销售额、客单价、复购率、退款率等指标时，先读这个 Skill，按口径写 SQL。
allowed-tools: [retrieve_context, run_sql, final_answer]
---

# 查指标口径（metric-lookup）

## 什么时候用
用户问题里出现指标词：销售额 / 收入 / 营收 / 客单价 / 订单数 / 复购率 / 退款率 / 新客户 / 毛利，
或者英文 / 西语的对应词（revenue, AOV, repeat rate, refund rate…）。

## 工作流
1. 先调 `retrieve_context`，query 写指标名（比如“净销售额”），拿到指标定义、排除项和参考 SQL。
2. 按定义里的口径写 SQL：`grain` 是 order_line 还是 order 决定了从哪张视图取数；
   `excludes` 里的东西（测试单、取消单、重复单、运费、税）不要自己再过滤一遍——
   清洗视图 `v_orders_clean` / `v_lines_net` 已经处理过，重复过滤会把数算小。
3. `final_answer` 的 `metric_ids` 里列出用到的指标 id（比如 `net_sales`），结论里的数字照常写 `{{cell:...}}` 引用。

## 禁区
- 不要凭常识定口径：“销售额”默认是净销售额（扣退款、不含运费和税），不是 GMV；GMV 要用户明确说“毛销售额 / GMV”才用。
- 不要把退款率算成退款金额占比：退款率 = 退款订单数 / 总订单数。
- 派生数字（增长率、占比、差值）在 SQL 里算，不要心算。
