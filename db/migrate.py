"""Versioned, repeatable database migrations.

Usage::

    python -m db.migrate              # apply everything pending (creates the DB if needed)
    python -m db.migrate --status     # show applied / pending / changed migrations
    python -m db.migrate --dry-run    # list what would run, change nothing

Design:

* ``schema_migrations`` records each applied version with a checksum and timestamp.
* ``000_baseline`` is ``schema.sql``. It already contains the columns added by the
  upgrade-only migrations (``upgrade_only=True``), so on a fresh install those are
  recorded as *baseline-covered* instead of being run.
* Everything is safe to re-run: a statement that fails only because the change is
  already present (duplicate column/key, table exists, can't drop missing key) is
  tolerated and logged. That is also how a legacy, hand-migrated database is adopted.
* Any other error stops the run and the migration is NOT recorded.
* An advisory lock prevents two processes migrating at once.

MySQL/MariaDB DDL is not transactional, so a migration that fails half-way is
re-run from the start next time; the tolerance above is what makes that safe.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
logger = logging.getLogger("db.migrate")

LOCK_NAME = "signal_bot_schema_migrations"
LOCK_TIMEOUT_SECONDS = 60

# MySQL / MariaDB error numbers meaning "this change is already in place".
TOLERATED_ERRNOS = {
    1050,  # table already exists
    1060,  # duplicate column name
    1061,  # duplicate key name
    1091,  # can't DROP; column/key doesn't exist
    1068,  # multiple primary key defined
    1826,  # duplicate foreign key constraint name
}


@dataclass(frozen=True)
class Migration:
    version: str
    filename: str
    description: str
    upgrade_only: bool = False  # already part of schema.sql for fresh installs


# Order matters. This is the order previously documented in the README.
MIGRATIONS: tuple[Migration, ...] = (
    Migration("000_baseline", "schema.sql", "Core schema (raw data, features, backtests)"),
    Migration("001_users_and_paper", "migrate_add_users_and_paper.sql", "Users and paper-trading tables"),
    Migration("002_paper_accounting", "migrate_p0_paper_accounting.sql", "Paper accounting columns"),
    Migration("003_trail_exit_reason", "migrate_add_trail_exit_reason.sql", "Trailing-stop exit reason"),
    Migration("004_nullable_mark_price", "migrate_nullable_mark_price.sql", "Nullable funding mark price"),
    Migration("005_pro_trader_and_ml", "migrate_pro_trader_and_ml.sql", "ML columns, revoked tokens, audit log"),
    Migration("006_news_events", "migrate_news_events.sql", "News AI events and signals"),
    Migration("007_news_execution", "migrate_news_execution.sql", "News AI execution columns"),
    Migration("008_smart_money", "migrate_smart_money.sql", "Smart-money screener signals"),
    Migration("009_wallet_tracking", "migrate_wallet_tracking.sql", "Wallet tracker tables"),
    Migration("010_wib_columns", "migrate_add_wib_columns.sql", "WIB generated columns", upgrade_only=True),
    Migration("010a_repair_wib_columns", "migrate_repair_wib_columns.sql", "Repair partially applied WIB generated columns", upgrade_only=True),
    Migration("011_data_segment", "migrate_add_data_segment.sql", "Backtest data_segment column", upgrade_only=True),
    Migration("012_fix_wib_timezone", "migrate_fix_wib_timezone.sql", "WIB timezone fix", upgrade_only=True),
    Migration("013_login_attempts", "migrate_login_attempts.sql", "Durable login rate limiting"),
    Migration("014_background_jobs", "migrate_background_jobs.sql", "Durable background job state"),
    Migration("015_system_flags", "migrate_system_flags.sql", "Cross-process emergency-stop flag"),
    Migration("016_paper_orders", "migrate_paper_orders.sql", "Durable paper order lifecycle ledger"),
    Migration("017_paper_order_telegram", "migrate_paper_order_telegram.sql", "Persist paper-order Telegram preference"),
    Migration("018_strategy_auto_promotion", "migrate_strategy_auto_promotion.sql", "Configurable winner promotion and paper Telegram controls"),
    Migration("019_login_attempt_state", "migrate_login_attempt_state.sql", "Track pending login reservations separately from failed attempts"),
    Migration("020_user_session_version", "migrate_user_session_version.sql", "Invalidate prior sessions after password reset and account changes"),
    Migration("021_wallet_tracker_runtime_schema", "migrate_wallet_tracker_runtime_schema.sql", "Move Wallet Tracker schema upgrades out of runtime startup"),
    Migration("022_retailbot2_runtime_schema", "migrate_retailbot2_runtime_schema.sql", "Move RetailBot2 schema upgrades out of runtime startup"),
    Migration("023_screener_runtime_schema", "migrate_screener_runtime_schema.sql", "Move Smart Money Screener schema upgrades out of runtime startup"),
    Migration("024_paper_generator_instances", "migrate_paper_generator_instances.sql", "Isolate independent ML generator paper config instances"),
    Migration("025_users_role_active_index", "migrate_users_role_active_index.sql", "Index active administrator lookups for concurrency serialization"),
    Migration("026_retailbot2_telegram_outbox", "migrate_retailbot2_telegram_outbox.sql", "Persist and retry RetailBot2 Telegram notifications"),
    Migration("027_retailbot2_outbox_claim_token", "migrate_retailbot2_outbox_claim_token.sql", "Fence stale RetailBot2 outbox workers by claim token"),
    Migration("028_retailbot2_safe_control_defaults", "migrate_retailbot2_safe_control_defaults.sql", "Ensure RetailBot2 defaults to trading disabled and transition legacy control state"),
    Migration("029_custom_exit_policy", "migrate_custom_exit_policy.sql", "Snapshot custom exit settings on paper orders and positions"),
    Migration("030_wallet_telegram_selection", "migrate_wallet_telegram_selection.sql", "Select wallets for future Telegram swap alerts"),
    Migration("031_screener_momentum", "migrate_screener_momentum.sql", "Link volume watches to closed-candle momentum confirmations"),
    Migration("032_paper_deployment_archive", "migrate_paper_deployment_archive.sql", "Preserve archived paper deployments and their history"),
    Migration("033_paper_config_strategy_params", "migrate_paper_config_strategy_params.sql", "Store validated backtest strategy parameter overrides for paper trading"),
    Migration("034_app_telegram_and_compliance", "migrate_app_telegram_and_compliance.sql", "Database-backed Telegram settings and user compliance terms"),
    Migration("035_durable_ws_tickets_and_rate_limits", "migrate_durable_ws_tickets_and_rate_limits.sql", "Durable multi-worker WebSocket tickets and compute rate limits"),
    Migration("036_service_control", "migrate_service_control.sql", "Runtime pause/resume switches for background workers"),
    Migration("037_news_ai_settings", "migrate_news_ai_settings.sql", "Runtime overrides for News AI guardrails"),
    Migration("038_custom_strategies", "migrate_custom_strategies.sql", "Shared custom strategy definitions"),
    Migration("039_news_ai_runtime_controls", "migrate_news_ai_runtime_controls.sql", "News AI sizing and polling overrides"),
    Migration("040_retailbot2_alias_lifecycle_rename", "migrate_retailbot2_alias_lifecycle_rename.sql", "Rename persisted BB_REV_INV_inverse / DBL_PAT_INV_inverse lifecycle rows to canonical *_INV"),
    Migration("041_remove_rdt_tables", "migrate_remove_rdt_tables.sql", "Rename rdt_telegram_outbox to telegram_outbox and drop rdt_trades, rdt_strategy_stats, rdt_strategy_lifecycle, bot_control"),
    Migration("042_news_risk_evaluations", "migrate_news_risk_evaluations.sql", "Persist News AI risk evaluation evidence"),
    Migration("043_news_risk_reactions", "migrate_news_risk_reactions.sql", "Store terminal post-evaluation price reactions"),
    Migration("044_news_risk_delivery_control", "migrate_news_risk_delivery_control.sql", "Add explicit risk digest delivery opt-in"),
    Migration("045_news_risk_source_reviews", "migrate_news_risk_source_reviews.sql", "Persist operator source evidence reviews"),
    Migration("046_news_primary_publications", "migrate_news_primary_publications.sql", "Archive primary-source publication versions"),
    Migration("047_news_liquidation_observations", "migrate_news_liquidation_observations.sql", "Archive Bybit liquidation stream observations"),
    Migration("048_news_etf_flow_observations", "migrate_news_etf_flow_observations.sql", "Archive US spot ETF net flow observations"),
    Migration("049_news_whale_observations", "migrate_news_whale_observations.sql", "Archive provider-labelled whale transfer observations"),
    Migration("050_news_confirmation_research_runs", "migrate_news_confirmation_research_runs.sql", "Archive non-promotable News AI confirmation research reports"),
    Migration("051_news_confirmation_validation", "migrate_news_confirmation_validation.sql", "Persist prospective confirmation validation plans and results"),
    Migration("052_hyperliquid_wallet_reads", "migrate_hyperliquid_wallet_reads.sql", "Archive keyless Hyperliquid native perpetual wallet observations"),
    Migration("053_hyperliquid_wallet_coverage", "migrate_hyperliquid_wallet_coverage.sql", "Persist observed Hyperliquid polling gap and cap metadata"),
    Migration("054_hyperliquid_wallet_ledger", "migrate_hyperliquid_wallet_ledger.sql", "Archive bounded Hyperliquid wallet ledger response receipts"),
    Migration("055_hyperliquid_monitor_selection", "migrate_hyperliquid_monitor_selection.sql", "Persist explicit versioned Hyperliquid wallet monitor selection"),
    Migration("056_hyperliquid_discovery", "migrate_hyperliquid_discovery.sql", "Archive bounded Hyperliquid public wallet discovery samples"),
)


# --------------------------------------------------------------------------- SQL

def split_statements(sql: str) -> list[str]:
    """Split a SQL script on ``;`` outside strings, backtick names and comments.

    Handles ``-- line`` and ``# line`` comments, ``/* block */`` comments (kept out of
    the output), single/double-quoted strings with ``\\`` and doubled-quote escapes.
    """
    statements: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    quote: str | None = None
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if quote:
            buf.append(ch)
            if ch == "\\" and quote != "`" and i + 1 < n:
                buf.append(nxt)
                i += 2
                continue
            if ch == quote:
                if nxt == quote:  # doubled quote escape
                    buf.append(nxt)
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
        elif ch == "-" and nxt == "-" and (i + 2 >= n or sql[i + 2] in " \t\r\n"):
            while i < n and sql[i] != "\n":
                i += 1
            continue
        elif ch == "#":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        elif ch == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            buf.append(" ")
            continue
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _is_database_scoping(statement: str) -> bool:
    """``USE db`` / ``CREATE DATABASE``: the runner owns database selection."""
    head = statement.lstrip().upper()
    return head.startswith("USE ") or head.startswith("CREATE DATABASE") or head.startswith("CREATE SCHEMA")


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------ runner

class MigrationError(RuntimeError):
    pass


def _errno(exc: Exception) -> int | None:
    return getattr(exc, "errno", None)


def _read(migration: Migration, directory: Path) -> str:
    path = directory / migration.filename
    if not path.is_file():
        raise MigrationError(f"missing migration file: {path}")
    return path.read_text(encoding="utf-8")


def ensure_tracking_table(cursor) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version     VARCHAR(100) NOT NULL PRIMARY KEY,
            filename    VARCHAR(200) NOT NULL,
            checksum    CHAR(64)     NOT NULL,
            status      VARCHAR(30)  NOT NULL DEFAULT 'applied',
            applied_at  TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB
        """
    )


def applied_versions(cursor) -> dict[str, str]:
    cursor.execute("SELECT version, checksum FROM schema_migrations")
    return {row[0]: row[1] for row in cursor.fetchall()}


def _table_exists(cursor, name: str) -> bool:
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = %s",
        (name,),
    )
    return int(cursor.fetchone()[0]) > 0


def _has_application_tables(cursor) -> bool:
    """Return whether this database already has tables beyond migration bookkeeping."""
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
        "AND table_name <> 'schema_migrations'"
    )
    return int(cursor.fetchone()[0]) > 0


def plan(cursor, directory: Path = HERE, migrations: Sequence[Migration] = MIGRATIONS) -> list[dict]:
    """Return one entry per migration: state is applied | pending | changed."""
    done = applied_versions(cursor)
    out = []
    for m in migrations:
        current = checksum(_read(m, directory))
        if m.version not in done:
            state = "pending"
        elif done[m.version] != current:
            state = "changed"  # applied earlier, file edited since (informational)
        else:
            state = "applied"
        out.append({"version": m.version, "filename": m.filename, "description": m.description,
                    "state": state, "upgrade_only": m.upgrade_only})
    return out


def run_statements(cursor, statements: Iterable[str], *, label: str, log: Callable[[str], None] = logger.info) -> int:
    """Execute statements, tolerating 'already applied' errors. Returns tolerated count."""
    tolerated = 0
    for index, statement in enumerate(statements, start=1):
        if _is_database_scoping(statement):
            continue
        try:
            cursor.execute(statement)
        except Exception as exc:  # driver-specific error classes
            code = _errno(exc)
            if code in TOLERATED_ERRNOS:
                tolerated += 1
                log(f"{label}: statement {index} already applied (errno {code}); continuing")
                continue
            preview = " ".join(statement.split())[:120]
            raise MigrationError(f"{label}: statement {index} failed: {exc} [{preview}]") from exc
    return tolerated


def apply_pending(
    conn,
    *,
    directory: Path = HERE,
    migrations: Sequence[Migration] = MIGRATIONS,
    dry_run: bool = False,
    log: Callable[[str], None] = logger.info,
) -> list[str]:
    """Apply pending migrations in order. Returns the versions that were applied/recorded."""
    cursor = conn.cursor()
    cursor.execute("SELECT GET_LOCK(%s, %s)", (LOCK_NAME, LOCK_TIMEOUT_SECONDS))
    locked = cursor.fetchone()
    if not locked or int(locked[0] or 0) != 1:
        raise MigrationError("could not acquire the migration lock (another migration is running?)")
    handled: list[str] = []
    try:
        if dry_run:
            # A dry-run must not initialize migration bookkeeping as a side effect.
            done = applied_versions(cursor) if _table_exists(cursor, "schema_migrations") else {}
        else:
            ensure_tracking_table(cursor)
            done = applied_versions(cursor)
        # A missing OHLCV table alone does not make a partially initialized database fresh.
        # Exclude schema_migrations, which was just created above, from this check.
        fresh_install = not _has_application_tables(cursor)

        for m in migrations:
            text = _read(m, directory)
            digest = checksum(text)
            if m.version in done:
                if done[m.version] != digest:
                    log(f"NOTE {m.version}: {m.filename} changed since it was applied; not re-run")
                continue

            if m.upgrade_only and fresh_install and migrations[0].version in handled:
                if dry_run:
                    log(f"would record {m.version} as covered by baseline")
                else:
                    _record(cursor, conn, m, digest, "baseline-covered")
                    log(f"recorded {m.version} (covered by baseline)")
                handled.append(m.version)
                continue

            if dry_run:
                log(f"would apply {m.version}  {m.filename}")
                handled.append(m.version)
                continue

            log(f"applying {m.version}  {m.filename}")
            tolerated = run_statements(cursor, split_statements(text), label=m.version, log=log)
            if m.version == "038_custom_strategies":
                legacy_path = ROOT / "custom_strategies.json"
                from db.custom_strategy_store import import_legacy_definitions, load_legacy_definitions
                try:
                    definitions = load_legacy_definitions(legacy_path)
                    inserted = import_legacy_definitions(cursor, definitions)
                    log(f"custom_strategies.json found: {inserted} definitions imported")
                except FileNotFoundError:
                    log(f"WARNING: custom_strategies.json not found at {legacy_path}; no strategies imported. "
                        "Run python -m tools.import_custom_strategies --path PATH.")
                except (ValueError, OSError) as exc:
                    conn.rollback()
                    raise MigrationError(f"Invalid or unreadable legacy strategy file ({type(exc).__name__})") from exc
            _record(cursor, conn, m, digest, "applied" if not tolerated else "applied-idempotent")
            handled.append(m.version)
        return handled
    finally:
        try:
            cursor.execute("SELECT RELEASE_LOCK(%s)", (LOCK_NAME,))
            cursor.fetchall()
        except Exception:  # pragma: no cover - connection already gone
            pass
        cursor.close()


def _record(cursor, conn, m: Migration, digest: str, status: str) -> None:
    cursor.execute(
        "INSERT INTO schema_migrations (version, filename, checksum, status) VALUES (%s, %s, %s, %s) "
        "ON DUPLICATE KEY UPDATE filename = VALUES(filename), checksum = VALUES(checksum), status = VALUES(status)",
        (m.version, m.filename, digest, status),
    )
    conn.commit()


# --------------------------------------------------------------------------- CLI

def _connect(create_database: bool = True):
    import mysql.connector

    from config import MYSQL_CONFIG

    cfg = dict(MYSQL_CONFIG)
    database = cfg.pop("database")
    conn = mysql.connector.connect(init_command="SET time_zone = '+00:00'", **cfg)
    cursor = conn.cursor()
    if create_database:
        safe = database.replace("`", "")
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{safe}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
    cursor.execute(f"USE `{database.replace('`', '')}`")
    cursor.close()
    return conn


def migration_status(
    cursor,
    *,
    directory: Path = HERE,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> list[dict]:
    """Report migration state without creating or changing database objects.

    A database without the tracking table has no recorded migrations, so all
    registered migrations are reported as pending until the normal migration
    command initializes tracking.
    """
    if _table_exists(cursor, "schema_migrations"):
        return plan(cursor, directory=directory, migrations=migrations)
    return [
        {
            "version": migration.version,
            "filename": migration.filename,
            "description": migration.description,
            "state": "pending",
            "upgrade_only": migration.upgrade_only,
        }
        for migration in migrations
    ]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply database migrations")
    parser.add_argument("--status", action="store_true", help="show migration state and exit")
    parser.add_argument("--dry-run", action="store_true", help="show what would run, change nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    try:
        # Inspection modes must not create the configured database as a side effect.
        conn = _connect(create_database=not (args.status or args.dry_run))
    except Exception as exc:
        print(f"Cannot connect to the database: {exc}", file=sys.stderr)
        return 2
    try:
        if args.status:
            cur = conn.cursor()
            try:
                for row in migration_status(cur):
                    print(f"{row['state']:<8} {row['version']:<28} {row['description']}")
            finally:
                cur.close()
            return 0
        applied = apply_pending(conn, dry_run=args.dry_run)
        print(f"{'Would apply' if args.dry_run else 'Applied'} {len(applied)} migration(s)." if applied
              else "Database is up to date.")
        return 0
    except MigrationError as exc:
        print(f"MIGRATION FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
