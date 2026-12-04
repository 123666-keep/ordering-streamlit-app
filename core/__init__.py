# -*- coding: utf-8 -*-
"""核心模块包。只依赖 sqlite + 标准库，不依赖 Streamlit。"""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path
import sqlite3

from . import weather

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
_SOURCE_DB = DATA_DIR / "seed.db"      # 随仓库分发的只读种子
_LOCAL_DB = DATA_DIR / "shop.db"       # 本地可写库，不进版本管理


def _is_cloud():
    """判断是否运行在 Streamlit Community Cloud。

    该容器的文件系统是临时的：重启后写入全部丢失。在线演示时每个浏览器会话
    各用一份临时库，互不影响；仓库里的 data/shop.db 只当只读种子。
    本地可用环境变量 SHOP_DB_MODE=temp/file 手动覆盖。
    """
    mode = os.environ.get("SHOP_DB_MODE", "").strip().lower()
    if mode == "temp":
        return True
    if mode == "file":
        return False
    return Path("/home/appuser").exists()


def _seed_db():
    if _SOURCE_DB.exists():
        return _SOURCE_DB
    return _LOCAL_DB if _LOCAL_DB.exists() else None


def _effective_db_path():
    if not _is_cloud():
        if not _LOCAL_DB.exists():
            seed = _seed_db()
            if seed:
                shutil.copy2(seed, _LOCAL_DB)
        return _LOCAL_DB
    tmp = Path(tempfile.gettempdir()) / "shop_orders.db"
    seed = _seed_db()
    if not tmp.exists() and seed:
        shutil.copy2(seed, tmp)
    return tmp


def _session_db_path():
    """云端按浏览器会话分库：各自从种子复制一份，操作互不覆盖。

    模块只加载一次，所以路径不能写死在 DB_PATH 里，必须在每次 connect 时按
    当前 Streamlit 会话取。取不到会话（例如健康检查）才退回共享临时库。
    """
    sid = ""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx
        ctx = get_script_run_ctx()
        sid = getattr(ctx, "session_id", "") or ""
    except Exception:
        sid = ""
    if not sid:
        return _effective_db_path()
    name = "shop_orders_" + hashlib.sha1(sid.encode("utf-8")).hexdigest()[:10] + ".db"
    tmp = Path(tempfile.gettempdir()) / name
    seed = _seed_db()
    if not tmp.exists() and seed:
        shutil.copy2(seed, tmp)
    return tmp


DB_PATH = _effective_db_path()


def _ensure_tables(conn):
    """老库补表：询价（想买但没货）是后加的，不重建整库。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS lost_sale ("
        "  id     INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  sku_id TEXT NOT NULL,"
        "  day    TEXT NOT NULL,"
        "  hour   INTEGER NOT NULL,"
        "  qty    INTEGER NOT NULL)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_lost_sku_day ON lost_sale(sku_id, day)")
    weather.ensure_tables(conn)


def connect(path=None):
    # Streamlit 每次重跑脚本都换线程，而连接是缓存在 session_state 里的，
    # 所以必须关掉同线程检查，否则切页就报 ProgrammingError。
    target = path or (_session_db_path() if _is_cloud() else DB_PATH)
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    _ensure_tables(conn)
    return conn
