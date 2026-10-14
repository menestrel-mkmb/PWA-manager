# pwm/sync

- **@purpose** Reconciliação completa DB ↔ filesystem ↔ config vivo ↔ catálogo: relatório de anomalias sem modificação de estado e um resolutor por anomalia.

A matriz completa anomalia × ação de resolução vive em `../state-machines.md`.

## Tipos

### `AnomalyType(str, Enum)`

- **@purpose** Enumeração dos 11 tipos de anomalia detectáveis; os valores são os literais usados nos payloads do relatório.
- **@contract** variants:
  - `UNMANAGED_DECRYPTED` = `"unmanaged_decrypted"` — diretório de perfil descriptografado fora do DB.
  - `ORPHAN_ARCHIVE` = `"orphan_archive"` — `.aes` sem persona correspondente.
  - `MISSING_PROFILE` = `"missing_profile"` — persona do DB sem dir e sem `.aes` (namespace gerenciado).
  - `EXTERNAL_INSTALL` = `"external_install"` — instalação externa (detecção completa na Fase 3, adapter).
  - `CONFIG_DRIFT` = `"config_drift"` — config vivo diverge do DB, ou JSON inválido.
  - `PENDING_DECRYPT` = `"pending_decrypt"` — dir + `.aes` coexistindo (ciclo interrompido, namespace gerenciado).
  - `STALE_SITE` = `"stale_site"` — site no DB mas não no `config.json` do firefoxpwa.
  - `DESKTOP_VISIBILITY_DRIFT` = `"desktop_visibility_drift"` — `.desktop` recriado externamente (firefoxpwa site update).
  - `REAL_PENDING_DECRYPT` = `"real_pending_decrypt"` — profile real do firefoxpwa com dir + `.aes` coexistindo.
  - `REAL_MISSING_PROFILE` = `"real_missing_profile"` — profile real do firefoxpwa ausente (sem dir e sem `.aes`).
  - `CATALOG_DRIFT` = `"catalog_drift"` — entrada suspensa do catálogo recriada externamente.

### `SyncReport`

- **@purpose** Acumulador de anomalias + flags de consistência por domínio.
- **@contract** fields: `anomalies: list[dict[str, Any]]` (cada item `{"type", "entity_id", "details"}`), `db_consistent: bool`, `fs_consistent: bool`, `config_valid: bool` — todos `True` por padrão.

### `SyncReport.add_anomaly(type_: AnomalyType, entity_id: str, details: dict[str, Any])`

- **@purpose** Registra uma anomalia e marca a flag de domínio correspondente.
- **@contract** inputs: tipo, id da entidade (ou `"*"` quando a resolução é agregada/global) e detalhes livres; outputs: `None`.
- **@constraints** `fs_consistent` vira `False` com `MISSING_PROFILE`, `ORPHAN_ARCHIVE` ou `REAL_MISSING_PROFILE`; `config_valid` vira `False` com `CONFIG_DRIFT`.

### `SyncReport.requires_resolution`

- **@purpose** Propriedade: verdadeira com pelo menos uma anomalia acumulada.

## Execução

### `run_sync(live_config_path: Path | None = None) -> SyncReport`

- **@purpose** Reconciliação completa; NUNCA modifica estado, apenas reporta.
- **@contract** inputs: caminho alternativo do config vivo (default: `LIVE_CONFIG_PATH`); outputs: `SyncReport` preenchido; errors: nenhum tipado — config ilegível vira anomalia, não exceção.
- **@constraints** Cobertura da varredura:
  1. FS do namespace gerenciado (`PROFILES_DIR`): órfãos (`orphan_archive`), descriptografados não gerenciados (`unmanaged_decrypted`), personas sem rastro (`missing_profile`) e ciclo interrompido (`pending_decrypt`).
  2. Sites: `stale_site` só para o que o firefoxpwa removeu externamente — sites suspensos pelo catalog lock e sites que ainda têm launcher (restoráveis) não são stale; config ilegível pula a checagem.
  3. Config vivo: comparado ao `generate_config()`; JSON inválido vira `config_drift` com `error`, divergência com `diff_summary`.
  4. `.desktop`: `desktop_visibility_drift` por app detectado, detalhes incluem hint de resolução.
  5. Catálogo: um único item `catalog_drift` agregado (`entity_id="*"`, sites amostrados em até 20 + hint), já que a resolução é global.
  6. Profiles reais do firefoxpwa: `real_pending_decrypt` (dir + `.aes`) e `real_missing_profile` (nenhum dos dois) por profile gerenciado.

## Resolutores

Cada função corrige UMA anomalia; nenhuma é destrutiva para dados além do que descreve.

### `resolve_orphan_archive(entity_id: str) -> Path`

- **@purpose** Move o `.aes` órfão para `backups/` (arquivamento manual reversível).
- **@contract** outputs: caminho de destino em `BACKUP_DIR`; errors: `FileNotFoundError` — archive inexistente.

### `resolve_unmanaged_import(profile_id: str) -> str`

- **@purpose** Importa perfil descriptografado como persona gerenciada (mesmo id, desabilitada) — o sync deixa de reportar essa entidade como anomalia.
- **@contract** outputs: id importado.
- **@sideEffects** INSERT em `personas` com `enabled=0` e `sort_order` máximo + 1.

### `resolve_missing_forget(persona_id: str) -> None`

- **@purpose** Esquece persona cujos arquivos sumiram — remove a intenção do DB.
- **@contract** errors: `FileNotFoundError` — persona inexistente.
- **@sideEffects** DELETE em `personas` e em suas associações `persona_sites`.

### `regenerate_config() -> Path`

- **@purpose** Resolve `config_drift` regenerando o derivado a partir do DB e publicando o config VIVO junto do snapshot.
- **@contract** outputs: caminho publicado (via `publish_config`).

### `restore_snapshot() -> Path`

- **@purpose** Resolve `config_drift` confiando no último snapshot gerado — copia por cima do config vivo, sem tocar no DB.
- **@contract** outputs: caminho do snapshot efetivamente copiado (`config.complete.json`, preferido, senão `config.last_valid.json`); errors: `FileNotFoundError` — nenhum snapshot disponível.
- **@sideEffects** Sobrescreve o config vivo (`assert_writable` antes).

### `resolve_missing_relink(persona_id: str, found_name: str) -> Path`

- **@purpose** Usuário renomeou/movou a pasta: aponta de volta ao id esperado, renomeando.
- **@contract** outputs: caminho destino; errors: `FileNotFoundError` — origem não é diretório; `FileExistsError` — destino já existe.

### `resolve_missing_restore_archive(persona_id: str) -> Path`

- **@purpose** O `.aes` da persona está em `backups/`: traz de volta para `profiles/`.
- **@contract** outputs: caminho de destino do `.aes`; errors: `FileNotFoundError` — backup inexistente.

### `resolve_pending_complete(profile_id: str, master_password: bytes) -> Path`

- **@purpose** Conclui ciclo interrompido: re-criptografa o dir sobre o `.aes` antigo.
- **@contract** inputs: perfil + senha mestra; outputs: caminho do archive re-criptografado; errors: `FileNotFoundError` — perfil ausente.

### `resolve_pending_discard(profile_id: str) -> Path`

- **@purpose** Descarta o dir parcial e mantém o `.aes` já válido (namespace gerenciado).
- **@contract** outputs: caminho do `.aes` mantido; errors: `FileNotFoundError` — dir inexistente.
- **@sideEffects** `rmtree` do diretório parcial.

### `resolve_stale_forget(site_id: str) -> None`

- **@purpose** Remove site stale do DB (removido do firefoxpwa externamente).
- **@contract** errors: `FileNotFoundError` — site inexistente no DB.
- **@sideEffects** DELETE em `persona_sites` e `sites` para o `app_id`.

### `resolve_real_pending_complete(profile_id: str) -> Path`

- **@purpose** Conclui ciclo interrompido no profile REAL: mantém o dir e remove o `.aes`.
- **@contract** outputs: caminho do dir do profile; errors: `FileNotFoundError` — `.aes` inexistente.

### `resolve_real_pending_discard(profile_id: str) -> Path`

- **@purpose** Descarta o dir parcial e mantém o `.aes` (fonte confiável) — para o namespace real.
- **@contract** outputs: caminho do `.aes` mantido; errors: `FileNotFoundError` — dir inexistente; `PermissionError` — profile em uso (nunca `rmtree` de diretório que o Firefox está usando).

### `resolve_real_missing_forget(profile_id: str) -> int`

- **@purpose** Profile real ausente (sem dir e sem `.aes`): remove as referências do DB.
- **@contract** outputs: número de sites removidos.
- **@sideEffects** Remove os sites que apontavam para o profile (e suas associações), e a persona auto-criada quando ficar sem sites; republica o config (`publish_config`).
- **@constraints** Persona só é removida quando nenhuma outra associação sobra.

### `resolve_catalog_reapply() -> dict`

- **@purpose** Reaplica o catalog lock — suspende novamente entradas recriadas externamente.
- **@contract** outputs: resultado de `catalog.apply_catalog` para os sites inativos correntes.

### `rebuild_db_from_snapshot(snapshot_path: Path) -> int`

- **@purpose** (Re)importa metadados de um config JSON para o DB — usado pelo `pwm db rebuild-from-snapshot` (DB destruído).
- **@contract** inputs: caminho de snapshot JSON (com `personas` → `sites`); outputs: número de personas importadas.
- **@sideEffects** INSERT OR IGNORE em `personas` (desabilitada), `sites` (`source='imported'`, `profile_id=f"profile-{pid}"`) e `persona_sites`.
- **@constraints** Seguro sobre DB vazio ou já populado (idempotente por chave primária).

## Anomalia × ação (resumo)

| Anomalia | Ações de resolução |
| --- | --- |
| `orphan_archive` | `resolve_orphan_archive` |
| `unmanaged_decrypted` | `resolve_unmanaged_import` |
| `missing_profile` | `resolve_missing_forget` / `resolve_missing_relink` / `resolve_missing_restore_archive` |
| `config_drift` | `regenerate_config` / `restore_snapshot` |
| `pending_decrypt` | `resolve_pending_complete` / `resolve_pending_discard` |
| `stale_site` | `resolve_stale_forget` |
| `desktop_visibility_drift` | `pwm.desktop.reapply_visibility` (rota `/api/recovery/resolve`, ação `reapply` conforme hint do relatório) |
| `real_pending_decrypt` | `resolve_real_pending_complete` / `resolve_real_pending_discard` |
| `real_missing_profile` | `resolve_real_missing_forget` / restore de bundle |
| `catalog_drift` | `resolve_catalog_reapply` (ação global) |
| `external_install` | detecção completa na Fase 3 (adapter) |

Comportamento detalhado por estado/transição: `../state-machines.md`.
