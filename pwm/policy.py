"""Policy do runtime (docs/addons-ui-v2.md §0/D14 — instalação silenciosa).

Escopo: `runtime/distribution/policies.json` é lido por TODOS os perfis do
runtime (Firefox não suporta policies.json por perfil). O modo silencioso
instala add-ons via `ExtensionSettings[id] = {installation_mode:
"normal_installed", install_url}` na abertura de cada perfil — o mesmo
mecanismo que já instala o uBlock (entrada pré-existente, NÃO gerenciado por
nós). Entradas temporárias (D14/Q1): removidas quando todos os alvos são
detectados instalados — só removemos o que o próprio manager adicionou
(`data/addon-policy.json` lista as entradas gerenciadas).
"""
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from pwm import external
from pwm.logging_config import get_logger

log = get_logger("policy")


class PolicyError(RuntimeError):
    """Falha ao ler/escrever a policy do runtime."""


def policy_path() -> Path:
    return external.runtime_dir() / "distribution" / "policies.json"


def _managed_path() -> Path:
    from pwm import config

    return config.DATA_DIR / "addon-policy.json"


def _load_policy() -> dict:
    p = policy_path()
    if not p.is_file():
        raise PolicyError(f"policies.json not found: {p}")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PolicyError(f"unreadable/corrupted policies.json: {p} ({e})") from e


def _backup_policy() -> Path | None:
    """Cópia de segurança no data dir antes de qualquer escrita."""
    src = policy_path()
    if not src.is_file():
        return None
    from pwm import config

    dest = config.DATA_DIR / "policy-backups"
    dest.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = dest / f"policies-{ts}.json"
    shutil.copy2(src, out)
    return out


def _load_managed() -> dict[str, dict]:
    try:
        data = json.loads(_managed_path().read_text(encoding="utf-8"))
        return data.get("managed", {})
    except (OSError, ValueError):
        return {}


def _save_managed(managed: dict[str, dict]) -> None:

    path = _managed_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    from pwm.addons import _atomic_write_text

    _atomic_write_text(
        path,
        json.dumps({"managed": managed}, indent=1, sort_keys=True) + "\n",
        0o600,
    )


def add_extension_setting(
    addon_id: str,
    install_url: str | None,
    installation_mode: str = "normal_installed",
) -> str:
    """Merge idempotente de `ExtensionSettings[addon_id]` (com backup).

    Entrada pré-existente (ex.: uBlock do LibreWolf) fica INTACTA — retornos:
    `"added"` (criada e gerenciada), `"already-managed"` ou `"already-foreign"`
    (entrada de terceiro, não tocada — a instalación via policy já acontece
    sem intervenção nossa).
    """
    data = _load_policy()
    policies = data.setdefault("policies", {})
    ext = policies.setdefault("ExtensionSettings", {})
    existing = ext.get(addon_id)
    managed = _load_managed()
    if existing is not None:
        if addon_id in managed:
            return "already-managed"
        # entrada pré-existente de terceiro (ex.: uBlock do LibreWolf): a
        # instalação via policy acontece sem intervenção nossa e NÃO
        # registramos como gerenciada (o remove preserva o que não é nosso)
        return "already-foreign"
    _backup_policy()
    entry: dict[str, str] = {"installation_mode": installation_mode}
    if install_url:
        entry["install_url"] = install_url
    external.assert_writable(policy_path())
    ext[addon_id] = entry
    _atomic_write(policy_path(), json.dumps(data, indent=4, sort_keys=False) + "\n")
    managed[addon_id] = {"ts": _now(), "install_url": install_url}
    _save_managed(managed)
    log.info("policy: ExtensionSettings['%s'] = %s", addon_id, entry)
    return "added"


def remove_extension_setting(addon_id: str) -> bool:
    """Remove SOMENTE entradas gerenciadas por nós (nunca as de terceiros).

    False quando não gerenciamos a entrada (policy de terceiro permanece).
    """
    managed = _load_managed()
    if addon_id not in managed:
        log.info("policy: '%s' is not managed - entry preserved", addon_id)
        return False
    path = policy_path()
    if path.is_file():
        data = _load_policy()
        ext = data.get("policies", {}).get("ExtensionSettings", {})
        if addon_id in ext:
            _backup_policy()
            external.assert_writable(path)
            del ext[addon_id]
            _atomic_write(path, json.dumps(data, indent=4, sort_keys=False) + "\n")
            log.info("policy: ExtensionSettings['%s'] removed", addon_id)
    managed.pop(addon_id, None)
    _save_managed(managed)
    return True


def managed_entry(addon_id: str) -> dict | None:
    return _load_managed().get(addon_id)


def managed_entries() -> list[dict]:
    """Entradas gerenciadas por nós (com `active` no policies.json atual)."""
    managed = _load_managed()
    active: set[str] = set()
    try:
        ext = _load_policy().get("policies", {}).get("ExtensionSettings", {})
        active = set(ext.keys())
    except PolicyError:
        pass
    out = []
    for addon_id in sorted(managed):
        info = managed[addon_id] if isinstance(managed[addon_id], dict) else {}
        out.append({
            "addon_id": addon_id,
            "ts": info.get("ts"),
            "install_url": info.get("install_url"),
            "active": addon_id in active,
        })
    return out


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    from pwm.addons import _atomic_write_text

    _atomic_write_text(path, text, 0o644)
