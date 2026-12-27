# 复现步骤与原始命令记录

## 1. 环境准备

### 1.1 Docker Compose 路径

```bash
docker compose up -d --build
docker compose ps
curl -s http://127.0.0.1:8000/api/health/
# 期望：{"status":"ok","service":"order-recon-reports","schema_version":"1.0"}
```

`app` 启动时会自动执行：`python initial/manage.py migrate --noinput` → `python initial/manage.py seed_data --seed 20260317` → `python initial/manage.py serve_bench --host 0.0.0.0 --port 8000 --threads 8`。

在容器内运行独立 verifier：

```bash
docker compose run --rm app python verifier/run_verifier.py \
  --solution-dir reference \
  --database-admin-url postgresql://postgres:postgres@db:5432/postgres \
  --output-json verifier/evidence/verify_reference_docker.json
```

> 作者本机没有 Docker，本路径未在当前机器实际执行；已验证的是下面 1.2 的原生路径。两种路径使用完全相同的依赖版本（requirements.txt）与 PostgreSQL 16 系列。

### 1.2 原生 PostgreSQL 16 路径（本次实测）

Windows（PowerShell 7）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_native.ps1
powershell -ExecutionPolicy Bypass -File scripts\run_verifier.ps1 -SolutionDir reference
```

Linux / macOS：

```bash
bash scripts/setup_native.sh
bash scripts/run_verifier.sh reference
```

`setup_native.*` 封装了以下步骤（Windows 版要求 Python 3.12，脚本会自动寻找 `py -3.12`/`python3.12`；也可用 `-Python` 或 `PYTHON=` 指定）。`pgserver==0.1.4` 仅提供 CPython 3.9–3.12 的 wheel，Python 3.13 会因找不到 wheel 失败：

```powershell
py -3.12 -m venv .venv-native
.venv-native\Scripts\python.exe -m pip install -r requirements.txt
.venv-native\Scripts\python.exe -m pip install --extra-index-url https://pypi.org/simple pgserver==0.1.4
.venv-native\Scripts\python.exe scripts\native_pg.py --data-dir .native\pgdata --output .native\database_url.txt
$env:DATABASE_URL = "<上一步输出的 DSN 将库名改为 order_recon>"
.venv-native\Scripts\python.exe initial\manage.py migrate --noinput
.venv-native\Scripts\python.exe initial\manage.py seed_data --seed 20260317
```

本次实测使用 Windows 11 + Python 3.12.10 + Python 3.12 对应的 pgserver 0.1.4（PostgreSQL 16.2）。`scripts/setup_native.ps1` 已在本机端到端实跑（自动创建 `order_recon` 库、迁移并导入种子；本次因本机到 pypi.org 下载慢，传入 `-PgserverIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple`，脚本默认仍为官方 `https://pypi.org/simple`）；`scripts/run_verifier.ps1 -SolutionDir reference` 也已实跑并输出 49/49。原始输出见 `verifier/evidence/logs/setup_native_console.log` 与 `run_verifier_script_console.log`。`SEED_SUMMARY` 原始输出：

```text
SEED_SUMMARY={"categories": 24, "customers": 8000, "order_items": 150000, "orders": 50000, "payments": 60000, "products": 240, "refunds": 12000, "seed": 20260317}
```

在 Windows 上，pgserver 的 wheel 曾缺少 `pginstall/share/postgresql/timezone`，导致 Django 报 `invalid value for parameter "TimeZone": "UTC"`；把 Git for Windows 的 `C:\Program Files\Git\mingw64\share\zoneinfo` 复制到该目录后恢复。`scripts/native_pg.py` 已内置该自动修复步骤。

## 2. 功能测试

```powershell
$env:DATABASE_URL = (Get-Content .native\order_recon_url.txt -Raw).Trim()
.venv-native\Scripts\python.exe -m pytest initial -v
.venv-native\Scripts\python.exe -m pytest reference -v
.venv-native\Scripts\python.exe -m pytest alternative -v
```

实测：三个工作区各自 14 条测试全部通过（`14 passed`，退出码 0）；原始输出保存在 `verifier/evidence/logs/pytest_initial.log`、`pytest_reference.log`、`pytest_alternative.log`。

> 测试夹具在 pytest-django 的事务块内调用 `seed_data`；此时 `VACUUM` 被 PostgreSQL 禁止，因此 `seed_data` 在 `connection.in_atomic_block` 为真时改用 `ANALYZE`，非事务的正式导入仍执行 `VACUUM (ANALYZE)`。

## 3. 独立 verifier（单工作区）

```powershell
.venv-native\Scripts\python.exe verifier\run_verifier.py `
  --solution-dir reference `
  --database-admin-url postgresql://postgres:postgres@127.0.0.1:5432/postgres `
  --output-json verifier\evidence\verify_reference.json `
  --log-dir verifier\evidence\logs
```

说明：

- `--database-admin-url` 是 PostgreSQL 管理连接 DSN（库名一般为 `postgres` 或 `postgresql://...?...` 形式）；verifier 会创建随机名 `verify_<solution>_<8hex>` 的临时库，执行候选工作区的 `migrate` 与 `seed_data --seed 20260317`，在子进程中运行 `verifier/probe_checks.py`，最后终止连接并删除临时库。
- 不会把 DSN 写入报告；日志里的 DSN 会被替换为 `<DATABASE_URL_REDACTED>`。
- 退出码：0=全部通过，1=有失败项，2=基础设施错误（迁移/种子/探针异常）。

本次实测结果（最终运行以 `verifier/evidence/verify_*.json` 为准）：

```text
reference    VERIFIER_SUMMARY {"solution":"reference","total":49,"passed":49,"failed":0,"skipped":0,...}
alternative  VERIFIER_SUMMARY {"solution":"alternative","total":49,"passed":49,"failed":0,"skipped":0,...}
initial      VERIFIER_SUMMARY {"solution":"initial","total":49,"passed":25,"failed":23,"skipped":1,...}
```

## 4. 区分性矩阵（全部对象一次跑完）

```powershell
.venv-native\Scripts\python.exe verifier\check_discrimination.py `
  --database-admin-url postgresql://postgres:postgres@127.0.0.1:5432/postgres
```

脚本依次验证 `reference`、`alternative`、`initial`、6 个 `variants/lazy_*`，逐项核对预期失败 ID 是否真的失败，并写出：

- `verifier/evidence/verify_<name>.json`（每个对象的完整结果，默认目录即 `verifier/evidence/`）
- `verifier/evidence/discrimination_report.json`（汇总矩阵，`all_expectations_met` 应为 `true`）
- `verifier/evidence/logs/<name>_migrate.log / _seed.log / _probe.log`（原始 stdout/stderr）

## 5. 基准测试与 goldens

```powershell
# 参考解 / 第二实现基准（写入 verifier/evidence/bench_*.json）
.venv-native\Scripts\python.exe tools\bench.py --project-dir reference --database-url postgresql://postgres:@127.0.0.1:5432/order_recon_ref --label reference --output verifier\evidence\bench_reference.json
.venv-native\Scripts\python.exe tools\bench.py --project-dir alternative --database-url postgresql://postgres:@127.0.0.1:5432/order_recon_alt --label alternative --output verifier\evidence\bench_alternative.json

# 仅在初始工作区 + 固定种子库上重采 goldens
.venv-native\Scripts\python.exe tools\capture_goldens.py --project-dir initial --database-url postgresql://postgres:@127.0.0.1:5432/order_recon --out verifier\goldens\goldens.json
```

本次采集 goldens：12 组请求，初始工作区耗时约 30.7 秒；`reference/` 与 `alternative/` 对 12 组规范化 JSON 的 SHA-256 全部一致（见 `verifier/evidence/verify_*.json` 的 `golden:*` 检查）。

## 6. 交付包静态自检与 manifest

```powershell
.venv-native\Scripts\python.exe tools\make_manifest.py
.venv-native\Scripts\python.exe tools\check_package.py
```

`tools/check_package.py` 检查：必需文件齐全、manifest 哈希一致、goldens 12 条完整性、初始工作区无物化视图残留、reference/alternative 迁移存在、无 `__pycache__`/`.env`/`.db` 等垃圾文件、无 `cph_*` 或私钥模式。输出 `PACKAGE_CHECK=PASS` 才可交付。

## 7. 证据文件索引

| 文件 | 内容 |
| --- | --- |
| `verifier/evidence/verify_reference.json` | 参考解 49 项检查、逐项耗时、SQL 计数、EXPLAIN 摘要、环境 |
| `verifier/evidence/verify_alternative.json` | 第二正确实现 49 项检查 |
| `verifier/evidence/verify_initial.json` | 初始工作区失败详情（性能/SQL/EXPLAIN/刷新） |
| `verifier/evidence/verify_lazy_*.json` | 6 个偷懒变体的失败详情 |
| `verifier/evidence/discrimination_report.json` | 区分性矩阵汇总 |
| `verifier/evidence/bench_*.json` | 基准采样原始数据 |
| `verifier/evidence/baseline_initial_refresh.json` | 初始刷新接口单次耗时/SQL 实测 |
| `verifier/evidence/logs/*.log` | 每次 verifier 的 migrate/seed/probe 原始输出，以及 `pytest_*.log`、`setup_native_console.log`、`discrimination_console.log` |

## 8. 实测边界与注意事项

- **Docker 未实跑**：作者环境无 Docker/WSL/系统 PostgreSQL；Docker 配置为静态交付，建议买家在有 Docker 的 Linux 环境补跑一次 `docker compose up -d --build` 与容器内 verifier。
- **时间/性能漂移**：P95 为墙钟时间，受 CPU、磁盘、内存与并发后台负载影响；阈值相对参考解/第二实现留有约 2.8× 及以上余量（深分页/并发达 2.8×–3.5×，其余 6×–20×）。如买家机器更慢，可保持阈值不变并用 `verifier/evidence/bench_*.json` 对照。
- **EXPLAIN 门禁范围**：只针对 4 个报表接口的 4 张事实表；不检查小维表、orders 无条件 COUNT、刷新接口，详见 `README.md` 与 `docs/baseline.md` 第 4 节。
- **PostgreSQL 版本**：实测为 16.2（pgserver wheel）；Docker 使用 `postgres:16` 官方镜像（最新 16.x）。若未来 16.x 小版本改变代价模型，参考解/第二实现均以延迟与 EXPLAIN 结果为准，可在 Docker 环境复核。