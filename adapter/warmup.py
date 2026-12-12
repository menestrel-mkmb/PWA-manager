"""Warm-up pós-unlock (F2.2 do plano mestre v2): em um boot FS-mode, tudo
que depende do DB roda SOMENTE aqui, quando a chave existe na RAM.

Contrato:
- `post_unlock_warmup(aes_key)` — chamado pelo `/auth/unlock` após
  `store.set_key`: deriva a db_key (HKDF `pwm-db`), migra o DB para cipher
  (idempotente, F2.1) e executa os passos que o lifespan não completou.
- `post_lock_cleanup()` — chamado em lock/wipe/shutdown: apaga a db_key até
  da RAM (o arquivo em repouso fica cifrado).
- Cada passo tolera falha e registra em log: warm-up nunca derruba o unlock
  (o DB segue usável em estado de transição/plaintext até migrar).
"""

from pwm.logging_config import get_logger

log = get_logger("warmup")

# Idempotência do watcher/warm-up: múltiplos unlocks não duplicam trabalho.
_warmup_done = False
_warmup_failed = False


def reset_warmup_state() -> None:
    global _warmup_done, _warmup_failed
    _warmup_done = False
    _warmup_failed = False


def warmup_pending() -> bool:
    """True quando o boot FS-mode não completou e o warmup não rodou."""
    return not _warmup_done or _warmup_failed


def post_unlock_warmup(aes_key: bytes) -> None:
    """Chave de banco na RAM + trabalho pós-boot que exigia o DB."""
    global _warmup_done

    # v3/D3+I4: selo dos metadados — PRIMEIRO passo do warm-up: o config
    # vivo precisa estar aberto antes de _import_sites_from_config/
    # _sync_live_config (e do `config_ok` do fs-mode). Falha de arquivo
    # individual nunca derruba o 204 do unlock; report vai ao log.
    try:
        from pwm import meta

        report = meta.unseal_all(aes_key)
        for f in report["failed"]:
            log.warning("unseal de metadado falhou: %s: %s", f["id"], f["error"])
        if report["sealed"]:
            log.info("Selo de metadados aberto: %d artefato(s)", len(report["sealed"]))
    except Exception:
        log.exception("unseal dos metadados (v3) falhou — disco segue em transição")

    from pwm import db, effective

    db.set_database_key(db.derive_db_key(aes_key))

    try:
        if from_pwm_needs_migration():
            from pwm import vault

            if vault.load_vault() is None:
                # Sem salt não há como rederivar a db_key depois do restart:
                # cifrar aqui deixaria o DB inabrível. O próximo
                # /config/crypto-params cria o cofre e um novo unlock migra.
                log.warning(
                    "Migração SQLCipher adiada: vault.json ausente (chave sem salt)"
                )
            else:
                migrated = db.migrate_db_to_cipher(aes_key)
                if migrated:
                    log.info("Migração SQLCipher concluída no unlock")
    except Exception:
        log.exception("Falha na migração do DB (F2.1) — retrará no próximo unlock")

    try:
        db.initialize_db()  # idempotente: schema no estado final (cipher)
    except Exception:
        log.exception("initialize_db pós-unlock falhou")

    try:
        from adapter.routes import system as _sys

        _sys._import_sites_from_config()
        _sys._sync_live_config()
    except Exception:
        log.exception("import/sync do config vivo pós-unlock falhou")

    try:
        from pwm.db import set_runtime_state

        effective.set_reconcile_pending(effective.has_encrypted_active_profiles())
        set_runtime_state(effective.APPLY_PROGRESS_KEY, {"running": False})
    except Exception:
        log.exception("flags pós-unlock (reconcile/progress) falharam")

    try:
        if effective.install_mode_active():
            from adapter.routes import system as _sys

            _sys._start_watcher()
    except Exception:
        log.exception("start do watcher pós-unlock falhou")

    _warmup_done = True
    log.info("Warm-up pós-unlock completo")


def from_pwm_needs_migration() -> bool:
    """True quando o DB em disco ainda é plaintext (pré-F2.1)."""
    from pwm import db

    return db.DB_PATH.exists() and not db.db_file_encrypted()


def post_lock_cleanup() -> None:
    """Wipe da db_key na RAM: o arquivo fica seguro em repouso."""
    from pwm import db

    db.clear_database_key()
    reset_warmup_state()
