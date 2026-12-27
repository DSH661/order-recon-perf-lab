# 第三方依赖与许可证（THIRD-PARTY）

本任务包不内嵌以下项目源码；运行或测试时由 `requirements.txt` / `requirements-native.txt` 安装。版本为本次验证环境实测版本。

| 组件 | 版本 | 许可证 | 用途 | 来源 |
| --- | --- | --- | --- | --- |
| Django | 5.2.20 | BSD-3-Clause | Web 框架、ORM、迁移、测试客户端 | https://www.djangoproject.com/ |
| djangorestframework | 3.16.1 | BSD-3-Clause | REST API 视图、序列化与校验 | https://www.django-rest-framework.org/ |
| psycopg[binary] | 3.2.13 | LGPL-3.0-only | PostgreSQL 驱动（含二进制 wheel） | https://www.psycopg.org/psycopg3/ |
| pytest | 8.4.2 | MIT | 功能测试运行器 | https://pytest.org/ |
| pytest-django | 4.14.0 | BSD-3-Clause | pytest 的 Django 集成 | https://pytest-django.readthedocs.io/ |
| waitress | 3.0.2 | ZPL-2.1 | 可复现 HTTP 基准的 WSGI 服务器 | https://docs.pylonsproject.org/projects/waitress/ |
| pgserver（仅原生脚本） | 0.1.4 | Apache-2.0 | 在无 Docker/系统 PostgreSQL 的机器上提供本地 PostgreSQL 16 | https://github.com/orm011/pgserver |
| PostgreSQL（随 pgserver wheel 分发） | 16.2 | PostgreSQL License | 数据库服务端 | https://www.postgresql.org/about/licence/ |

传递依赖（未直接声明版本，由 pip 解析）：`asgiref`（BSD-3-Clause）、`sqlparse`（BSD-3-Clause）、`tzdata`（Apache-2.0）、`psycopg-binary`（LGPL-3.0-only）、`pytest` 相关 `iniconfig` / `pluggy` / `packaging`（MIT/BSD）、`pgserver` 相关 `psutil`（BSD-3-Clause）、`fasteners`（Apache-2.0）、`platformdirs`（MIT）、`colorama`（BSD-3-Clause）。

使用方式：上述依赖仅作为库被调用，未修改其源码，未重新分发其源代码；如将本包用于商业分发，请保留各依赖自身的许可证与版权声明。