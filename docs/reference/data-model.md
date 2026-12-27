# Modelo de dados

Contratos de persistência. Fontes: `pwm/db.py`, `pwm/config.py`, `pwm/external.py`, `pwm/vault.py`, `pwm/addons.py`, `pwm/runtime_sync.py`, `pwm/runtime_profiles.py`.

## Banco SQLite — `data/persona_manager.db`

**Driver (Fase 2/v2)**: DB em repouso é **SQLCipher** (`sqlcipher3-wheels`); `db_key = HKDF(vault_key, info="pwm-db")` vive só na RAM (unlock/lock). Header do arquivo nunca é `SQLite format 3\x00`. Base plaintext é a superfície de TRANSIÇÃO (pré-F2.1): abre sem chave; migração idempotente corre no primeiro unlock (`db.migrate_db_to_cipher`, `vault.mode = "db_migration"` — receita `sqlcipher_export`; `user_version` reposto manualmente).

Conexão (`pwm/db.py`): `sqlite3.Row`/`cipher3.Row` (Row do próprio driver), autocommit (`isolation_level=None`), `PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=5000`. `SCHEMA_VERSION = 5`; migrações idempotentes aplicadas por `initialize_db()` (cipher sem chave → `DatabaseLockedError` → FS-mode adiada ao unlock). Arquivo ausente COM chave na RAM nasce CIPHER direto (init novo).

### v1 — `SCHEMA_SQL`

#### `personas`
| Coluna | Tipo | Restrições |
|---|---|---|
| `id` | TEXT | PRIMARY KEY; `uuid4().hex[:8]` (nunca `all`/`temp-new`/`unassigned`) |
| `name` | TEXT | NOT NULL |
| `enabled` | BOOLEAN | DEFAULT 0 |
| `sort_order` | INTEGER | DEFAULT 0 |
| `created_at` / `updated_at` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP |

Não existem linhas sintéticas: a migração v4 remove `all`/`temp-new` e seus vínculos; o código ignora esses ids legados e o reservado `unassigned` (`NOT IN ('all', 'temp-new', 'unassigned')`). A API deriva duas visões sem linha no DB: `all` (todos os sites detectados) e `unassigned` (sites sem vínculo real) — nunca são gravadas no DB.

#### `sites`
| Coluna | Tipo | Restrições |
|---|---|---|
| `app_id` | TEXT | PRIMARY KEY (ULID do firefoxpwa) |
| `profile_id` | TEXT | NOT NULL; ULID do perfil real; pode ser `""` |
| `name` | TEXT | NOT NULL |
| `url` | TEXT | NOT NULL |
| `icon_url` | TEXT | NULL |
| `source` | TEXT | CHECK IN (`'manager'`, `'external'`, `'imported'`) DEFAULT `'manager'` |
| `last_seen` | TIMESTAMP | NULL |
| `created_at` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP |

Escritores: `runtime_sync.sync_runtime_sites` (UPSERT de novos/alterados, `source='imported'`; remoção externa apaga `sites`/`persona_sites`/`desktop_files` e registra evento), `rebuild_db_from_snapshot` (`source='imported'`), `resolve_real_missing_forget`; `sites.profile_id` também é atualizado pela extração de perfil dedicado (`runtime_profiles.extract_site_profile`).

#### `persona_sites` (n:n)
| Coluna | Referência |
|---|---|
| `persona_id` | `personas.id` ON DELETE CASCADE |
| `app_id` | `sites.app_id` ON DELETE CASCADE |
| PK composta | `(persona_id, app_id)` |

#### `runtime_state`
| Coluna | Tipo |
|---|---|
| `key` | TEXT PRIMARY KEY |
| `value` | TEXT (JSON) |
| `updated_at` | TIMESTAMP DEFAULT CURRENT_TIMESTAMP |

Único escritor: `set_runtime_state` (INSERT OR REPLACE). Ler: `get_runtime_state(key) -> dict | None`.

#### `desktop_files`
| Coluna | Tipo | Restrições |
|---|---|---|
| `app_id` | TEXT | PRIMARY KEY, FK → `sites.app_id` |
| `original_name` | TEXT | NOT NULL |
| `is_hidden` | BOOLEAN | DEFAULT 0 |
| `updated_at` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP |

Upsert idempotente em `toggle_visibility`; lido por `detect_visibility_drift`/`reapply_visibility`.

### v2–v5 — migrações

- **v2**: tabela `scripts` (seeds `seed-permissoes`, `seed-cache-50mb`).
- **v3**: traduz títulos/descrições dos seeds para en-US.
- **v4**: remove `persona_sites` e `personas` de ids sintéticos `all`/`temp-new` (a visão "sem persona" passa a ser derivada e os sites sem persona ficam sempre ativos).
- **v5**: tabela e índice do catálogo de Cópias de Quarentena (`docs/plans/recovery-screen-enhance.md`).

#### `quarantine_index` (v5)
| Coluna | Tipo | Restrições |
|---|---|---|
| `id` | TEXT | PRIMARY KEY (`<ts>-<type>-<entity>-<rand>`) |
| `created_at` | TEXT | NOT NULL (ISO UTC, segundos) |
| `anomaly_type` / `action` / `origin` | TEXT | NOT NULL (`origin ∈ auto, manual, restore, unlock_conflict`) |
| `entity_id` / `entity_name` | TEXT | NOT NULL / DEFAULT `''` |
| `rel_path` / `key_rel_path` | TEXT | NOT NULL — caminhos relativos a `DATA_DIR` |
| `size_bytes` | INTEGER | DEFAULT 0 — tamanho do `.tar.aes` |
| `capsule_sha256` | TEXT | NOT NULL — checksum de integridade |
| `acknowledged_at` / `restored_at` | TEXT | NULL — marcadores de leitura/restauração |

Índice `idx_quarantine_group(anomaly_type, entity_id, created_at)`; listagem e poda desempatam por `rowid DESC`. A restauração atualiza metadados, `restored_at`, `reconcile_pending`/`apply_gen` na mesma transação.

#### `scripts`
| Coluna | Tipo | Restrições |
|---|---|---|
| `id` | TEXT | PRIMARY KEY (`secrets.token_hex(6)`); seeds `seed-permissoes`, `seed-cache-50mb` |
| `title` | TEXT | NOT NULL |
| `description` | TEXT | DEFAULT '' |
| `prefs` | TEXT | NOT NULL (JSON array de `{key, value}`) |
| `sort_order` | INTEGER | DEFAULT 0 |
| `created_at` / `updated_at` | TIMESTAMP | DEFAULT CURRENT_TIMESTAMP |

### Relações e namespaces

```
personas 1 ──< persona_sites >── n sites 1 ──1 desktop_files
                                  sites.profile_id ── perfil real (~/.local/share/firefoxpwa/profiles/<id>)
personas.id ──────────────────── data/profiles/<persona_id>.aes   (namespace: managed_persona_ids())
sites.profile_id ─────────────── data/profiles/<site_profile>.aes  (namespace: managed_profile_ids())
```

Duas famílias de identificador compartilham `data/profiles/`: `managed_persona_ids()` (uuids curtos de persona) e `managed_profile_ids()` (ULIDs reais distintos em `sites.profile_id`).

### Integridade e backup

- `verify_integrity() -> {ok, path, quick_check, fk_violations, schema_version}` — `PRAGMA quick_check` + `PRAGMA foreign_key_check`; DB cipher sem chave → `quick_check: "locked"` + `db_ok: None` (FS-mode). Gate CLI: FS-mode exit 0 (não trava o boot); `pwm db verify-integrity` (exit 1 real = corrupção).
- `backup_db(dest=None) -> Path` — DB cipher: ATTACH destino com a MESMA `db_key` + `sqlcipher_export` → **saída cifrada** (abre só com a mesma chave); DB plaintext (transição): API de backup do SQLite, plaintext → `backups/persona_manager.<ts>.db` chmod 0600.
- `rebuild_db_from_snapshot(snapshot_path) -> int` — INSERT OR IGNORE de `config.last_valid.json`.

## Registro de chaves `runtime_state`

| Chave | Significado | Escritores |
|---|---|---|
| `jwt_secret` | Segredo HS256 (base64 de 32 B aleatórios) | `security.get_jwt_secret()` |
| `crypto_salt` | Legada — migrada para `vault.json` por `_migrate_from_db()` | `vault.py` |
| `addon_install` | `{mode: "dialog"\|"silent", consent: bool}` — modo global de instalação de add-ons; `silent` exige `consent=true` | `addons.set_addon_install_settings` (via POST `/settings/addon-install`) |
| `runtime_sync_events` | `{items: [...]}` — histórico recente (máx. 30) de adições/remoções detectadas no runtime, com `resolved` para reinstalados | `runtime_sync.save_events` |
| `lock_conflicts` | `{items: [...]}` — últimos conflitos de desbloqueio (dados sensíveis planos movidos para Cópia de Quarentena) | `session._record_lock_conflict` |
| `recovery_auto_report` | `{items: [...]}` — relatório de auto-resoluções; itens pendentes até `acknowledged_at` | `recovery_state` |
| `recovery_auto_failures` | `{items: [...]}` — falhas de auto-resolução expostas no card manual | `recovery_state` |
| `recovery_auto_suppressed` | `{items: [...]}` — pares tipo+entidade com auto-resolução suspensa após restore manual | `recovery_state` |
| `reconcile_pending` | Flag de reconciliação pendente | `effective.set_reconcile_pending` |
| `apply_progress` | Marcador de progresso `{running, current, total, message}` | `_start_apply_marker`/`_tick`/`_finish` |
| `last_apply` | Relatório convergido `{ts, ok, locked, unlocked, hidden, shown, pending, failed, rounds}` | `converge_state`/`apply_state` |
| `apply_gen` | Contador durável de mutação; incrementado somente em `set_reconcile_pending(True)` e POST `/sites/sync` | `effective.py` |
| `pending_lock` | Pendências de lock/unlock (enriquecidas com `label`/`apps`/`in_use`) | `effective.get_pending`/`_add_pending` |
| `lock_on_logout` | `{enabled: bool}` DEFAULT True | POST `/settings/lock-on-logout` |
| `vault` | **Namespace reservado** da Fase v1 (R5 do mestre): `{mode, stage, started_at}` — `password_switch` (fases da troca de senha), `db_migration` (Fase 2 do mestre) e adições do v2; limpo quando a fase termina. **Consumo só via `vault.record_vault_state`/`clear_vault_state`** (helper único) | `vault.record_vault_state`/`clear_vault_state` |

## Mapa do filesystem

Raiz `DATA_DIR` (`PWM_DATA_DIR`, default `<repo>/data` ou `~/.local/share/pwa-manager`):

| Caminho | Papel | Componente |
|---|---|---|
| `persona_manager.db` | Banco (ver acima) | `db.py` |
| `vault.json` | salt + iterações do cofre (chmod 600) | `vault.py` |
| `key-sentinel.aes` | Sentinela (`pwm-sentinel-v1`) | `vault.py` |
| `profiles/*.aes` + `profiles/<id>/` | Cópias gerenciadas: arquivo cifrado ↔ diretório decifrado | `session.py` |
| `real-profiles/<id>.lock.aes` | Pacote selado só dos dados sensíveis do perfil real (`REAL_ARCHIVE_DIR`); o diretório do perfil permanece com prefs/histórico/caches | `session.py`, `profiles_io.py` |
| `backups/catalog-forget/<profile>-<ts>/` | Snapshot do `config.json` e `.pwm.bak` antes de esquecer um profile ausente | `catalog.py` |
| `backups/quarantine/<id>.tar.aes` + `<id>.key` | Cópia de Quarentena cifrada (manifesto + payload, DEK com duplo wrap); índice em `quarantine_index` | `quarantine.py` |
| `backups/quarantine/<id>.key.rewrap.bak` | Backup temporário do sidecar durante troca de senha; restaurado/consumido por `recover_rewrap` e removido por `commit_rewrap` | `quarantine.py`, `vault.py` |
| `backups/runtime-profiles/` | Snapshots do `config.json` do runtime antes de extrair um PWA para perfil dedicado | `runtime_profiles.py` |
| `backups/` | `persona_manager.<ts>.db` (cipher F2.3), `addon-store/<pid>/<aid>/<ts>/` + selo `<ts>.tar.aes` (v3 D11), `runtime-profiles/<app_id>-<ts>.json` (snapshot de extrações); demais pastas antigas são Cópias legadas (somente leitura na UI) | `db.py`, `quarantine.py`, `addons.py`, `meta.py`, `runtime_profiles.py` |
| `config.complete.json` / `config.last_valid.json` | Snapshot derivado / último válido — **selados PWM2 no lock** (v3: `pwm/meta.py`) | `merge.py` |
| `scripts.json` | `scripts.json` dentro do bundle de resgate (export) | `vault.export_bundle` |
| `addon-envelopes/<addon-id>.json` | Envelope de config persistido — **selado no lock** (v3) | `addons.persist_envelope` |
| `addon-state.json` | Estados de ciclo de vida + histórico (últimos 20) — **selado no lock** (v3) | `addons.record_state` |
| `addon-install.json` | Estados de instalação (`dialog`/`silent`) — **selado no lock** (v3) | `addons.launch_dialog_install`/`install_silent` |
| `addon-policy.json` | Diário de política de add-ons — **selado no lock** (v3) | `addons.py` |
| `addon-xpi/<addon-id>.xpi` | Cache de XPI (plaintext permanente, regenerável) | `addons.ensure_xpi_cache` |
| `policy-backups/` | `policies-<ts>.json` — backup antes de alterar política — **selado no lock** (v3) | `policy.py` |
| `pwm.log` | Log rotativo (3×1 MB) — plaintext permanente, sem labels humanos (v3 D6) | `logging_config.py` |
| `.op.lock` | flock de operações de perfil | `oplock.py` |
| `key-sentinel.aes` em `SENTINEL_PATH` | Ver acima | — |

Fora de `DATA_DIR` (stores host, protegidos por `external.assert_writable`):

| Caminho (default) | Papel |
|---|---|
| `~/.local/share/firefoxpwa/` | `config.json` (catálogo `profiles`/`sites`; fonte da verdade dos PWAs instalados e dos perfis do runtime), `profiles/<ulid>/`, `template/*.template`, `runtime/distribution/policies.json` |
| `~/.local/share/applications/FFPWA-*.desktop` | Launchers (→`.deskcrypt` quando oculto, chmod 0600) |
| `~/.config/pwa-manager/config.json` | Config viva (`LIVE_CONFIG_PATH`) |
| `~/.var/app/org.mozilla.firefox/...` | Fallback Flatpak, apenas com raiz default |

## Identidades e navegação de arquivos

- `.aes` — arquivo cifrado PWM2 (header 33 B: `PWM2|v|salt|nonce`; tamanho do `.aes` = clear + 49 B).
- `.lock.aes` — pacote TAR cifrado PWM2 apenas com os dados sensíveis do profile real (lock parcial); o diretório do profile nunca é removido.
- `FFPWA-<app_id>.desktop` — launcher gerado pelo firefoxpwa; `.deskcrypt` = oculto.
- `storage/default/moz-extension+++<UUID>/idb/*.sqlite` — store IndexedDB de add-on; sufixo `^userContextId=4294967295`, `user_version=416`.
- `data/addon-envelopes/` — envelope `pwm-addon-storage` v2 (`keys` = `storage.local`, `sync_keys` = `storage.sync`, `skipped`); v1 continua aceito.
- `data/backups/addon-store/...` — árvore bruta por perfil + `manifest.json` com sha256.
