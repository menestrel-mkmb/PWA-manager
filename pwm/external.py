"""Stores externos do host e a guarda de escrita (ES-D1…ES-D6).

Quatro caminhos do sistema ficam FORA de `DATA_DIR` e sobrevivem a qualquer
`PWM_DATA_DIR` customizado (docs/external-stores-isolation.md, §0.1):

  ES-3  profiles reais do firefoxpwa   ~/.local/share/firefoxpwa/profiles
  ES-4  catálogo do firefoxpwa         ~/.local/share/firefoxpwa/config.json
  ES-5  launchers                      ~/.local/share/applications
  ES-6  config vivo                    ~/.config/pwa-manager/config.json

No incidente de 2026-09-29 uma segunda instância com `PWM_DATA_DIR` próprio
leu os 90 profiles vivos daqui, cifrou os `.aes` para o SEU data dir e apagou
os diretórios reais — o `rm -rf` do sandbox levou a cópia junto.

Duas camadas (escolhidas em ES-D1/ES-D4):

1. **raiz única** — `PWM_EXTERNAL_HOME` ancora os quatro stores de host;
   sem a variável a raiz é `Path.home()` (comportamento idêntico ao de hoje).
2. **guarda** — `assert_writable()` recusa escrita num store de host sem
   autorização: `PWM_EXTERNAL_HOME` declarado **ou** `PWM_HOST_STORES=1`.

Este módulo NÃO importa `pwm.config` no topo: `config` importa ESTE módulo
(para `LIVE_CONFIG_PATH`), então a leitura de `DATA_DIR` aqui é lazy.
"""
import os
from pathlib import Path
from typing import Any

from pwm.logging_config import get_logger

log = get_logger("external")

EXTERNAL_HOME_ENV = "PWM_EXTERNAL_HOME"
HOST_STORES_ENV = "PWM_HOST_STORES"

# Overrides finos por store (ES-D2): vencem a raiz.
ENV_REAL_PROFILES = "PWM_REAL_PROFILES_DIR"
ENV_FIREFOX_CONFIG = "PWM_FIREFOX_CONFIG"
ENV_APPS_DIR = "PWM_APPS_DIR"
ENV_LIVE_CONFIG = "PWM_LIVE_CONFIG"
ENV_TEMPLATE_DIR = "PWM_TEMPLATE_DIR"


class HostStoreBlockedError(PermissionError):
    """Escrita num store externo do host sem autorização (ES-D6)."""


def _block_hint() -> str:
    """As DUAS correções possíveis, na ordem preferida (ES-D6)."""
    return (
        "Corrija com uma das duas:\n"
        f"  1) declare a raiz única: {EXTERNAL_HOME_ENV}=$HOME\n"
        f"  2) ou autorize os stores do host: {HOST_STORES_ENV}=1 "
        "na Environment= da unit do systemd"
    )


def external_home_declared() -> bool:
    """True quando a raiz única veio explícita da env (ES-D4)."""
    return bool(os.environ.get(EXTERNAL_HOME_ENV))


def external_home() -> Path:
    """Raiz dos stores de host: `PWM_EXTERNAL_HOME` ou `$HOME` (ES-D1)."""
    raw = os.environ.get(EXTERNAL_HOME_ENV)
    return Path(raw) if raw else Path.home()


def is_authorized() -> bool:
    """Escape hatch universal (ES-D5): lido DIRETO de `os.environ` — nunca de
    `Settings`, que é `extra="forbid"` e derruba o boot com chave desconhecida.
    """
    return os.environ.get(HOST_STORES_ENV) == "1"


def _data_home(root: Path) -> Path:
    """`$XDG_DATA_HOME` só quando a raiz é a default (ES-D1)."""
    if not external_home_declared():
        xdg = os.environ.get("XDG_DATA_HOME")
        if xdg:
            return Path(xdg)
    return root / ".local" / "share"


def _override(env_key: str, default: Path) -> Path:
    raw = os.environ.get(env_key)
    return Path(raw) if raw else default


def real_profiles_dir() -> Path:
    """ES-3: profiles reais do firefoxpwa."""
    default = _data_home(external_home()) / "firefoxpwa" / "profiles"
    return _override(ENV_REAL_PROFILES, default)


def template_dir() -> Path | None:
    """ES-7: template do firefoxpwa (perfis novos copiam TODO o conteúdo).

    `firefoxpwa profile create --template` usa o diretório `*.template` mais
    recente sob `.../firefoxpwa/template/`. Retorna `None` quando não há
    template (a aba Scripts desabilita a ação com essa razão).
    """
    raw = os.environ.get(ENV_TEMPLATE_DIR)
    if raw:
        p = Path(raw)
        return p if p.is_dir() else None
    root = _data_home(external_home()) / "firefoxpwa" / "template"
    if not root.is_dir():
        return None
    candidates = sorted(
        (c for c in root.glob("*.template") if c.is_dir()),
        key=lambda c: c.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def firefoxpwa_config_path() -> Path:
    """ES-4: catálogo (`config.json`) do firefoxpwa."""
    default = _data_home(external_home()) / "firefoxpwa" / "config.json"
    return _override(ENV_FIREFOX_CONFIG, default)


def runtime_dir() -> Path:
    """ES-8: runtime (Firefox/LibreWolf binário + `distribution/`).

    É aqui que vive `distribution/policies.json` — global a TODOS os perfis
    do runtime (Firefox não lê policies.json por perfil; docs/addons-ui-v2.md
    §0 E4).
    """
    return _data_home(external_home()) / "firefoxpwa" / "runtime"


def apps_dir() -> Path:
    """ES-5: launchers `.desktop`/`.deskcrypt` do menu."""
    return _override(ENV_APPS_DIR, _data_home(external_home()) / "applications")


def live_config_path() -> Path:
    """ES-6: config vivo consumido pelo sync.

    Sem `XDG_CONFIG_HOME`: reproduz o caminho histórico
    `~/.config/pwa-manager/config.json` (`pwm/config.py`).
    """
    default = external_home() / ".config" / "pwa-manager" / "config.json"
    return _override(ENV_LIVE_CONFIG, default)


def store_paths() -> dict[str, Path]:
    """Os quatro stores de host, na ordem da tabela ES-3…ES-6."""
    return {
        "real_profiles": real_profiles_dir(),
        "firefoxpwa_config": firefoxpwa_config_path(),
        "apps": apps_dir(),
        "live_config": live_config_path(),
    }


def _data_dir() -> Path:
    """Lazy: `pwm.config` importa este módulo (ciclo quebrado por aqui)."""
    from pwm import config

    return config.DATA_DIR


def _norm(path: Path) -> Path:
    try:
        return Path(os.path.realpath(str(path)))
    except OSError:  # pragma: no cover — realpath só falha em caminho inválido
        return Path(os.path.abspath(str(path)))


def _under(path: Path, root: Path | None) -> bool:
    if root is None:
        return False
    return path.is_relative_to(_norm(root))


def can_write(path: Path | str) -> bool:
    """True quando a escrita de `path` está autorizada (ES-D4).

    Libera se o caminho está sob `DATA_DIR` (o próprio data dir do app, que
    `PWM_DATA_DIR` já isola), ou sob a raiz **declarada**, ou com a flag.
    """
    if is_authorized():
        return True
    p = _norm(Path(path))
    if _under(p, _data_dir()):
        return True
    return external_home_declared() and _under(p, external_home())


def assert_writable(path: Path | str) -> None:
    """Guarda nos pontos de escrita de store de host (ES-D4/ES-D6).

    Propaga `HostStoreBlockedError` — sem mudança de API: quem chama só
    vê uma exceção nova na família `PermissionError`.
    """
    if can_write(path):
        return
    message = f"Escrita bloqueada em store externo do host: {path}\n{_block_hint()}"
    log.error("host store bloqueado: %s", path)
    raise HostStoreBlockedError(message)


def status() -> dict[str, Any]:
    """Estado da guarda para o `pwm deps-check` (ES-D7)."""
    stores = {
        name: {"path": str(p), "writable": can_write(p)}
        for name, p in store_paths().items()
    }
    return {
        "external_home": str(external_home()),
        "external_home_declared": external_home_declared(),
        "host_stores_flag": is_authorized(),
        "authorized": is_authorized() or all(s["writable"] for s in stores.values()),
        "stores": stores,
    }
