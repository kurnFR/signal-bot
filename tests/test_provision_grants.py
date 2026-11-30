"""Guard against drift between CI MariaDB grants and db.migrate schema."""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import textwrap
import unittest
import uuid
from pathlib import Path
from typing import Iterable, Sequence

from db.migrate import MIGRATIONS, split_statements

ROOT = Path(__file__).resolve().parents[1]
ACTION_YML_PATH = ROOT / ".github" / "actions" / "provision-mariadb" / "action.yml"
DB_DIR = ROOT / "db"

_HEREDOC_RE = re.compile(r"<<['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?\s*\n(.*?)\n\s*\1(?:\n|$)", re.DOTALL)
_SQL_GRANT_RE = re.compile(r"\bON\s+`?signal_bot_test`?\.`?([A-Za-z_][A-Za-z0-9_]*)`?", re.IGNORECASE)
_CREATE_TABLE_RE = re.compile(
    r"^\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:`?[A-Za-z_][A-Za-z0-9_]*`?\.)?`?([A-Za-z_][A-Za-z0-9_]*)`?",
    re.IGNORECASE,
)
_DROP_TABLE_RE = re.compile(
    r"^\s*DROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_RENAME_TABLE_RE = re.compile(
    r"^\s*RENAME\s+TABLE\s+(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def _strip_ident(token: str) -> str:
    cleaned = token.strip().strip("`")
    if "." in cleaned:
        cleaned = cleaned.split(".")[-1].strip("`")
    return cleaned


def _extract_tables_from_python_script(script: str) -> list[str]:
    tree = ast.parse(textwrap.dedent(script))
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.For):
            continue
        loop_src = ast.get_source_segment(textwrap.dedent(script), node) or ""
        if "GRANT" not in loop_src.upper() or "signal_bot_test" not in loop_src:
            continue
        if isinstance(node.iter, (ast.Tuple, ast.List)):
            for elt in node.iter.elts:
                if (
                    isinstance(elt, (ast.Tuple, ast.List))
                    and elt.elts
                    and isinstance(elt.elts[0], ast.Constant)
                    and isinstance(elt.elts[0].value, str)
                ):
                    found.append(elt.elts[0].value.strip())
    return found


def parse_provision_grant_tables(action_yml_text: str) -> list[str]:
    """Parse table names granted on signal_bot_test in provision-mariadb/action.yml."""
    tables: list[str] = []

    for match in _HEREDOC_RE.finditer(action_yml_text):
        body = match.group(2)
        if "GRANT" in body.upper() and "signal_bot_test" in body:
            try:
                tables.extend(_extract_tables_from_python_script(body))
            except SyntaxError:
                pass
    for match in _SQL_GRANT_RE.finditer(action_yml_text):
        table_name = match.group(1)
        if table_name not in {"table"}:
            tables.append(table_name)

    deduped = list(dict.fromkeys(t for t in tables if t))
    if not deduped:
        raise AssertionError(
            "Failed to parse any granted table names from .github/actions/provision-mariadb/action.yml"
        )
    return deduped


def expected_tables_from_shipped_migrations() -> set[str]:
    """Compute the table set produced by a fresh python -m db.migrate run from SQL DDL."""
    tables: set[str] = {"schema_migrations"}
    for migration in MIGRATIONS:
        if migration.upgrade_only:
            continue
        sql = (DB_DIR / migration.filename).read_text(encoding="utf-8")
        for stmt in split_statements(sql):
            if re.match(r"^\s*CREATE\s+TEMPORARY\s+TABLE\b", stmt, re.IGNORECASE):
                continue
            m_create = _CREATE_TABLE_RE.match(stmt)
            if m_create:
                tables.add(_strip_ident(m_create.group(1)).lower())
                continue
            m_rename = _RENAME_TABLE_RE.match(stmt)
            if m_rename:
                for pair in m_rename.group(1).split(","):
                    parts = re.split(r"\s+TO\s+", pair, flags=re.IGNORECASE)
                    if len(parts) == 2:
                        tables.discard(_strip_ident(parts[0]).lower())
                        tables.add(_strip_ident(parts[1]).lower())
                continue
            m_drop = _DROP_TABLE_RE.match(stmt)
            if m_drop:
                for item in m_drop.group(1).split(","):
                    tables.discard(_strip_ident(item).lower())
    return tables


def assert_grant_tables_exist(granted_tables: Sequence[str], existing_tables: Iterable[str]) -> None:
    """Assert every table granted in action.yml exists in existing_tables."""
    existing_lower = {name.lower() for name in existing_tables}
    missing = [table for table in granted_tables if table.lower() not in existing_lower]
    if missing:
        raise AssertionError(
            "Table(s) granted in .github/actions/provision-mariadb/action.yml "
            f"do not exist after python -m db.migrate: {', '.join(missing)}"
        )


class TestProvisionGrantSchemaParity(unittest.TestCase):
    def test_parses_nonempty_grant_list_from_action_yml(self):
        tables = parse_provision_grant_tables(ACTION_YML_PATH.read_text(encoding="utf-8"))
        self.assertTrue(tables)
        self.assertIn("ohlcv", tables)

    def test_action_yml_grants_match_shipped_migration_ddl(self):
        granted = parse_provision_grant_tables(ACTION_YML_PATH.read_text(encoding="utf-8"))
        schema_tables = expected_tables_from_shipped_migrations()
        assert_grant_tables_exist(granted, schema_tables)

    def test_pre_828_action_yml_fails_naming_missing_rdt_tables(self):
        stale_action_yml = """
runs:
  using: composite
  steps:
    - name: Seed isolated test admin identity
      shell: bash
      run: |
        python - <<'PY'
        for table, privileges in (("ohlcv", "SELECT, INSERT, UPDATE, DELETE"),
                                  ("rdt_telegram_outbox", "SELECT, INSERT, UPDATE, DELETE"),
                                  ("rdt_trades", "SELECT, INSERT, UPDATE, DELETE"),
                                  ("rdt_strategy_lifecycle", "SELECT, INSERT, UPDATE, DELETE"),
                                  ("rdt_strategy_stats", "SELECT, INSERT, UPDATE, DELETE")):
            cur.execute(f"GRANT {privileges} ON signal_bot_test.{table} TO {account}")
        PY
"""
        granted = parse_provision_grant_tables(stale_action_yml)
        schema_tables = expected_tables_from_shipped_migrations()
        with self.assertRaises(AssertionError) as ctx:
            assert_grant_tables_exist(granted, schema_tables)
        message = str(ctx.exception)
        for dropped in ("rdt_telegram_outbox", "rdt_trades", "rdt_strategy_lifecycle", "rdt_strategy_stats"):
            self.assertIn(dropped, message)


@unittest.skipUnless(os.getenv("WALLET_TRACKER_MARIADB_TESTS") == "1", "opt-in MariaDB integration test")
class TestProvisionGrantMariaDBParity(unittest.TestCase):
    def test_provision_grant_tables_exist_after_python_m_db_migrate(self):
        import mysql.connector
        from config import MYSQL_CONFIG

        cfg = dict(MYSQL_CONFIG)
        db_name = f"sb_grants_it_{uuid.uuid4().hex[:12]}"
        admin = mysql.connector.connect(**{k: v for k, v in cfg.items() if k != "database"})
        cur = admin.cursor()
        created = False
        try:
            cur.execute(f"CREATE DATABASE {db_name}")
            created = True
            admin.commit()

            env = dict(os.environ)
            env["MYSQL_DATABASE"] = db_name
            env["PYTHONPATH"] = str(ROOT)
            subprocess.run(
                [sys.executable, "-m", "db.migrate"],
                cwd=str(ROOT),
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )

            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                (db_name,),
            )
            existing_tables = {row[0] for row in cur.fetchall()}
            granted = parse_provision_grant_tables(ACTION_YML_PATH.read_text(encoding="utf-8"))
            assert_grant_tables_exist(granted, existing_tables)
        finally:
            if created:
                cur.execute(f"DROP DATABASE IF EXISTS {db_name}")
                admin.commit()
            cur.close()
            admin.close()


if __name__ == "__main__":
    unittest.main()
