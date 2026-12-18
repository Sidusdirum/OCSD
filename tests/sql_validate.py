# tests/sql_validate.py
"""Проверка схемы (Data-reform): Main — пользовательские таблицы,
SDE — справочники, Market — цены."""
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = BASE_DIR / "data" / "sql"
MAIN_DB_PATH = SQL_DIR / "Main.sqlite"
SDE_DB_PATH = SQL_DIR / "SDE.sqlite"
MARKET_DB_PATH = SQL_DIR / "Market.sqlite"

for _path in (MAIN_DB_PATH, SDE_DB_PATH, MARKET_DB_PATH):
    if not _path.exists():
        print(f"❌ Файл БД не найден: {_path}")
        print("💡 Сначала запустите: python scripts/setup_sql.py")
        raise SystemExit(1)

conn = sqlite3.connect(str(MAIN_DB_PATH))
conn.execute("ATTACH DATABASE ? AS sde", (str(SDE_DB_PATH),))
conn.execute("ATTACH DATABASE ? AS market", (str(MARKET_DB_PATH),))

tables = [r[0] for r in conn.execute(
    "SELECT name FROM main.sqlite_master WHERE type='table' ORDER BY name"
)]
print("Main-таблицы:", tables)

# Должны быть НОВЫЕ пользовательские
expected_new = {"blueprint", "invention_skills", "app_settings",
                "production_plan", "plan_invention"}
missing_new = expected_new - set(tables)
print("Новые таблицы на месте:", not missing_new,
      f"(не хватает: {missing_new})" if missing_new else "")

# НЕ должно быть СТАРЫХ
legacy = {"user_bpc", "bpc_sources", "production_scenarios",
          "scenario_components", "scenario_invention", "plan_strategy"}
leftover = legacy & set(tables)
print("Старых таблиц не осталось:", not leftover,
      f"(остались: {leftover})" if leftover else "")

# SDE и Market — отдельные файлы
sde_tables = {r[0] for r in conn.execute(
    "SELECT name FROM sde.sqlite_master WHERE type='table'"
)}
market_tables = {r[0] for r in conn.execute(
    "SELECT name FROM market.sqlite_master WHERE type='table'"
)}
print("SDE-таблицы:", sorted(sde_tables))
print("Market-таблицы:", sorted(market_tables))

print("app_settings:", conn.execute("SELECT * FROM app_settings").fetchall())
print("decryptors (кол-во):",
      conn.execute("SELECT COUNT(*) FROM decryptors").fetchone()[0])

conn.close()
