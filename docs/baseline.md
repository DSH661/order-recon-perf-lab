# 基线、参考解与第二正确实现实测

## 1. 实测环境

| 项 | 值 |
| --- | --- |
| 平台 | Windows 11（`Windows-11-10.0.26100-SP0`） |
| Python | 3.12.10 |
| Django | 5.2.20 |
| Django REST Framework | 3.16.1 |
| psycopg | 3.2.13（binary） |
| PostgreSQL | 16.2（pgserver 0.1.4 内置的 `x86_64-pc-mingw64` 构建） |
| waitress | 3.0.2 |
| 数据集 | seed=20260317：8,000 客户 / 24 类目 / 240 商品 / 50,000 订单 / 150,000 订单行 / 60,000 支付 / 12,000 退款 |

说明：本机没有 Docker、WSL 或系统 PostgreSQL 服务；上述数据由原生 pgserver 实例实测得到。基准脚本 `tools/bench.py` 使用 Django `Client`（WSGI 进程内请求）测墙钟时间，使用 `connection.execute_wrapper` 独立统计 SQL 次数（不依赖 Django DEBUG 日志）；`verifier/probe_checks.py` 使用同一统计方式。参考解与第二实现的验证均在每次新建、结束后删除的隔离临时库上执行。

## 2. 核心接口基线对照

采样：5 次预热 + 20 次采样，取中位数 / P95（初始工作区因单次请求过慢，使用 1 次预热 + 3 次采样，且只用于说明量级）。单位：毫秒（ms）/ SQL 条数。

| 接口 | initial 中位 / P95 / SQL | reference 中位 / P95 / SQL | alternative 中位 / P95 / SQL | verifier 阈值（P95 / SQL） |
| --- | --- | --- | --- | --- |
| `orders-summary` 2026Q1 | 5949.80 / 6155.71 / 12,331 | 21.01 / 23.01 / 3 | 4.26 / 4.69 / 3 | 500 / 6 |
| `top-customers` limit=20 2026Q1 | 5976.10 / 6065.33 / 12,331 | 37.93 / 42.20 / 1 | 27.30 / 30.40 / 1 | 600 / 4 |
| `margin-by-category` 2026Q1 | 3098.39 / 3170.63 / 6,168 | 49.33 / 71.65 / 3 | 4.29 / 5.20 / 2 | 600 / 6 |
| `monthly-export` 2026-03 | 2167.16 / 2169.10 / 4,277 | 7.46 / 8.16 / 1 | 1.35 / 1.86 / 1 | 300 / 4 |
| `orders` 第 200 页，page_size=100 | 483.72 / 492.96 / 1,002 | 43.37 / 99.27 / 5 | 67.01 / 120.73 / 5 | 350 / 8 |
| `POST /api/reports/refresh/` | 34,827.65（单次）/ 74,002 | 88.62（3 次中位，最大 89.48）/ 2 | 1021.86（3 次中位，最大 1046.45）/ 4 | ≤3000 / 6 |
| 并发 8 线程 × 20 请求（160 次） | 未执行（已被判定失败） | 160/160 成功，P50 122.14，P95 355.94，最大 555.88 | 160/160 成功，P50 29.53，P95 111.47，最大 469.59 | 0 错误，P95 ≤1000 |

原始证据：

- `verifier/evidence/bench_initial.json`（`--warmup 1 --samples 3 --skip-refresh --skip-concurrency`）
- `verifier/evidence/baseline_initial_refresh.json`（初始刷新单次实测：`elapsed_ms=34827.65`，`sql_count=74002`，HTTP 200）
- `verifier/evidence/bench_reference.json`
- `verifier/evidence/bench_alternative.json`

## 3. 优化点对照

| 缺陷 | initial 表现 | reference 做法 | alternative 做法 |
| --- | --- | --- | --- |
| 序列化 N+1 | `OrderListSerializer` 对每条订单逐行查 customer/items/product/category/payments/refunds（第 200 页 1,002 SQL） | `select_related("customer")` + `Prefetch(items→product__category)` + `prefetch_related(payments/refunds)`，5 SQL | 同 reference 的列表预取（报表部分完全不同） |
| 缺失复合/覆盖索引 | 订单表只有主键/`order_no` 唯一索引；子表只有 FK 单列索引 | 0002 迁移：`(created_at,status) INCLUDE (total_amount,customer,id)`、`(customer,created_at) INCLUDE (total_amount,status,id)`、`(created_at,id)`、`(created_at,customer) INCLUDE (...)`；子表 `order` 覆盖索引 `INCLUDE amount` / `INCLUDE product,quantity,unit_cost,line_total` | 0002 迁移：创建物化视图 `mv_order_facts`、`mv_order_category_facts` 及对应唯一/查询索引 |
| Python 侧逐行聚合 | 报表逐订单查退款/支付/订单行，在 Python 累加 | ORM 关联子查询/聚合下推到数据库（3/1/3/1 SQL） | 报表直接查物化视图（原生 SQL，3/1/2/1 SQL） |
| 深分页与全量计数 | 第 200 页 1,002 SQL、P95 492.96 ms | 预取后 5 SQL、P95 99.27 ms | 预取后 5 SQL、P95 120.73 ms |
| 刷新逐客户写入 | 8,000 客户逐个 `get_or_create` + `save`，34.8 s / 74,002 SQL | 单条 `INSERT INTO ... SELECT ... ON CONFLICT DO UPDATE`（2 SQL，~89 ms） | `REFRESH MATERIALIZED VIEW` ×2 + 单条 upsert + 汇总查询（4 SQL，~1.02 s） |

## 4. EXPLAIN 检查结果与边界

verifier 对 4 个报表接口在默认参数下实际执行的每条读 SQL 运行 `EXPLAIN (FORMAT JSON)`，并递归检查计划节点：

- **参考解（reference）**：4 个接口全部无违规。典型计划：
  - `orders-summary`：`ledger_order` Index Only Scan + `ledger_refund` Index Only Scan（3 条 SQL 均如此；`ledger_customer` 为小维表 Seq Scan，允许）；
  - `top-customers`：`ledger_order` Index Only Scan + `ledger_refund` Index Only Scan（`ledger_customer` Seq Scan 允许）；
  - `margin-by-category`：`ledger_order` Index Only Scan + `ledger_orderitem` Index Scan（`ledger_product`、`ledger_category` 为小维表 Seq Scan，允许）；
  - `monthly-export`：`ledger_order`、`ledger_payment`、`ledger_refund` 全部 Index Only Scan。
- **第二正确实现（alternative）**：报表直接读取物化视图，不访问 4 张基础事实表，因此校验通过（0 个事实表 Seq Scan）。
- **lazy_missing_indexes**：功能、SQL 预算、延迟均能通过，但 4 个报表接口全部被 EXPLAIN 检查判负（`ledger_order` 等事实表 Seq Scan），说明 EXPLAIN 门禁能抓住「延迟侥幸达标但没建索引」的偷懒解。
- **不纳入 EXPLAIN 门禁的对象**：
  - 小维表 `ledger_customer`、`ledger_product`、`ledger_category` 的 Seq Scan（行数 ≤ 8,000，合法且更优）；
  - `GET /api/orders/` 的无条件 `COUNT(*)`（全表精确计数，Planner 合法选择 Seq Scan）；
  - `POST /api/reports/refresh/`（批量写入/视图刷新，只做延迟与 SQL 预算门禁）。
  
  这一边界写入 `README.md`、`TASK.md`、`rubric.json` 与 verifier 代码常量 `FACT_TABLES`，避免用「任意表都不能 Seq Scan」造成误杀。