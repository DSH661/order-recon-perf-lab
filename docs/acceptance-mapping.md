# 验收标准逐条映射（Acceptance Mapping）

| # | 客户验收标准 | 对应交付物 | 对应 verifier 检查 | 实测证据 | 结论 |
| --- | --- | --- | --- | --- | --- |
| ① | 任务说明、初始 workspace、参考解、verifier 齐全 | `TASK.md`；`initial/`；`reference/`；`alternative/`；`verifier/`；`tools/`；`docs/`；`rubric.json`；`MANIFEST.sha256` | `verifier/run_verifier.py` 可独立运行；`tools/check_package.py` 检查必需文件、manifest、goldens、结构标记 | `verifier/evidence/verify_reference.json`、`verify_alternative.json`、`verify_initial.json`；`MANIFEST.sha256`；`logs/*.log` | 通过 |
| ② | 环境能独立启动并稳定复现 | `requirements.txt`；`requirements-native.txt`；`Dockerfile`；`docker-compose.yml`；`Makefile`；`scripts/setup_native.ps1`；`scripts/setup_native.sh`；`scripts/native_pg.py`；`scripts/ensure_database.py`；`scripts/run_verifier.ps1`；`tools/bench.py` | `dataset_shape`（8000/24/240/50000/150000/60000/12000）；每次验证新建临时库；`seed_summary_matches_expected` | `logs/*_migrate.log`、`logs/*_seed.log`、`logs/setup_native_console.log`、`logs/run_verifier_script_console.log`；`docs/repro.md`；`verifier/evidence/bench_*.json` 中的环境信息 | 通过（原生路径 `setup_native.ps1` + `run_verifier.ps1` 本机实测；Docker 路径静态提供，本机无 Docker 未实跑，见边界） |
| ③ | verifier 独立设计复核，覆盖功能、回归、正确性，适用时含性能 | `verifier/probe_checks.py`、`query_probe.py`、`refresh_call.py`、`run_verifier.py`、`goldens/goldens.json` | 49 项：12 goldens（逐字节 SHA-256）+ 7 校验回归 + 7 契约/刷新/响应头/金额格式 + 5 新鲜度 + 4 EXPLAIN + 6 延迟 + 6 SQL 预算 + 1 并发 + 1 数据集形状 | `verify_reference.json`（49/49）、`verify_alternative.json`（49/49）、`verify_initial.json`（25 通过/23 失败/1 跳过） | 通过 |
| ④ | 不完整实现与规避测试不通过，不同正确实现均通过 | 两个正确实现：`reference/`（ORM + 复合/覆盖索引）、`alternative/`（原生 SQL + 物化视图）；6 个偷懒变体：`variants/lazy_*`；`verifier/check_discrimination.py` | 12 组 goldens、7 项校验、刷新契约/幂等、5 项新鲜度、4 项 EXPLAIN、6 项延迟、6 项 SQL 预算、1 项并发 | `verifier/evidence/discrimination_report.json`：`all_expectations_met=true`；reference/alternative 全过；initial 与 6 变体全按预期失败 | 通过 |
| ⑤ | 附来源与授权说明 | `LICENSE`（MIT）、`SOURCES.md`、`THIRD-PARTY.md`、`UNIQUENESS.md` | `tools/check_package.py` 静态扫描（必需文件、`cph_*` 密钥模式、私钥、`.env`/缓存文件、manifest 哈希） | `SOURCES.md`、`THIRD-PARTY.md`、`UNIQUENESS.md`、`LICENSE`；`tools/check_package.py` 输出 | 通过 |

## 判分口径与本地边界（逐条核对）

1. **功能正确性（goldens）**：12 组请求由初始工作区在固定种子库上采集，规范化 JSON（`sort_keys=True, separators=(",", ":"), ensure_ascii=False`）的 SHA-256 必须逐字节一致；参考解与第二正确实现均全部通过，`lazy_ignore_refunds`、`lazy_wrong_margin` 等被拒绝。
2. **回归与契约**：健康检查、校验错误 400/404、订单列表 status 过滤、金额两位小数格式、`X-DB-Query-Count` 与实际 `execute_wrapper` 计数一致、刷新返回与幂等；任何优化破坏契约都会失败。
3. **新鲜度**：插入新客户/订单/订单行/支付/退款（`created_at=2026-02-15T12:00:00+00:00`）后调用刷新，要求 summary/top/margin/monthly 的增量与预期完全一致；随后清理并再次刷新。`lazy_stale_cache` 在此失败。
4. **性能**：5 次预热 + 20 次采样，取 P95；阈值见 `rubric.json` 与 `README.md`。若首次预热超过 2× 阈值则提前判负；刷新接口在子进程中硬超时 5 秒。`initial`、`lazy_orders_n_plus_one`、`lazy_slow_refresh` 等被拒绝。
5. **SQL 数量**：使用 `connection.execute_wrapper` 独立统计每次请求执行的 SQL 语句数（参考解 3/1/3/1/5/2；第二实现 3/1/2/1/5/4）。
6. **EXPLAIN 边界（明确不判负的情形）**：
   - 仅 4 个报表接口（`orders-summary`、`top-customers`、`margin-by-category`、`monthly-export`）在默认参数下实际执行的 SQL 做 `EXPLAIN (FORMAT JSON)`；
   - 仅禁止 4 张核心事实表 `ledger_order`、`ledger_orderitem`、`ledger_payment`、`ledger_refund` 出现 `Seq Scan`；
   - 小维表 `ledger_customer`（8,000 行）、`ledger_product`（240 行）、`ledger_category`（24 行）允许 `Seq Scan`；
   - `GET /api/orders/` 的全表 `COUNT(*)` 与 `POST /api/reports/refresh/` 不做 EXPLAIN 门禁，仅受延迟/SQL 预算约束；
   - 物化视图方案（`alternative`）不访问基础事实表，因此天然通过该门禁；缺索引方案（`lazy_missing_indexes`）在 4 个报表接口全部被此门禁拒绝。
7. **并发**：仅当 4 个报表延迟检查全部通过时才执行 8 线程 × 20 请求（160 次）；初始工作区因前置性能失败将并发项标记为 skipped，但整体仍因 23 项失败而不通过。
8. **环境边界**：本机没有 Docker，`Dockerfile`/`docker-compose.yml` 未在当前机器实际 `docker compose up`；本机实测证据来自 Windows 11 + Python 3.12.10 + PostgreSQL 16.2（pgserver 0.1.4）原生路径，其中 `scripts/setup_native.ps1` 已端到端跑通（自动寻找 Python 3.12、创建 `order_recon` 库、迁移、固定种子），`scripts/run_verifier.ps1 -SolutionDir reference` 已实跑并输出 49/49；原始日志见 `verifier/evidence/logs/setup_native_console.log`、`run_verifier_script_console.log` 与 `logs/*_migrate.log` / `*_seed.log`。建议买家在 Docker 环境按 `docs/repro.md` 的容器命令复核一次。