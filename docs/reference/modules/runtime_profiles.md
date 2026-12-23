# pwm/runtime_profiles

- **@purpose** Lê os perfis reais do runtime `firefoxpwa` (`config.json`) para a página Perfis e extrai um PWA para um perfil dedicado novo, sem copiar dados do perfil antigo.

## Erros e constantes

### `class RuntimeProfileError(Exception)`

- **@contract** campos `code`, `status` (400/404/409) e `params`; as rotas convertem em `ApiError`.
- **@constraints** códigos: `runtime_profiles.config_missing`/`config_unreadable`/`cli_missing`/`cli_failed`/`in_use`/`already_dedicated` (409), `site_not_found` (404).

### `BACKUP_SUBDIR`

- **@purpose** subdiretório de `BACKUP_DIR` para snapshots `config.json` antes de extrair (`backups/runtime-profiles/<app_id>-<ts>-<rand>.json`).

## Funções

### `list_profiles() -> list[dict]`

- **@purpose** Lista perfis do `config.json` com contagem/lista de PWAs e badges (`is_default`, `shared`).
- **@contract** outputs: `[{profile_id, name, description, is_default, shared, site_count, sites: [{app_id, name, url}]}]` ordenado (Default primeiro, depois nome casefold); erros: `RuntimeProfileError` para config ausente/ilegível.
- **@constraints** `shared=True` quando o perfil tem mais de um PWA; contagem derivada do campo `profile` de `sites`; perfis sem metadados em `profiles` são sintetizados a partir dos sites.

### `extract_site_profile(app_id: str, name: str | None = None) -> dict`

- **@purpose** Cria um perfil novo e vazio via `firefoxpwa profile create --name` e move o MESMO `app_id` para ele no `config.json` + DB.
- **@contract** inputs: `app_id`, nome opcional (default: nome do site); outputs: `{status: "extracted", app_id, profile_id, name, source_profile_id, source_shared, backup, db_updated}`; errors: `RuntimeProfileError` (`site_not_found` 404, `already_dedicated`/`in_use` 409, `cli_missing`/`cli_failed` 409); `OpLockTimeout` propaga.
- **@sideEffects** Roda sob `profile_ops(timeout=INTERACTIVE_OPS_TIMEOUT)`; grava snapshot timestampado + `config.json.pwm.bak`; o CLI cria o perfil vazio; `save_catalog` atômico atualiza `sites[app_id].profile` e as listas `profiles[*].sites`; `UPDATE sites SET profile_id` no DB; em erro restaura o snapshot. Nenhum dado é copiado; o perfil/diretório antigo permanece.
- **@constraints** Recusa perfil de origem em uso e perfil não-Default que já é dedicado; `source_shared` indica origem com mais de um PWA.
