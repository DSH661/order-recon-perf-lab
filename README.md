# Order Recon Performance Lab

一个可独立运行、可复现判分的 **Django 5.2 + DRF + psycopg 3 + PostgreSQL 16** 性能优化任务包：在固定的订单对账数据集（5 万订单 / 15 万订单行 / 6 万支付 / 1.2 万退款 / 8 千客户）上，优化 4 个报表接口、深分页订单列表与客户终身价值刷新接口，同时保持 JSON 契约逐字段一致。

## 包内容

| 路径 | 说明 |
| --- | --- |
| `initial/` | 初始工作区：功能完整（14 条 pytest 通过），但存在 5 类性能问题 |
| `reference/` | 参考解：ORM `annotate`/`Subquery` + 复合/覆盖索引 + 预取 + 集合式 upsert |
| `alternative/` | 第二正确实现：原始 SQL + 物化视图（`mv_order_facts` / `mv_order_category_facts`） |
| `verifier/` | 独立 verifier：固定 goldens、功能/契约/新鲜度/性能/SQL/EXPLAIN/并发检查、区分性矩阵 |
| `variants/lazy_*` | 6 个偷懒或规避测试变体，用于证明 verifier 有区分度 |
| `docs/` | 基线数据、复现步骤、验收标准逐条映射 |
| `tools/` | 基准测试、goldens 采集、包静态自检、manifest 生成 |
| `scripts/` | Docker 之外的 Windows/Linux 原生 PostgreSQL 启动与验证脚本 |
| `TASK.md` | 可交给解题者的任务说明书 |
| `rubric.json` | 评分 rubric |
| `SOURCES.md` / `THIRD-PARTY.md` / `UNIQUENESS.md` | 来源、第三方依赖与原创性声明 |
| `MANIFEST.sha256` | 全部交付文件的 SHA-256 清单 |

## 快速开始

### 方式 A：Docker Compose（推荐；需 Docker + Compose v2）

```bash
docker compose up -d --build
curl -s "http://127.0.0.1:8000/api/health/"
curl -s "http://127.0.0.1:8000/api/reports/orders-summary/?date_from=2026-01-01&date_to=2026-03-31"
```

`app` 容器默认启动 `initial/` 工作区：`migrate` → `seed_data --seed 20260317` → Waitress（8 线程，8000 端口）。如需在容器内运行 verifier：

```bash
docker compose run --rm app python verifier/run_verifier.py \
  --solution-dir reference \
  --database-admin-url postgresql://postgres:postgres@db:5432/postgres \
  --output-json verifier/evidence/verify_reference_docker.json
```

> 说明：本包作者的本机没有 Docker，因此 `Dockerfile` / `docker-compose.yml` 未在本机实际 `docker compose up` 过；本机实测使用下面的方式 B（原生 PostgreSQL 16.2）。

### 方式 B：原生 PostgreSQL 16（Windows 已实测；Linux/macOS 脚本同构）

Windows PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_native.ps1
powershell -ExecutionPolicy Bypass -File scripts\run_verifier.ps1 -SolutionDir reference
```

Linux / macOS：

```bash
bash scripts/setup_native.sh
bash scripts/run_verifier.sh reference
```

原生方式用 `pgserver==0.1.4`（内置 PostgreSQL 16）在 `.native/pgdata` 启动本地实例，把 DSN 写入 `.native/database_url.txt`，自动创建 `order_recon` 库后执行迁移与固定种子导入。该 wheel 只提供 CPython 3.9–3.12 构建，脚本会自动寻找 Python 3.12（也可用 `-Python <path>` 手动指定）；若到 pypi.org 下载慢，可加 `-PgserverIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple`（默认仍为官方 PyPI）。`scripts/setup_native.ps1` 与 `scripts/run_verifier.ps1` 已在本机 3.12.10 环境端到端实跑。Windows 上若 `pgserver` 缺少 `timezone` 目录，`scripts/native_pg.py` 会从 Git for Windows 的 `mingw64/share/zoneinfo` 自动补齐（否则 Django 的 `SET TIME ZONE 'UTC'` 会报错）。

## 独立验证结果（本机实测）

环境：Windows 11（10.0.26100）、Python 3.12.10、Django 5.2.20、DRF 3.16.1、psycopg 3.2.13、PostgreSQL 16.2（pgserver 自带 MinGW x86_64 构建）、waitress 3.0.2。

完整区分性矩阵（`verifier/check_discrimination.py`）结果见 `verifier/evidence/discrimination_report.json`：

| 对象 | 期望 | 实测 | 通过/失败/跳过 | 失败原因（关键检查 ID） |
| --- | --- | --- | --- | --- |
| `reference` | 通过 | **PASS** | 49 / 0 / 0 | — |
| `alternative` | 通过 | **PASS** | 49 / 0 / 0 | — |
| `initial` | 失败 | **FAIL** | 25 / 23 / 1 | 性能、SQL 预算、EXPLAIN、刷新超时、新鲜度前置失败 |
| `variants/lazy_ignore_refunds` | 失败 | **FAIL** | 38 / 11 / 0 | summary/top/monthly goldens 与新鲜度失败 |
| `variants/lazy_missing_indexes` | 失败 | **FAIL** | 45 / 4 / 0 | 4 个报表接口 EXPLAIN 均出现核心事实表 Seq Scan |
| `variants/lazy_orders_n_plus_one` | 失败 | **FAIL** | 47 / 2 / 0 | 深分页 `page=200&page_size=100` 延迟与 SQL 预算失败 |
| `variants/lazy_slow_refresh` | 失败 | **FAIL** | 40 / 9 / 0 | 刷新硬超时 5s、刷新契约/幂等/性能/SQL 失败 |
| `variants/lazy_wrong_margin` | 失败 | **FAIL** | 47 / 2 / 0 | 2 个 margin goldens 失败 |
| `variants/lazy_stale_cache` | 失败 | **FAIL** | 41 / 8 / 0 | 4 个报表新鲜度检查失败（并因 0 SQL 触发 EXPLAIN 失败） |

每个对象的完整证据（逐检查项、原始耗时、SQL 计数、EXPLAIN 计划摘要、环境、迁移/种子日志）位于：

- `verifier/evidence/verify_reference.json`
- `verifier/evidence/verify_alternative.json`
- `verifier/evidence/verify_initial.json`
- `verifier/evidence/verify_lazy_*.json`
- `verifier/evidence/discrimination_report.json`
- `verifier/evidence/logs/*.log`（真实命令原始输出）

## 基准结果（5 次预热 + 20 次采样的中位数 / P95，in-process WSGI）

| 接口 | 初始工作区 | 参考解 | 第二正确实现 | 验收阈值 | SQL 预算 |
| --- | --- | --- | --- | --- | --- |
| `orders-summary` | 5949.80 / 6155.71 ms，12,331 SQL | 21.01 / 23.01 ms，3 SQL | 4.26 / 4.69 ms，3 SQL | P95 ≤ 500 ms | ≤ 6 |
| `top-customers` | 5976.10 / 6065.33 ms，12,331 SQL | 37.93 / 42.20 ms，1 SQL | 27.30 / 30.40 ms，1 SQL | P95 ≤ 600 ms | ≤ 4 |
| `margin-by-category` | 3098.39 / 3170.63 ms，6,168 SQL | 49.33 / 71.65 ms，3 SQL | 4.29 / 5.20 ms，2 SQL | P95 ≤ 600 ms | ≤ 6 |
| `monthly-export` | 2167.16 / 2169.10 ms，4,277 SQL | 7.46 / 8.16 ms，1 SQL | 1.35 / 1.86 ms，1 SQL | P95 ≤ 300 ms | ≤ 4 |
| `orders` 深分页（第 200 页，100 条） | 483.72 / 492.96 ms，1,002 SQL | 43.37 / 99.27 ms，5 SQL | 67.01 / 120.73 ms，5 SQL | P95 ≤ 350 ms | ≤ 8 |
| `POST /api/reports/refresh/` | 34,827.65 ms，74,002 SQL | 88.62 ms（中位），2 SQL | 1021.86 ms（中位），4 SQL | ≤ 3000 ms | ≤ 6 |
| 并发（8 线程 × 20 请求 = 160） | 未执行（已由性能检查判定失败） | 160/160，P95 355.94 ms | 160/160，P95 111.47 ms | 0 错误，P95 ≤ 1000 ms | — |

数据来自 `verifier/evidence/bench_initial.json`、`bench_reference.json`、`bench_alternative.json` 与 `baseline_initial_refresh.json`。原始命令与结果见 `docs/baseline.md` 和 `docs/repro.md`。

## 本地判分边界（务必阅读）

1. **EXPLAIN 检查范围**：只检查 4 个报表接口（`orders-summary`、`top-customers`、`margin-by-category`、`monthly-export`），只禁止 4 张核心事实表（`ledger_order`、`ledger_orderitem`、`ledger_payment`、`ledger_refund`）出现 `Seq Scan`。小维表（`ledger_customer`、`ledger_product`、`ledger_category`）允许 `Seq Scan`；`orders` 列表的全表 `COUNT(*)` 与刷新接口不做 EXPLAIN 门禁，只做延迟与 SQL 预算门禁。这是为了避免把「小表全扫」或「无条件精确 COUNT」误判成缺陷，同时仍能抓出缺失索引（见 `lazy_missing_indexes`）。
2. **性能门禁是墙钟时间**：依赖机器负载，阈值相对参考解/第二实现留有约 2.8× 及以上余量（深分页/并发达 2.8×–3.5×，其余 6×–20×）；本机实测数据如上。验证在隔离的新建数据库中执行，不依赖已有库状态。
3. **刷新硬超时**：刷新接口在独立子进程中运行，硬上限 5 秒；防止逐行写入实现拖垮验证。参考解 88 ms，第二实现约 1.0 s，初始实现约 34.8 s（被中止）。
4. **新鲜度检查**：向测试库插入 1 个订单/订单行/支付/退款（日期 2026-02-15），调用 `POST /api/reports/refresh/` 后重查 4 个报表接口，要求增量精确匹配；随后清理并再次刷新。用于拒绝跨请求响应缓存与过期物化视图。
5. **固定种子**：`seed=20260317`，使用 `COPY` 导入并在导入后执行 `VACUUM (ANALYZE)`；验证库为每次 run 新建的临时库，结束后自动删除。
6. **Docker 未在本机实跑**：见上文说明；Docker 路径提供了完整的 `Dockerfile`、`docker-compose.yml` 与健康检查，但本机交付证据全部来自原生 PostgreSQL 16.2。

## 许可

本任务包原创代码与文档采用 MIT License，见 `LICENSE`。第三方依赖及其许可证见 `THIRD-PARTY.md`；参考来源见 `SOURCES.md`。