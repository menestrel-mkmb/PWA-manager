"""Guardas estáticas da landing bilíngue (en-US na raiz, pt-BR em /pt-br/).

Cobrem metadados por idioma, hreflang recíproco, seletor de idioma com
bandeiras, resolução/redirect antes da pintura, runtime de idioma no app.js,
paridade estrutural entre as páginas e ausência de vazamento de idioma.
"""
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANDING = ROOT / "landing"
STYLES = LANDING / "styles.css"
SCRIPT = LANDING / "app.js"

PAGES_BASE = "https://menestrel-mkmb.github.io/PWA-manager/"
EN_BASE = PAGES_BASE
PT_BASE = f"{PAGES_BASE}pt-br/"

PAGES = (
    {
        "name": "en-US",
        "index": LANDING / "index.html",
        "lang": "en-US",
        "locale": "en-US",
        "locale_alt": "./pt-br/",
        "base": EN_BASE,
        "og_image": f"{PAGES_BASE}assets/og-en.png",
        "og_locale": "en_US",
        "og_alt": "pt_BR",
        "title": "PWA Manager — separate your Firefox apps by context",
        "description": (
            "Separate your Firefox PWAs by context: launchers hidden and Profiles "
            "encrypted at rest. Local, no cloud, for Linux."
        ),
        "headline": "Open work. Close the rest.",
        "group_label": "Language",
        "system_label": "System language",
        "system_title": "Follow system language",
        "en_href": "./",
        "pt_href": "./pt-br/",
        "en_current": True,
        "copy_copied": "Copied",
        "copy_ok": "Copied to clipboard.",
        "copy_fail": "Could not copy. Select the text and copy it manually.",
        "leaks": (
            "pular para o conteúdo", "abra o trabalho", "feche o resto",
            "separe seus aplicativos", "menu de aplicativos", "persona ativa",
            "oculto + cifrado", "oculta + cifrada", "desligada", "legível",
            "launchers ocultos", "cifragem pendente", "origem desconhecida",
            "documento do cartório", "remetente novo", "antes de abrir",
            "o mecanismo", "como funciona", "detalhe técnico", "escopo honesto",
            "não é antivírus", "instalar no linux", "guia completo no github",
            "com ajuda de uma ia", "a ia pode errar", "copiar prompt",
            "copiado", "não foi possível copiar", "abre em nova aba",
            "voltar ao topo", "ilustração:", "requisitos",
            "navegação principal", "links do rodapé", "voltar ao início",
            "tema", "quatro atos", "instalação",
        ),
    },
    {
        "name": "pt-BR",
        "index": LANDING / "pt-br" / "index.html",
        "lang": "pt-BR",
        "locale": "pt-BR",
        "locale_alt": "../",
        "base": PT_BASE,
        "og_image": f"{PAGES_BASE}assets/og.png",
        "og_locale": "pt_BR",
        "og_alt": "en_US",
        "title": "PWA Manager — separe seus aplicativos do Firefox por contexto",
        "description": (
            "Separe seus PWAs do Firefox por contexto: launchers ocultos e "
            "Profiles cifrados em repouso. Local, sem nuvem e para Linux."
        ),
        "headline": "Abra o trabalho. Feche o resto.",
        "group_label": "Idioma",
        "system_label": "Idioma do sistema",
        "system_title": "Seguir idioma do sistema",
        "en_href": "../",
        "pt_href": "./",
        "en_current": False,
        "copy_copied": "Copiado",
        "copy_ok": "Copiado para a área de transferência.",
        "copy_fail": "Não foi possível copiar. Selecione o texto e copie manualmente.",
        "leaks": (
            "skip to content", "main navigation", "how it works",
            "what it doesn't do", "open work.", "close the rest.",
            "separate your firefox apps", "install on linux", "view on github",
            "full guide on github", "install with ai help", "copy a prompt",
            "ai can get things wrong", "could not copy",
            "copied to clipboard", "opens in a new tab", "back to top",
            "footer links", "system language", "follow system language",
            "applications menu", "four acts", "the mechanism",
            "the technical detail", "honest scope", "not an antivirus",
            "applications menu", "contexts", "before opening",
            "notary document", "new sender", "personal e-mail",
            "unknown origin", "opened in triage", "triage pwa",
            "hidden + encrypted", "launchers hidden", "encryption pending",
            "illustration:", "requirements", "installation",
            "what pwa manager doesn't do", "password manager", "file vault",
        ),
    },
)

HREFLANG_EXPECTED = {
    ("en-US", EN_BASE),
    ("pt-BR", PT_BASE),
    ("x-default", EN_BASE),
}
TRANSLATABLE_ATTRS = (
    "aria-label", "title", "alt", "content",
    "data-copied-label", "data-copy-ok", "data-copy-fail",
)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.html_attrs: dict[str, str] = {}
        self.metas: dict[str, str] = {}
        self.alternates: list[tuple[str, str]] = []
        self.text_parts: list[str] = []
        self.attr_text: list[str] = []
        self.classes: Counter[str] = Counter()
        self.tags: Counter[str] = Counter()
        self.ids: set[str] = set()
        self.symbols: set[str] = set()
        self.uses: list[str] = []
        self._skip = 0
        self._in_svg = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: value or "" for name, value in attrs}
        self.tags[tag] += 1
        for cls in data.get("class", "").split():
            self.classes[cls] += 1
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "html":
            self.html_attrs = data
        elif tag == "meta":
            key = data.get("name") or data.get("property")
            if key:
                self.metas[key] = data.get("content", "")
        elif tag == "link" and data.get("rel") == "alternate" and data.get("hreflang"):
            self.alternates.append((data["hreflang"], data.get("href", "")))
        if tag == "symbol":
            self.symbols.add(data.get("id", ""))
        if tag == "use":
            self.uses.append(data.get("href", ""))
        for key in TRANSLATABLE_ATTRS:
            if data.get(key):
                self.attr_text.append(data[key])
        if tag in {"script", "style"}:
            self._skip += 1
        if tag == "svg":
            self._in_svg += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1
        if tag == "svg" and self._in_svg:
            self._in_svg -= 1

    def handle_data(self, data: str) -> None:
        if self._skip or self._in_svg:
            return
        self.text_parts.append(data)


def _parse(path: Path) -> _PageParser:
    parser = _PageParser()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _html(page: dict) -> str:
    return page["index"].read_text(encoding="utf-8")


def _attrs(tag: str) -> dict[str, str]:
    return dict(re.findall(r'([\w:-]+)="([^"]*)"', tag))


def _text_content(page: dict) -> str:
    parsed = _parse(page["index"])
    parts = list(parsed.text_parts) + parsed.attr_text
    return re.sub(r"\s+", " ", " ".join(parts)).strip().lower()


def test_language_metadata_hreflang_and_og_are_per_page() -> None:
    titles = set()
    for page in PAGES:
        parsed = _parse(page["index"])
        html = _html(page)
        attrs = parsed.html_attrs
        assert attrs["lang"] == page["lang"], page["name"]
        assert attrs["data-locale"] == page["locale"], page["name"]
        assert attrs["data-locale-alt"] == page["locale_alt"], page["name"]
        assert attrs.get("data-theme") == "dark"

        canonical = re.search(r'<link rel="canonical" href="([^"]+)">', html)
        assert canonical and canonical.group(1) == page["base"], page["name"]
        assert parsed.metas["og:url"] == page["base"], page["name"]
        assert parsed.metas["og:image"] == page["og_image"], page["name"]
        assert parsed.metas["og:locale"] == page["og_locale"], page["name"]
        assert parsed.metas["og:locale:alternate"] == page["og_alt"], page["name"]
        assert parsed.metas["description"] == page["description"], page["name"]
        assert parsed.metas["og:description"] == page["description"], page["name"]
        assert parsed.metas["twitter:description"] == page["description"]
        assert page["headline"] in parsed.metas["og:title"], page["name"]
        assert page["headline"] in parsed.metas["twitter:title"], page["name"]
        title = re.search(r"<title>([^<]+)</title>", html)
        assert title and title.group(1) == page["title"], page["name"]
        assert page["headline"] in parsed.metas["og:title"]
        titles.add(title.group(1))

        assert set(parsed.alternates) == HREFLANG_EXPECTED, page["name"]
        assert len(parsed.alternates) == 3, page["name"]
        assert sum(1 for href, _ in parsed.alternates if href == "x-default") == 1

    assert len(titles) == 2, "títulos das duas páginas não podem coincidir"


def test_locale_switch_has_system_and_flag_links_in_header() -> None:
    for page in PAGES:
        html = _html(page)
        assert html.count('data-locale-value="') == 3, page["name"]
        assert html.index('class="site-header__controls"') < html.index(
            'class="pwm-locale-switch"'
        )
        assert html.index('class="pwm-locale-switch"') < html.index(
            'class="pwm-theme-switch"'
        )
        assert html.index('class="pwm-theme-switch"') < html.index(
            'class="site-header__actions"'
        )

        group = re.search(r'<div class="pwm-locale-switch"[^>]*>', html)
        assert group, page["name"]
        group_attrs = _attrs(group.group(0))
        assert group_attrs.get("role") == "group"
        assert group_attrs.get("aria-label") == page["group_label"]

        system = re.search(
            r'<button[^>]*data-locale-value="system"[^>]*>(.*?)</button>',
            html,
            re.DOTALL,
        )
        assert system, page["name"]
        sys_attrs = _attrs(system.group(0).split(">", 1)[0] + ">")
        assert sys_attrs.get("type") == "button", page["name"]
        assert sys_attrs.get("aria-pressed") == "false", page["name"]
        assert sys_attrs.get("aria-label") == page["system_label"], page["name"]
        assert sys_attrs.get("title") == page["system_title"], page["name"]
        assert re.search(r"\shidden(?:\s|>)", system.group(0).split(">", 1)[0] + ">")
        assert 'href="#i-globe"' in system.group(1), page["name"]
        assert '<symbol id="i-globe"' in html, page["name"]

        expected = {
            "en-US": {
                "href": page["en_href"],
                "label": "English (US)",
                "current": page["en_current"],
                "flag_fills": ("#B22234", "#3C3B6E"),
            },
            "pt-BR": {
                "href": page["pt_href"],
                "label": "Português (Brasil)",
                "current": not page["en_current"],
                "flag_fills": ("#009C3B", "#FFDF00", "#002776"),
            },
        }
        for locale, spec in expected.items():
            block = re.search(
                rf'<a[^>]*data-locale-value="{locale}"[^>]*>.*?</a>',
                html,
                re.DOTALL,
            )
            assert block, f'{page["name"]}: link {locale} ausente'
            opening = block.group(0).split(">", 1)[0] + ">"
            anchor = _attrs(opening)
            body = block.group(0).split(">", 1)[1]
            assert anchor.get("href") == spec["href"], (page["name"], locale)
            assert anchor.get("hreflang") == locale, (page["name"], locale)
            assert anchor.get("lang") == locale, (page["name"], locale)
            assert anchor.get("aria-label") == spec["label"], (page["name"], locale)
            assert anchor.get("title") == spec["label"], (page["name"], locale)
            classes = anchor.get("class", "").split()
            assert ("pwm-locale-btn--active" in classes) is spec["current"], (
                page["name"], locale
            )
            assert (anchor.get("aria-current") == "page") is spec["current"], (
                page["name"], locale
            )
            assert 'class="pwm-flag"' in body and 'viewBox="0 0 28 20"' in body, (
                page["name"], locale
            )
            for fill in spec["flag_fills"]:
                assert f'fill="{fill}"' in body, (page["name"], locale, fill)


def test_locale_prepaint_script_resolves_and_redirects_before_css() -> None:
    for page in PAGES:
        html = _html(page)
        script_start = html.index('localStorage.getItem("pwm.locale")')
        css_start = html.index('<link rel="stylesheet"')
        assert script_start < css_start, (
            f'{page["name"]}: resolução de idioma precisa rodar antes do CSS'
        )
        prepaint = html[
            html.rfind("<script>", 0, script_start) : html.index("</script>", script_start)
        ]
        for needle in (
            'localStorage.getItem("pwm.locale")',
            '"system"', '"en-US"', '"pt-BR"',
            "navigator.languages", "navigator.language",
            'indexOf("pt")', 'indexOf("en")',
            'getAttribute("data-locale")',
            'getAttribute("data-locale-alt")',
            "window.location.replace(",
            "window.location.hash",
            "catch", "return;",
        ):
            assert needle in prepaint, f'{page["name"]}: pré-pintura de idioma sem {needle}'
        assert 'data-locale-alt="' in html, page["name"]


def test_locale_runtime_is_local_preference_aware_and_escapable() -> None:
    js = SCRIPT.read_text(encoding="utf-8")
    for needle in (
        'const STORAGE_KEY = "pwm.locale"',
        'const VALID = new Set(["system", "en-US", "pt-BR"])',
        "navigator.languages",
        "navigator.language",
        "localStorage.getItem(STORAGE_KEY)",
        "localStorage.setItem(STORAGE_KEY, value)",
        "window.location.href = otherHref + window.location.hash",
        "window.location.replace(otherHref + window.location.hash)",
        '"languagechange"',
        "pwm-locale-btn--active",
        'setAttribute("aria-pressed"',
        "systemButton.hidden = false",
        "data-locale-value",
        "data-locale-alt",
        "catch",
    ):
        assert needle in js, f"runtime de idioma sem {needle}"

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


def test_copy_feedback_copy_is_per_language_in_data_attributes() -> None:
    for page in PAGES:
        html = _html(page)
        buttons = re.findall(r'<button[^>]*class="copy-button"[^>]*>', html)
        assert len(buttons) == 2, page["name"]
        for tag in buttons:
            attrs = _attrs(tag)
            assert attrs.get("data-copied-label") == page["copy_copied"], page["name"]
            assert attrs.get("data-copy-ok") == page["copy_ok"], page["name"]
            assert attrs.get("data-copy-fail") == page["copy_fail"], page["name"]


def test_pages_share_structure_and_do_not_leak_the_other_language() -> None:
    parsed = {page["name"]: _parse(page["index"]) for page in PAGES}
    en = parsed["en-US"]
    pt = parsed["pt-BR"]

    for key in (
        "act", "act--flip", "limit-item", "limit-note",
        "stage-layer--before", "stage-layer--after",
        "copy-button", "pwm-theme-btn", "pwm-locale-btn",
        "context-card", "persona-pair", "launcher-tile", "context-chip",
    ):
        assert en.classes[key] == pt.classes[key], f"estrutura divergente: {key}"

    for tag in ("h1", "h2", "h3", "main", "header", "footer"):
        assert en.tags[tag] == pt.tags[tag], f"tags divergentes: {tag}"

    assert en.symbols == pt.symbols, "sprite de ícones divergente"
    assert set(en.uses) == set(pt.uses), "ícones usados divergem"
    assert len(en.ids) == len(pt.ids), "quantidade de ids divergente"
    common_ids = {
        "top", "hero-title", "hero-stage-caption", "spec-title",
        "install-commands", "ai-install-prompt", "copy-status",
    }
    assert common_ids <= en.ids and common_ids <= pt.ids

    for page in PAGES:
        text = _text_content(page)
        for leak in page["leaks"]:
            assert leak not in text, f'{page["name"]}: vazamento de idioma: {leak!r}'


def test_header_css_fits_locale_switch_and_compact_breakpoints() -> None:
    css = STYLES.read_text(encoding="utf-8")
    for needle in (
        ".site-header__controls {",
        ".pwm-theme-switch,\n.pwm-locale-switch {",
        ".pwm-theme-btn,\n.pwm-locale-btn {",
        ".pwm-flag {",
        "width: 20px;",
        "height: 14px;",
        "box-shadow: 0 0 0 1px var(--border-soft);",
        "@media (max-width: 70rem)",
        "@media (max-width: 48rem)",
        '@media (max-width: 30rem)',
        '"brand actions"',
        '"controls controls"',
        "--header-h: 7rem;",
        "justify-self: stretch;",
        "gap: 1px;",
        "padding: 1px;",
    ):
        assert needle in css, f"CSS do header/seletor de idioma sem {needle}"
    assert "pwm-locale-btn--active" in css
    assert "pwm-locale-btn:focus-visible" in css

    switch_block = re.search(
        r"\.pwm-theme-switch,\n\.pwm-locale-switch \{(.*?)\n\}", css, re.DOTALL
    )
    button_block = re.search(
        r"\.pwm-theme-btn,\n\.pwm-locale-btn \{(.*?)\n\}", css, re.DOTALL
    )
    assert switch_block and "border-radius: 999px;" in switch_block.group(1)
    assert button_block and "border-radius: 999px;" in button_block.group(1)
