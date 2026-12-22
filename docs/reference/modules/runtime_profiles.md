# pwm/runtime_profiles

- **@purpose** Ler os perfis reais do runtime (`config.json` do firefoxpwa) e extrair um PWA para um perfil dedicado novo, sem copiar dados.

## Erros e constantes

### `class RuntimeProfileError(Exception)`

- **@contract** campos `code: str`, `status: int` (default 400), `params: dict`; as rotas mapeiam para `ApiError(status, code, params)`.
- **@constraints** códigos estáveis: `runtime_profiles.config_missing`/`config_unreadable`/`cli_missing`/`cli_failed` (409), `site_not_found` (404), `in_use`/`already_dedicated` (409).

### `BACKUP_SUBDIR = "runtime-profiles"`

- **@purpose** subdiretório em `BACKUP_DIR` para os snapshots timestampados do `config.json` antes de cada extração (0600).

## Funções

### `list_profiles() -> list[dict]`

- **@contract** outputs: perfis do runtime (Default primeiro, depois por nome) com `{profile_id, name, description, is_default, shared, site_count, sites: [{app_id, name, url}]}`; `shared=True` quando mais de um PWA usa o perfil; erros: `RuntimeProfileError` para config ausente/ilegível.

### `extract_site_profile(app_id: str, name: str | None = None) -> dict`

- **@contract** inputs: id do PWA e nome opcional do novo perfil; outputs: `{status: "extracted", app_id, profile_id, name, source_profile_id, source_shared, backup, db_updated}`; errors: `site_not_found` (404), `already_dedicated` (409 — perfil não-Default com um único PWA), `in_use` (409 — `profiles_io.is_profile_in_use` no perfil de origem), `cli_missing`/`cli_failed` (409).
- **@sideEffects** Roda sob `profile_ops(timeout=INTERACTIVE_OPS_TIMEOUT)`; grava backup timestampado + `config.json.pwm.bak`; cria um perfil NOVO vazio via `firefoxpwa profile create --name` (sem `--template`), move o MESMO `app_id` em `sites[app_id].profile` e nas listas `profiles[*].sites` do `config.json` com escrita atômica; atualiza `sites.profile_id` no DB. Nenhum dado do perfil antigo é copiado e o perfil/arquivo antigo permanece intacto; em falha após o backup o config original é restaurado.
