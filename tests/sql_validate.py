# tests/sql_validate.py
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "sql" / "Blueprints.sqlite"

conn = sqlite3.connect(str(DB_PATH))

tables = [r[0] for r in conn.execute(
    "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
)]
print("Таблицы:", tables)

# Должны быть НОВЫЕ
expected_new = {"blueprint", "invention_skills", "app_settings",
                "production_plan", "plan_strategy", "plan_invention"}
missing_new = expected_new - set(tables)
print("Новые таблицы на месте:", not missing_new,
      f"(не хватает: {missing_new})" if missing_new else "")

# НЕ должно быть СТАРЫХ
legacy = {"user_bpc", "bpc_sources", "production_scenarios",
          "scenario_components", "scenario_invention"}
leftover = legacy & set(tables)
print("Старых таблиц не осталось:", not leftover,
      f"(остались: {leftover})" if leftover else "")

print("app_settings:", conn.execute("SELECT * FROM app_settings").fetchall())
print("decryptors (кол-во):", conn.execute("SELECT COUNT(*) FROM decryptors").fetchone()[0])

conn.close()