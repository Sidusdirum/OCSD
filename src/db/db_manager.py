import logging
import sqlite3
from pathlib import Path
from typing import Optional, List, Dict, Any, Tuple
from contextlib import contextmanager

log = logging.getLogger("ocsd.db")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
SQL_DIR = BASE_DIR / "data" / "sql"

# Data-reform (фаза 6): три БД — пользовательские данные (Main), SDE-
# справочники (SDE), снапшоты цен (Market). get_connection: connect(Main)
# + ATTACH(SDE read-only, Market). Имена таблиц между БД не коллидируют,
# поэтому запросы работают без квалификации.
MAIN_DB_PATH = SQL_DIR / "Main.sqlite"
SDE_DB_PATH = SQL_DIR / "SDE.sqlite"
MARKET_DB_PATH = SQL_DIR / "Market.sqlite"

# Активности (значения хранятся в БД строками)
ACTIVITY_MANUFACTURING = "manufacturing"
ACTIVITY_COPYING = "copying"
ACTIVITY_INVENTION = "invention"
ACTIVITY_REACTION = "reaction"

VALID_BLUEPRINT_KINDS = ("bpo", "bpc", "reaction")
VALID_PLAN_ACTIVITIES = (ACTIVITY_MANUFACTURING, ACTIVITY_REACTION)

# Дефолтный ключ локации для стоимости запуска работ.
# Будущее расширение (SCC/facility tax): ключ = system_id/region_id.
DEFAULT_LOCATION_KEY = "default"


_DB_SETUP_HINTS = {
    "Main": "scripts/setup_sql.py",
    "SDE": "scripts/setup_sql.py + scripts/setup_staticdata.py",
    "Market": "scripts/setup_sql.py + scripts/setup_marketdata.py",
}


def _require_db_files() -> None:
    """Fail fast, если хотя бы один из трёх файлов БД отсутствует."""
    for path in (MAIN_DB_PATH, SDE_DB_PATH, MARKET_DB_PATH):
        if not path.exists():
            hint = _DB_SETUP_HINTS.get(path.stem, "scripts/setup_sql.py")
            raise FileNotFoundError(
                f"Database file not found: {path}. Run {hint} first."
            )


def _attach_readonly(conn: sqlite3.Connection, path: Path, alias: str) -> None:
    """ATTACH как read-only через URI (file:...?mode=ro). Работает, если
    главное соединение открыто с uri=True (проверено на sqlite 3.53)."""
    conn.execute(
        f"ATTACH DATABASE ? AS {alias}",
        (path.as_uri() + "?mode=ro",),
    )


@contextmanager
def get_connection():
    """
    Соединение с БД. После успешного выхода из блока — commit,
    при исключении — откат (закрытие без commit откатывает).
    Явные conn.commit() внутри кода остаются допустимыми (идемпотентны).
    Три БД: connect(Main) + ATTACH(SDE read-only, Market).
    """
    _require_db_files()
    conn = sqlite3.connect(MAIN_DB_PATH.as_uri(), uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _attach_readonly(conn, SDE_DB_PATH, "sde")
    conn.execute("ATTACH DATABASE ? AS market", (MARKET_DB_PATH.as_uri(),))
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# ==========================================
# 1. Предметы
# ==========================================

def get_item_name(typeid: int) -> str:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT name_ru, name_en FROM items WHERE typeid = ?", (typeid,)
        ).fetchone()
        if not row:
            return f"Unknown Item ({typeid})"
        return row['name_ru'] or row['name_en'] or f"Unknown ({typeid})"


def get_item_names_bulk(typeids: List[int]) -> Dict[int, str]:
    if not typeids:
        return {}
    placeholders = ",".join("?" * len(typeids))
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT typeid, name_ru, name_en FROM items WHERE typeid IN ({placeholders})",
            typeids,
        ).fetchall()
    return {
        r['typeid']: (r['name_ru'] or r['name_en'] or f"Unknown ({r['typeid']})")
        for r in rows
    }


def find_product_by_name(name_query: str) -> List[Dict[str, Any]]:
    search = f"%{name_query.lower()}%"
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT typeid, name_en, name_ru FROM items
            WHERE LOWER(COALESCE(name_en, '')) LIKE ?
               OR LOWER(COALESCE(name_ru, '')) LIKE ?
            LIMIT 10
            """,
            (search, search),
        ).fetchall()
        return [dict(r) for r in rows]


def get_item_category(typeid: int) -> Optional[Dict[str, Any]]:
    """Возвращает category_id и name для предмета через group."""
    with get_connection() as conn:
        row = conn.execute("""
            SELECT c.category_id, c.name
            FROM items i
            JOIN item_groups g ON g.group_id = i.group_id
            JOIN item_categories c ON c.category_id = g.category_id
            WHERE i.typeid = ?
        """, (typeid,)).fetchone()
        return dict(row) if row else None


def is_ship(typeid: int) -> bool:
    """Корабль ли это (category_id = 6)."""
    cat = get_item_category(typeid)
    return bool(cat and cat['category_id'] == 6)


def find_manufacturable_products(search_text: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Ищет продукты, у которых есть manufacturing-чертёж, по части названия."""
    search = f"%{search_text.lower()}%"
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT DISTINCT i.typeid, i.name_en, i.name_ru, bp.blueprint_typeid
            FROM items i
            JOIN blueprint_products bp ON bp.product_typeid = i.typeid AND bp.activity = 'manufacturing'
            WHERE LOWER(COALESCE(i.name_en, '')) LIKE ?
               OR LOWER(COALESCE(i.name_ru, '')) LIKE ?
            LIMIT ?
        """, (search, search, limit)).fetchall()
        return [dict(r) for r in rows]


# ==========================================
# 2. SDE-чертежи
# ==========================================

def find_bp_by_product(product_typeid: int) -> Optional[int]:
    """Находит blueprint_typeid по product_typeid для manufacturing.

    Детерминированно: первый по blueprint_typeid (концепция «1 БПЦ на
    предмет»; при мультипличности см. get_blueprint_map_for_products).
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT blueprint_typeid FROM blueprint_products "
            "WHERE activity = 'manufacturing' AND product_typeid = ? "
            "ORDER BY blueprint_typeid LIMIT 1",
            (product_typeid,),
        ).fetchone()
        return row['blueprint_typeid'] if row else None


def get_blueprint_row(bp_typeid: int, activity: str = ACTIVITY_MANUFACTURING) -> Optional[Dict[str, Any]]:
    """
    Возвращает данные SDE-чертежа для указанной активности.
    По умолчанию manufacturing (обратная совместимость со старым кодом).
    """
    with get_connection() as conn:
        row = conn.execute("""
            SELECT
                b.blueprint_typeid,
                b.max_production_limit,
                a.time_seconds,
                a.has_me,
                p.product_typeid,
                p.quantity AS product_quantity
            FROM blueprints b
            JOIN blueprint_activities a
                ON a.blueprint_typeid = b.blueprint_typeid AND a.activity = ?
            JOIN blueprint_products p
                ON p.blueprint_typeid = b.blueprint_typeid AND p.activity = ?
            WHERE b.blueprint_typeid = ?
            LIMIT 1
        """, (activity, activity, bp_typeid)).fetchone()
        return dict(row) if row else None


def get_materials_for_blueprint(bp_typeid: int, activity: str = ACTIVITY_MANUFACTURING) -> Dict[int, float]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT material_typeid, quantity FROM blueprint_materials "
            "WHERE blueprint_typeid = ? AND activity = ?",
            (bp_typeid, activity),
        ).fetchall()
        return {r['material_typeid']: float(r['quantity']) for r in rows}


def get_blueprint_map_for_products(product_typeids: List[int]) -> Dict[int, int]:
    """Пакетно: {product_typeid: blueprint_typeid} для manufacturing.

    Детерминированно: при нескольких BP на один предмет побеждает ПЕРВЫЙ по
    blueprint_typeid (концепция «1 БПЦ на предмет»); остальные логируются
    как warning. Браузер Blueprints использует то же правило.
    """
    if not product_typeids:
        return {}
    placeholders = ",".join("?" * len(product_typeids))
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT product_typeid, blueprint_typeid FROM blueprint_products "
            f"WHERE activity = 'manufacturing' "
            f"AND product_typeid IN ({placeholders}) "
            f"ORDER BY product_typeid, blueprint_typeid",
            product_typeids,
        ).fetchall()
    result: Dict[int, int] = {}
    for r in rows:
        tid = r['product_typeid']
        if tid in result:
            log.warning(
                "Multiple manufacturing BPs for product %s: keeping %s, "
                "ignoring %s (1-BPC-per-item rule)",
                tid, result[tid], r['blueprint_typeid'],
            )
            continue
        result[tid] = r['blueprint_typeid']
    return result


def get_activity_info(bp_typeid: int, activity: str) -> Optional[Dict[str, Any]]:
    """Время и has_me по активности."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT time_seconds, has_me FROM blueprint_activities "
            "WHERE blueprint_typeid = ? AND activity = ?",
            (bp_typeid, activity),
        ).fetchone()
        return dict(row) if row else None


def get_products_for_activity(bp_typeid: int, activity: str) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT product_typeid, quantity, probability FROM blueprint_products "
            "WHERE blueprint_typeid = ? AND activity = ?",
            (bp_typeid, activity),
        ).fetchall()
        return [dict(r) for r in rows]


# ==========================================
# 3. Инвент: поиск T1 → T2 (SDE)
# ==========================================

def get_invention_info_for_t2_product(t2_product_typeid: int) -> Optional[Dict[str, Any]]:
    """
    Для T2 продукта находит:
    - T2 чертёж (manufacturing),
    - T1 чертёж (источник инвента) через blueprint_products(activity='invention'),
    - вероятность и количество ранов из SDE,
    - дейтакоры (материалы invention у T1 чертежа).
    Возвращает словарь или None.
    """
    with get_connection() as conn:
        t2_bp = conn.execute("""
            SELECT blueprint_typeid FROM blueprint_products
            WHERE activity = 'manufacturing' AND product_typeid = ?
            LIMIT 1
        """, (t2_product_typeid,)).fetchone()
        if not t2_bp:
            return None
        t2_bp_typeid = t2_bp['blueprint_typeid']

        # T1 чертёж, из которого инвентится T2 BPC
        t1_row = conn.execute("""
            SELECT blueprint_typeid, quantity, probability
            FROM blueprint_products
            WHERE activity = 'invention' AND product_typeid = ?
            LIMIT 1
        """, (t2_bp_typeid,)).fetchone()
        if not t1_row:
            return None
        t1_bp_typeid = t1_row['blueprint_typeid']

        # Дейтакоры (материалы invention у T1 чертежа)
        datacores = conn.execute("""
            SELECT material_typeid, quantity
            FROM blueprint_materials
            WHERE blueprint_typeid = ? AND activity = 'invention'
        """, (t1_bp_typeid,)).fetchall()

    return {
        "t2_bp_typeid": t2_bp_typeid,
        "t1_bp_typeid": t1_bp_typeid,
        "probability": t1_row['probability'],
        "t2_runs_per_bpc": t1_row['quantity'],
        "datacores": [dict(d) for d in datacores],
    }

def list_decryptors() -> List[Dict[str, Any]]:
    """Все декрипторы (для combo в GUI)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT typeid, name, chance_multiplier, runs_modifier, "
            "       me_modifier, te_modifier FROM decryptors ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]

# ==========================================
# 3.5 Реакции (SDE, activity='reaction')
# ==========================================

def _warn_duplicate_reaction_blueprints(
        rows: List[Dict[str, Any]],
) -> None:
    """
    Гард данных (Global-tree, гард 3): продукт реакции должен производиться
    РОВНО ОДНИМ reaction-чертежом. Несколько РАЗНЫХ чертежей на один продукт
    — аномалия SDE-данных: логируем warning (вызывающий код детерминированно
    берёт первый по blueprint_typeid). На живых данных не должно встречаться;
    это уровень проверки данных, а не выбор рецепта в UI.
    """
    bps_by_product: Dict[int, set] = {}
    for r in rows:
        bps_by_product.setdefault(r["product_typeid"], set()).add(
            r["blueprint_typeid"])
    for product_tid in sorted(bps_by_product):
        bps = bps_by_product[product_tid]
        if len(bps) > 1:
            log.warning(
                "multiple reaction blueprints produce item %s: %s - using "
                "the first by blueprint_typeid; check SDE data",
                product_tid, sorted(bps),
            )


def get_reaction_products_for_materials(
        material_typeids: List[int],
) -> List[Dict[str, Any]]:
    """
    Обратный поиск реакция-рецептур: для каждого переданного материала
    находит reaction-рецепты, которые его ПРОИЗВОДЯТ, и сырьё этих рецептов.

    Возвращает список строк (по одной на каждую пару продукт-сырьё):
        {material_typeid,           # сырьё рецепта
         material_quantity_per_bp,  # расход сырья на чертёж
         blueprint_typeid,          # reaction-чертёж
         product_typeid,            # производимый материал (из входного списка)
         product_quantity}          # выход рецепта

    Нужно tree_builder'у (шаг 4): материал без manufacturing-чертежа
    может получаться реакцией — узел становится activity='reaction',
    его дети — сырьё рецепта (закупаемое).

    Порядок строк детерминирован (ORDER BY blueprint_typeid,
    material_typeid): при нескольких reaction-чертежах на один продукт
    вызывающий код берёт первый по blueprint_typeid, а здесь логируется
    warning (гард данных, Global-tree).
    """
    if not material_typeids:
        return []
    placeholders = ",".join("?" * len(material_typeids))
    with get_connection() as conn:
        rows = conn.execute(f"""
            SELECT
                m.material_typeid,
                m.quantity             AS material_quantity_per_bp,
                m.blueprint_typeid,
                p.product_typeid,
                p.quantity             AS product_quantity
            FROM blueprint_products p
            JOIN blueprint_activities a
                ON a.blueprint_typeid = p.blueprint_typeid
               AND a.activity = 'reaction'
            JOIN blueprint_materials m
                ON m.blueprint_typeid = p.blueprint_typeid
               AND m.activity = 'reaction'
            WHERE p.activity = 'reaction'
              AND p.product_typeid IN ({placeholders})
            ORDER BY p.blueprint_typeid, m.material_typeid
        """, material_typeids).fetchall()
        result = [dict(r) for r in rows]

    _warn_duplicate_reaction_blueprints(result)
    return result


# ==========================================
# 4. Лимиты (SDE)
# ==========================================

def validate_production_limit(bp_typeid: int, requested_runs: int) -> Tuple[bool, str]:
    bp = get_blueprint_row(bp_typeid)
    if not bp:
        return False, f"❌ Чертеж {bp_typeid} не найден."

    limit = bp['max_production_limit']
    if limit is None:
        return True, f"✅ Лимит не ограничен. Разрешено: {requested_runs} запусков."
    if requested_runs <= limit:
        return True, f"✅ Лимит соблюдён. Запрошено: {requested_runs}, максимум: {limit}."
    return False, (
        f"❌ Ошибка лимита! Запрошено {requested_runs}, "
        f"но у этого BPC максимум {limit} запусков."
    )


# ==========================================
# 5. Пользовательские чертежи (таблица `blueprint`)
#    ВНИМАНИЕ: цена запуска работы здесь НЕ хранится -
#    это свойство предмета/локации, см. run_costs (секция 7.5).
# ==========================================

def upsert_blueprint(
        bp_typeid: int,
        kind: str,
        me: int = 0,
        te: int = 0,
        max_runs: int = 1,
        source: Optional[str] = None,
        bpc_cost: float = 0.0,
        quantity: int = 1,
) -> None:
    """Создаёт или обновляет запись пользовательского чертежа."""
    if kind not in VALID_BLUEPRINT_KINDS:
        raise ValueError(f"Недопустимый kind: {kind}. Ожидается одно из {VALID_BLUEPRINT_KINDS}")
    if max_runs < 1:
        raise ValueError(f"max_runs должен быть >= 1, получено {max_runs}")
    if quantity < 1:
        raise ValueError(f"quantity должен быть >= 1, получено {quantity}")

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO blueprint (bp_typeid, kind, me, te, max_runs, source,
                                   bpc_cost, quantity)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(bp_typeid, kind) DO UPDATE SET
                me = excluded.me,
                te = excluded.te,
                max_runs = excluded.max_runs,
                source = excluded.source,
                bpc_cost = excluded.bpc_cost,
                quantity = excluded.quantity
        """, (bp_typeid, kind, me, te, max_runs, source, bpc_cost, quantity))


def get_blueprint_entry(bp_typeid: int, kind: str) -> Optional[Dict[str, Any]]:
    """Возвращает пользовательскую запись чертежа или None."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM blueprint WHERE bp_typeid = ? AND kind = ?",
            (bp_typeid, kind),
        ).fetchone()
        return dict(row) if row else None


def find_identical_blueprint(
        bp_typeid: int,
        kind: str,
        me: int,
        te: int,
        max_runs: int,
        bpc_cost: float,
) -> Optional[Dict[str, Any]]:
    """
    Ищет чертёж с точно такими же параметрами.
    bpc_cost сравнивается с допуском 0.01.
    """
    with get_connection() as conn:
        row = conn.execute("""
            SELECT * FROM blueprint
            WHERE bp_typeid = ?
              AND kind = ?
              AND me = ?
              AND te = ?
              AND max_runs = ?
              AND ABS(bpc_cost - ?) < 0.01
            LIMIT 1
        """, (bp_typeid, kind, me, te, max_runs, bpc_cost)).fetchone()
        return dict(row) if row else None


def list_blueprints(kind: Optional[str] = None) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        if kind is not None:
            rows = conn.execute(
                "SELECT * FROM blueprint WHERE kind = ? ORDER BY bp_typeid", (kind,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM blueprint ORDER BY bp_typeid").fetchall()
        return [dict(r) for r in rows]


def update_blueprint_fields(bp_typeid: int, kind: str, **fields: Any) -> bool:
    """
    Частично обновляет запись чертежа.
    Разрешённые поля: me, te, max_runs, source, bpc_cost, quantity.
    Возвращает True, если запись существовала и была обновлена.
    """
    allowed = {"me", "te", "max_runs", "source", "bpc_cost", "quantity"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False

    set_clause = ", ".join(f"{k} = ?" for k in updates)
    values = [*updates.values(), bp_typeid, kind]
    with get_connection() as conn:
        cur = conn.execute(
            f"UPDATE blueprint SET {set_clause} WHERE bp_typeid = ? AND kind = ?",
            values,
        )
        return cur.rowcount > 0


def find_blueprint_references(bp_typeid: int, kind: str) -> Dict[str, List[int]]:
    """
    Находит ссылки на пользовательский чертёж:
      - plans: id планов, где этот чертёж - blueprint плана;
      - inventions: id планов, где чертёж участвует в инвенте (T1 или T2).
    Используется delete_blueprint для проверки перед удалением.
    """
    result: Dict[str, List[int]] = {"plans": [], "inventions": []}
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id FROM production_plan "
            "WHERE blueprint_bp_typeid = ? AND blueprint_kind = ?",
            (bp_typeid, kind),
        ).fetchall()
        result["plans"] = [r['id'] for r in rows]

        rows = conn.execute(
            "SELECT plan_id FROM plan_invention "
            "WHERE t1_bp_typeid = ? OR t2_bp_typeid = ?",
            (bp_typeid, bp_typeid),
        ).fetchall()
        result["inventions"] = [r['plan_id'] for r in rows]
    return result


def delete_blueprint(bp_typeid: int, kind: str, force: bool = False) -> bool:
    """
    Удаляет запись пользовательского чертежа.
    Если чертёж используется в планах (production_plan / plan_invention),
    удаление запрещено - бросается ValueError со списком планов.
    force=True удаляет принудительно (используй осознанно).
    """
    if not force:
        refs = find_blueprint_references(bp_typeid, kind)
        if refs["plans"] or refs["inventions"]:
            raise ValueError(
                f"Чертёж {bp_typeid} ({kind}) используется и не может быть удалён. "
                f"Планы: {refs['plans']}, инвент-планы: {refs['inventions']}. "
                f"Сначала удали или переназначь эти планы (или используй force=True)."
            )

    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM blueprint WHERE bp_typeid = ? AND kind = ?",
            (bp_typeid, kind),
        )
        return cur.rowcount > 0


def get_effective_blueprint(
        bp_typeid: int,
        kind: str,
        activity: str = ACTIVITY_MANUFACTURING,
) -> Optional[Dict[str, Any]]:
    """
    Собирает пользовательские параметры чертежа (ME/TE/runs/cost)
    вместе с SDE-данными активности (time_seconds, has_me, продукт).
    Используется core-слоем как единая точка получения данных чертежа.
    """
    with get_connection() as conn:
        row = conn.execute("""
            SELECT
                ubp.bp_typeid,
                ubp.kind,
                ubp.me,
                ubp.te,
                ubp.max_runs,
                ubp.source,
                ubp.bpc_cost,
                ubp.quantity,
                b.max_production_limit,
                a.time_seconds,
                a.has_me,
                p.product_typeid,
                p.quantity AS product_quantity
            FROM blueprint ubp
            JOIN blueprints b ON b.blueprint_typeid = ubp.bp_typeid
            LEFT JOIN blueprint_activities a
                ON a.blueprint_typeid = ubp.bp_typeid AND a.activity = ?
            LEFT JOIN blueprint_products p
                ON p.blueprint_typeid = ubp.bp_typeid AND p.activity = ?
            WHERE ubp.bp_typeid = ? AND ubp.kind = ?
        """, (activity, activity, bp_typeid, kind)).fetchone()
        return dict(row) if row else None


# ==========================================
# 6. Навыки инвента (таблица `invention_skills`)
# ==========================================

def get_invention_skill_bonus(t1_bp_typeid: int) -> float:
    """Возвращает skill_bonus для T1 чертежа (0.0, если записи нет)."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT skill_bonus FROM invention_skills WHERE t1_bp_typeid = ?",
            (t1_bp_typeid,),
        ).fetchone()
        return float(row['skill_bonus']) if row else 0.0


def set_invention_skill_bonus(t1_bp_typeid: int, skill_bonus: float) -> None:
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO invention_skills (t1_bp_typeid, skill_bonus)
            VALUES (?, ?)
            ON CONFLICT(t1_bp_typeid) DO UPDATE SET skill_bonus = excluded.skill_bonus
        """, (t1_bp_typeid, skill_bonus))


def list_invention_skills() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM invention_skills ORDER BY t1_bp_typeid"
        ).fetchall()
        return [dict(r) for r in rows]


# ==========================================
# 7. Настройки приложения (таблица `app_settings`)
# ==========================================

def get_app_settings() -> Dict[str, Any]:
    """Возвращает настройки (одна строка). Если строки нет — создаёт дефолтную."""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        if row:
            return dict(row)
        conn.execute("INSERT INTO app_settings (id) VALUES (1)")
        row = conn.execute("SELECT * FROM app_settings WHERE id = 1").fetchone()
        return dict(row)


def update_app_settings(
        sales_tax_percent: Optional[float] = None,
        broker_fee_percent: Optional[float] = None,
        structure_me_bonus_t1: Optional[float] = None,
        structure_me_bonus_upwell: Optional[float] = None,
        structure_me_bonus_t2: Optional[float] = None,
        structure_me_bonus_drones: Optional[float] = None,
        skills_implants_invention_bonus: Optional[float] = None,
) -> None:
    """Частично обновляет строку настроек (только переданные поля)."""
    fields = {
        "sales_tax_percent": sales_tax_percent,
        "broker_fee_percent": broker_fee_percent,
        "structure_me_bonus_t1": structure_me_bonus_t1,
        "structure_me_bonus_upwell": structure_me_bonus_upwell,
        "structure_me_bonus_t2": structure_me_bonus_t2,
        "structure_me_bonus_drones": structure_me_bonus_drones,
        "skills_implants_invention_bonus": skills_implants_invention_bonus,
    }
    updates = {k: v for k, v in fields.items() if v is not None}
    if not updates:
        return
    set_clause = ", ".join(f"{key} = ?" for key in updates)
    with get_connection() as conn:
        conn.execute(
            f"UPDATE app_settings SET {set_clause} WHERE id = 1",
            [*updates.values()],
        )


# ==========================================
# 7.1 Бонусы ME структур и навыки инвента
#     Ключ бонуса хранится в production_plan.structure_me_bonus_key,
#     проценты — в app_settings. Резолв ключ -> процент при расчёте.
# ==========================================

STRUCTURE_ME_BONUS_OPTIONS = (
    ("none", "None"),
    ("t1_ships", "Large and medium T1 ships & modules"),
    ("upwell", "Upwell structures, fuel & cap components"),
    ("t2_ships", "Large and medium T2 ships & components"),
    ("drones_ammo", "Drones & Ammo"),
)

VALID_STRUCTURE_BONUS_KEYS = tuple(key for key, _ in STRUCTURE_ME_BONUS_OPTIONS)

_STRUCTURE_BONUS_COLUMN = {
    "t1_ships": "structure_me_bonus_t1",
    "upwell": "structure_me_bonus_upwell",
    "t2_ships": "structure_me_bonus_t2",
    "drones_ammo": "structure_me_bonus_drones",
}


def validate_structure_bonus_key(key: Any) -> str:
    """Валидирует ключ бонуса структуры; ValueError при неизвестном ключе."""
    if not isinstance(key, str) or key not in VALID_STRUCTURE_BONUS_KEYS:
        raise ValueError(
            f"Недопустимый structure_me_bonus_key: {key!r}. "
            f"Ожидается одно из {VALID_STRUCTURE_BONUS_KEYS}"
        )
    return key


def resolve_structure_me_bonus(key: Optional[str]) -> float:
    """Процент ME-бонуса структуры по ключу плана (0.0 для 'none'/None)."""
    if not key or key == "none":
        return 0.0
    column = _STRUCTURE_BONUS_COLUMN.get(key)
    if column is None:
        raise ValueError(f"Неизвестный ключ structure_me_bonus: {key!r}")
    return float(get_app_settings().get(column, 0.0) or 0.0)


# ==========================================
# 7.5 Ставка за ран по активностям (run_costs)
#     run_price - линейная ставка за ОДИН ран активности (manufacturing /
#     invention / reaction) по предмету (рецепту) в конкретной локации.
#     Деньги линейны по ранам; упаковка в запуски на ставку не влияет.
#     location_key: сегодня всегда 'default'; будущие SCC/facility tax -
#     ключи по системам/регионам.
# ==========================================

def get_run_price(
        product_typeid: int,
        activity: str = "manufacturing",
        location_key: str = DEFAULT_LOCATION_KEY,
) -> float:
    """Ставка за один ран активности по предмету (0, если не задана)."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT run_price FROM run_costs "
            "WHERE typeid = ? AND activity = ? AND location_key = ?",
            (product_typeid, activity, location_key),
        ).fetchone()
        return float(row['run_price']) if row else 0.0


def has_run_price(
        product_typeid: int,
        activity: str = "manufacturing",
        location_key: str = DEFAULT_LOCATION_KEY,
) -> bool:
    """Есть ли строка цены рана для предмета (независимо от значения).

    Отличает «не задано» (нет строки → браузер «—») от «задано 0».
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM run_costs "
            "WHERE typeid = ? AND activity = ? AND location_key = ?",
            (product_typeid, activity, location_key),
        ).fetchone()
    return row is not None


def set_run_price(
        product_typeid: int,
        run_price: float,
        activity: str = "manufacturing",
        location_key: str = DEFAULT_LOCATION_KEY,
) -> None:
    """Устанавливает ставку за ран активности для предмета (в локации)."""
    if run_price < 0:
        raise ValueError("run_price must be >= 0")
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO run_costs (typeid, activity, location_key, run_price)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(typeid, activity, location_key) DO UPDATE SET
                run_price = excluded.run_price
        """, (product_typeid, activity, location_key, run_price))


def list_run_prices(location_key: str = DEFAULT_LOCATION_KEY) -> List[Dict[str, Any]]:
    """Все заданные ставки за ран (для отладки/UI)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM run_costs WHERE location_key = ? "
            "ORDER BY typeid, activity",
            (location_key,),
        ).fetchall()
        return [dict(r) for r in rows]


# ==========================================
# 7a. Браузер пользовательских записей
#     (страница Blueprints, Global-tree-plus)
# ==========================================

def list_blueprint_records_full() -> List[Dict[str, Any]]:
    """Все пользовательские записи (kind bpc/reaction) с контекстом браузера.

    Строка: параметры записи (me/te/max_runs/bpc_cost/quantity/source),
    продукт (typeid, имя), группа/категория (SDE-иерархия), параметры рецепта
    (has_me, time_seconds, product_quantity) и run_price из run_costs
    (manufacturing для bpc, reaction для reaction). Сортировка: категория →
    группа → имя. Запись без продуктовой строки в SDE даёт NULL-поля
    (UI показывает Unknown). kind='bpo' не включается.
    """
    kind_case = (
        "CASE b.kind WHEN 'reaction' THEN 'reaction' "
        "ELSE 'manufacturing' END"
    )
    with get_connection() as conn:
        rows = conn.execute(f"""
            SELECT b.bp_typeid, b.kind, b.me, b.te, b.max_runs,
                   b.source, b.bpc_cost, b.quantity,
                   p.product_typeid,
                   i.name_en AS product_name_en,
                   i.name_ru AS product_name_ru,
                   g.group_id, g.name AS group_name,
                   c.category_id, c.name AS category_name,
                   a.has_me, a.time_seconds,
                   p.quantity AS product_quantity,
                   rc.run_price
            FROM blueprint b
            LEFT JOIN blueprint_products p
                   ON p.blueprint_typeid = b.bp_typeid
                  AND p.activity = {kind_case}
            LEFT JOIN items i ON i.typeid = p.product_typeid
            LEFT JOIN item_groups g ON g.group_id = i.group_id
            LEFT JOIN item_categories c ON c.category_id = g.category_id
            LEFT JOIN blueprint_activities a
                   ON a.blueprint_typeid = b.bp_typeid
                  AND a.activity = {kind_case}
            LEFT JOIN run_costs rc
                   ON rc.typeid = p.product_typeid
                  AND rc.activity = {kind_case}
                  AND rc.location_key = ?
            WHERE b.kind IN ('bpc', 'reaction')
            ORDER BY c.name, g.name,
                     COALESCE(i.name_ru, i.name_en, ''), b.bp_typeid
        """, (DEFAULT_LOCATION_KEY,)).fetchall()
    return [dict(r) for r in rows]


def find_production_blueprints(product_typeid: int) -> List[Dict[str, Any]]:
    """Все чертежи, производящие предмет (manufacturing + reaction).

    Для диалога «Добавить BPC» и детекции мультипличности: если строк
    больше одной, UI обязан показать блок-предупреждения (концепция
    «1 БПЦ на предмет»). Сортировка: activity, blueprint_typeid.
    """
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT bp.blueprint_typeid, bp.activity,
                   bp.quantity AS product_quantity, bp.probability,
                   a.has_me, a.time_seconds,
                   i.name_en AS name_en, i.name_ru AS name_ru
            FROM blueprint_products bp
            LEFT JOIN blueprint_activities a
                   ON a.blueprint_typeid = bp.blueprint_typeid
                  AND a.activity = bp.activity
            LEFT JOIN items i ON i.typeid = bp.product_typeid
            WHERE bp.product_typeid = ?
            ORDER BY bp.activity, bp.blueprint_typeid
        """, (product_typeid,)).fetchall()
    return [dict(r) for r in rows]


def find_record_for_item(product_typeid: int) -> Optional[Dict[str, Any]]:
    """Существующая пользовательская запись, продукт которой — этот предмет.

    Для enforcement концепции «1 БПЦ на предмет»: если запись есть и
    пользователь создаёт ещё одну на этот предмет — блокировка с сообщением.
    """
    with get_connection() as conn:
        row = conn.execute("""
            SELECT b.bp_typeid, b.kind
            FROM blueprint b
            JOIN blueprint_products p ON p.blueprint_typeid = b.bp_typeid
            WHERE p.product_typeid = ? AND b.kind IN ('bpc', 'reaction')
            ORDER BY b.bp_typeid
            LIMIT 1
        """, (product_typeid,)).fetchone()
    return dict(row) if row else None


def find_producible_items(search_text: str, limit: int = 20) -> List[Dict[str, Any]]:
    """Производимые предметы (manufacturing/reaction) по части названия.

    Для поиска предмета в диалоге «Добавить BPC». При нескольких BP на
    предмет — несколько строк (по одной на BP); мультипличность в диалоге
    проверяется через find_production_blueprints.

    T2-продукты ИСКЛЮЧЕНЫ (гард, 16.12.2026): предмет, чей manufacturing-
    чертёж является продуктом инвент-строки, не является кандидатом на
    запись BPC — T2 BPC виртуален, производится инвентом внутри плана.
    """
    search = f"%{search_text.lower()}%"
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT DISTINCT i.typeid, i.name_en, i.name_ru,
                   bp.blueprint_typeid, bp.activity
            FROM items i
            JOIN blueprint_products bp ON bp.product_typeid = i.typeid
            WHERE bp.activity IN ('manufacturing', 'reaction')
              AND (LOWER(COALESCE(i.name_en, '')) LIKE ?
                   OR LOWER(COALESCE(i.name_ru, '')) LIKE ?)
              AND NOT EXISTS (
                  SELECT 1 FROM blueprint_products inv
                  WHERE inv.activity = 'invention'
                    AND inv.product_typeid = bp.blueprint_typeid
              )
            ORDER BY i.typeid, bp.activity, bp.blueprint_typeid
            LIMIT ?
        """, (search, search, limit)).fetchall()
    return [dict(r) for r in rows]


# ==========================================
# 8. План производства (production_plan)
# ==========================================

def create_production_plan(
        label: str,
        product_typeid: int,
        run_count: int,
        blueprint_bp_typeid: int,
        blueprint_kind: str,
        activity: str,
        structure_me_bonus_key: str = "none",
        runs_per_job: Optional[int] = None,
) -> int:
    """
    Создаёт план, возвращает его id.

    Объём плана выражается ТОЛЬКО через run_count = ЧИСЛО РАНОВ (ран — атом
    выхода/денег). Запуски (джобы) производны и выводятся потребителями через
    derive_plan_volume: jobs = ceil(run_count / runs_per_job). runs_per_job —
    ранов на один запуск (NULL = max_runs копии чертёжа).
    """
    if blueprint_kind not in VALID_BLUEPRINT_KINDS:
        raise ValueError(f"Invalid blueprint_kind: {blueprint_kind}. Expected one of {VALID_BLUEPRINT_KINDS}")
    if activity not in VALID_PLAN_ACTIVITIES:
        raise ValueError(f"Invalid plan activity: {activity}. Expected manufacturing or reaction")
    if run_count < 1:
        raise ValueError(f"run_count must be >= 1, got {run_count}")
    if runs_per_job is not None and runs_per_job < 1:
        raise ValueError(f"runs_per_job must be >= 1 or None, got {runs_per_job}")
    validate_structure_bonus_key(structure_me_bonus_key)

    with get_connection() as conn:
        cur = conn.execute("""
            INSERT INTO production_plan
                (label, product_typeid, run_count, runs_per_job,
                 blueprint_bp_typeid, blueprint_kind, activity,
                 structure_me_bonus_key)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (label, product_typeid, run_count, runs_per_job,
              blueprint_bp_typeid, blueprint_kind, activity,
              structure_me_bonus_key))
        return cur.lastrowid


def get_production_plan(plan_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM production_plan WHERE id = ?", (plan_id,)
        ).fetchone()
        return dict(row) if row else None


def get_active_plan() -> Optional[Dict[str, Any]]:
    """
    LEGACY (единоличный активный план). Используется переходным слоем
    GUI до Шага 8. Для пула используй get_pool_plans / set_plan_active.
    """
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM production_plan WHERE is_active = 1 LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def list_plans() -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM production_plan ORDER BY is_active DESC, created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

def update_production_plan(plan_id: int, **fields: Any) -> None:
    """
    Частично обновляет план производства по id.

    Разрешённые поля (whitelist):
        label, product_typeid, run_count, runs_per_job,
        blueprint_bp_typeid, blueprint_kind, activity, is_active,
        structure_me_bonus_key.

    Поведение:
        * неизвестное поле или пустое/невалидное значение -> ValueError;
        * плана с таким id нет -> KeyError;
        * нарушение ограничений БД (например, дубликат label) -> ValueError.

    Обновление атомарно: если хотя бы одно поле не проходит валидацию,
    ни одно поле не записывается. Возвращает None; успех подтверждается
    отсутствием исключения.
    """
    allowed = {
        "label", "product_typeid", "run_count", "runs_per_job",
        "blueprint_bp_typeid", "blueprint_kind", "activity", "is_active",
        "structure_me_bonus_key",
    }

    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(
            f"Недопустимые поля для обновления плана: {sorted(unknown)}. "
            f"Разрешены: {sorted(allowed)}"
        )
    if not fields:
        raise ValueError("Не передано ни одного поля для обновления.")

    updates: Dict[str, Any] = {}

    if "label" in fields:
        label = fields["label"]
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"label должен быть непустой строкой, получено {label!r}")
        updates["label"] = label.strip()

    if "product_typeid" in fields:
        value = fields["product_typeid"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"product_typeid должен быть целым >= 1, получено {value!r}")
        updates["product_typeid"] = value

    if "run_count" in fields:
        value = fields["run_count"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"run_count должен быть целым >= 1, получено {value!r}")
        updates["run_count"] = value

    if "runs_per_job" in fields:
        value = fields["runs_per_job"]
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(
                    f"runs_per_job должен быть целым >= 1 или None, получено {value!r}"
                )
        updates["runs_per_job"] = value

    if "blueprint_bp_typeid" in fields:
        value = fields["blueprint_bp_typeid"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"blueprint_bp_typeid должен быть целым >= 1, получено {value!r}")
        updates["blueprint_bp_typeid"] = value

    if "blueprint_kind" in fields:
        value = fields["blueprint_kind"]
        if value not in VALID_BLUEPRINT_KINDS:
            raise ValueError(
                f"Недопустимый blueprint_kind: {value!r}. "
                f"Ожидается одно из {VALID_BLUEPRINT_KINDS}"
            )
        updates["blueprint_kind"] = value

    if "activity" in fields:
        value = fields["activity"]
        if value not in VALID_PLAN_ACTIVITIES:
            raise ValueError(
                f"Недопустимый activity: {value!r}. "
                f"Ожидается одно из {VALID_PLAN_ACTIVITIES}"
            )
        updates["activity"] = value

    if "is_active" in fields:
        value = fields["is_active"]
        if isinstance(value, bool):
            updates["is_active"] = 1 if value else 0
        elif isinstance(value, int) and value in (0, 1):
            updates["is_active"] = value
        else:
            raise ValueError(f"is_active должен быть bool или 0/1, получено {value!r}")

    if "structure_me_bonus_key" in fields:
        updates["structure_me_bonus_key"] = validate_structure_bonus_key(
            fields["structure_me_bonus_key"])

    set_clause = ", ".join(f"{key} = ?" for key in updates)
    values = [*updates.values(), plan_id]

    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM production_plan WHERE id = ?", (plan_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"План с id={plan_id} не найден.")
        try:
            conn.execute(
                f"UPDATE production_plan SET {set_clause} WHERE id = ?", values
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                f"Не удалось обновить план {plan_id}: {exc}"
            ) from exc

# --- 8.1 Пул: is_active = «план включён в пул» (активных может быть много) ---

def set_plan_active(plan_id: int, active: bool) -> None:
    """
    Включает/выключает план в пуле производства.
    Семантика: is_active = «план участвует в aggregate_active_plans».
    Флагов может быть много; другие планы не затрагиваются.
    """
    with get_connection() as conn:
        conn.execute(
            "UPDATE production_plan SET is_active = ? WHERE id = ?",
            (1 if active else 0, plan_id),
        )


def get_pool_plans() -> List[Dict[str, Any]]:
    """Все планы, включённые в пул (is_active=1)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM production_plan WHERE is_active = 1 "
            "ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


# --- LEGACY: единоличный активный план (переходный слой GUI до Шага 8) ---

def set_active_plan(plan_id: int) -> None:
    """
    LEGACY: делает план единственным активным (снимает флаг со всех).
    Используется переходным слоем bpc_management.set_active_scenario.
    Новый код используй set_plan_active.
    """
    with get_connection() as conn:
        conn.execute("UPDATE production_plan SET is_active = 0")
        conn.execute("UPDATE production_plan SET is_active = 1 WHERE id = ?", (plan_id,))


def delete_production_plan(plan_id: int) -> bool:
    """Удаляет план; plan_strategy и plan_invention удаляются каскадно."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM production_plan WHERE id = ?", (plan_id,))
        return cur.rowcount > 0


# ==========================================
# 9. Стратегия плана (plan_strategy)
# ==========================================

def set_plan_strategy(plan_id: int, typeid: int, produce_self: bool) -> None:
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO plan_strategy (plan_id, typeid, produce_self)
            VALUES (?, ?, ?)
            ON CONFLICT(plan_id, typeid) DO UPDATE SET produce_self = excluded.produce_self
        """, (plan_id, typeid, 1 if produce_self else 0))


def get_plan_strategy(plan_id: int) -> Dict[int, bool]:
    """{typeid: produce_self} для плана."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT typeid, produce_self FROM plan_strategy WHERE plan_id = ?",
            (plan_id,),
        ).fetchall()
    return {r['typeid']: bool(r['produce_self']) for r in rows}


def clear_plan_strategy(plan_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM plan_strategy WHERE plan_id = ?", (plan_id,))


# ==========================================
# 10. Параметры инвеента (plan_invention)
# ==========================================

def save_plan_invention(plan_id: int, params: Dict[str, Any]) -> None:
    """
    Сохраняет/обновляет СТРУКТУРНЫЕ параметры инвеента для плана.
    params должен содержать ключи:
      t1_bp_typeid, datacore_a_typeid, datacore_a_qty,
      datacore_b_typeid, datacore_b_qty, decryptor_typeid (Optional),
      t2_bp_typeid, t2_product_typeid

    ЦЕН ранов здесь НЕ живут (решение №2, 16.12.2026): цена инвент-рана —
    свойство предмета run_costs(typeid=T1-продукт, activity='invention'),
    цена T2-manufacturing рана — run_costs(typeid=T2-продукт,
    activity='manufacturing'). Поля t1_bpc_runs / t1_invention_run_price /
    t2_manufacturing_run_price удалены из схемы (write-only / дубли).
    """
    required = {
        "t1_bp_typeid", "datacore_a_typeid", "datacore_a_qty",
        "datacore_b_typeid", "datacore_b_qty", "t2_bp_typeid", "t2_product_typeid",
    }
    missing = required - set(params.keys())
    if missing:
        raise ValueError(f"Отсутствуют параметры инвеента: {missing}")

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO plan_invention (
                plan_id, t1_bp_typeid,
                datacore_a_typeid, datacore_a_qty,
                datacore_b_typeid, datacore_b_qty,
                decryptor_typeid, t2_bp_typeid, t2_product_typeid
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(plan_id) DO UPDATE SET
                t1_bp_typeid = excluded.t1_bp_typeid,
                datacore_a_typeid = excluded.datacore_a_typeid,
                datacore_a_qty = excluded.datacore_a_qty,
                datacore_b_typeid = excluded.datacore_b_typeid,
                datacore_b_qty = excluded.datacore_b_qty,
                decryptor_typeid = excluded.decryptor_typeid,
                t2_bp_typeid = excluded.t2_bp_typeid,
                t2_product_typeid = excluded.t2_product_typeid
        """, (
            plan_id,
            params["t1_bp_typeid"],
            params["datacore_a_typeid"],
            params["datacore_a_qty"],
            params["datacore_b_typeid"],
            params["datacore_b_qty"],
            params.get("decryptor_typeid"),
            params["t2_bp_typeid"],
            params["t2_product_typeid"],
        ))


def get_plan_invention(plan_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM plan_invention WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        return dict(row) if row else None


# ==========================================
# 11. Пользовательские BPC: форматирование метки.
#     Legacy-чтение (create_user_bpc / list_user_bpcs_* /
#     get_user_bpc_by_label / find_identical_bpc / _bpc_entry_to_legacy)
#     удалено 16.12.2026 (правка №2: в редакторе убрано комбо BPC,
#     концепция «1 БПЦ на предмет»). Нативный API: get_blueprint_entry /
#     upsert_blueprint / find_record_for_item / blueprint_label.
# ==========================================

def blueprint_label(row: Dict[str, Any], product_typeid: Optional[int] = None) -> str:
    """
    Readable name built from the blueprint data (no label column):
        BPC Diium Core Defense Field Extender I (Runs: 40, ME: 10, TE: 20)
    """
    kind_label = {"bpo": "BPO", "bpc": "BPC", "reaction": "Reaction"}.get(
        str(row.get("kind", "")).lower(),
        str(row.get("kind", "?")).upper(),
    )
    if product_typeid is None:
        sde = get_blueprint_row(row["bp_typeid"])
        product_typeid = sde["product_typeid"] if sde else None
    product_name = get_item_name(product_typeid) if product_typeid \
        else f"Unknown ({row['bp_typeid']})"
    return (
        f"{kind_label} {product_name} "
        f"(Runs: {row.get('max_runs', '?')}, "
        f"ME: {row.get('me', '?')}, TE: {row.get('te', '?')})"
    )








# ==========================================
# 12. Страховка для оставшихся старых импортов
# ==========================================

def _deprecated_write(func_name: str):
    """Заглушка для функций старой схемы: бросает ошибку."""
    def stub(*args, **kwargs):
        raise NotImplementedError(
            f"Функция {func_name}() удалена при рефакторинге: старые таблицы "
            f"user_bpc/bpc_sources/production_scenarios больше не существуют. "
            f"Используй новые функции db_manager (upsert_blueprint, "
            f"create_production_plan и т.д.)."
        )
    stub.__name__ = func_name
    stub.__doc__ = "DEPRECATED. Заглушка переходного периода."
    return stub


def __getattr__(name: str):
    """
    Страховка: любое неизвестное старое имя импортируется как заглушка,
    бросющая понятную ошибку при вызове (импорт не падает).
    """
    if name.startswith("_"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return _deprecated_write(name)