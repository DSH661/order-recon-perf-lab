# 任务说明：订单对账报表 API 性能优化

## 背景

`initial/` 是一个可运行的 Django 5.2 + Django REST Framework + psycopg 3 + PostgreSQL 16 订单对账报表服务。数据集由 `manage.py seed_data --seed 20260317` 确定性生成：

| 表 | 行数 |
| --- | ---: |
| `ledger_customer` | 8,000 |
| `ledger_category` | 24 |
| `ledger_product` | 240 |
| `ledger_order` | 50,000 |
| `ledger_orderitem` | 150,000 |
| `ledger_payment` | 60,000 |
| `ledger_refund` | 12,000 |

服务对外提供以下接口（所有响应均带 `X-DB-Query-Count` 头）：

- `GET /api/health/`
- `GET /api/reports/orders-summary/?date_from=YYYY-MM-DD&date_to=YYYY-MM-DD`
- `GET /api/reports/top-customers/?limit=N&date_from=...&date_to=...`
- `GET /api/reports/margin-by-category/?date_from=...&date_to=...`
- `GET /api/reports/monthly-export/?year=YYYY&month=M`
- `GET /api/orders/?page=N&page_size=M&status=paid|completed|refunded`
- `POST /api/reports/refresh/`

初始工作区功能正确（`pytest` 14/14 通过），但性能很差：报表接口在 Python 侧逐订单查询/聚合，序列化器逐行触发 N+1，订单表缺少复合索引，深分页使用大 OFFSET + 无预取，刷新接口逐客户 `get_or_create`/`save`。在 5 万订单数据上，单个报表请求可达 6 秒 / 1.2 万条 SQL，刷新接口约 35 秒 / 7.4 万条 SQL。

## 任务目标

在 `initial/` 的基础上完成性能优化，使功能与 JSON 契约完全不变，同时把 4 个报表接口、深分页订单列表与刷新接口优化到下面的预算内，并保证不同正确实现都能通过独立 verifier 的验收。

### 必须保持的行为（正确性契约）

1. 所有接口的 JSON 字段名、字段顺序、排序规则、`Decimal` 两位小数字符串格式、空结果结构、`400/404` 校验错误与 `X-DB-Query-Count` 响应头与初始工作区一致。
2. 12 组 goldens（`verifier/goldens/goldens.json`，覆盖 2025-06、2025-11、2025-12、2026Q1、2026Q4、2026-12 等区间及第 1/200 页订单）规范化 JSON 的 SHA-256 必须逐字节一致。
3. 数据刷新语义：`POST /api/reports/refresh/` 必须正确重建客户终身价值表并返回全量汇总；在插入新客户/订单/订单行/支付/退款并调用刷新后，4 个报表接口必须立即反映增量；不能使用跨请求的过期响应缓存。
4. 仍能从空数据库 `migrate` 并 `seed_data --seed 20260317` 独立启动；不得修改固定种子或数据分布；不得把答案硬编码进接口。

### 性能与 SQL 预算（独立 verifier 在隔离临时库上测定）

| 接口 | P95 延迟上限 | 单请求 SQL 上限 |
| --- | ---: | ---: |
| `GET /api/reports/orders-summary/`（2026Q1） | ≤ 500 ms | ≤ 6 |
| `GET /api/reports/top-customers/?limit=20`（2026Q1） | ≤ 600 ms | ≤ 4 |
| `GET /api/reports/margin-by-category/`（2026Q1） | ≤ 600 ms | ≤ 6 |
| `GET /api/reports/monthly-export/?year=2026&month=3` | ≤ 300 ms | ≤ 4 |
| `GET /api/orders/?page=200&page_size=100` | ≤ 350 ms | ≤ 8 |
| `POST /api/reports/refresh/` | ≤ 3000 ms | ≤ 6 |
| 并发：8 线程 × 20 请求 = 160 次（4 个报表接口混合） | 0 个错误，P95 ≤ 1000 ms | — |

延迟统计：每接口 5 次预热 + 20 次采样，取 P95；若首次预热超过 2× 预算则快速判负。SQL 计数使用 `connection.execute_wrapper` 独立统计，不依赖 Django DEBUG 日志。

### EXPLAIN 索引使用要求

对 4 个报表接口（`orders-summary`、`top-customers`、`margin-by-category`、`monthly-export`）在默认参数下实际执行的每条读 SQL 运行 `EXPLAIN (FORMAT JSON)`，要求：

- 4 张核心事实表 `ledger_order`、`ledger_orderitem`、`ledger_payment`、`ledger_refund` 均不得出现 `Seq Scan`；
- 小维表 `ledger_customer`、`ledger_product`、`ledger_category` 允许 `Seq Scan`；
- `orders` 列表的全表 `COUNT(*)` 与刷新接口不纳入 EXPLAIN 门禁，仅受延迟/SQL 预算约束。

### 建议排查方向（不限于此）

- 报表聚合下推到数据库（ORM `annotate`/`Subquery`、原生 SQL 或物化视图均可）；
- 为订单表及子表添加真正被查询计划使用的复合/覆盖索引，并提交 Django migration；
- 订单列表消除序列化 N+1（`select_related` / `prefetch_related`），消除全量数据 Python 侧切片；
- 刷新接口改为集合式 SQL（如 `INSERT ... SELECT ... ON CONFLICT DO UPDATE`）或等价的物化视图重建；
- 任何能在预算内通过 verifier 的正确实现都被接受（参考 `reference/` 与 `alternative/` 两种完全不同的实现）。

## 交付要求

1. 修改后的可运行 Django 工作区（保留 `manage.py`、`ledger/`、迁移、测试）。
2. 新的迁移文件（如添加索引或物化视图），确保在空库上 `migrate` 成功。
3. 在 `README` 或交付说明中写明优化思路、验证命令与真实输出/证据；不得只写“预期输出”。
4. 不得把 API 密钥、密码或无关私有信息写入代码与文档。

## 自测命令

```bash
# 1) 功能测试（14 条）
cd initial && DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/order_recon pytest -q

# 2) 独立 verifier（会新建并删除隔离验证库）
python verifier/run_verifier.py --solution-dir <你的工作区> \
  --database-admin-url postgresql://postgres:postgres@127.0.0.1:5432/postgres \
  --output-json verifier/evidence/verify_result.json

# 3) 基准（可选）
python tools/bench.py --project-dir <你的工作区> \
  --database-url postgresql://postgres:postgres@127.0.0.1:5432/order_recon \
  --output verifier/evidence/bench_result.json
```

verifier 的 49 项检查由 12 组 goldens、7 组校验回归、健康/表结构/响应头/金额格式/订单筛选、刷新契约与幂等、5 项新鲜度检查、4 项 EXPLAIN、4×2 报表性能与 SQL 预算、深分页性能与 SQL、刷新性能与 SQL、并发检查组成；全部通过才退出码 0。