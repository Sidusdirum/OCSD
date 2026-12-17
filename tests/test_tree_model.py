"""Юнит-тесты отображенной логики ProductionTreeModel (offscreen).

Сводка BPC для произведённых компонентов с записью: раны (джобы × ранов
за джоб), ME/TE копии, цена рана. Проверка условий показа (produced /
has_own_bp / has_bpc_record). QApplication не требуется (статический
хелпер + импорт QColor).
"""
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.gui.models.tree_model import ProductionTreeModel


def _node(**over):
    data = {
        "name": "Comp", "produce": True, "has_own_bp": True,
        "has_bpc_record": True, "jobs_needed": 3, "actual_runs": 60,
        "max_runs": 20, "me": 5, "te": 20, "run_price": 50000.0,
        "qty": 600, "children": [],
    }
    data.update(over)
    return data


def test_bpc_summary_format():
    # сводка только для РАЗВЁРНУТОЙ ветки (производим + есть запись BPC)
    summary = ProductionTreeModel._bpc_summary(_node(), expanded=True)
    assert summary == ("60 runs = 3 jobs × 20; ME 5, TE 20; "
                       "50,000 ISK/run")


def test_bpc_summary_zero_run_price():
    summary = ProductionTreeModel._bpc_summary(
        _node(run_price=0.0), expanded=True)
    assert summary.endswith("0 ISK/run")


def test_bpc_summary_conditions():
    # свёрнутая ветка — qty/цены как обычно, сводки нет
    assert ProductionTreeModel._bpc_summary(_node(), expanded=False) is None
    # нет своего BP (реакция / закупной лист) — сводки нет
    assert ProductionTreeModel._bpc_summary(
        _node(has_own_bp=False), expanded=True) is None
    # нет записи BPC в базе — сводки нет
    assert ProductionTreeModel._bpc_summary(
        _node(has_bpc_record=False), expanded=True) is None
    # поля отсутствуют (дефолтные узлы) — сводки нет
    assert ProductionTreeModel._bpc_summary({}, expanded=True) is None


def test_bpc_summary_reaction():
    """Сводка реакции: раны + цена рана (ME/TE у реакций нет)."""
    rxn = {
        "produce": True, "activity": "reaction", "has_bpc_record": True,
        "actual_runs": 5, "jobs_needed": 5, "run_price": 12.0,
    }
    assert ProductionTreeModel._bpc_summary(rxn, expanded=True) == \
        "5 runs; 12 ISK/run"
    # нет записи реакции — сводки нет
    assert ProductionTreeModel._bpc_summary(
        {**rxn, "has_bpc_record": False}, expanded=True) is None
    # свёрнутая ветка — сводки нет
    assert ProductionTreeModel._bpc_summary(rxn, expanded=False) is None