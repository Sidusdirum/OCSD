import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SQL_DIR = BASE_DIR / "data" / "sql"

# Data-reform (фаза 6): единая БД разделена на три с разным жизненным циклом:
#   Main.sqlite   — пользовательские данные (планы, чертежи, run_costs,
#                   настройки); read-write;
#   SDE.sqlite    — SDE-справочники; read-only, пересоздаётся setup_staticdata;
#   Market.sqlite — снапшоты цен; read-write (setup_marketdata + будущий
#                   авто-апдейт цен в приложении).
# Пересоздание SDE/Market НЕ трогает пользовательские данные.
MAIN_DB_PATH = SQL_DIR / "Main.sqlite"
SDE_DB_PATH = SQL_DIR / "SDE.sqlite"
MARKET_DB_PATH = SQL_DIR / "Market.sqlite"


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(str(path))


def init_main_schema() -> None:
    """Пользовательские данные: планы, чертежи, run_costs, настройки."""
    conn = _connect(MAIN_DB_PATH)
    cur = conn.cursor()

    print("🗑️ Main: очистка и пересоздание пользовательских таблиц...")
    tables_to_drop = [
        "plan_invention",
        "plan_strategy",
        "production_plan",
        "invention_skills",
        "run_costs",
        "blueprint",
        "app_settings",
        # Старые таблицы удалённой схемы (на случай surviving БД)
        "scenario_components",
        "scenario_invention",
        "production_scenarios",
        "bpc_sources",
        "user_bpc",
        "tax_profile",
    ]
    for table in tables_to_drop:
        cur.execute(f"DROP TABLE IF EXISTS {table}")

    # ==========================================
    # Пользовательские чертежи (BPC/BPO/reaction)
    # ==========================================

    cur.execute("""
        CREATE TABLE blueprint (
            bp_typeid INTEGER NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('bpo', 'bpc', 'reaction')),
            me INTEGER NOT NULL DEFAULT 0,
            te INTEGER NOT NULL DEFAULT 0,
            max_runs INTEGER NOT NULL DEFAULT 1 CHECK (max_runs >= 1),
            source TEXT,
            bpc_cost REAL NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
            PRIMARY KEY (bp_typeid, kind)
        )
    """)

    # ==========================================
    # Стоимость рана по активностям (run_costs).
    # run_price - линейная ставка за ОДИН ран активности (manufacturing /
    # invention / reaction): деньги линейны по ранам, упаковка в запуски на
    # них не влияет. Ключ локации заложен на будущее (SCC / facility tax:
    # разные цены для разных систем/регионов); сегодня UI работает только
    # с location_key = 'default'.
    # ==========================================

    cur.execute("""
        CREATE TABLE run_costs (
            typeid INTEGER NOT NULL,
            activity TEXT NOT NULL DEFAULT 'manufacturing'
                CHECK (activity IN ('manufacturing', 'invention', 'reaction')),
            location_key TEXT NOT NULL DEFAULT 'default',
            run_price REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (typeid, activity, location_key)
        )
    """)

    # ==========================================
    # Навыки инвента (заполняются вручную)
    # ==========================================

    cur.execute("""
        CREATE TABLE invention_skills (
            t1_bp_typeid INTEGER PRIMARY KEY,
            skill_bonus REAL NOT NULL DEFAULT 0.0
        )
    """)

    # ==========================================
    # Настройки приложения (одна строка)
    # ==========================================

    cur.execute("""
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            sales_tax_percent REAL NOT NULL DEFAULT 2.5,
            broker_fee_percent REAL NOT NULL DEFAULT 3.0,
            structure_me_bonus_t1 REAL NOT NULL DEFAULT 0.0,
            structure_me_bonus_upwell REAL NOT NULL DEFAULT 0.0,
            structure_me_bonus_t2 REAL NOT NULL DEFAULT 0.0,
            structure_me_bonus_drones REAL NOT NULL DEFAULT 0.0,
            skills_implants_invention_bonus REAL NOT NULL DEFAULT 0.0
        )
    """)
    cur.execute(
        "INSERT INTO app_settings (id, sales_tax_percent, broker_fee_percent) "
        "VALUES (1, 2.5, 3.0)"
    )

    # ==========================================
    # План производства
    # run_count = ЧИСЛО РАНОВ (ран — атом выхода/денег). Запуски (джобы)
    # производны: jobs = ceil(run_count / runs_per_job).
    # runs_per_job = ранов на один запуск (1..max_runs копии); NULL =
    # брать max_runs копии чертёжа.
    # ==========================================

    cur.execute("""
        CREATE TABLE production_plan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            label TEXT NOT NULL UNIQUE,
            product_typeid INTEGER NOT NULL,
            run_count INTEGER NOT NULL DEFAULT 1 CHECK (run_count >= 1),
            runs_per_job INTEGER CHECK (runs_per_job IS NULL OR runs_per_job >= 1),
            blueprint_bp_typeid INTEGER NOT NULL,
            blueprint_kind TEXT NOT NULL CHECK (blueprint_kind IN ('bpo', 'bpc', 'reaction')),
            activity TEXT NOT NULL CHECK (activity IN ('manufacturing', 'reaction')),
            is_active INTEGER NOT NULL DEFAULT 0,
            structure_me_bonus_key TEXT NOT NULL DEFAULT 'none',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ==========================================
    # Стратегия (по typeid, без activity)
    # ==========================================

    cur.execute("""
        CREATE TABLE plan_strategy (
            plan_id INTEGER NOT NULL,
            typeid INTEGER NOT NULL,
            produce_self INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (plan_id, typeid),
            FOREIGN KEY(plan_id) REFERENCES production_plan(id) ON DELETE CASCADE
        )
    """)

    # ==========================================
    # Параметры инвеента (одна на план, только для T2) — СТРУКТУРНЫЕ.
    # Цены ранов здесь НЕ живут (решение №2, 16.12.2026): инвент-цена —
    # run_costs(T1-продукт, activity='invention'), T2-manufacturing цена —
    # run_costs(T2-продукт, activity='manufacturing').
    # ==========================================

    cur.execute("""
        CREATE TABLE plan_invention (
            plan_id INTEGER PRIMARY KEY,
            t1_bp_typeid INTEGER NOT NULL,
            datacore_a_typeid INTEGER NOT NULL,
            datacore_a_qty INTEGER NOT NULL,
            datacore_b_typeid INTEGER NOT NULL,
            datacore_b_qty INTEGER NOT NULL,
            decryptor_typeid INTEGER,
            t2_bp_typeid INTEGER NOT NULL,
            t2_product_typeid INTEGER NOT NULL,
            FOREIGN KEY(plan_id) REFERENCES production_plan(id) ON DELETE CASCADE
        )
    """)

    # ==========================================
    # Индексы
    # ==========================================

    cur.execute("CREATE INDEX IF NOT EXISTS idx_blueprint_kind ON blueprint(kind)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_plan_strategy_typeid ON plan_strategy(typeid)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_plan_invention_t2bp ON plan_invention(t2_bp_typeid)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_production_plan_active ON production_plan(is_active)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_production_plan_product ON production_plan(product_typeid)")

    conn.commit()
    conn.close()
    print(f"✅ Main schema recreated: {MAIN_DB_PATH}")


def init_sde_schema() -> None:
    """SDE-справочники: предметы, группы, категории, регионы, системы,
    чертежи, декрипторы."""
    conn = _connect(SDE_DB_PATH)
    cur = conn.cursor()

    print("🗑️ SDE: очистка и пересоздание справочников...")
    tables_to_drop = [
        "decryptors",
        "blueprint_products",
        "blueprint_materials",
        "blueprint_activities",
        "blueprints",
        "items",
        "item_groups",
        "item_categories",
        "solar_systems",
        "regions",
    ]
    for table in tables_to_drop:
        cur.execute(f"DROP TABLE IF EXISTS {table}")

    # ==========================================
    # Справочники
    # ==========================================

    cur.execute("""
        CREATE TABLE item_categories (
            category_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE item_groups (
            group_id INTEGER PRIMARY KEY,
            category_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY(category_id) REFERENCES item_categories(category_id)
        )
    """)

    cur.execute("""
        CREATE TABLE items (
            typeid INTEGER PRIMARY KEY,
            name_en TEXT NOT NULL,
            name_ru TEXT,
            group_id INTEGER,
            FOREIGN KEY(group_id) REFERENCES item_groups(group_id)
        )
    """)

    cur.execute("""
        CREATE TABLE regions (
            region_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE solar_systems (
            system_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            region_id INTEGER NOT NULL,
            constellation_id INTEGER,
            security_status REAL,
            FOREIGN KEY(region_id) REFERENCES regions(region_id)
        )
    """)

    # ==========================================
    # SDE-чертежи
    # ==========================================

    cur.execute("""
        CREATE TABLE blueprints (
            blueprint_typeid INTEGER PRIMARY KEY,
            max_production_limit INTEGER
        )
    """)

    cur.execute("""
        CREATE TABLE blueprint_activities (
            blueprint_typeid INTEGER NOT NULL,
            activity TEXT NOT NULL,
            time_seconds REAL NOT NULL DEFAULT 0,
            has_me INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (blueprint_typeid, activity),
            FOREIGN KEY(blueprint_typeid) REFERENCES blueprints(blueprint_typeid)
        )
    """)

    cur.execute("""
        CREATE TABLE blueprint_materials (
            blueprint_typeid INTEGER NOT NULL,
            activity TEXT NOT NULL,
            material_typeid INTEGER NOT NULL,
            quantity REAL NOT NULL,
            PRIMARY KEY (blueprint_typeid, activity, material_typeid),
            FOREIGN KEY(blueprint_typeid) REFERENCES blueprints(blueprint_typeid),
            FOREIGN KEY(material_typeid) REFERENCES items(typeid)
        )
    """)

    cur.execute("""
        CREATE TABLE blueprint_products (
            blueprint_typeid INTEGER NOT NULL,
            activity TEXT NOT NULL,
            product_typeid INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            probability REAL,
            PRIMARY KEY (blueprint_typeid, activity, product_typeid),
            FOREIGN KEY(blueprint_typeid) REFERENCES blueprints(blueprint_typeid),
            FOREIGN KEY(product_typeid) REFERENCES items(typeid)
        )
    """)

    cur.execute("""
        CREATE TABLE decryptors (
            typeid INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            chance_multiplier REAL NOT NULL,
            runs_modifier INTEGER NOT NULL,
            me_modifier INTEGER NOT NULL,
            te_modifier INTEGER NOT NULL
        )
    """)

    # Decryptors columns: type_id, name, chance_multiplier, runs, me, te
    decryptor_data = [
        (34203, "Augmentation Decryptor", 0.6, 9, -2, 2),
        (34208, "Optimized Augmentation Decryptor", 0.9, 7, 2, 0),
        (34206, "Symmetry Decryptor", 1.0, 2, 1, 8),
        (34205, "Process Decryptor", 1.1, 0, 3, 6),
        (34201, "Accelerant Decryptor", 1.2, 1, 2, 10),
        (34204, "Parity Decryptor", 1.5, 3, 1, -2),
        (34202, "Attainment Decryptor", 1.8, 4, -1, 4),
        (34207, "Optimized Attainment Decryptor", 1.9, 2, 1, -2),
    ]
    cur.executemany(
        "INSERT INTO decryptors (typeid, name, chance_multiplier, runs_modifier, me_modifier, te_modifier) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        decryptor_data,
    )

    # ==========================================
    # Индексы
    # ==========================================

    cur.execute("CREATE INDEX IF NOT EXISTS idx_items_group ON items(group_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_groups_category ON item_groups(category_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_systems_region ON solar_systems(region_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bp_activities ON blueprint_activities(activity)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bp_activities_has_me ON blueprint_activities(activity, has_me)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bp_materials_lookup ON blueprint_materials(blueprint_typeid, activity)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bp_products_lookup ON blueprint_products(activity, product_typeid)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bp_products_bp ON blueprint_products(blueprint_typeid, activity)")

    conn.commit()
    conn.close()
    print(f"✅ SDE schema recreated: {SDE_DB_PATH}")


def init_market_schema() -> None:
    """Маркет: снапшоты цен."""
    conn = _connect(MARKET_DB_PATH)
    cur = conn.cursor()

    print("🗑️ Market: очистка и пересоздание таблиц цен...")
    cur.execute("DROP TABLE IF EXISTS price_snapshots")

    cur.execute("""
        CREATE TABLE price_snapshots (
            typeid INTEGER NOT NULL,
            region_id INTEGER NOT NULL,
            max_buy_price REAL,
            min_sell_price REAL,
            buy_percentile REAL,
            sell_percentile REAL,
            buy_volume INTEGER,
            sell_volume INTEGER,
            buy_order_count INTEGER,
            sell_order_count INTEGER,
            snapshot_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (typeid, region_id)
        )
    """)

    cur.execute("CREATE INDEX IF NOT EXISTS idx_price_typeid ON price_snapshots(typeid, region_id)")

    conn.commit()
    conn.close()
    print(f"✅ Market schema recreated: {MARKET_DB_PATH}")


def init_schema() -> None:
    """Создать все три БД (точка входа; используется тестами)."""
    init_main_schema()
    init_sde_schema()
    init_market_schema()
    print("💡 Теперь запустите:")
    print("   1. scripts/setup_staticdata.py")
    print("   2. scripts/setup_marketdata.py")


if __name__ == "__main__":
    init_schema()
