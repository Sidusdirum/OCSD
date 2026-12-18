"""gui_flat main window: sidebar + контентный stack + отладочная панель.

Решения волны 1 (9_New_gui.md): шапки/хлебных крошек НЕТ; сайдбар —
заголовок «OCSD Flow», вкладки с отступом, Settings внизу; отладочная
панель скрыта по умолчанию. Netting-вкладка — волна 2.

Общие модули (debug_console, window_chrome, models/tree_model) переехали
в gui_flat при снятии старого GUI (18.12.2026).
"""
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QLabel, QPushButton, QStackedWidget, QFrame,
)

from src.gui_flat.pages.overview_page import OverviewPage
from src.gui_flat.pages.scenario_editor_page import ScenarioEditorPage
from src.gui_flat.pages.blueprints_page import BlueprintsPage
from src.gui_flat.pages.netting_page import NettingPage
from src.gui_flat.pages.settings_page import SettingsPage
from src.gui_flat.window_chrome import enable_dark_title_bar
from src.gui_flat.debug_console import DebugConsole, install_debug_logging, setup_core_logging

log = logging.getLogger("ocsd.gui_flat.main_window")

SIDEBAR_WIDTH = 240


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OCSD Flow")
        self.resize(1200, 800)

        # Логирование до создания страниц — всё, что залогируют страницы
        # на старте, попадёт в панель.
        setup_core_logging()
        enable_dark_title_bar(self)

        central = QWidget()
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ==========================================
        # САЙДБАР: «OCSD Flow» + вкладки + Settings внизу
        # ==========================================
        body_widget = QWidget()
        body_layout = QHBoxLayout(body_widget)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)

        title = QLabel("OCSD Flow")
        title.setProperty("class", "SidebarTitle")
        sidebar_layout.addWidget(title)

        # Scenarios в сайдбаре нет (решение 18.12.2026): Plan editor —
        # контекстная страница (вход: строки Overview, карточки Netting,
        # «Add plan», стрелка «←»).
        self.btn_overview = self._sidebar_button("Overview")
        self.btn_blueprints = self._sidebar_button("Blueprints")
        self.btn_netting = self._sidebar_button("Netting")

        sidebar_layout.addWidget(self.btn_overview)
        sidebar_layout.addWidget(self.btn_blueprints)
        sidebar_layout.addWidget(self.btn_netting)
        sidebar_layout.addStretch()

        self.btn_settings = self._sidebar_button("Settings")
        sidebar_layout.addWidget(self.btn_settings)

        body_layout.addWidget(sidebar)

        # ==========================================
        # КОНТЕНТ
        # ==========================================
        self.stack = QStackedWidget()
        self.stack.setObjectName("ContentArea")

        self.page_overview = OverviewPage()
        self.page_editor = ScenarioEditorPage()
        self.page_blueprints = BlueprintsPage()
        self.page_netting = NettingPage()
        self.page_settings = SettingsPage()

        # Связки
        self.page_overview.scenario_selected.connect(self._open_scenario_editor)
        self.page_netting.scenario_selected.connect(self._open_scenario_editor)
        # Стрелка «←» в редакторе → Netting; «Add plan» (Netting) →
        # редактор в режиме нового плана.
        self.page_editor.navigate_to_netting.connect(
            lambda: self._switch_page(3))
        self.page_netting.add_plan_requested.connect(self._open_new_plan)
        self.page_editor.scenario_deleted.connect(self._on_scenario_deleted)

        self.stack.addWidget(self.page_overview)   # 0
        self.stack.addWidget(self.page_editor)     # 1
        self.stack.addWidget(self.page_blueprints)  # 2
        self.stack.addWidget(self.page_netting)    # 3
        self.stack.addWidget(self.page_settings)   # 4

        body_layout.addWidget(self.stack)
        root_layout.addWidget(body_widget)

        # ==========================================
        # ОТЛАДОЧНАЯ ПАНЕЛЬ — скрыта по умолчанию
        # ==========================================
        self.debug_console = DebugConsole()
        self.debug_console.setVisible(False)
        root_layout.addWidget(self.debug_console)
        install_debug_logging(self.debug_console)

        # Связи
        self.btn_overview.clicked.connect(lambda: self._switch_page(0))
        self.btn_blueprints.clicked.connect(lambda: self._switch_page(2))
        self.btn_netting.clicked.connect(lambda: self._switch_page(3))
        self.btn_settings.clicked.connect(lambda: self._switch_page(4))

        self._switch_page(0)

    def _sidebar_button(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setProperty("class", "SidebarBtn")
        btn.setCheckable(True)
        return btn

    def _switch_page(self, index: int):
        self.stack.setCurrentIndex(index)

        for btn in (self.btn_overview, self.btn_blueprints,
                    self.btn_netting, self.btn_settings):
            btn.setChecked(False)

        if index == 0:
            self.btn_overview.setChecked(True)
            self.page_overview.refresh_data()  # обновляем при переходе
        elif index == 1:
            pass  # Plan editor — контекстная страница (кнопки в сайдбаре нет)
        elif index == 2:
            self.btn_blueprints.setChecked(True)
            self.page_blueprints.refresh()     # перезапись BPC при переходе
        elif index == 3:
            self.btn_netting.setChecked(True)
            self.page_netting.refresh()        # пересчёт неттинга при переходе
        elif index == 4:
            self.btn_settings.setChecked(True)
            self.page_settings.refresh()       # настройки при переходе

    def _open_scenario_editor(self, scenario_id: int):
        """Переключается на редактор и загружает выбранный сценарий."""
        self._switch_page(1)
        self.page_editor.load_scenario(scenario_id)

    def _open_new_plan(self):
        """«Add plan» (Netting): редактор в режиме нового плана."""
        self.page_editor.reset_to_new()
        self._switch_page(1)

    def _on_scenario_deleted(self):
        """Сценарий удалён — возврат в Overview (после полногопорта)."""
        self._switch_page(0)