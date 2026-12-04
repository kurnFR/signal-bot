"""Isolated monitor configuration; optimistic concurrency prevents lost edits."""
import json
from contextlib import closing
from db.db import get_pool,_owned_cursor
from wallet_tracker.hyperliquid_monitor import selected_wallets,MAX_WALLETS

class SelectionConflict(ValueError):
    pass

def normalize_selection(wallets):
    if not isinstance(wallets,list):
        raise ValueError("Expected wallet list")
    return selected_wallets(wallets) if wallets else []

def _read(cur,lock=False):
    cur.execute("SELECT revision,wallets FROM hyperliquid_monitor_selection WHERE id=1"+(" FOR UPDATE" if lock else ""))
    row=cur.fetchone()
    if not row:
        raise ValueError("Missing selection migration")
    raw=row["wallets"]
    wallets=normalize_selection(json.loads(raw) if isinstance(raw,(str,bytes)) else raw)
    revision=row["revision"]
    if type(revision) is not int or not 0<=revision<2**53-1:
        raise ValueError("Invalid selection revision")
    return {"wallets":wallets,"revision":revision,"max_wallets":MAX_WALLETS,
            "execution_authorized":False,"telegram_enabled":False}

def read_selection(connection=None):
    if connection is None:
        with _owned_cursor(get_pool().get_connection(),dictionary=True) as cur:
            return _read(cur)
    with closing(connection.cursor(dictionary=True)) as cur:
        result=_read(cur)
    connection.commit()
    return result

def save_selection(wallets,revision):
    normalized=normalize_selection(wallets)
    if type(revision) is not int or not 0<=revision<2**53-1:
        raise ValueError("Invalid selection revision")
    conn=get_pool().get_connection()
    with _owned_cursor(conn,dictionary=True) as cur:
        cur.execute("SELECT DATABASE() AS db_name")
        if cur.fetchone()["db_name"]!="signal_bot_test":
            raise PermissionError("Selection changes require isolated signal_bot_test")
        current=_read(cur,lock=True)
        if current["revision"]!=revision:
            raise SelectionConflict("Wallet selection changed; reload before saving")
        if current["wallets"]!=normalized:
            cur.execute("""UPDATE hyperliquid_monitor_selection SET wallets=%s,
                revision=revision+1,updated_at=UTC_TIMESTAMP(6) WHERE id=1""",(json.dumps(normalized),))
        result=_read(cur)
        conn.commit()
        return result
