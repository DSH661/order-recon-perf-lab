# 来源与授权说明（SOURCES）

## 1. 数据集来源

- 全部数据由 `initial/ledger/management/commands/seed_data.py` 使用 Python 标准库 `random.Random(20260317)` 确定性合成生成，不包含任何真实客户、订单、支付、退款或个人信息。
- 生成规模固定为：24 个类目、240 个商品、8,000 个客户、50,000 个订单、150,000 条订单行、60,000 条支付、12,000 条退款。
- 数据通过 PostgreSQL `COPY` 导入，并在导入后执行 `VACUUM (ANALYZE)`；在干净数据库上重复执行得到完全相同的数据分布与 12 组 goldens。
- 无外部数据集、无抓取数据、无购买数据、无第三方数据授权依赖。

## 2. 代码来源与原创性

- `initial/`、`reference/`、`alternative/`、`verifier/`、`variants/`、`tools/`、`scripts/` 与文档均为本任务包专门编写，作者拥有完整版权，按根目录 `LICENSE` 的 MIT License 授权。
- 未复制任何第三方项目的源代码文件；参考实现仅使用公开框架 API（Django ORM、Django migrations、Django REST Framework、psycopg 3、PostgreSQL SQL）。
- 参考解与第二正确实现是两种独立设计：
  - `reference/`：Django ORM `Subquery`/`annotate` 聚合 + 复合/覆盖索引 + `select_related`/`Prefetch` + 单条 `INSERT ... ON CONFLICT DO UPDATE`；
  - `alternative/`：PostgreSQL 物化视图 `mv_order_facts` / `mv_order_category_facts` + 原生 SQL 查询 + 刷新时 `REFRESH MATERIALIZED VIEW`。

## 3. 技术参考（仅文档与公开规范）

- Django 5.2 Documentation — QuerySet API, Aggregation, `Subquery`, `Index(include=...)`, `Prefetch`: https://docs.djangoproject.com/en/5.2/
- Django REST Framework 3.16 Documentation: https://www.django-rest-framework.org/
- psycopg 3 Documentation: https://www.psycopg.org/psycopg3/docs/
- PostgreSQL 16 Documentation — Indexes, `EXPLAIN`, Materialized Views, `VACUUM`, `COPY`: https://www.postgresql.org/docs/16/
- pgserver（本地内嵌 PostgreSQL 16 的 Python 包）: https://github.com/orm011/pgserver

## 4. 授权声明

- 本任务包全部原创内容采用 MIT License（见 `LICENSE`）。
- 运行时依赖不被内嵌到本包源码中，仅通过 `requirements.txt` / `requirements-native.txt` 声明版本；其许可证见 `THIRD-PARTY.md`。
- 交付包不包含任何 API 密钥、账号凭据、私有环境变量或平台内部信息。