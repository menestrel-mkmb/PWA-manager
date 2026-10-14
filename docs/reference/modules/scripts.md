# pwm/scripts

- **@purpose** Scripts declarativos da aba Scripts (docs/scripts-tab.md): CRUD em SQLite, export/import, status de cada script no `user.js` de todos os sites + template, aplicação/remoção de prefs e varredura de conflitos.

Cada script é um título + descrição + lista de prefs `{key, value}` aplicadas ao `user.js`. A fonte da verdade é o arquivo no disco (D4): o status é lido do `user.js` de cada site e toda mutação é idempotente. Alvos (D1): perfis reais dos sites + linha fixa do template do firefoxpwa. Indisponíveis (D2): perfil cifrado/ausente são pulados com razão. Perfil em uso não bloqueia (docs/refactor-async-life-cycles.md, §2.3): `user.js` só é lido na inicialização do Firefox, então gravar com o PWA aberto é seguro — o efeito chega no reinício; o status expõe `in_use` só para a UI avisar.

## Constantes e erros

### `TEMPLATE_TARGET`

- **@purpose** Pseudo-alvo fixo da aba (`"__template__"`): a linha fixa do template do firefoxpwa, usado como `where` nos relatórios de `doctor`.
- **@constraints** Nunca é `app_id` de site real.

### `EXPORT_FORMAT` / `EXPORT_VERSION`

- **@purpose** Identidade do payload exportável (`"pwm-scripts"` / `1`); `import_scripts` valida o par e rejeita qualquer formato/versão divergente.

### `ScriptError(ValueError)`

- **@purpose** Dados de script inválidos — o adapter converte em 400.

## CRUD

### `normalize_prefs(prefs: Any) -> list[dict]`

- **@purpose** Valida/normaliza a lista de prefs de um script (bool | int | str), preservando a ordem de entrada.
- **@contract** inputs: lista não vazia de objetos `{key, value}` — `key` texto não vazio, única no script; `value` renderizável por `render_pref_value`; outputs: lista de `{"key", "value"}` com chaves sem espaços nas bordas; errors: `ScriptError` — lista vazia ou não-lista, item não-dict, chave vazia/duplicada, tipo de valor fora do subconjunto.
- **@constraints** Chave duplicada é rejeitada mesmo com o mesmo valor (o último não vence em silêncio).

### `list_scripts() -> list[dict]`

- **@purpose** Lista todos os scripts, ordenada A→Z por título (case-insensitive).
- **@contract** outputs: `{id, title, description, prefs (desserializado), sort_order}` por linha.
- **@constraints** `sort_order` é legacy: só desempata, nunca define a ordem exibida.

### `get_script(script_id: str) -> dict | None`

- **@purpose** Recupera um script por id; `None` quando inexistente (não é erro).

### `all_site_ids() -> list[str]`

- **@purpose** Lista de `app_id` dos sites, ordenada por nome (case-insensitive) — base para a seleção de alvos.

### `create_script(title: str, description: str, prefs: Any) -> dict`

- **@purpose** Cria um script com id gerado (`secrets.token_hex(6)`) e `sort_order` máximo + 1.
- **@contract** outputs: o script criado (lido de volta do DB); errors: `ScriptError` — título vazio ou prefs inválidos.
- **@sideEffects** INSERT em `scripts`.

### `update_script(script_id: str, title: str, description: str, prefs: Any) -> dict`

- **@purpose** Sobrescreve título/descrição/prefs de um script.
- **@contract** outputs: o script atualizado; errors: `LookupError` — id inexistente; `ScriptError` — título vazio ou prefs inválidos.
- **@sideEffects** UPDATE + `updated_at = CURRENT_TIMESTAMP`.
- **@constraints** `sort_order` não é alterado por update.

### `delete_script(script_id: str) -> bool`

- **@purpose** Apaga o script por id.
- **@contract** outputs: `True` quando uma linha foi removida; errors: `LookupError` — id inexistente.

## Export / import (v1.1)

### `export_scripts() -> dict`

- **@purpose** Payload portátil da lista (E1 de docs/scripts-tab-enhanced.md) — JSON puro, sem criptografia, conteúdo não sensível; serve ao `pwm script export`, `GET /api/scripts/export` e ao bundle rescue.
- **@contract** outputs: `{"format", "version", "exported_at" (ISO UTC, resolução de segundos), "scripts": list_scripts()}`.
- **@example**

```python
payload = export_scripts()
```

### `import_scripts(payload: Any, *, replace: bool = False) -> dict`

- **@purpose** Merge (upsert por id) ou substituição total da lista a partir do payload JSON.
- **@contract** inputs: payload com `format` == `EXPORT_FORMAT`, `version` == `EXPORT_VERSION` e lista `scripts`; sem `replace`, scripts não listados permanecem intactos; com `replace`, os não listados são REMOVIDOS (seeds saem se o arquivo não os trouxer — E7); outputs: `{"created", "updated", "removed"}`; errors: `ScriptError` — payload não-dict, formato/versão desconhecida, lista `scripts` ausente, entrada inválida (o erro aponta `Entrada #N`), id duplicado NO arquivo (arquivo editado à mão nunca vence o último em silêncio).
- **@constraints** Dois passos: leitura/resolução de ids completa ANTES de qualquer escrita (payload inválido = zero side-effect parcial); entradas sem `id` recebem id gerado livre de colisão com o DB e com o arquivo; sem `sort_order`, recebem `sort_order` máximo + 1, sequencial por entrada.
- **@example**

```python
result = import_scripts(payload)                      # merge (default)
result = import_scripts(payload, replace=True)        # substituição total
```

## Status

### `site_status(profile_id: str, prefs: dict[str, Any]) -> tuple[str, str]`

- **@purpose** `(status, reason)` de um site para um conjunto de prefs; motivo de indisponível em pt-BR.
- **@contract** outputs: `missing`/`divergent`/`applied` de `pwm.userjs` (com `no_file` convertido para `missing`), ou `("unavailable", "sem profile"|"criptografado"|"perfil ausente")`.
- **@constraints** Perfil em uso NÃO é indisponível: a escrita em `user.js` é segura com o PWA aberto; criptografado tem detecção pela existência do `.aes`.

### `template_status(prefs: dict[str, Any]) -> dict`

- **@purpose** Status do `user.js` do template do firefoxpwa.
- **@contract** outputs: `{"status", "reason"}`; quando o template não existe: `{"status": "unavailable", "reason": "sem template"}`.

### `script_status(script: dict) -> dict`

- **@purpose** Status do script em TODOS os sites + o template (linha fixa da aba).
- **@contract** outputs: `{"items": [{app_id, name, profile_id, status, reason, in_use}] (por nome do site), "template": {status, reason}}`.
- **@constraints** `in_use` é reportado por perfil real com lock ativo — não bloqueia, só avisa.

## Mutação

### `apply_script(script: dict, app_ids: list[str], include_template: bool = False) -> dict`

- **@purpose** Aplica as prefs do script nos alvos selecionados; com `include_template=True`, também no template.
- **@contract** outputs: `{"applied": [app_id], "skipped": [{id, reason}], "failed": [{id, error}], "template": {"status": "ok"} | {"status": "skipped"|"failed", "reason"}}`; batch: um alvo falho não derruba os demais (vai para `failed`).
- **@sideEffects** Escrita em `user.js` dos perfis alvo sob `profile_ops()`; verificação de escrita do diretório de perfis (`assert_writable`) e do template.
- **@constraints** Idempotente: alvo já no estado desejado é contado como aplicado sem tocar nos bytes; site desconhecido e perfil cifrado/ausente viram `skipped` com motivo em pt-BR; sem alvo e sem template, dicionário vazio de listas (escreve nada).

### `remove_from_script(script: dict, app_ids: list[str], include_template: bool = False) -> dict`

- **@purpose** Remove as chaves de prefs do script dos alvos selecionados; mesma forma de resultado, motivos de skip e idempotência de `apply_script`, com remoção de linhas no lugar de upsert (via `remove_prefs` — chave ausente é no-op).

## Doctor

### `doctor(profile: str | None = None) -> list[dict]`

- **@purpose** Varre TODAS as chaves de `user.js` procurando conflitos (B1 do v2) via `pwm.userjs.find_conflicts`.
- **@contract** inputs: ULID do perfil — com filtro, a varredura fica restrita a esse perfil (template fora de escopo); sem filtro, cobre perfis reais + template; outputs: `[{where, conflicts: [{key, occurrences: [{line, raw}]}]}]` — lista vazia = limpo; errors: nenhum tipado.
- **@constraints** Só disco (perfis reais + template), sem DB e sem rede; `where` é o ULID do perfil ou `TEMPLATE_TARGET` para o template.
