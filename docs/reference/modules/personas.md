# pwm/personas

- **@purpose** Backup portátil de personas (docs/plans/personas-backup.md): export/import do manifesto de CRUD (personas + sites) com religação opcional site→perfil para restore "recuperável". Serve ao `GET/POST /api/personas/export|import`, ao `pwm persona export|import` e ao fluxo de backup do catálogo na UI.

As visões derivadas `all` (todos os sites) e `unassigned` (sites sem persona) não têm linha no DB e ficam de fora do envelope, assim como os sites sem vínculo real — são domínio de sync/vault, não de backup de persona. O namespace de perfis tratado aqui é o REAL do firefoxpwa (`sites.profile_id` → `data/real-profiles/<pid>.lock.aes` + `~/.local/share/firefoxpwa/profiles/<pid>/`); a cópia gerenciada `data/profiles/<persona>.aes` não participa.

## Constantes e erros

### `EXPORT_FORMAT` / `EXPORT_VERSION`

- **@purpose** Identidade do payload (`"pwm-personas"` / `1`); `import_personas` valida o par e rejeita formato/versão divergente.

### `PersonaError(ValueError)`

- **@purpose** Envelope inválido — o adapter converte em 400, o CLI em exit 1.

## Export

### `export_personas(*, include_profiles: bool = False) -> dict`

- **@purpose** Gera o payload portátil (JSON puro, não sensível) a partir do DB + estado do FS.
- **@contract**
  - inputs: `include_profiles=False` → manifesto de CRUD; `True` → acrescenta a lista `profiles` (backup completo/ recuperável).
  - outputs: `{"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "exported_at" (ISO UTC, resolução de segundos), "personas": [{"id", "name", "enabled", "sort_order", "site_ids"}], "sites": [{"app_id", "name", "url", "icon_url"}]}`; com `include_profiles=True`, acrescenta `profiles: [{"app_id", "profile_id", "state"}]`; não há flag `all_enabled`.
  - sideEffects: nenhum (somente leitura).
- **@constraints** Ids sintéticos legados `all`/`temp-new`, o reservado `unassigned` e sites sem vínculo real nunca entram em `personas`/`sites`; sites duplicados por múltiplas personas aparecem uma única vez; o estado de cada vínculo é COMPUTADO no FS no momento do export (`state ∈ decrypted | locked | missing`), nunca lido do DB.

## Import

### `import_personas(payload: Any, *, replace: bool = False, key: bytes | None = None) -> dict`

- **@purpose** Merge (upsert por id) ou substituição do manifesto a partir do payload JSON.
- **@contract**
  - inputs: payload `dict` com `format`/`version` válidos, listas `personas` e `sites` (e opcionalmente `profiles`); `replace=False` (merge, default) mantém as personas não listadas; `replace=True` remove as não listadas (linhas sintéticas legadas são ignoradas; `all_enabled`, se presente, é ignorado; sites nunca são removidos); `key` é a chave da sessão/gate para verificar `.aes` dos vínculos — ausente, vínculos a `.aes` são pulados (dir plaintext religa sem chave).
  - outputs: `{"created", "updated", "removed", "sites_created", "sites_updated", "linked", "unlinked"}`.
  - errors: `PersonaError` — payload não-dict, formato/versão desconhecidos, listas ausentes, entrada inválida (erro aponta `Entrada #N` / `Site #N` / `Perfil #N`), `id` reservado (`all`/`temp-new`/`unassigned`) no arquivo, id duplicado NO arquivo, site duplicado, referência a `app_id` desconhecido (não definido no arquivo nem no DB).
- **@constraints** Dois passos: validação + resolução completa ANTES de qualquer escrita (mesma disciplina de `import_scripts`: payload inválido = zero side-effect parcial); `sort_order` ausente recebe o máximo + 1 do DB (sequencial por entrada); `enabled` ausente default `false`; id ausente recebe `uuid.uuid4().hex[:8]` livre de colisão; site novo recebe `source='imported'` e `profile_id=''`; em conflito, só `name`/`url`/`icon_url` são atualizados — `profile_id` local só muda quando o Passo 6 comprova o dado (dir ou `.aes` aberto com `key`); religação verificada vence vínculo local divergente; `persona_sites` de cada persona importada é substituída inteiramente; ids `all`/`temp-new`/`unassigned` são rejeitados na validação.
- **@sideEffects** UPSERT de sites/personas, DELETE/INSERT de `persona_sites` (e de personas não listadas quando `replace=True`); religação de `sites.profile_id` no Passo 6 (fora do bloco de transação — envolve FS e `decrypt_check` em streaming); o chamador (rota/CLI) é responsável por `publish_config()` e `set_reconcile_pending(True)` após o sucesso.
- **@example**

```python
payload = export_personas(include_profiles=True)
# ... em outra máquina, com a chave da sessão destravada:
result = import_personas(payload, key=aes_key)
# result == {"created": ..., "linked": ..., "unlinked": ...}
```
