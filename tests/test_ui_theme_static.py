"""Guardas estáticas do tema Nord (escuro/claro), marca e seletor de tema."""
import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
INDEX = UI / "index.html"
THEME = UI / "theme.css"
THEME_JS = UI / "lib" / "theme.js"
THEME_SWITCH = UI / "components" / "ThemeSwitch.js"
DASHBOARD = UI / "components" / "Dashboard.js"
APP = UI / "app.js"
ACTIONS = UI / "components" / "AppActions.js"
ACTION_LOG = UI / "components" / "ActionLog.js"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _block(css: str, selector: str) -> str:
    marker = f"{selector} {{"
    start = css.index(marker)
    end = css.index("\n}", start)
    return css[start:end]


def _tokens(block: str) -> dict[str, str]:
    return {
        name[2:]: value.strip()
        for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)
    }


def _dark() -> dict[str, str]:
    return _tokens(_block(_read(THEME), '[data-bs-theme="dark"]'))


def _light() -> dict[str, str]:
    return _tokens(_block(_read(THEME), '[data-bs-theme="light"]'))


def _luminance(hex_color: str) -> float:
    color = hex_color.lstrip("#")
    channels = [int(color[i : i + 2], 16) / 255 for i in (0, 2, 4)]

    def linear(channel: float) -> float:
        return (
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
        )

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground: str, background: str) -> float:
    high, low = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _rgba(value: str) -> tuple[int, int, int, float]:
    match = re.fullmatch(r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)", value)
    assert match, f"rgba inválido: {value}"
    red, green, blue, alpha = match.groups()
    return int(red), int(green), int(blue), float(alpha)


def _blend(over: str, alpha: float, under: str) -> str:
    ov = tuple(int(over.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
    un = tuple(int(under.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
    mixed = (round(o * alpha + u * (1 - alpha)) for o, u in zip(ov, un))
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def test_dark_and_light_token_blocks() -> None:
    css = _read(THEME)
    assert ':root,\n[data-bs-theme="dark"] {' in css
    assert '[data-bs-theme="light"] {' in css
    dark, light = _dark(), _light()

    for token in (
        "bg", "surface", "surface-2", "border", "border-soft", "border-control",
        "text", "text-2", "text-muted", "accent", "accent-2", "accent-deep",
        "accent-wash", "limit", "limit-text", "limit-hover", "limit-wash",
        "ok", "ok-text", "ok-hover", "ok-wash", "danger", "danger-text",
        "danger-fill", "danger-fill-hover", "danger-wash", "on-accent",
        "on-ok", "on-limit", "on-danger", "focus-ring", "backdrop",
        "shadow-sm", "shadow-md", "shadow-lg",
    ):
        assert token in dark, f"token escuro ausente: --{token}"
        assert token in light, f"token claro ausente: --{token}"

    # Base oficial Nord e derivados documentados
    assert dark["bg"] == "#2e3440" and dark["surface"] == "#3b4252"
    assert dark["surface-2"] == "#434c5e" and dark["border"] == "#4c566a"
    assert dark["text"] == "#eceff4" and dark["accent"] == "#88c0d0"
    assert dark["accent-deep"] == "#5e81ac" and dark["danger"] == "#bf616a"
    assert dark["border-control"] == "#929aaa"  # derivado AA
    assert dark["danger-text"] == "#dab6bd"
    assert light["bg"] == "#eceff4" and light["surface"] == "#e5e9f0"
    assert light["surface-2"] == "#d8dee9"
    assert light["border-control"] == "#4c566a"
    assert light["accent"] == "#4b6281" and light["danger-text"] == "#8c515b"

    assert "color-scheme: dark;" in _block(css, '[data-bs-theme="dark"]')
    assert "color-scheme: light;" in _block(css, '[data-bs-theme="light"]')


def test_text_and_fill_contrast_meet_wcag_aa_in_both_themes() -> None:
    text_pairs = (
        ("text", "bg"), ("text", "surface"), ("text", "surface-2"),
        ("text-2", "bg"), ("text-2", "surface"), ("text-2", "surface-2"),
        ("text-muted", "bg"), ("text-muted", "surface"), ("text-muted", "surface-2"),
        ("accent", "bg"), ("accent", "surface"),
        ("danger-text", "bg"), ("danger-text", "surface"), ("danger-text", "surface-2"),
        ("limit-text", "bg"), ("limit-text", "surface"), ("limit-text", "surface-2"),
        ("ok-text", "bg"), ("ok-text", "surface"), ("ok-text", "surface-2"),
        ("on-accent", "accent"), ("on-accent", "accent-2"),
        ("on-ok", "ok"), ("on-ok", "ok-hover"),
        ("on-limit", "limit"), ("on-limit", "limit-hover"),
        ("on-danger", "danger-fill"), ("on-danger", "danger-fill-hover"),
    )
    for name, tokens in (("escuro", _dark()), ("claro", _light())):
        for foreground, background in text_pairs:
            ratio = _contrast(tokens[foreground], tokens[background])
            assert ratio >= 4.5, (
                f"{name}: {foreground} sobre {background} = {ratio:.2f}:1"
            )


def test_control_boundaries_and_focus_meet_3_to_1() -> None:
    for name, tokens in (("escuro", _dark()), ("claro", _light())):
        for surface in ("bg", "surface", "surface-2"):
            for role in ("border-control", "focus-ring", "accent"):
                ratio = _contrast(tokens[role], tokens[surface])
                assert ratio >= 3.0, (
                    f"{name}: {role} sobre {surface} = {ratio:.2f}:1 (< 3,0)"
                )


def test_alert_and_active_washes_keep_text_legible() -> None:
    for name, tokens in (("escuro", _dark()), ("claro", _light())):
        for wash_name in ("accent-wash", "limit-wash", "ok-wash", "danger-wash"):
            red, green, blue, alpha = _rgba(tokens[wash_name])
            base = _blend(f"#{red:02x}{green:02x}{blue:02x}", alpha, tokens["surface"])
            ratio = _contrast(tokens["text"], base)
            assert ratio >= 4.5, (
                f"{name}: text sobre {wash_name}/surface = {ratio:.2f}:1"
            )

        # Estados ativos: texto neutro sobre accent-wash/surface e accent sobre
        # accent-wash/bg (o accent NÃO é usado como texto pequeno em surface-2).
        red, green, blue, alpha = _rgba(tokens["accent-wash"])
        accent_hex = f"#{red:02x}{green:02x}{blue:02x}"
        on_surface = _blend(accent_hex, alpha, tokens["surface"])
        on_bg = _blend(accent_hex, alpha, tokens["bg"])
        assert _contrast(tokens["text"], on_surface) >= 4.5, name
        assert _contrast(tokens["accent"], on_bg) >= 4.5, name


def test_legacy_colors_removed_from_ui_sources() -> None:
    legacy = (
        "#adb5bd", "#ff8a92", "#7c858f", "#9aa4ae", "#8ab4f8",
        "#0d1117", "#1a1d23", "#3b82f6", "#cfe2ff", "#9ec5fe",
        "#75b798", "#dee2e6", "#aeb7c1", "#4b535c", "#6c757d",
        "#0d6efd", "rgba(0,0,0", "rgba(13,110,253", "rgba(59,130,246",
        "rgba(255,138,146", "rgba(138,180,248",
        "rgb(0,0,0",
    )
    files = [INDEX, THEME, APP, *sorted((UI / "components").glob("*.js")),
             *sorted((UI / "stores").glob("*.js")), *sorted((UI / "lib").glob("*.js"))]
    for path in files:
        if path.name == "LocaleSwitch.js":
            continue  # bandeiras mantêm as cores oficiais
        normalized = re.sub(r"\s+", "", _read(path).lower())
        for color in legacy:
            assert color not in normalized, (
                f"cor legada {color} ainda presente em {path.relative_to(ROOT)}"
            )

    style = re.search(r"<style>(.*?)</style>", _read(INDEX), re.DOTALL).group(1)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", style), "hex hardcoded no CSS de layout"
    assert not re.search(r"rgba?\(", style), "rgb/rgba hardcoded no CSS de layout"


def test_bootstrap_override_layer_covers_components() -> None:
    css = _read(THEME)
    for needle in (
        "--bs-body-bg: var(--bg)",
        "--bs-primary-rgb: var(--accent-rgb)",
        "--bs-border-color: var(--border)",
        ".btn-primary {",
        ".btn-outline-secondary,",
        ".btn-success {",
        ".btn-outline-success {",
        ".btn-warning {",
        ".btn-outline-warning {",
        ".btn-info {",
        ".btn-outline-info {",
        ".btn-danger {",
        ".btn-outline-danger {",
        ".form-control,",
        ".form-select {",
        ".form-check-input:checked",
        '[data-bs-theme="dark"] .form-check-input:checked[type="checkbox"]',
        '[data-bs-theme="light"] .form-check-input:checked[type="checkbox"]',
        '[data-bs-theme="dark"] .form-select',
        '[data-bs-theme="light"] .form-select',
        ".alert-primary,",
        ".alert-success {",
        ".alert-warning {",
        ".alert-danger {",
        ".alert-light {",
        ".bg-primary,",
        ".bg-info,",
        ".bg-success,",
        ".bg-warning,",
        ".bg-danger,",
        ".bg-secondary,",
        ".bg-primary.text-dark,",
        ".bg-info.text-dark,",
        ".bg-warning.text-dark,",
        ".text-white {",
        ".text-danger {",
        ".nav-tabs {",
        ".card {",
        ".dropdown-menu {",
        ".progress {",
        ".toast {",
        '[data-bs-theme="light"] .btn-success,',
        '[data-bs-theme="light"] .btn-warning {',
    ):
        assert needle in css, f"override ausente em theme.css: {needle}"


def test_theme_runtime_storage_and_prepaint_order() -> None:
    js = _read(THEME_JS)
    html = _read(INDEX)

    assert 'THEME_STORAGE_KEY = "pwm.theme"' in js
    for value in ('"system"', '"dark"', '"light"'):
        assert value in js
    assert 'prefers-color-scheme: dark' in js
    assert "document.documentElement.dataset.bsTheme" in js
    assert "localStorage.getItem" in js and "localStorage.setItem" in js
    assert "try {" in js and "catch" in js
    assert 'addEventListener("change"' in js
    assert "setTheme" in js and "initTheme" in js and "resolvedTheme" in js

    prepaint = html.index('localStorage.getItem("pwm.theme")')
    assert prepaint < html.index("./vendor/bootstrap.min.css"), (
        "script de pré-pintura precisa vir antes dos CSS"
    )
    assert prepaint < html.index("./theme.css")
    assert 'setAttribute("data-bs-theme"' in html


def test_theme_switch_lives_in_header_sheet_and_auth() -> None:
    switch = _read(THEME_SWITCH)
    for needle in (
        "Automático", "theme.system", "theme.dark", "theme.light",
        "bi-display", "bi-moon-stars", "bi-sun", "aria-pressed",
        "common.theme", "variant === 'row'", "setTheme", "themePreference",
    ):
        assert needle in switch, f"ThemeSwitch sem {needle}"

    app = _read(APP)
    assert 'from "./lib/theme.js"' in app and "initTheme()" in app
    assert 'from "./components/ThemeSwitch.js"' in app
    assert "<ThemeSwitch />" in app and 'class="locale-auth"' in app
    assert app.index("<ThemeSwitch />") > app.index('class="locale-auth"')

    actions = _read(ACTIONS)
    assert 'from "./ThemeSwitch.js"' in actions
    assert "<ThemeSwitch />" in actions.split("v-else", 1)[0], "header sem seletor"
    sheet = actions.split("v-else", 1)[1]
    assert '<ThemeSwitch variant="row" />' in sheet
    assert 't("common.theme")' in sheet

    html = _read(INDEX)
    assert '<script type="module" src="./components/ThemeSwitch.js"></script>' in html
    assert ".pwm-theme-switch" in html and ".pwm-theme-btn--active" in html
    assert "min-width: 44px; min-height: 44px;" in html
    assert ".pwm-theme-switch .pwm-theme-btn { width: 44px; padding: 0; }" in html
    assert ".locale-auth" in html and "display: flex" in html

    pt = json.loads(_read(UI / "locales" / "pt-br.json"))
    en = json.loads(_read(UI / "locales" / "en-us.json"))
    expected = {
        "pt-br.json": {
            "common.theme": "Tema",
            "theme.system": "Automático",
            "theme.dark": "Escuro",
            "theme.light": "Claro",
        },
        "en-us.json": {
            "common.theme": "Theme",
            "theme.system": "Automatic",
            "theme.dark": "Dark",
            "theme.light": "Light",
        },
    }
    for name, catalog in (("pt-br.json", pt), ("en-us.json", en)):
        for key, value in expected[name].items():
            assert catalog.get(key) == value
    assert set(pt) == set(en), "catálogos pt-BR/en-US precisam ter as mesmas chaves"


def test_brand_assets_favicons_and_usage() -> None:
    assets = UI / "assets"
    for name in ("mark.svg", "favicon.svg", "favicon-32.png"):
        assert (assets / name).is_file(), f"asset ausente: {name}"
    png = (assets / "favicon-32.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", png[16:24]) == (32, 32)

    html = _read(INDEX)
    assert '<link rel="icon" href="./assets/favicon.svg" type="image/svg+xml">' in html
    assert '<link rel="icon" href="./assets/favicon-32.png" sizes="32x32"' in html
    assert ".pwm-brand-mark" in html and ".pwm-auth-brand" in html

    dashboard = _read(DASHBOARD)
    assert dashboard.count('src="./assets/mark.svg"') == 2, "mark no desktop + compacto"
    for marker in ('class="navbar-brand', 'class="compact-brand'):
        brand = dashboard.split(marker, 1)[1].split("</span>", 1)[0]
        assert 'src="./assets/mark.svg"' in brand
        assert "bi-" not in brand, "ícone antigo de grid ainda na marca"
    assert 'style="background:#' not in dashboard, "cor inline no Dashboard"

    for path in (
        UI / "components" / "LoginView.js",
        UI / "components" / "SetupView.js",
        UI / "components" / "UnlockView.js",
        UI / "components" / "RecoveryView.js",
    ):
        src = _read(path)
        assert 'src="./assets/mark.svg"' in src, f"mark ausente em {path.name}"
        assert (assets / "mark.svg").is_file()

    login = _read(UI / "components" / "LoginView.js")
    assert "bi-shield-lock" not in login and "pwm-auth-title" in login
    assert 'style="background:#' not in _read(ACTION_LOG)
