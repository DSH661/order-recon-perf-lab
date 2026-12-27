# verifier 说明

## 文件

| 文件 | 作用 |
| --- | --- |
| `run_verifier.py` | 编排器：建隔离库 → 迁移 → 固定种子 → 子进程探针 → 合并报告 → 删库 |
| `probe_checks.py` | 在候选 Django 项目内执行 49 项检查（goldens/契约/校验/刷新/新鲜度/性能/SQL/EXPLAIN/并发） |
| `query_probe.py` | `execute_wrapper` SQL 计数 + `EXPLAIN (FORMAT JSON)` 事实表 Seq Scan 检测 |
| `refresh_call.py` | 在独立子进程中调用刷新接口，配合硬超时（默认 5 秒） |
| `check_discrimination.py` | 对 reference / alternative / initial / 6 个 lazy 变体跑完整矩阵并断言预期 |
| `goldens/goldens.json` | 12 组规范化响应及 SHA-256（由初始工作区 + seed=20260317 采集） |

## 49 项检查分布

| 类别 | 数量 | 说明 |
| --- | ---: | --- |
| `functional.golden` | 12 | 规范化 JSON 逐字节 SHA-256 |
| `environment` | 1 | 固定数据集行数形状 |
| `functional.contract` | 7 | 健康、响应头、金额格式、订单 status 筛选、刷新契约、刷新幂等、性能阶段响应头 |
| `functional.validation` | 7 | 日期/limit/page/status/月份边界与 404 |
| `functional.freshness` | 5 | 插入新订单后 4 个报表增量 + 清理 |
| `performance.explain` | 4 | 4 个报表接口：4 张事实表无 Seq Scan |
| `performance.latency` | 6 | 4 报表 + 深分页 + 刷新 |
| `performance.sql_budget` | 6 | 4 报表 + 深分页 + 刷新 |
| `performance.concurrency` | 1 | 8 线程 × 20 请求，0 错误，P95 ≤ 1000 ms |

## 阈值

- `orders-summary`: P95 ≤ 500 ms，SQL ≤ 6
- `top-customers`: P95 ≤ 600 ms，SQL ≤ 4
- `margin-by-category`: P95 ≤ 600 ms，SQL ≤ 6
- `monthly-export`: P95 ≤ 300 ms，SQL ≤ 4
- `orders?page=200&page_size=100`: P95 ≤ 350 ms，SQL ≤ 8
- `refresh`: ≤ 3000 ms，SQL ≤ 6，硬超时 5 s
- 并发：160 次全部 200，0 错误，P95 ≤ 1000 ms

## 判分边界

- EXPLAIN 仅针对 4 个报表接口的 4 张事实表 `ledger_order`、`ledger_orderitem`、`ledger_payment`、`ledger_refund`；小维表允许 Seq Scan。
- `GET /api/orders/` 的无条件 `COUNT(*)` 与刷新接口不参与 EXPLAIN 门禁。
- 并发检查仅在 4 个报表延迟检查全部通过后执行；否则记为 skipped，整体仍因其它失败项不通过。

## 运行

```bash
python verifier/run_verifier.py --solution-dir reference \
  --database-admin-url postgresql://postgres:postgres@127.0.0.1:5432/postgres \
  --output-json verifier/evidence/verify_reference.json \
  --log-dir verifier/evidence/logs

python verifier/check_discrimination.py \
  --database-admin-url postgresql://postgres:postgres@127.0.0.1:5432/postgres
```

不传 `--output-dir` 时，`check_discrimination.py` 默认把 `verify_<name>.json` 与 `discrimination_report.json` 写到 `verifier/evidence/`。