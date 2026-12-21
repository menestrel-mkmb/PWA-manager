"""Guardas estáticas dos temas claro/escuro da landing page.

A landing é estática e separada do app, mas espelha os tokens semânticos de
`ui/theme.css`. Aqui travamos paridade, contraste, pré-pintura, seletor de
3 estados e o fallback sem JavaScript.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANDING = ROOT / "landing"
STYLES = LANDING / "styles.css"
SCRIPT = LANDING / "app.js"
UI = ROOT / "ui"
APP_THEME = UI / "theme.css"

PAGES = (
    {
        "name": "en-US",
        "index": LANDING / "index.html",
        "lang": "en-US",
        "stylesheet": "./styles.css",
        "theme_group": "Theme",
        "theme_labels": (
            ("system", "System"), ("dark", "Dark"), ("light", "Light"),
        ),
    },
    {
        "name": "pt-BR",
        "index": LANDING / "pt-br" / "index.html",
        "lang": "pt-BR",
        "stylesheet": "../styles.css",
        "theme_group": "Tema",
        "theme_labels": (
            ("system", "Sistema"), ("dark", "Escuro"), ("light", "Claro"),
        ),
    },
)

SHARED_TOKENS = (
    "bg", "surface", "surface-2", "border", "border-soft", "border-control",
    "text", "text-2", "text-muted", "accent", "accent-2", "accent-deep",
    "accent-wash", "accent-wash-strong", "limit", "limit-text", "limit-hover",
    "limit-wash", "ok", "ok-text", "ok-hover", "ok-wash", "danger",
    "danger-text", "danger-fill", "danger-fill-hover", "danger-wash",
    "on-accent", "on-ok", "on-limit", "on-danger", "focus-ring",
    "focus-ring-wash", "backdrop", "shadow-sm", "shadow-md", "shadow-lg",
)
FONT_TOKENS = ("font-sans", "font-mono")
LANDING_ONLY_TOKENS = {
    "surface-muted", "surface-inset", "window-bar-bg", "accent-border",
    "ok-border", "limit-border",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _block(css: str, marker: str) -> str:
    start = css.index(marker)
    end = css.index("\n}", start)
    return css[start:end]


def _tokens(block: str) -> dict[str, str]:
    return {
        name[2:]: value.strip()
        for name, value in re.findall(r"(--[\w-]+):\s*([^;]+);", block)
    }


def _landing_themes() -> tuple[dict[str, str], dict[str, str]]:
    css = _read(STYLES)
    dark = _tokens(_block(css, ':root,\n[data-theme="dark"] {'))
    light = _tokens(_block(css, '[data-theme="light"] {'))
    return dark, light


def _app_themes() -> tuple[dict[str, str], dict[str, str]]:
    css = _read(APP_THEME)
    dark = _tokens(_block(css, ':root,\n[data-bs-theme="dark"] {'))
    light = _tokens(_block(css, '[data-bs-theme="light"] {'))
    return dark, light


def _hero_theme_block(css: str) -> str:
    # Bloco compartilhado de fontes/raios (o 4º seletor do app).
    marker = ':root,\n[data-bs-theme="dark"],\n[data-bs-theme="light"] {'
    return _block(css, marker)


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
    return tuple(int(g) if i < 3 else float(g) for i, g in enumerate(match.groups()))


def _over(token_value: str, backdrop: str) -> str:
    """Cor opaca resultante de um token hex ou rgba sobre um fundo hex."""
    if token_value.startswith("#"):
        return token_value
    red, green, blue, alpha = _rgba(token_value)
    back = tuple(int(backdrop.lstrip("#")[i : i + 2], 16) for i in (0, 2, 4))
    mixed = (round(c * alpha + b * (1 - alpha)) for c, b in zip((red, green, blue), back))
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def test_landing_theme_blocks_exist_with_expected_base() -> None:
    css = _read(STYLES)
    assert ':root,\n[data-theme="dark"] {' in css
    assert '[data-theme="light"] {' in css
    assert "color-scheme: dark;" in _block(css, ':root,\n[data-theme="dark"] {')
    assert "color-scheme: light;" in _block(css, '[data-theme="light"] {')
    dark, light = _landing_themes()
    assert dark["bg"] == "#2e3440" and dark["text"] == "#eceff4"
    assert light["bg"] == "#eceff4" and light["text"] == "#2e3440"
    assert light["accent"] == "#4b6281"
    for token in SHARED_TOKENS + tuple(LANDING_ONLY_TOKENS):
        assert token in dark, f"token escuro ausente: --{token}"
        assert token in light, f"token claro ausente: --{token}"
    shared = _tokens(_block(css, ":root {"))
    for token in FONT_TOKENS:
        assert token in shared, f"token compartilhado ausente: --{token}"


def test_shared_tokens_match_app_in_both_themes() -> None:
    land_dark, land_light = _landing_themes()
    app_dark, app_light = _app_themes()
    for name, land, app in (("escuro", land_dark, app_dark), ("claro", land_light, app_light)):
        missing = [token for token in SHARED_TOKENS if token not in app]
        assert not missing, f"tokens ausentes no app ({name}): {missing}"
        for token in SHARED_TOKENS:
            assert land[token] == app[token], (
                f"{name}: --{token} divergiu (landing {land[token]} != app {app[token]})"
            )
        # A landing pode ter tokens extras de palco, mas não outros divergentes.
        extras = set(land) - set(app)
        assert extras == LANDING_ONLY_TOKENS, f"tokens locais inesperados: {extras}"

    land_fonts = _tokens(_block(_read(STYLES), ":root {"))
    app_fonts = _tokens(_hero_theme_block(_read(APP_THEME)))
    for token in FONT_TOKENS:
        assert land_fonts[token] == app_fonts[token], f"--{token} divergiu do app"


def test_text_and_fill_contrast_meet_wcag_aa() -> None:
    text_pairs = (
        ("text", "bg"), ("text", "surface"), ("text", "surface-2"),
        ("text-2", "bg"), ("text-2", "surface"), ("text-2", "surface-2"),
        ("text-muted", "bg"), ("text-muted", "surface"), ("text-muted", "surface-2"),
        ("accent", "bg"), ("accent", "surface"),
        ("limit-text", "bg"), ("limit-text", "surface"), ("limit-text", "surface-2"),
        ("ok-text", "bg"), ("ok-text", "surface"), ("ok-text", "surface-2"),
        ("danger-text", "bg"), ("danger-text", "surface"), ("danger-text", "surface-2"),
        ("on-accent", "accent"), ("on-accent", "accent-2"),
        ("on-ok", "ok"), ("on-limit", "limit"), ("on-danger", "danger-fill"),
    )
    for name, tokens in zip(("escuro", "claro"), _landing_themes()):
        for foreground, background in text_pairs:
            ratio = _contrast(tokens[foreground], tokens[background])
            assert ratio >= 4.5, f"{name}: {foreground}/{background} = {ratio:.2f}:1"


def test_control_boundaries_and_focus_meet_3_to_1() -> None:
    for name, tokens in zip(("escuro", "claro"), _landing_themes()):
        for surface in ("bg", "surface", "surface-2"):
            for role in ("border-control", "focus-ring", "accent"):
                ratio = _contrast(tokens[role], tokens[surface])
                assert ratio >= 3.0, f"{name}: {role}/{surface} = {ratio:.2f}:1"


def test_landing_composites_keep_text_legible() -> None:
    """Chips, selos, alerts e botão de tema ativo usam washes/insets."""
    for name, tokens in zip(("escuro", "claro"), _landing_themes()):
        # Texto neutro do botão de tema ativo / chips sobre accent-wash/surface.
        active_wash = _over(tokens["accent-wash"], tokens["surface"])
        assert _contrast(tokens["text"], active_wash) >= 4.5, f"{name}: tema ativo"
        # Texto de chip accent sobre accent-wash/bg (context cards usam --bg).
        chip_wash = _over(tokens["accent-wash"], tokens["bg"])
        assert _contrast(tokens["accent"], chip_wash) >= 4.5, f"{name}: context-chip"
        # Selo/limit text sobre limit-wash/surface (doc-request, new-sender).
        limit_wash = _over(tokens["limit-wash"], tokens["surface"])
        assert _contrast(tokens["limit-text"], limit_wash) >= 4.5, f"{name}: limit-wash"
        # Superfícies locais de palco: texto apagado sobre muted/inset.
        muted = _over(tokens["surface-muted"], tokens["surface"])
        assert _contrast(tokens["text-muted"], muted) >= 4.5, f"{name}: surface-muted"
        assert _contrast(tokens["text"], muted) >= 4.5, f"{name}: surface-muted"
        inset = _over(tokens["surface-inset"], tokens["surface"])
        assert _contrast(tokens["text-muted"], inset) >= 4.5, f"{name}: surface-inset"
        assert _contrast(tokens["text-2"], inset) >= 4.5, f"{name}: surface-inset"


def test_no_raw_colors_outside_token_blocks() -> None:
    css = _read(STYLES)
    stripped = css
    for marker in (
        ':root,\n[data-theme="dark"] {',
        '[data-theme="light"] {',
        ":root {",
    ):
        start = stripped.index(marker)
        end = stripped.index("\n}", start) + 2
        stripped = stripped[:start] + stripped[end:]
    raw = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)|hsla?\([^)]*\)", stripped)
    assert not raw, f"cores fora dos blocos de token: {raw[:10]}"


def test_prepaint_script_sets_theme_and_meta_before_css() -> None:
    for page in PAGES:
        html = _read(page["index"])
        assert re.search(
            rf'<html lang="{re.escape(page["lang"])}"[^>]*data-theme="dark"', html
        ), page["name"]
        assert '<meta name="color-scheme" content="dark light">' in html
        assert '<meta name="theme-color" content="#2E3440">' in html

        script_start = html.index('localStorage.getItem("pwm.theme")')
        css_start = html.index(
            f'<link rel="stylesheet" href="{page["stylesheet"]}">'
        )
        assert script_start < css_start, (
            f'{page["name"]}: pré-pintura precisa rodar antes do CSS'
        )
        prepaint = html[
            html.rfind("<script>", 0, script_start) : html.index("</script>", script_start)
        ]
        for needle in (
            'localStorage.getItem("pwm.theme")',
            '"system"', '"dark"', '"light"',
            "matchMedia",
            'setAttribute("data-theme", theme)',
            'querySelector(\'meta[name="theme-color"]\')',
            '"#2E3440"', '"#ECEFF4"',
            "catch",
        ):
            assert needle in prepaint, f'{page["name"]}: pré-pintura sem {needle}'


def test_theme_switch_markup_is_accessible_and_no_js_safe() -> None:
    for page in PAGES:
        html = _read(page["index"])
        assert (
            f'<div class="pwm-theme-switch" role="group" '
            f'aria-label="{page["theme_group"]}" hidden>' in html
        ), page["name"]
        assert html.index('class="pwm-theme-switch"') > html.index("</nav>")
        assert html.index('class="pwm-theme-switch"') < html.index(
            'class="site-header__actions"'
        )

        for value, label in page["theme_labels"]:
            button = re.search(
                rf'<button[^>]*data-theme-value="{value}"[^>]*>', html, re.DOTALL
            )
            assert button, f'{page["name"]}: botão de tema ausente: {value}'
            tag = button.group(0)
            assert 'type="button"' in tag
            assert 'aria-pressed=' in tag
            assert f'aria-label="{label}"' in tag and f'title="{label}"' in tag
        assert 'data-theme-value="system"' in html and 'aria-pressed="true"' in html
        assert html.count('data-theme-value="') == 3, page["name"]

        for symbol in ("i-theme-system", "i-theme-dark", "i-theme-light"):
            assert f'<symbol id="{symbol}"' in html
            assert f'href="#{symbol}"' in html


def test_switch_css_and_two_line_header() -> None:
    css = _read(STYLES)
    for needle in (
        ".pwm-theme-switch,\n.pwm-locale-switch {",
        ".pwm-theme-btn,\n.pwm-locale-btn {",
        ".pwm-flag {",
        "width: 44px;",
        "height: 44px;",
        ".pwm-theme-btn--active,",
        ".pwm-locale-btn--active,",
        "background: var(--accent-wash);",
        "border-color: var(--accent-deep);",
        ".pwm-theme-btn:focus-visible,",
        ".pwm-locale-btn:focus-visible",
        "outline: 3px solid var(--focus-ring);",
        "outline-offset: 2px;",
        "@media (max-width: 70rem)",
        "@media (max-width: 48rem)",
        "@media (max-width: 30rem)",
        '"brand actions"',
        '"controls controls"',
        "--header-h: 7rem;",
        "[hidden] {",
    ):
        assert needle in css, f"CSS do seletor/header sem {needle}"
    assert "position: sticky;" in css and "background: var(--bg);" in css


def test_app_js_theme_runtime_is_local_and_system_aware() -> None:
    js = _read(SCRIPT)
    for needle in (
        'const STORAGE_KEY = "pwm.theme"',
        'const THEME_COLORS = { dark: "#2E3440", light: "#ECEFF4" }',
        "prefers-color-scheme: dark",
        'window.matchMedia?.("(prefers-color-scheme: dark)")',
        "localStorage.getItem(STORAGE_KEY)",
        "localStorage.setItem(STORAGE_KEY, value)",
        "root.setAttribute(\"data-theme\", resolved)",
        "themeMeta.setAttribute(\"content\", THEME_COLORS[resolved])",
        'button.setAttribute("aria-pressed"',
        "pwm-theme-btn--active",
        "group.hidden = false",
        'media.addEventListener("change", onSchemeChange)',
        "if (preference === \"system\") applyTheme();",
        "catch",
    ):
        assert needle in js, f"runtime do tema sem {needle}"
    assert js.count("localStorage") == 4, (
        "localStorage só para as preferências de tema e idioma"
    )
    for forbidden in (
        "document.cookie",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "EventSource",
        "sessionStorage",
        "indexedDB",
    ):
        assert forbidden not in js, f"app.js não deve usar {forbidden}"


def test_fallback_without_javascript_is_dark_and_hides_switch() -> None:
    css = _read(STYLES)
    assert "[hidden] {\n  display: none !important;\n}" in css
    for page in PAGES:
        html = _read(page["index"])
        # O HTML inicial é escuro; os seletores de tema nascem hidden e os de copiar idem.
        assert re.search(
            rf'<html lang="{re.escape(page["lang"])}"[^>]*data-theme="dark"', html
        ), page["name"]
        assert html.count('class="pwm-theme-btn"') == 3, page["name"]
        assert (
            f'class="pwm-theme-switch" role="group" '
            f'aria-label="{page["theme_group"]}" hidden' in html
        ), page["name"]
        assert html.count("data-copy-target") >= 2
        for match in re.finditer(r'<button[^>]*data-copy-target="[^"]+"[^>]*>', html):
            assert " hidden" in match.group(0), page["name"]
