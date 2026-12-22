import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pwm import config
from pwm.config import DB_PATH, LIVE_CONFIG_PATH, PROFILES_DIR
from pwm.db import get_connection
from pwm.logging_config import get_logger

log = get_logger("recovery")


def manifest_path() -> Path:
    """Manifesto fica no DATA_DIR (0600), nunca em /tmp compartilhado."""
    return config.DATA_DIR / "recovery-manifest.json"


def run_full_scan(strict: bool = False) -> dict:
    """Scan completo pós-boot. Retorna manifesto de anomalias.

    strict=True → lança SystemExit(1) se a INTEGRIDADE falhar (DB ilegível).
    Anomalias 'normais' (orphan/unmanaged/missing/pending/drift) apenas
    warnam: a RecoveryView existe para resolvê-las com o usuário.

    FS-mode (Fase 2 do mestre, R7): DB cifrado sem chave no clamor do boot —
    quick_check e comparações de DB não rodam; manifesto sai com `fs_mode: true`
    e `db_ok=None` (não é falha): `strict` NÃO aborta. Conclusão pós-unlock.
    """
    from pwm.db import DatabaseLockedError, db_file_encrypted, get_database_key

    manifest: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "requires_auth": False,
        "fs_mode": False,
        "anomalies": {
            "unmanaged_decrypted": [],
            "orphan_archives": [],
            "missing_profiles": [],
            "external_installs": [],
            "pending_decrypt": [],
            "config_drift": [],
            "real_pending_decrypt": [],
            "real_missing_profiles": [],
        },
        "integrity": {"db_ok": False, "config_ok": False},
    }

    # FS-mode: DB cipher + sem chave + cofre presente (cofre restaurado =
    # instalação real em repouso; arquivo cifrado-sem-cofre é corrupção —
    # cai no caminho de quick_check normal e `--strict` aborta).
    pre_unlock_pending = db_file_encrypted() and get_database_key() is None
    from pwm.vault import load_vault, sentinel_exists

    fs_mode = pre_unlock_pending and load_vault() is not None

    # Estado virgem (plano web-first-run, Fase A1): 0 DB + 0 sentinela +
    # 0 `.aes` (manager e real) = nada criptografado existe — nem cofre
    # sozinho conta como dado (salt puro, sem desbloqueio registrado).
    # Não é veredicto de integridade: `db_ok=None` e o `--strict` NÃO
    # aborta — é o que permite o serviço subir sem `pwm init` (o onboarding
    # web cria vault/hash/DB no primeiro acesso; cobre também a janela
    # pós-`initialize` e pré-primeiro-unlock, em que o vault já existe).
    # Cobre o caminho obsoleto: cofre sem DB com sentinela presente era
    # tratado como perda de DB e segue abortando.
    from pwm import profiles_io
    from pwm.config import REAL_ARCHIVE_DIR

    _aes = list(PROFILES_DIR.glob("*.aes")) if PROFILES_DIR.exists() else []
    _aes_real = profiles_io.archive_paths(REAL_ARCHIVE_DIR)
    virgin = not DB_PATH.exists() and not sentinel_exists() and not _aes and not _aes_real

    # 1. Integridade do DB (fonte de verdade): quick_check real
    db_ok: bool | None = False
    if fs_mode:
        manifest["fs_mode"] = True
        manifest["integrity"]["db_ok"] = None
        log.info("FS-mode: encrypted DB without key - DB checks deferred to unlock")
    elif virgin:
        db_ok = None
        manifest["integrity"]["db_ok"] = None
        log.info(
            "Virgin state: no DB/vault/sentinel/.aes - "
            "integrity deferred to first unlock (web onboarding)"
        )
    else:
        db_ok = DB_PATH.exists() and DB_PATH.stat().st_size > 0
        if db_ok:
            try:
                with get_connection() as conn:
                    quick = conn.execute("PRAGMA quick_check").fetchone()[0]
                db_ok = quick == "ok"
                if not db_ok:
                    log.error("DB quick_check failed: %s", quick)
            except DatabaseLockedError:
                # Corrupção pode mascarar "cifrado" — só conta como FS-mode
                # COM cofre presente (R7 legítimo); sem cofre = falha real.
                if load_vault() is not None:
                    manifest["integrity"]["db_ok"] = None
                    manifest["fs_mode"] = True
                    strict = False  # sem veredicto a relatar
                    db_ok = None
                else:
                    log.error("Unreadable DB without vault: treated as corruption")
                    db_ok = False
            except Exception as e:  # noqa: BLE001 — qualquer DB ilegível conta
                log.error("Unreadable DB: %s", e)
                db_ok = False
        if not manifest["fs_mode"]:
            manifest["integrity"]["db_ok"] = db_ok

    # 2. Config vivo legível? (drift semântico fica para pwm sync / UI)
    # v3: config vivo SELADO (par `.aes`) não é "ok" nem "drift" — não foi
    # verificado (config_ok: None, idem db_ok em FS-mode); o deselo acontece
    # no warm-up pós-unlock.
    live_ok: bool | None = True
    if LIVE_CONFIG_PATH.exists():
        try:
            json.loads(LIVE_CONFIG_PATH.read_text())
        except (json.JSONDecodeError, OSError) as e:
            live_ok = False
            manifest["anomalies"]["config_drift"].append(
                {"entity": str(LIVE_CONFIG_PATH), "error": str(e)}
            )
            log.warning("Unreadable live config: %s", e)
    elif Path(str(LIVE_CONFIG_PATH) + ".aes").exists():
        live_ok = None
    manifest["integrity"]["config_ok"] = live_ok

    # 3. Scan de profiles cruzado com o DB (fonte de verdade)
    #    Evolução Fase 5: antes tudo era órfão/unmanaged pois ignorava o DB;
    #    agora o manifesto reflete reconciliação real (macro §4.2)
    # FS-mode (R7): sem DB não há cruzamento — anomalias vazias + fs_mode.
    if PROFILES_DIR.exists() and not manifest["fs_mode"]:
        db_profiles: set[str] = set()
        if db_ok:
            try:
                # Namespace do store gerenciado (data/profiles/) é persona id.
                # Bug corrigido na Fase 6: usava sites.profile_id (namespace
                # dos profiles REAIS), o que gerava anomalias falsas em massa.
                from pwm.db import managed_persona_ids

                db_profiles = managed_persona_ids()
            except Exception:  # noqa: BLE001 — DB ilegível → sem cruzamento
                db_profiles = set()

        archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        decrypted = {
            f.name for f in PROFILES_DIR.iterdir()
            if f.is_dir() and not f.name.startswith('.')
        }
        both = archives & decrypted  # ciclo interrompido
        decrypted_nonempty = {
            name for name in decrypted
            if any((PROFILES_DIR / name).iterdir())
        }

        manifest["anomalies"]["orphan_archives"] = sorted(
            (archives - decrypted) - db_profiles
        )
        manifest["anomalies"]["unmanaged_decrypted"] = sorted(
            (decrypted_nonempty - archives) - db_profiles
        )
        manifest["anomalies"]["missing_profiles"] = sorted(
            db_profiles - archives - decrypted
        )
        manifest["anomalies"]["pending_decrypt"] = sorted(both)

        for cat, items in manifest["anomalies"].items():
            for entity in items:
                if isinstance(entity, str):
                    log.warning("Anomaly detected: %s -> %s", cat, entity)

    # 3c. Store real do firefoxpwa (Fase 7/F5) — precisa do DB (R7: skip FS-mode)
    if db_ok and not manifest["fs_mode"]:
        from pwm import profiles_io
        from pwm.db import managed_profile_ids

        for pid in sorted(managed_profile_ids()):
            d = profiles_io.profile_path(pid)
            has_dir = d.is_dir()
            has_archive = profiles_io.archive_path(pid).exists()
            has_plain = has_dir and profiles_io.has_sensitive_data(d)
            if has_archive and has_plain:
                manifest["anomalies"]["real_pending_decrypt"].append(pid)
                log.warning("Anomaly detected: real_pending_decrypt -> %s", pid)
            elif not has_dir and not has_archive:
                manifest["anomalies"]["real_missing_profiles"].append(pid)
                log.warning("Anomaly detected: real_missing_profile -> %s", pid)

    # 4. Se há anomalias críticas, exige auth — FS-mode exige POR DEFINIÇÃO
    has_critical = any(
        v for k, v in manifest["anomalies"].items() if isinstance(v, list)
    )
    manifest["requires_auth"] = bool(has_critical) or manifest["fs_mode"]

    # Salva manifesto no DATA_DIR (atômico + 0600)
    wanted = manifest_path()
    wanted.parent.mkdir(parents=True, exist_ok=True)
    tmp = wanted.with_name(wanted.name + ".tmp")
    try:
        tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(wanted)
    finally:
        tmp.unlink(missing_ok=True)

    # strict só com VEREDICTO real: db_ok=None (FS-mode/locked) não aborta
    if strict and manifest["integrity"]["db_ok"] is False:
        log.error("--strict: DB integrity failed; aborting startup")
        raise SystemExit(1)

    return manifest
