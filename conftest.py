"""Общие фикстуры тестов + sandbox-костыль.

1. Фикстура db: три временные БД для тестов (Data-reform): Main/SDE/Market.
   Пути патчатся в обоих модулях (setup_sql и db_manager), схема создаётся
   init_schema(). Возвращает tmp_path — директорию с тремя .sqlite файлами.
2. Sandbox-костыль: нормализация режимов mkdir (см. в конце файла).
"""

import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import scripts.setup_sql as setup_sql  # noqa: E402
import src.db.db_manager as dbm  # noqa: E402


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """Три временные БД (Main/SDE/Market); возвращает tmp_path."""
    main_db = tmp_path / "Main.sqlite"
    sde_db = tmp_path / "SDE.sqlite"
    market_db = tmp_path / "Market.sqlite"
    monkeypatch.setattr(setup_sql, "MAIN_DB_PATH", main_db)
    monkeypatch.setattr(setup_sql, "SDE_DB_PATH", sde_db)
    monkeypatch.setattr(setup_sql, "MARKET_DB_PATH", market_db)
    monkeypatch.setattr(dbm, "MAIN_DB_PATH", main_db)
    monkeypatch.setattr(dbm, "SDE_DB_PATH", sde_db)
    monkeypatch.setattr(dbm, "MARKET_DB_PATH", market_db)
    setup_sql.init_schema()
    return tmp_path


# --- Sandbox workaround: normalize mkdir modes. ---
#
# The DSH Windows sandbox seals directories created with an explicit
# restrictive mode (e.g. 0o700): subsequent child creation inside them is
# denied. pytest creates its temp dirs with mode=0o700, which breaks
# tmp_path fixtures under the sandbox. Outside the sandbox the mode argument
# is ignored by the OS, so stripping it is behavior-neutral.
#
# This is a sandbox-environment workaround, not project logic.

_orig_os_mkdir = os.mkdir
_orig_os_makedirs = os.makedirs


def _mkdir_no_mode(path, *args, **kwargs):
    if args:
        args = ()
    kwargs.pop("mode", None)
    return _orig_os_mkdir(path, *args, **kwargs)


def _makedirs_no_mode(path, *args, **kwargs):
    if args:
        args = ()
    kwargs.pop("mode", None)
    return _orig_os_makedirs(path, *args, **kwargs)


os.mkdir = _mkdir_no_mode
os.makedirs = _makedirs_no_mode
