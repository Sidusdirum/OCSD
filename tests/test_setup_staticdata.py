"""Фильтр published при импорте SDE (фикс 17.12.2026).

Баг: nepublished-записи дампа попадали в БД — в частности, два рецепта
на одну реакцию (корень гарда «несколько BP на реакцию»,
7_Global_tree.md §4). Фикс: load_types грузит только предметы
с published=true; load_blueprints — только чертежи published-предметов
(вместе с чертежом не попадают его activities/reactions/materials/
products). Synthetic-мир, без обращения к data/.
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import scripts.setup_staticdata as staticdata

SCHEMA = """
CREATE TABLE items (
    typeid INTEGER PRIMARY KEY,
    name_en TEXT, name_ru TEXT, group_id INTEGER
);
CREATE TABLE blueprints (
    blueprint_typeid INTEGER PRIMARY KEY, max_production_limit INTEGER
);
CREATE TABLE blueprint_activities (
    blueprint_typeid INTEGER, activity TEXT,
    time_seconds REAL, has_me INTEGER
);
CREATE TABLE blueprint_materials (
    blueprint_typeid INTEGER, activity TEXT,
    material_typeid INTEGER, quantity REAL
);
CREATE TABLE blueprint_products (
    blueprint_typeid INTEGER, activity TEXT,
    product_typeid INTEGER, quantity INTEGER, probability REAL
);
"""


def _item(tid, name_en, name_ru, published):
    d = {"_key": tid, "name": {"en": name_en, "ru": name_ru}, "groupID": 1}
    if published is not None:
        d["published"] = published
    return d


def _bp(tid, activity, product_tid, product_qty=1, prob=None):
    products = [{"typeID": product_tid, "quantity": product_qty}]
    if prob is not None:
        products[0]["probability"] = prob
    return {
        "blueprintTypeID": tid,
        "maxProductionLimit": None,
        "activities": {
            activity: {
                "time": 60.0,
                "materials": [{"typeID": 111, "quantity": 5.0}],
                "products": products,
            }
        },
    }


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """Synthetic SDE-мир: 100/300 published, 200 nepublished,
    400 — без поля published. Чертежи: 100 (mfg), 200 (reaction —
    nepublished, модель бага «2 рецепта на 1 реакцию»), 300 (mfg)."""
    types_path = tmp_path / "types.jsonl"
    types_path.write_text("\n".join([
        json.dumps(_item(100, "Pub A", "Паб А", True)),
        json.dumps(_item(200, "Unpub B", "Анпаб Б", False)),
        json.dumps(_item(300, "Pub C", "Паб Ц", True)),
        json.dumps(_item(400, "No Field", "Без поля", None)),
    ]), encoding="utf-8")

    bps_path = tmp_path / "blueprints.jsonl"
    bps_path.write_text("\n".join([
        json.dumps(_bp(100, "manufacturing", 500, 1)),
        json.dumps(_bp(200, "reaction", 333, 10)),
        json.dumps(_bp(300, "manufacturing", 600, 1)),
    ]), encoding="utf-8")

    monkeypatch.setattr(staticdata, "TYPES_JSONL", types_path)
    monkeypatch.setattr(staticdata, "BLUEPRINTS_JSONL", bps_path)

    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    yield conn
    conn.close()


def test_unpublished_items_skipped(world):
    stats = staticdata.load_types(world)
    items = {row[0] for row in world.execute("SELECT typeid FROM items")}
    # published=true — грузятся; false и без поля — пропуск
    assert items == {100, 300}
    assert stats["unpublished"] == 2
    assert stats["loaded"] == 2


def test_unpublished_blueprint_skipped(world):
    """Чертёж nepublished-предмета не попадает в БД целиком — вместе с
    reaction-активностью (корень бага «2 рецепта на 1 реакцию»)."""
    staticdata.load_types(world)
    staticdata.load_blueprints(world)

    bps = {row[0] for row in
           world.execute("SELECT blueprint_typeid FROM blueprints")}
    assert bps == {100, 300}          # 200 — nepublished, пропуск

    acts = {tuple(row) for row in world.execute(
        "SELECT blueprint_typeid, activity FROM blueprint_activities")}
    assert acts == {(100, "manufacturing"), (300, "manufacturing")}

    # продукт реакции 333 и её чертёж-источник 200 отсутствуют
    prods = {row[0] for row in world.execute(
        "SELECT product_typeid FROM blueprint_products")}
    assert 333 not in prods
    mats = {row[0] for row in world.execute(
        "SELECT DISTINCT blueprint_typeid FROM blueprint_materials")}
    assert 200 not in mats


def test_published_blueprint_full_load(world):
    staticdata.load_types(world)
    stats = staticdata.load_blueprints(world)
    assert stats["bps_loaded"] == 2
    assert stats["unpublished_skipped"] == 1

    mats = {tuple(row) for row in world.execute(
        "SELECT blueprint_typeid, material_typeid, quantity "
        "FROM blueprint_materials")}
    assert mats == {(100, 111, 5.0), (300, 111, 5.0)}

    prods = {tuple(row) for row in world.execute(
        "SELECT blueprint_typeid, product_typeid, quantity "
        "FROM blueprint_products")}
    assert prods == {(100, 500, 1), (300, 600, 1)}


def test_blueprints_require_types_first(world):
    """Пустая таблица items (нарушен порядок) -> RuntimeError, а не
    молчаливая загрузка всех чертежей."""
    with pytest.raises(RuntimeError, match="load_types"):
        staticdata.load_blueprints(world)