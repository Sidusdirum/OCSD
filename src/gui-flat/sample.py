# Шаблон новой версии UI адаптированный к глобальному неттингу пула производства.

import sys
from pathlib import Path
from collections import deque, defaultdict
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QStackedWidget, QTreeWidget, QTreeWidgetItem,
    QLineEdit, QFrame, QScrollArea, QComboBox, QSpinBox, QHeaderView
)
from PySide6.QtGui import QColor, QBrush, QFont, QFontDatabase
from PySide6.QtCore import Qt

# ============================ DATA ============================
COMPONENTS = {
    'Auto-Integrity Preservation Seal': {
        'bom': [
            ('Reinforced Carbon Fiber', 3),
            ('Supertensile Plastics', 2),
        ],
    },
    'Reinforced Carbon Fiber': {
        'bom': [
            ('Unit alfa', 2),
            ('Unit beta', 1),
        ],
    },
    'Supertensile Plastics': {'bom': []},
    'Unit alfa': {'bom': []},
    'Unit beta': {'bom': []},
    'Megacyte': {'bom': []},
    'Zydrine': {'bom': []},
    'Test Cultures': {'bom': []},
    'Nocxium': {'bom': []},
    'Tritanium': {'bom': []},
    'Polymers endorfine': {'bom': []},
    'Datacore A': {'bom': []},
    'Datacore B': {'bom': []},
    'Datacore C': {'bom': []},
}

PLANS = {
    'Gila': {
        'qty': 5,
        'invent': {
            'attempts_per_unit': 1,
            'bom': [('Datacore A', 2), ('Datacore B', 1)],
        },
        'bom': [
            ('Megacyte', 100),
            ('Auto-Integrity Preservation Seal', 2),
            ('Zydrine', 50),
            ('Test Cultures', 1),
        ],
    },
    'Providence': {
        'qty': 3,
        'invent': {
            'attempts_per_unit': 1,
            'bom': [('Datacore A', 2), ('Datacore C', 1)],
        },
        'bom': [
            ('Nocxium', 200),
            ('Tritanium', 1000),
            ('Auto-Integrity Preservation Seal', 1),
            ('Zydrine', 30),
            ('Polymers endorfine', 2),
        ],
    },
    'Ultranovohudonosor plazma II': {
        'qty': 2,
        'bom': [
            ('Zydrine', 40),
            ('Polymers endorfine', 3),
            ('Test Cultures', 2),
        ],
    },
}

INVENTORY = {
    'Megacyte': 200, 'Zydrine': 500, 'Test Cultures': 20,
    'Tritanium': 2000, 'Unit alfa': 100, 'Unit beta': 50,
    'Polymers endorfine': 15, 'Supertensile Plastics': 0,
    'Auto-Integrity Preservation Seal': 0, 'Reinforced Carbon Fiber': 0,
    'Nocxium': 0,
    'Datacore A': 0, 'Datacore B': 2, 'Datacore C': 0,
}


# ============================ CORE ============================
def compute_all(plans, components, inventory):
    all_bom = {**components}
    for pname, plan in plans.items():
        all_bom[pname] = {'bom': plan['bom']}

    gross = {}
    invent_materials = set()

    def walk(plan_name, nodes, mult, is_invent=False):
        for name, qpp in nodes:
            total = qpp * mult
            gross.setdefault(name, {'total': 0, 'by_plan': {}})
            gross[name]['total'] += total
            gross[name]['by_plan'][plan_name] = \
                gross[name]['by_plan'].get(plan_name, 0) + total
            if is_invent:
                invent_materials.add(name)
            walk(plan_name, all_bom.get(name, {}).get('bom', []),
                 total, is_invent)

    for pname, plan in plans.items():
        walk(pname, plan['bom'], plan['qty'], is_invent=False)
        if 'invent' in plan:
            inv = plan['invent']
            attempts = plan['qty'] * inv.get('attempts_per_unit', 1)
            walk(pname, inv['bom'], attempts, is_invent=True)

    levels = {}
    q = deque()
    for pname in plans:
        levels[pname] = 0
        q.append(pname)
    while q:
        comp = q.popleft()
        lvl = levels[comp]
        for child, _ in all_bom.get(comp, {}).get('bom', []):
            if child not in levels or levels[child] > lvl + 1:
                levels[child] = lvl + 1
                q.append(child)
        if comp in plans and 'invent' in plans[comp]:
            for child, _ in plans[comp]['invent']['bom']:
                if child not in levels or levels[child] > lvl + 1:
                    levels[child] = lvl + 1
                    q.append(child)

    net_buy = {}
    net_produce = {}
    details = {}
    parent_gross = {}
    invent_attempts = {}

    max_lvl = max(levels.values()) if levels else 0
    for lvl in range(0, max_lvl + 1):
        for comp in [c for c, l in levels.items() if l == lvl]:
            if lvl == 0:
                gross_qty = plans[comp]['qty']
            else:
                gross_qty = parent_gross.get(comp, 0)

            inv = inventory.get(comp, 0)
            used = min(gross_qty, inv)
            net = gross_qty - used

            has_bom = bool(components.get(comp, {}).get('bom'))
            if lvl == 0:
                ctype = 'изделие'
            elif has_bom:
                ctype = 'комплектующее'
            else:
                ctype = 'сырьё'

            structural_by_plan = gross.get(comp, {}).get('by_plan', {})
            details[comp] = {
                'level': lvl, 'type': ctype,
                'gross': gross_qty, 'used_inv': used, 'net': net,
                'is_shared': len(structural_by_plan) > 1,
                'by_plan': structural_by_plan,
                'structural_total': gross.get(comp, {}).get('total', 0),
                'used_in_invent': comp in invent_materials,
            }

            if net > 0:
                if ctype == 'сырьё':
                    net_buy[comp] = net
                else:
                    net_produce[comp] = net

                if lvl == 0:
                    for child, qpp in plans[comp]['bom']:
                        parent_gross[child] = \
                            parent_gross.get(child, 0) + net * qpp
                    if 'invent' in plans[comp]:
                        inv_obj = plans[comp]['invent']
                        attempts = net * inv_obj.get('attempts_per_unit', 1)
                        invent_attempts[comp] = attempts
                        for child, qpp in inv_obj['bom']:
                            parent_gross[child] = \
                                parent_gross.get(child, 0) + qpp * attempts
                else:
                    for child, qpp in components.get(comp, {}).get('bom', []):
                        parent_gross[child] = \
                            parent_gross.get(child, 0) + net * qpp

    return {
        'gross': gross, 'net_buy': net_buy,
        'net_produce': net_produce, 'details': details,
        'invent_attempts': invent_attempts,
        'invent_materials': invent_materials,
    }


RESULT = compute_all(PLANS, COMPONENTS, INVENTORY)


# ============================ FONTS ============================
def find_fonts_dir():
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "assets" / "fonts",
        Path.cwd() / "assets" / "fonts",
        Path("/assets/fonts"),
        ]
    for c in candidates:
        if (c / "OpenMono-Regular.ttf").exists():
            return c
    return candidates[0]


def load_app_fonts():
    fonts_dir = find_fonts_dir()
    files = {
        'regular': 'OpenMono-Regular.ttf',
        'bold': 'OpenMono-Bold.ttf',
        'black': 'OpenMono-Black.ttf',
        'cond': 'OpenMono-ExtraCondensed.ttf',
    }
    families = {}
    for key, fname in files.items():
        path = fonts_dir / fname
        if not path.exists():
            print(f"[font] WARN: не найден {path}", file=sys.stderr)
            continue
        fid = QFontDatabase.addApplicationFont(str(path))
        if fid == -1:
            print(f"[font] WARN: не удалось загрузить {path}", file=sys.stderr)
            continue
        fams = QFontDatabase.applicationFontFamilies(fid)
        if fams:
            families[key] = fams[0]

    valid_fams = [f for f in families.values() if f]
    same_family = len(set(valid_fams)) == 1 if valid_fams else False

    def find_style(fam, hint):
        try:
            styles = QFontDatabase.styles(fam)
        except Exception:
            styles = []
        hint_clean = hint.replace(" ", "").lower()
        for s in styles:
            if hint_clean in s.replace(" ", "").lower():
                return s
        return None

    def make(key, pt, weight=None, stretch=None, style_hint=None):
        fam = families.get(key) or families.get('regular') or "Segoe UI"
        f = QFont(fam)
        f.setPointSize(pt)
        if same_family:
            st = find_style(fam, style_hint) if style_hint else None
            if st:
                f.setStyleName(st)
            else:
                if weight is not None:
                    f.setWeight(weight)
                if stretch is not None:
                    f.setStretch(stretch)
        return f

    W = QFont.Weight
    S = QFont.Stretch

    return {
        'regular': make('regular', 10, weight=W.Normal, stretch=S.Unstretched,
                        style_hint='Regular'),
        'bold': make('bold', 12, weight=W.Bold, style_hint='Bold'),
        'black': make('black', 16, weight=W.Black, style_hint='Black'),
        'cond': make('cond', 10, stretch=S.ExtraCondensed,
                     style_hint='ExtraCondensed'),
    }


FONTS = None


# ============================ STYLE ============================
STYLESHEET = """
QMainWindow, QWidget { background: #1a1a1a; color: #e0e0e0; }
QLabel { color: #e0e0e0; }
QLabel#header { color: #ffffff; }
QLabel#title  { color: #ffffff; }
QLabel#subtitle { color: #909090; }
QPushButton { background: #303030; border: 1px solid #4a4a4a;
              padding: 6px 14px; border-radius: 4px; color: #e0e0e0; }
QPushButton:hover { background: #404040; }
QPushButton#tab { background: transparent; border: none; padding: 10px 24px;
                  border-bottom: 2px solid transparent; color: #808080; }
QPushButton#tab:checked { color: #ffffff; border-bottom: 2px solid #5a8fd0; }
QTreeWidget { background: #222222; border: 1px solid #3a3a3a;
              border-radius: 4px; }
QTreeWidget::item { padding: 6px; }
QTreeWidget::item:selected { background: #2a4a6a; }
QHeaderView::section { background: #282828; color: #c0c0c0; padding: 6px;
                       border: none; border-bottom: 1px solid #3a3a3a; }
QLineEdit { background: #282828; border: 1px solid #4a4a4a;
            padding: 6px; border-radius: 4px; color: #e0e0e0; }
QComboBox { background: #282828; border: 1px solid #4a4a4a;
            padding: 6px; border-radius: 4px; color: #e0e0e0; }
QComboBox::drop-down { border: none; }
QComboBox QAbstractItemView { background: #282828; color: #e0e0e0;
                              selection-background-color: #2a4a6a; }
QSpinBox { background: #282828; border: 1px solid #4a4a4a;
           padding: 4px; border-radius: 4px; color: #e0e0e0; }
QScrollArea { border: none; }
"""


# ============================ DEMAND SCREEN ============================
class DemandScreen(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.mode = 'products'

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("ПОТРЕБНОСТЬ ПО ВСЕМ ПЛАНАМ")
        title.setObjectName("header")
        if FONTS:
            title.setFont(FONTS['black'])
        header.addWidget(title)
        header.addStretch()
        layout.addLayout(header)

        tabs = QHBoxLayout()
        tabs.setSpacing(0)
        self.tab_products = QPushButton("ИЗДЕЛИЯ")
        self.tab_products.setObjectName("tab"); self.tab_products.setCheckable(True)
        self.tab_products.clicked.connect(lambda: self._switch('products'))
        tabs.addWidget(self.tab_products)

        self.tab_invent = QPushButton("ИНВЕНТ")
        self.tab_invent.setObjectName("tab"); self.tab_invent.setCheckable(True)
        self.tab_invent.clicked.connect(lambda: self._switch('invent'))
        tabs.addWidget(self.tab_invent)

        self.tab_components = QPushButton("КОМПЛЕКТУЮЩИЕ")
        self.tab_components.setObjectName("tab"); self.tab_components.setCheckable(True)
        self.tab_components.clicked.connect(lambda: self._switch('components'))
        tabs.addWidget(self.tab_components)

        self.tab_buy = QPushButton("ЗАКУПКА")
        self.tab_buy.setObjectName("tab"); self.tab_buy.setCheckable(True)
        self.tab_buy.clicked.connect(lambda: self._switch('buy'))
        tabs.addWidget(self.tab_buy)

        if FONTS:
            for btn in (self.tab_products, self.tab_invent,
                        self.tab_components, self.tab_buy):
                btn.setFont(FONTS['bold'])

        tabs.addStretch()
        layout.addLayout(tabs)

        self.stats = QLabel()
        self.stats.setObjectName("subtitle")
        layout.addWidget(self.stats)

        self.filters_widget = QWidget()
        filters = QHBoxLayout(self.filters_widget)
        filters.setContentsMargins(0, 0, 0, 0)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск...")
        self.search.textChanged.connect(self.refresh)
        filters.addWidget(self.search)

        self.plan_filter = QComboBox()
        self.plan_filter.addItem("Все планы")
        for pn in PLANS:
            self.plan_filter.addItem(pn)
        self.plan_filter.setMaximumWidth(320)
        self.plan_filter.currentTextChanged.connect(self.refresh)
        filters.addWidget(self.plan_filter)

        self.shared_filter = QComboBox()
        self.shared_filter.addItems(["Все", "Только общие"])
        self.shared_filter.currentTextChanged.connect(self.refresh)
        filters.addWidget(self.shared_filter)

        filters.addStretch()
        layout.addWidget(self.filters_widget)

        self.content_stack = QStackedWidget()
        layout.addWidget(self.content_stack)

        products_page = QWidget()
        p_layout = QVBoxLayout(products_page)
        p_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        self.cards_widget = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_widget)
        self.cards_layout.setSpacing(12)
        self.cards_scroll.setWidget(self.cards_widget)
        p_layout.addWidget(self.cards_scroll)
        self.content_stack.addWidget(products_page)

        self.tree = QTreeWidget()
        self.tree.setUniformRowHeights(True)
        if FONTS:
            self.tree.setFont(FONTS['cond'])
            self.tree.header().setFont(FONTS['cond'])
        self.content_stack.addWidget(self.tree)

        self.set_mode('products')

    def set_mode(self, mode):
        self.mode = mode
        self.tab_products.setChecked(mode == 'products')
        self.tab_invent.setChecked(mode == 'invent')
        self.tab_components.setChecked(mode == 'components')
        self.tab_buy.setChecked(mode == 'buy')
        self.filters_widget.setVisible(mode != 'products')
        self.content_stack.setCurrentIndex(0 if mode == 'products' else 1)
        self.populate()

    def _switch(self, mode):
        self.set_mode(mode)

    def populate(self):
        if self.mode == 'products':
            self._populate_products()
        elif self.mode == 'invent':
            self._populate_invent()
            self.refresh()
        elif self.mode == 'components':
            self._populate_components()
            self.refresh()
        else:
            self._populate_buy()
            self.refresh()
        self.update_stats()

    # ---------- products ----------
    def _populate_products(self):
        while self.cards_layout.count():
            it = self.cards_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for pn, plan in PLANS.items():
            self.cards_layout.addWidget(self._plan_card(pn, plan))
        self.cards_layout.addStretch()

    def _plan_card(self, plan_name, plan):
        f = QFrame()
        f.setStyleSheet("QFrame { background: #262626; border: 1px solid #3a3a3a;"
                        " border-radius: 6px; }")
        l = QHBoxLayout(f)
        l.setContentsMargins(16, 12, 16, 12)

        info = QVBoxLayout()

        # Кликабельное название изделия (наследует Regular 10pt)
        t = QLabel(plan_name)
        t.setObjectName("title")
        t.setStyleSheet(
            "QLabel { color: #ffffff; }"
            "QLabel:hover { color: #5a8fd0; }"
        )
        t.setCursor(Qt.PointingHandCursor)
        t.setToolTip("Открыть план")
        t.mousePressEvent = (
            lambda event, p=plan_name: self.main.show_editor(p)
            if event.button() == Qt.LeftButton else None
        )
        info.addWidget(t)

        d = RESULT['details'].get(plan_name, {})
        shared = [n for n, dd in RESULT['details'].items()
                  if dd['is_shared'] and plan_name in dd['by_plan']]
        comp_count = self._count(plan['bom'])

        sub_text = (f"{plan['qty']} шт  ·  произвести: "
                    f"{d.get('net', plan['qty'])}  ·  компонентов: {comp_count}")

        if 'invent' in plan:
            attempts = RESULT['invent_attempts'].get(plan_name, 0)
            if attempts > 0:
                sub_text += f"  ·  ⚗ инвент: {attempts} попыток"
            else:
                sub_text += "  ·  ⚗ инвент: не требуется"

        if shared:
            shared_str = ", ".join(shared[:2])
            if len(shared) > 2:
                shared_str += f" (+{len(shared) - 2})"
            sub_text += f"  ·  общих: {shared_str}"

        sub = QLabel(sub_text)
        sub.setObjectName("subtitle")
        if FONTS:
            sub.setFont(FONTS['cond'])
        if shared:
            sub.setToolTip("Общие с другими планами: " + ", ".join(shared))
        info.addWidget(sub)

        l.addLayout(info)
        l.addStretch()
        return f

    def _count(self, nodes):
        c = 0
        for name, _ in nodes:
            c += 1
            c += self._count(COMPONENTS.get(name, {}).get('bom', []))
        return c

    # ---------- invent ----------
    def _populate_invent(self):
        self.tree.clear()
        self.tree.setHeaderLabels(["Инвент", "Попыток", "Компонент", "В плане"])
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)

        for pname, attempts in RESULT['invent_attempts'].items():
            plan = PLANS[pname]
            inv_bom = plan['invent']['bom']

            parent = QTreeWidgetItem(self.tree)
            parent.setText(0, pname)
            parent.setText(1, str(attempts))
            parent.setForeground(0, QBrush(QColor("#ffd080")))
            parent._name = pname
            parent._is_shared = False
            parent._by_plan = {pname: 1}
            parent._is_group = False

            for comp_name, qpp in inv_bom:
                in_plan = qpp * attempts
                d = RESULT['details'].get(comp_name, {})
                global_net = d.get('net', 0)
                is_shared = d.get('is_shared', False)

                it = QTreeWidgetItem(parent)
                it.setText(2, comp_name + ("  ●" if is_shared else ""))
                it.setText(3, str(in_plan))

                tt = (f"{comp_name}\n"
                      f"В этом плане: {in_plan}\n"
                      f"Всего по планам: {d.get('gross', in_plan)}\n"
                      f"На складе: {d.get('used_inv', 0)}\n"
                      f"Заказать: {global_net}")
                if is_shared:
                    tt += "\nОбщий: " + ", ".join(
                        sorted(d.get('by_plan', {}).keys()))
                it.setToolTip(2, tt)

                if is_shared:
                    it.setForeground(2, QBrush(QColor("#a0d0ff")))
                if global_net > 0:
                    it.setForeground(3, QBrush(QColor("#ff8080")))

                it._name = comp_name
                it._is_shared = is_shared
                it._by_plan = d.get('by_plan', {pname: in_plan})
                it._is_group = False

        self.tree.expandAll()

    # ---------- components ----------
    def _populate_components(self):
        self.tree.clear()
        self.tree.setHeaderLabels(
            ["Компонент", "Нужно", "На складе", "Произвести", "Планов"])
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)

        items = [(n, d) for n, d in RESULT['details'].items()
                 if d['type'] == 'комплектующее' and d['net'] > 0]

        groups = defaultdict(list)
        for name, d in items:
            groups[d['level']].append((name, d))

        for lvl in sorted(groups.keys()):
            group_items = sorted(groups[lvl], key=lambda x: -x[1]['net'])

            group = QTreeWidgetItem(self.tree)
            group.setText(0, f"L{lvl}  ·  {len(group_items)} поз.")
            group.setForeground(0, QBrush(QColor("#d0d0d0")))
            group._is_group = True
            group._name = ""
            group._is_shared = False
            group._by_plan = {}

            for name, d in group_items:
                plans_list = sorted(d['by_plan'].keys())
                it = QTreeWidgetItem(group)
                it.setText(0, name + ("  ●" if d['is_shared'] else ""))
                it.setToolTip(0, name)
                it.setText(1, str(d['gross']))
                it.setText(2, str(d['used_inv']))
                it.setText(3, str(d['net']))
                it.setText(4, str(len(plans_list)))
                it.setToolTip(4, "Используется в: " + ", ".join(plans_list))

                if d['is_shared']:
                    it.setForeground(0, QBrush(QColor("#a0d0ff")))
                it.setForeground(3, QBrush(QColor("#80d0ff")))

                it._name = name
                it._is_shared = d['is_shared']
                it._by_plan = d['by_plan']
                it._is_group = False

        self.tree.expandAll()

    # ---------- buy ----------
    def _populate_buy(self):
        self.tree.clear()
        self.tree.setHeaderLabels(
            ["Компонент", "Нужно", "На складе", "Заказать", "Планов"])
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3, 4):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)

        items = [(n, d) for n, d in RESULT['details'].items()
                 if d['type'] == 'сырьё' and d['net'] > 0]
        items.sort(key=lambda x: -x[1]['net'])

        for name, d in items:
            plans_list = sorted(d['by_plan'].keys())
            prefix = "⚗ " if d['used_in_invent'] else ""
            it = QTreeWidgetItem(self.tree)
            it.setText(0, prefix + name + ("  ●" if d['is_shared'] else ""))
            tt = name
            if d['used_in_invent']:
                tt += "\n⚗ используется в инвенте"
            it.setToolTip(0, tt)

            it.setText(1, str(d['gross']))
            it.setText(2, str(d['used_inv']))
            it.setText(3, str(d['net']))
            it.setText(4, str(len(plans_list)))

            if d['used_in_invent']:
                it.setToolTip(4, "Для инвента: " + ", ".join(plans_list))
            else:
                it.setToolTip(4, "Используется в: " + ", ".join(plans_list))

            if d['is_shared']:
                it.setForeground(0, QBrush(QColor("#a0d0ff")))
            if d['used_in_invent']:
                it.setForeground(0, QBrush(QColor("#ffd080")))
            it.setForeground(3, QBrush(QColor("#ff8080")))

            it._name = name
            it._is_shared = d['is_shared']
            it._by_plan = d['by_plan']
            it._is_group = False

    # ---------- filter ----------
    def refresh(self):
        if self.mode == 'products':
            return
        text = self.search.text().lower()
        pl = self.plan_filter.currentText()
        sh = self.shared_filter.currentText()

        def matches_filter(item):
            if getattr(item, '_is_group', False):
                return False
            if text and text not in getattr(item, '_name', '').lower():
                return False
            if sh == "Только общие" and not getattr(item, '_is_shared', False):
                return False
            if pl != "Все планы" and pl not in getattr(item, '_by_plan', {}):
                return False
            return True

        def apply(item):
            has_visible_child = False
            for j in range(item.childCount()):
                if apply(item.child(j)):
                    has_visible_child = True

            if getattr(item, '_is_group', False):
                vis = has_visible_child
            elif item.childCount() > 0:
                vis = matches_filter(item) or has_visible_child
            else:
                vis = matches_filter(item)

            item.setHidden(not vis)
            return vis

        for i in range(self.tree.topLevelItemCount()):
            apply(self.tree.topLevelItem(i))

    def update_stats(self):
        if self.mode == 'products':
            n_plans = len(PLANS)
            n_invent = len(RESULT['invent_attempts'])
            n_comp = sum(1 for d in RESULT['details'].values()
                         if d['type'] == 'комплектующее' and d['net'] > 0)
            n_shared = sum(1 for d in RESULT['details'].values()
                           if d['is_shared'])
            self.stats.setText(
                f"Планов: {n_plans}  ·  Инвентов: {n_invent}  ·  "
                f"Комплектующих: {n_comp}  ·  Общих: {n_shared}")
        elif self.mode == 'invent':
            n = len(RESULT['invent_attempts'])
            n_mat = len([m for m in RESULT['invent_materials']
                         if RESULT['details'].get(m, {}).get('net', 0) > 0])
            self.stats.setText(
                f"Инвентов: {n}  ·  Материалов к закупке: {n_mat}")
        elif self.mode == 'components':
            items = [d for d in RESULT['details'].values()
                     if d['type'] == 'комплектующее' and d['net'] > 0]
            shared = sum(1 for d in items if d['is_shared'])
            self.stats.setText(
                f"Комплектующих к производству: {len(items)}  ·  "
                f"Общих: {shared}")
        else:
            items = [d for d in RESULT['details'].values()
                     if d['type'] == 'сырьё' and d['net'] > 0]
            shared = sum(1 for d in items if d['is_shared'])
            self.stats.setText(
                f"Позиций к закупке: {len(items)}  ·  Общих: {shared}")


# ============================ EDITOR ============================
class EditorScreen(QWidget):
    def __init__(self, main, plan_name):
        super().__init__()
        self.main = main
        self.plan_name = plan_name
        self.plan = PLANS[plan_name]

        l = QVBoxLayout(self)
        l.setContentsMargins(20, 20, 20, 20)
        l.setSpacing(10)

        h = QHBoxLayout()
        back = QPushButton("← К изделиям")
        back.clicked.connect(lambda: main.show_demand('products'))
        h.addWidget(back)
        t = QLabel(f"ПЛАН · {plan_name}")
        t.setObjectName("header")
        if FONTS:
            t.setFont(FONTS['black'])
        h.addWidget(t)
        h.addStretch()
        h.addWidget(QLabel("Кол-во:"))
        self.spin = QSpinBox()
        self.spin.setRange(1, 100000)
        self.spin.setValue(self.plan['qty'])
        self.spin.setSuffix(" шт")
        self.spin.valueChanged.connect(self.on_qty)
        h.addWidget(self.spin)
        l.addLayout(h)

        info = QLabel("Дерево BOM. ● — общие компоненты. "
                      "⚗ — блок инвента (Datacores).")
        info.setObjectName("subtitle")
        l.addWidget(info)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(
            ["Компонент", "Норма", "В плане", "По всем (с учётом склада)"])
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        if FONTS:
            self.tree.setFont(FONTS['cond'])
            hdr.setFont(FONTS['cond'])
        l.addWidget(self.tree)

        frame = QFrame()
        frame.setStyleSheet("QFrame { background: #2a2010;"
                            " border: 1px solid #5d4d2d; border-radius: 4px; }")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(12, 8, 12, 8)
        self.impact = QLabel("Измените количество — увидите влияние.")
        self.impact.setStyleSheet("color: #c0b080;")
        self.impact.setWordWrap(True)
        fl.addWidget(self.impact)
        l.addWidget(frame)
        self.populate()

    def populate(self):
        self.tree.clear()
        plan_item = QTreeWidgetItem(self.tree)
        plan_item.setText(0, self.plan_name)
        plan_item.setText(2, str(self.plan['qty']))
        plan_item.setText(3, str(self.plan['qty']))
        plan_item.setForeground(0, QBrush(QColor("#ffffff")))

        if 'invent' in self.plan:
            inv = self.plan['invent']
            attempts = self.plan['qty'] * inv.get('attempts_per_unit', 1)
            inv_item = QTreeWidgetItem(plan_item)
            inv_item.setText(0, "⚗  Инвент")
            inv_item.setText(2, f"{attempts} попыток")
            inv_item.setForeground(0, QBrush(QColor("#ffd080")))

            for name, qpp in inv['bom']:
                total = qpp * attempts
                d = RESULT['details'].get(name, {})
                is_shared = d.get('is_shared', False)
                it = QTreeWidgetItem(inv_item)
                it.setText(0, name + ("  ●" if is_shared else ""))
                it.setText(1, str(qpp))
                it.setText(2, str(total))
                it.setText(3, str(d.get('gross', total)))
                it.setForeground(0, QBrush(QColor("#ffd080")))
                tt = f"{name}\n(материал инвента, идёт в Закупку)"
                if is_shared:
                    tt += "\nОбщий: " + ", ".join(
                        sorted(d.get('by_plan', {}).keys()))
                it.setToolTip(0, tt)

        self._add_bom_children(self.plan['bom'], self.plan['qty'], plan_item)
        self.tree.expandAll()

    def _add_bom_children(self, nodes, mult, parent):
        for name, qpp in nodes:
            total = qpp * mult
            it = QTreeWidgetItem(parent)

            gdata = RESULT['gross'].get(name, {})
            by_plan = gdata.get('by_plan', {})
            is_shared = len(by_plan) > 1
            d = RESULT['details'].get(name, {})
            actual_need = d.get('gross', total)

            it.setText(0, name + ("  ●" if is_shared else ""))
            tt = name
            if is_shared:
                tt += f"\nОбщий: {', '.join(sorted(by_plan))}"
                tt += f"\nСтруктурно нужно: {gdata.get('total', total)}"
                it.setForeground(0, QBrush(QColor("#a0d0ff")))
            it.setToolTip(0, tt)

            it.setText(1, str(qpp))
            it.setText(2, str(total))
            it.setText(3, str(actual_need))
            if actual_need > INVENTORY.get(name, 0):
                it.setForeground(3, QBrush(QColor("#ff8080")))

            self._add_bom_children(
                COMPONENTS.get(name, {}).get('bom', []), total, it)

    def on_qty(self, n):
        global RESULT
        old = {k: v['gross'] for k, v in RESULT['details'].items()}
        PLANS[self.plan_name]['qty'] = n
        RESULT = compute_all(PLANS, COMPONENTS, INVENTORY)
        new = {k: v['gross'] for k, v in RESULT['details'].items()}
        deltas = []
        for k in sorted(set(old) | set(new)):
            o, v = old.get(k, 0), new.get(k, 0)
            if o != v:
                deltas.append(f"{k}: {o}→{v} ({v - o:+d})")
        if deltas:
            self.impact.setText("Общая потребность:   " + "   ".join(deltas))
            self.impact.setStyleSheet("color: #ffd080;")
        else:
            self.impact.setText("Изменений нет.")
            self.impact.setStyleSheet("color: #909090;")
        self.populate()


# ============================ MAIN ============================
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Калькулятор производства — v8")
        self.resize(1300, 800)
        self.setStyleSheet(STYLESHEET)

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)

        self.demand_screen = DemandScreen(self)
        self._editor = None

        self.stack.addWidget(self.demand_screen)
        self.stack.setCurrentWidget(self.demand_screen)

    def show_demand(self, tab='products'):
        self.demand_screen.set_mode(tab)
        self.stack.setCurrentWidget(self.demand_screen)

    def show_editor(self, pn):
        if self._editor is not None:
            self.stack.removeWidget(self._editor)
            self._editor.deleteLater()
        self._editor = EditorScreen(self, pn)
        self.stack.addWidget(self._editor)
        self.stack.setCurrentWidget(self._editor)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    FONTS = load_app_fonts()
    app.setFont(FONTS['regular'])
    w = MainWindow()
    w.show()
    sys.exit(app.exec())