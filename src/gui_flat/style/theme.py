"""gui_flat theme — единая палитра и константы шрифтов.

Единый источник истины по цветам и шрифтам нового GUI. В коде страниц
НЕ должно быть литералов цветов/шрифтов — только ссылки на PALETTE и
qss-классы (style/main.qss).

Единый источник цветов и шрифтов (старый GUI снят 18.12.2026; tree_model
перенесён в gui_flat.models и импортирует эту палитру).
"""

PALETTE = {
    # Фоны
    "MainBackground":       "#121218",
    "WindowBackground":     "#1e1e24",

    # Фреймы
    "MainFrameLight":       "#2a2a35",
    "MainFrameDark":        "#1a1a22",
    "WindowFrameLight":     "#353545",
    "WindowFrameDark":      "#252530",

    # Текст
    "TextPrimary":          "#dcdcdc",
    "TextSecondary":        "#888888",
    "TextMuted":            "#aaaaaa",
    "TextHeader":           "#ffffff",

    # Акценты
    "AccentColorRed":       "#d94848",
    "AccentColorRed_dark":  "#b03636",

    "AccentColorGreen":     "#4caf50",
    "AccentColorGreen_dark": "#388e3c",

    "AccentColorOrange":    "#e69138",
    "AccentColorOrange_dark": "#b86f22",

    "AccentColorBlue":      "#2d6cdf",
    "AccentColorBlue_dark": "#1e4fa8",
    "AccentColorBlue_light": "#5A95E8",

    "AccentColorMint":      "#08e8de",
    "AccentColorMint_dark": "#06b3a9",
    "AccentColorMint_light": "#5cf2ea",

    "AccentColorReaction": "#00a693",

    # Будущие акценты
    "AccentColorPink":      "#e91e63",
    "AccentColorPurple":    "#9c27b0",
    "AccentColorTeal":      "#009688",
}

# Шрифты (шаблон: OpenMono). Загрузчик: style/style_loader.load_fonts().
FONT_FAMILY = "OpenMono"
FONT_SIZE_BODY = 10    # pt — основной текст
FONT_SIZE_BOLD = 12    # pt — подзаголовки/акценты
FONT_SIZE_TITLE = 16   # pt — заголовки страниц (уровень «OCSD Flow»)
FONT_SIZE_COND = 10    # pt — ExtraCondensed (волна 2: неттинг)

# HTML rich text (экономический блок редактора): QLabel rich text не
# стилизуется qss-классами — только inline-стили, поэтому размеры
# вынесены сюда (стилевая дисциплина: в коде страницы литералов нет).
HTML_NOTE_SIZE = "8pt"
HTML_PROFIT_SIZE = "14pt"