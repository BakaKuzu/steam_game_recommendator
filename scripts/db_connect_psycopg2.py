#!/usr/bin/env python3
"""Connect to Postgres using psycopg2 and run sanity checks.

This uses the exact pattern you provided but adds a few conveniences:
- reads `DATABASE_URL` or `CONNECTION_STRING` from environment/.env
- strips surrounding quotes if present
- ensures `sslmode=require` is present for Supabase
- prints helpful error messages on failure

Usage:
  pip install psycopg2-binary python-dotenv
  python scripts/db_connect_psycopg2.py
"""
from __future__ import annotations

import os
import sys
import urllib.parse

from dotenv import load_dotenv

load_dotenv()

try:
    import psycopg2
    from psycopg2 import sql
except Exception:
    print("Install psycopg2-binary first: pip install psycopg2-binary")
    raise


def _strip_quotes(s: str) -> str:
    if not s:
        return s
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        return s[1:-1]
    return s


def ensure_sslmode(url: str) -> str:
    # Safely ensure sslmode=require is present without heavy parsing
    if 'sslmode=' in url:
        return url
    if '?' in url:
        return url + '&sslmode=require'
    return url + '?sslmode=require'


def main() -> None:
    db_url = os.getenv('DATABASE_URL') or os.getenv('CONNECTION_STRING') or os.getenv('CONN_STR')
    if not db_url:
        print('No DATABASE_URL or CONNECTION_STRING found in environment or .env')
        sys.exit(1)

    db_url = _strip_quotes(db_url)
    db_url = ensure_sslmode(db_url)

    print('Connecting using:', db_url.replace(os.environ.get('PGPASSWORD', ''), '****'))

    try:
        conn = psycopg2.connect(db_url)
    except Exception as e:
        print('Connection failed:', e)
        print('\nCommon fixes:')
        print('- Ensure the password in the URL is correct (replace [YOUR-PASSWORD])')
        print('- Ensure your network allows outbound TCP to port 5432')
        print('- If your machine cannot use IPv6, resolve an IPv4 and set hostaddr in the URL')
        sys.exit(1)

    with conn:
        with conn.cursor() as cur:
            print('\n1) Public tables:')
            cur.execute("select table_name from information_schema.tables where table_schema='public' order by table_name;")
            tables = cur.fetchall()
            if not tables:
                print('  (no public tables)')
            else:
                for t in tables:
                    print('  -', t[0])

            print('\n2) pgvector extension:')
            cur.execute("select extname, extversion from pg_extension where extname='vector';")
            vec = cur.fetchone()
            if vec:
                print('  installed:', vec[0], vec[1])
            else:
                print('  vector extension not installed')

            print('\n3) public.games columns:')
            cur.execute("select column_name, data_type, udt_name from information_schema.columns where table_schema='public' and table_name='games' order by ordinal_position;")
            cols = cur.fetchall()
            if not cols:
                print('  table `public.games` not found')
            else:
                for c in cols:
                    print(f"  - {c[0]}: {c[1]} ({c[2]})")

            print('\n4) games row count:')
            try:
                cur.execute('select count(*) from public.games;')
                cnt = cur.fetchone()[0]
                print('  rows:', cnt)
            except Exception as e:
                print('  could not count rows:', e)

    conn.close()


if __name__ == '__main__':
    main()
