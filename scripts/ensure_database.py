#!/usr/bin/env python3
"""Create the application database on a fresh local PostgreSQL server if missing."""
from __future__ import annotations

import argparse
import sys

import psycopg
from psycopg import sql


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin-url", required=True, help="DSN of a maintenance database such as /postgres")
    parser.add_argument("--name", default="order_recon")
    args = parser.parse_args()

    with psycopg.connect(args.admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (args.name,))
            if cur.fetchone():
                print(f"database {args.name} already exists")
                return 0
            cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(args.name)))
            print(f"created database {args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())