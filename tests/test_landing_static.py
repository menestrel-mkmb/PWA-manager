"""Guardas estáticas da landing page (v1).

A landing é estática e separada do app: estes testes travam as promessas
verdadeiras (limites explícitos), a ausência de recursos de terceiros e as
decisões de escopo da v1 (sem curso, sem selo FOSS, sem instalador facilitado).
"""
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANDING = ROOT / "landing"
INDEX = LANDING / "index.html"
STYLES = LANDING / "styles.css"
SCRIPT = LANDING / "app.js"
ASSETS = LANDING / "assets"

GITHUB_REPO = "https://github.com/menestrel-mkmb/PWA-manager"
GITHUB_README = (
    "https://github.com/menestrel-mkmb/PWA-manager/blob/main/README.pt-BR.md"
)
PAGES_BASE = "https://menestrel-mkmb.github.io/PWA-manager/"
ALLOWED_EXTERNAL = {GITHUB_REPO, GITHUB_README}


class _Collector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.ids: set[str] = set()
        self.links: list[dict[str, str]] = []
        self.resources: list[tuple[str, str]] = []
        self.canonical = ""
        self.images: list[dict[str, str]] = []
        self.buttons: list[dict[str, str]] = []
        self.metas: dict[str, str] = {}
        self.classes: Counter[str] = Counter()
        self.tags: Counter[str] = Counter()
        self.uses: list[str] = []
        self.text_parts: list[str] = []
        self._in_style_or_script = False
        self._in_svg = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: value or "" for name, value in attrs}
        self.tags[tag] += 1
        for cls in data.get("class", "").split():
            self.classes[cls] += 1
        if data.get("id"):
            self.ids.add(data["id"])
        if tag == "a":
            self.links.append(data)
        if tag == "img":
            self.images.append(data)
        if tag == "button":
            self.buttons.append(data)
        if tag == "meta":
            key = data.get("name") or data.get("property")
            if key:
                self.metas[key] = data.get("content", "")
        if tag == "link" and data.get("rel") == "canonical":
            self.canonical = data.get("href", "")
        elif tag in {"script", "link"}:
            ref = data.get("src") or data.get("href")
            if ref:
                self.resources.append((tag, ref))
        if tag == "svg":
            self._in_svg += 1
        if tag == "use":
            self.uses.append(data.get("href", ""))
        if tag == "style":
            self._in_style_or_script = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style_or_script = False
        if tag == "svg" and self._in_svg:
            self._in_svg -= 1

    def handle_data(self, data: str) -> None:
        if self._in_style_or_script or self._in_svg:
            return
        self.text_parts.append(data)


def _parse() -> _Collector:
    parser = _Collector()
    parser.feed(INDEX.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _text() -> str:
    return re.sub(r"\s+", " ", " ".join(_parse().text_parts)).strip().lower()


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} não é PNG"
    assert data[12:16] == b"IHDR"
    return struct.unpack(">II", data[16:24])


def test_landing_files_and_assets_exist() -> None:
    for path in (
        INDEX,
        STYLES,
        SCRIPT,
        LANDING / "README.md",
        ASSETS / "mark.svg",
        ASSETS / "favicon.svg",
        ASSETS / "favicon-32.png",
        ASSETS / "og.png",
    ):
        assert path.is_file(), f"arquivo ausente: {path.relative_to(ROOT)}"

    assert _png_size(ASSETS / "favicon-32.png") == (32, 32)
    assert _png_size(ASSETS / "og.png") == (1200, 630)
    for svg in (ASSETS / "mark.svg", ASSETS / "favicon.svg"):
        root = ET.parse(svg).getroot()
        assert root.tag.endswith("svg")
        assert root.attrib.get("viewBox")


def test_landing_brand_assets_match_ui() -> None:
    ui_assets = ROOT / "ui" / "assets"
    for name in ("mark.svg", "favicon.svg", "favicon-32.png"):
        assert (ASSETS / name).read_bytes() == (ui_assets / name).read_bytes(), (
            f"asset de marca divergente entre landing e ui: {name}"
        )


def test_local_resources_resolve_and_no_remote_runtime_requests() -> None:
    doc = _parse()
    for tag, ref in doc.resources:
        assert not ref.startswith(("http://", "https://", "//")), (
            f"{tag} remoto na v1: {ref}"
        )
        path = (LANDING / ref).resolve()
        assert path.is_file(), f"recurso local ausente: {ref}"

    for image in doc.images:
        src = image.get("src", "")
        assert not src.startswith(("http://", "https://", "//"))
        assert (LANDING / src).resolve().is_file(), f"imagem ausente: {src}"
        assert "alt" in image, f"imagem sem alt: {src}"

    assert not re.search(r"url\(\s*['\"]?https?://", STYLES.read_text(encoding="utf-8"))
    assert "@import" not in STYLES.read_text(encoding="utf-8")

    script = SCRIPT.read_text(encoding="utf-8")
    for forbidden in (
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "EventSource",
        "sendBeacon",
        "document.cookie",
        "sessionStorage",
        "indexedDB",
    ):
        assert forbidden not in script, f"app.js não deve usar {forbidden}"

    # Único storage permitido: a preferência funcional de tema.
    assert 'const STORAGE_KEY = "pwm.theme"' in script
    assert script.count("localStorage") == 2, "localStorage só para preferência de tema"

    html_lower = INDEX.read_text(encoding="utf-8").lower()
    for tracker in ("googletagmanager", "gtag(", "google-analytics", "facebook.net", "hotjar"):
        assert tracker not in html_lower


def test_deploy_metadata_uses_github_pages_url() -> None:
    doc = _parse()
    assert doc.canonical == PAGES_BASE
    assert doc.metas["og:url"] == PAGES_BASE
    assert doc.metas["og:image"] == f"{PAGES_BASE}assets/og.png"


def test_external_links_are_only_github_repo_and_readme() -> None:
    doc = _parse()
    external = [a for a in doc.links if a.get("href", "").startswith(("http://", "https://"))]
    assert external, "a landing deve apontar para o GitHub"
    for link in external:
        assert link["href"] in ALLOWED_EXTERNAL, f"link externo não previsto: {link['href']}"
        assert link.get("target") == "_blank"
        rel = set(link.get("rel", "").split())
        assert {"noopener", "noreferrer"} <= rel

    html = INDEX.read_text(encoding="utf-8")
    assert html.count("(abre em nova aba)") == len(external), (
        "todo link externo precisa avisar que abre em nova aba"
    )


def test_internal_anchors_resolve() -> None:
    doc = _parse()
    assert {"conteudo", "top", "atos", "como-funciona", "limites", "instalar"} <= doc.ids
    for link in doc.links:
        href = link.get("href", "")
        if href.startswith("#") and len(href) > 1:
            assert href[1:] in doc.ids, f"âncora quebrada: {href}"

    for use in doc.uses:
        assert use.startswith("#") and use[1:] in doc.ids, f"ícone sem símbolo: {use}"


def test_page_has_one_h1_and_expected_landmarks() -> None:
    doc = _parse()
    assert doc.tags["h1"] == 1
    assert doc.tags["header"] >= 1
    assert doc.tags["main"] == 1
    assert doc.tags["footer"] == 1
    assert doc.tags["h2"] >= 4
    assert doc.metas["theme-color"].lower() == "#2e3440"
    assert doc.metas["description"]
    assert doc.metas["og:title"]
    assert 'lang="pt-BR"' in INDEX.read_text(encoding="utf-8")
    assert 'href="#conteudo"' in INDEX.read_text(encoding="utf-8")


def test_four_acts_and_four_limits_are_present() -> None:
    doc = _parse()
    assert doc.classes["act"] == 4
    assert doc.classes["act--flip"] == 2
    assert len(re.findall(r"data-act(?:\s|>)", INDEX.read_text(encoding="utf-8"))) == 4
    assert doc.classes["stage-layer--before"] == 4
    assert doc.classes["stage-layer--after"] == 4
    assert doc.classes["limit-note"] == 4
    assert doc.classes["limit-item"] == 8

    for act_id in ("ato-1-title", "ato-2-title", "ato-3-title", "ato-4-title"):
        assert act_id in doc.ids
    for caption_id in ("ato-1-caption", "ato-2-caption", "ato-3-caption", "ato-4-caption"):
        assert caption_id in doc.ids and f'id="{caption_id}"' in INDEX.read_text(encoding="utf-8")

    text = _text()
    assert text.count("ilustração:") >= 5


def test_truthful_claims_and_explicit_limits() -> None:
    text = _text()
    required = (
        "não analisa o documento",
        "não bloqueia links e não cria sandbox",
        "o que fica protegido são as outras personas",
        "não sabe qual conta está logada dentro do pwa",
        "se as duas personas estiverem ativas, os dois figmas ficam disponíveis",
        "não detecta phishing",
        "não verifica remetentes",
        "não impede roubo de cookies de sessão (cookie hijack)",
        "é uma camada, não a única",
        "não há desligamento por horário",
        "cifragem daquele profile fica pendente até o app fechar",
        "quando esses aplicativos estão fechados, o pwa manager cifra os profiles",
        "não é antivírus nem sandbox",
        "não inspeciona documentos, links, e-mails ou anexos",
        "não é gerenciador de senhas nem cofre de arquivos",
        "não cifra arquivos fora dos profiles gerenciados nem a partição inteira do disco",
        "não isola a navegação comum do firefox",
        "não escolhe a conta certa dentro de um app",
        "não troca personas por horário",
        "não é navegador nem instalador de pwas",
        "não roda em windows ou macos nesta versão",
    )
    for phrase in required:
        assert phrase in text, f"limite/promessa obrigatória ausente: {phrase}"

    # técnicos citados no bloco "O detalhe técnico" e nos passos
    for term in (
        "aes-256-gcm",
        "sqlcipher",
        "pbkdf2-sha256",
        "600 mil iterações",
        "32 bytes",
        "httponly",
        "127.0.0.1:8765",
        "systemd --user",
        "sem sudo",
        "sem nuvem",
    ):
        assert term in text, f"termo técnico ausente: {term}"


def test_v1_scope_is_not_leaked_into_the_page() -> None:
    html = INDEX.read_text(encoding="utf-8").lower()
    for forbidden in (
        "foss",
        "open source",
        "software livre",
        "licença",
        "licenca",
        "curso",
        "lista de espera",
        "instalador facilitado",
        "instalação facilitada",
        "instalador amigável",
        "em breve",
        "early access",
    ):
        assert forbidden not in html, f"item de v2 proibido na v1: {forbidden}"

    # afirmações que o produto não faz
    for overclaim in (
        "protege seus arquivos",
        "protege arquivos pessoais",
        "impede o cookie hijack",
        "bloqueia documentos maliciosos",
        "sandbox de documentos",
    ):
        assert overclaim not in html, f"promessa não sustentada: {overclaim}"


def test_install_quickstart_and_ai_prompt() -> None:
    html = INDEX.read_text(encoding="utf-8")
    assert "git clone https://github.com/menestrel-mkmb/PWA-manager.git" in html
    assert "cd PWA-manager" in html
    assert "./scripts/install-service.sh" in html
    assert "git@github.com" not in html
    assert "https://github.com/menestrel-mkmb/PWA-manager/blob/main/README.pt-BR.md" in html

    text = _text()
    assert "instalar com ajuda de uma ia" in text
    assert "a ia pode errar" in text
    assert "siga apenas o readme oficial" in text
    assert "espere meu ok antes de cada um" in text
    assert "não invente flags, repositórios ou atalhos" in text
    assert "o instalador não pede sudo" in text


def test_copy_buttons_are_progressive_enhancement() -> None:
    doc = _parse()
    copy_buttons = [b for b in doc.buttons if "copy-button" in b.get("class", "")]
    assert len(copy_buttons) == 2
    for button in copy_buttons:
        assert "hidden" in button, "botão de copiar precisa nascer oculto (sem JS não há botão morto)"
        assert button.get("type") == "button"
        target = button.get("data-copy-target", "")
        assert target in doc.ids, f"alvo de cópia inexistente: {target}"

    assert "copy-status" in doc.ids
    assert doc.classes["visually-hidden"] >= 1
    assert 'role="status"' in INDEX.read_text(encoding="utf-8")


def test_js_and_css_have_motion_and_focus_guards() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert "IntersectionObserver" in script
    assert "prefers-reduced-motion" in script
    assert "navigator.clipboard" in script
    assert "data-copy-target" in script
    assert "is-armed" in script and "is-seen" in script

    css = STYLES.read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css
    assert ":focus-visible" in css
    assert ".skip-link" in css
    assert "is-armed:not(.is-seen)" in css
    assert "outline: none" not in css
    assert "bootstrap" not in css.lower()


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel) for channel in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(foreground: str, background: str) -> float:
    high, low = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_nord_text_pairs_meet_wcag_aa() -> None:
    nord = {
        "nord0": "#2e3440",
        "nord1": "#3b4252",
        "nord2": "#434c5e",
        "nord4": "#d8dee9",
        "nord5": "#e5e9f0",
        "nord6": "#eceff4",
        "nord8": "#88c0d0",
        "nord13": "#ebcb8b",
        "nord14": "#a3be8c",
    }
    text_pairs = (
        ("nord6", "nord0"),
        ("nord5", "nord0"),
        ("nord4", "nord0"),
        ("nord6", "nord1"),
        ("nord5", "nord1"),
        ("nord4", "nord1"),
        ("nord6", "nord2"),
        ("nord8", "nord0"),
        ("nord8", "nord1"),
        ("nord0", "nord8"),  # texto do CTA primário
        ("nord13", "nord0"),
        ("nord13", "nord1"),
        ("nord14", "nord0"),
        ("nord14", "nord1"),
    )
    for foreground, background in text_pairs:
        ratio = _contrast(nord[foreground], nord[background])
        assert ratio >= 4.5, f"{foreground} sobre {background}: {ratio:.2f}:1 (< 4,5)"

    # papéis que não podem ser texto sobre as superfícies escuras
    assert _contrast(nord["nord0"], "#4c566a") < 2  # nord3 só como borda
    assert _contrast(nord["nord6"], "#5e81ac") < 4.5  # nord10 não recebe texto claro


def test_nord_palette_is_the_only_color_source() -> None:
    css = STYLES.read_text(encoding="utf-8").lower()
    for token in (
        "--bg: #2e3440",
        "--surface: #3b4252",
        "--surface-2: #434c5e",
        "--border: #4c566a",
        "--text: #eceff4",
        "--text-2: #e5e9f0",
        "--text-muted: #d8dee9",
        "--accent: #88c0d0",
        "--accent-2: #8fbcbb",
        "--accent-deep: #5e81ac",
        "--limit: #ebcb8b",
        "--ok: #a3be8c",
        "--danger: #bf616a",
    ):
        assert token in css, f"token Nord ausente: {token}"
    assert "#0d6efd" not in css
    assert "@font-face" not in css
