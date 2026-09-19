import json
import shutil
from pathlib import Path
from typing import Any

from pwm.db import get_connection, get_runtime_state
from pwm.logging_config import get_logger

log = get_logger("merge")

INSTALL_MODE_KEY = "install_mode"


def _install_mode_active() -> bool:
    """True quando o modo instalação está ativo no runtime_state."""
    state = get_runtime_state(INSTALL_MODE_KEY)
    return bool(state and state.get("enabled"))


def generate_config() -> dict[str, Any]:
    """Gera config.complete.json a partir do DB.

    Retorna dict com chaves ordenadas alfabeticamente em TODOS os níveis.
    Somente leitura: nunca escreve em disco (escrita é do caller).

    Quando o modo instalação está ativo, TODAS as personas são consideradas
    habilitadas (ignora o flag enabled do DB) para que sites recém-instalados
    sejam reconhecidos e atribuídos independentemente do estado atual.
    """
    install_mode = _install_mode_active()
    where_filter = "" if install_mode else "WHERE enabled = 1"

    with get_connection() as conn:
        personas = conn.execute(f"""
            SELECT id, name FROM personas
            {where_filter}
            ORDER BY sort_order, name
        """).fetchall()

        if not personas:
            return {"personas": {}, "sites": {}}

        persona_ids = [p["id"] for p in personas]
        placeholders = ",".join("?" * len(persona_ids))

        # JOIN com personas + ORDER BY sort_order garante dedup determinístico:
        # site duplicado fica na persona de menor sort_order (primeiro wins)
        sites = conn.execute(f"""
            SELECT s.app_id, s.name, s.url, s.icon_url, ps.persona_id
            FROM sites s
            JOIN persona_sites ps ON s.app_id = ps.app_id
            JOIN personas p ON p.id = ps.persona_id
            WHERE ps.persona_id IN ({placeholders})
            ORDER BY p.sort_order, p.name, s.name
        """, persona_ids).fetchall()

    result: dict[str, Any] = {
        "personas": {
            p["id"]: {"name": p["name"], "sites": {}} for p in personas
        },
        "sites": {},
    }

    seen_apps: set[str] = set()
    for site in sites:
        aid = site["app_id"]
        if aid in seen_apps:
            continue  # Dedup global: primeiro wins (menor sort_order)
        seen_apps.add(aid)
        result["personas"][site["persona_id"]]["sites"][aid] = {
            "name": site["name"],
            "url": site["url"],
            "icon": site["icon_url"],
        }

    # Contrato de ordenação recursiva (diff manual sempre possível)
    return json.loads(json.dumps(result, sort_keys=True))


def write_config(output_path: Path, backup_path: Path | None = None) -> None:
    """Escreve config com backup do estado anterior válido.

    Backup via copy2 (não move): o original permanece intocado
    até o replace atômico concluir.
    """
    config = generate_config()
    content = json.dumps(config, indent=2, ensure_ascii=False) + "\n"

    if backup_path and output_path.exists():
        try:
            json.loads(output_path.read_text())
            shutil.copy2(output_path, backup_path)
        except json.JSONDecodeError:
            pass  # Não faz backup de arquivo corrompido

    # Atomic write
    tmp = output_path.with_suffix(".json.tmp")
    tmp.write_text(content)
    tmp.replace(output_path)
    log.info("Config escrito: %s (%d personas)",
             output_path.name, len(config.get("personas", {})))
