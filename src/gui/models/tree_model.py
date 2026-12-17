from PySide6.QtCore import Qt, QAbstractItemModel, QModelIndex
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem
from typing import List, Dict, Any, Optional

from src.gui.theme import PALETTE


def _format_isd(value: Any) -> str:
    """Форматирует цену для отображения: '1,234,567'. Пусто — для None/отсутствия."""
    if value is None:
        return ""
    try:
        return f"{float(value):,.0f}"
    except (TypeError, ValueError):
        return ""


class TreeNode:
    """Вспомогательный класс для хранения данных узла в модели."""
    def __init__(self, data: Dict[str, Any], parent: Optional['TreeNode'] = None):
        self.data = data
        self.parent = parent
        self.children: List['TreeNode'] = []
        self.is_expanded = False # По умолчанию свернуто (покупаем)

    def row(self) -> int:
        if self.parent:
            return self.parent.children.index(self)
        return 0


class ProductionTreeModel(QAbstractItemModel):
    def __init__(self, headers: List[str], parent=None):
        super().__init__(parent)
        self.headers = headers
        self.root_node = TreeNode({"name": "Root"})
        self._expanded_state: Dict[int, bool] = {} # Храним состояние {typeid: expanded}

    def set_tree_data(self, tree_data: List[Dict[str, Any]]):
        """Загружает данные из дерева (список словарей) в модель."""
        self.beginResetModel()
        self.root_node.children.clear()

        def add_nodes(nodes: List[Dict[str, Any]], parent: TreeNode):
            for node_data in nodes:
                new_node = TreeNode(node_data, parent)
                # Восстанавливаем состояние из сохраненного словаря, если есть
                tid = node_data.get("typeid")
                if tid in self._expanded_state:
                    new_node.is_expanded = self._expanded_state[tid]

                parent.children.append(new_node)

                # Рекурсивно добавляем детей
                if node_data.get("children"):
                    add_nodes(node_data["children"], new_node)

        add_nodes(tree_data, self.root_node)
        self.endResetModel()

    def update_expanded_state(self, typeid: int, is_expanded: bool):
        """Обновляет сохраненное состояние раскрытия."""
        self._expanded_state[typeid] = is_expanded

    @staticmethod
    def _bpc_summary(data: Dict[str, Any],
                     expanded: bool = False) -> Optional[str]:
        """
        Сводка «как считается эта запись» для РАЗВЁРНУТОЙ ветки с
        пользовательской записью:
        - компонент: раны (джобы × ранов за джоб), ME/TE копии, цена рана;
        - реакция: раны + цена рана (у реакций нет ME/TE).

        Свёрнутая ветка показывает qty/цены как обычно — сводка только
        для развёрнутого варианта. Возвращает текст или None — узел не
        подходит (не развёрнут, нет записи).
        """
        if not expanded or not data.get("has_bpc_record"):
            return None
        run_price = data.get("run_price") or 0.0
        if data.get("activity") == "reaction":
            runs = data.get("actual_runs") or 0
            return f"{runs} runs; {run_price:,.0f} ISK/run"
        if not data.get("has_own_bp"):
            return None
        jobs = data.get("jobs_needed") or 0
        runs = data.get("actual_runs") or 0
        max_runs = data.get("max_runs") or 1
        me = data.get("me") or 0
        te = data.get("te") or 0
        parts = [
            f"{runs} runs = {jobs} jobs × {max_runs}",
            f"ME {me}, TE {te}",
            f"{run_price:,.0f} ISK/run",
        ]
        return "; ".join(parts)

    def set_live_expanded(self, typeid: int, expanded: bool) -> None:
        """
        Живое состояние раскрытия узла (от него зависит вариант отображения:
        сводка BPC vs qty/цены) + перерисовка строки. Вызывается из
        обработчика toggling в редакторе.
        """
        self._expanded_state[typeid] = expanded
        node = self._find_live_node(typeid)
        if node is None:
            return
        node.is_expanded = expanded
        for col in range(self.columnCount(QModelIndex())):
            idx = self.index(node.row(), col, self._index_of(node))
            if idx.isValid():
                self.dataChanged.emit(
                    idx, idx, [Qt.DisplayRole, Qt.ForegroundRole])

    def _find_live_node(self, typeid: int) -> Optional['TreeNode']:
        """Живой TreeNode по typeid (в текущем дереве)."""
        def walk(node: 'TreeNode') -> Optional['TreeNode']:
            for child in node.children:
                if child.data.get("typeid") == typeid:
                    return child
                found = walk(child)
                if found is not None:
                    return found
            return None
        return walk(self.root_node)

    def _index_of(self, node: 'TreeNode') -> QModelIndex:
        """QModelIndex узла (через цепочку родителей)."""
        if node.parent is None or node.parent is self.root_node:
            return self.index(node.row(), 0, QModelIndex())
        return self.index(node.row(), 0, self._index_of(node.parent))

    # --- Обязательные методы для QAbstractItemModel ---

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()

        parent_node = self.node_from_index(parent)
        if parent_node and row < len(parent_node.children):
            return self.createIndex(row, column, parent_node.children[row])
        return QModelIndex()

    def parent(self, index: QModelIndex) -> QModelIndex:
        if not index.isValid():
            return QModelIndex()

        child_node = self.node_from_index(index)
        parent_node = child_node.parent

        if parent_node == self.root_node or parent_node is None:
            return QModelIndex()

        return self.createIndex(parent_node.row(), 0, parent_node)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.column() > 0:
            return 0
        node = self.node_from_index(parent)
        return len(node.children) if node else 0

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return len(self.headers)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None

        node = self.node_from_index(index)
        col = index.column()
        # Вариант отображения — по ЖИВОМУ состоянию ветки: развёрнута +
        # есть запись BPC → сводка; иначе qty/цены как обычно.
        summary = self._bpc_summary(node.data, expanded=node.is_expanded)

        if role == Qt.DisplayRole or role == Qt.UserRole:
            if col == 0:
                name = node.data.get("name", "Unknown")
                # Произведённый компонент с записью BPC: имя + сводка
                # расчёта в скобках (qty/цены скрыты — см. ниже).
                return f"{name} ({summary})" if summary else name
            # qty и цены скрыты для произведённых компонентов с записью BPC
            if summary:
                return ""
            if col == 1:
                return node.data.get("qty", 0)
            elif col == 2:
                # Buy price: стоимость закупки количества (min_sell × qty)
                return _format_isd(node.data.get("buy_price"))
            elif col == 3:
                # Sell price: выручка при продаже количества (max_buy × qty)
                return _format_isd(node.data.get("sell_price"))
            elif col == 4:
                # Produce price: себестоимость производства количества сырьём
                return _format_isd(node.data.get("produce_price"))
            return ""

        if role == Qt.ForegroundRole and col == 0 and summary:
            # Цвет имени = конвенция «есть запись»: компоненты — синий,
            # реакции — AccentColorReaction (17.12.2026).
            if node.data.get("activity") == "reaction":
                return QColor(PALETTE["AccentColorReaction"])
            return QColor(PALETTE["AccentColorBlue"])

        if role == Qt.UserRole + 1:
            # Маркер для FlowingTextDelegate: ячейка со сводкой растягивается
            # на весь ряд (текст длиннее колонки; остальные колонки у таких
            # узлов пусты). Только первая колонка.
            return summary if (col == 0 and summary) else None

        if role == Qt.TextAlignmentRole:
            if col > 0:
                return Qt.AlignRight | Qt.AlignVCenter
            return Qt.AlignLeft | Qt.AlignVCenter

        return None

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole) -> Any:
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.headers[section]
        return None

    def node_from_index(self, index: QModelIndex) -> Optional[TreeNode]:
        if index.isValid():
            return index.internalPointer()
        return self.root_node


class FlowingTextDelegate(QStyledItemDelegate):
    """
    Текст первой колонки идёт дальше по строке (для ячеек со сводкой BPC:
    маркер UserRole+1). Сводка длиннее колонки Item, а последующие колонки
    у таких узлов пусты — текст рисуется до края viewport, не обрезаясь
    на границе колонки.
    """

    def paint(self, painter, option, index):
        if index.column() == 0 and index.data(Qt.UserRole + 1):
            view = self.parent()
            if view is not None:
                opt = QStyleOptionViewItem(option)
                self.initStyleOption(opt, index)
                # Растянуть rect до правого края viewport (весь ряд).
                opt.rect.setWidth(
                    view.viewport().width() - opt.rect.left())
                super().paint(painter, opt, index)
                return
        super().paint(painter, option, index)