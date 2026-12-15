"""Тест-хелпер для Data-reform: подключение к тестовому Main.sqlite с ATTACH SDE и Market.

До Data-reform тесты коннектились напрямую к одному файлу БД и выполняли
неаквалифицированные запросы (INSERT в items / blueprint / price_snapshots).
После разделения имена таблиц между БД не коллидируют, поэтому подключение к
Main с ATTACH SDE и Market сохраняет прежнее поведение: items резолвится в sde,
blueprint — в main, price_snapshots — в market. ATTACH хелпера read-write (в
отличие от продакшн-подключения): тесты сидят данные во все три БД.
"""

import sqlite3
from pathlib import Path


def connect_test_db(base_dir) -> sqlite3.Connection:
    """Подключение к Main.sqlite под base_dir с ATTACH SDE и Market."""
    base = Path(base_dir)
    conn = sqlite3.connect(str(base / "Main.sqlite"))
    conn.execute("ATTACH DATABASE ? AS sde", (str(base / "SDE.sqlite"),))
    conn.execute("ATTACH DATABASE ? AS market", (str(base / "Market.sqlite"),))
    return conn
