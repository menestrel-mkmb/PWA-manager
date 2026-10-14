# pwm/effective

- **@purpose** Estado efetivo do sistema — calcula quais sites/profiles devem estar ativos (OU sobre personas habilitadas; `all` entra como balde de não-atribuídos), planeja e aplica a reconciliação (criptografia de profiles + visibilidade `.desktop`), gerencia pendências de apps em uso e o progresso durável do apply.

## Constantes exportadas

### `INSTALL_MODE_KEY` / `RECONCILE_KEY` / `APPLY_PROGRESS_KEY` / `LAST_APPLY_KEY` / `APPLY_GEN_KEY` / `PENDING_KEY`

- **@purpose** Chaves fixas usadas em `runtime_state` (via `pwm.db`) para: modo instalação, bandeira de reconciliação, marcador de progresso do apply, relatório do último apply, geração monotônica de mutações e lista de pendências em uso.
- **@contract** outputs: `str` — identificadores estáveis de runtime_state.

## Estado e instruções do plano

### `class EffectiveState` (frozen dataclass)

- **@purpose** Snapshot imutável do estado efetivo calculado: quais sites/profiles devem estar ativos/inativos + maps de apoio.
- **@contract** outputs: campos seriados `active_sites`, `inactive_sites`, `active_profiles`, `inactive_profiles` (todos `frozenset[str]`), `install_mode` (`bool`), `site_profiles` (`dict[str, str]`: app_id → profile_id, `""` quando site sem profile), `site_names` (`dict[str, str]`: app_id → nome amigável).
- **@constraints** Fixo após computação (`frozen`); `site_profiles`/`site_names` usam default `dict()` vazio, cobertos pelo factory `compute_effective_state`.

### `class ActionPlan` (dataclass)

- **@purpose** Plano de ações derivado da comparação estado-desejado × filesystem.
- **@contract** outputs: listas de ids — `encrypt_profiles` (profiles inativos com diretório presente), `decrypt_profiles` (profiles ativos com `.aes` presente), `hide_sites` (sites inativos com `.desktop` visível), `show_sites` (sites ativos com `.desktop` oculto), cada um `list[str]` vazia por default.

### `class ApplyReport` (dataclass)

- **@purpose** Relatório de aplicação de plano, produzido por `apply_state`/`converge_state`.
- **@contract** outputs: listas de ids `locked`, `unlocked`, `hidden`, `shown` (`list[str]`), listas de dicts `pending`/`failed` (`{"id": ..., "reason"/"error": ..., [label/apps]}`), `rounds` (`int`, default 1 — nº de rodadas executadas por `converge_state`).

## Leitura e sinalização de estado

### `install_mode_active() -> bool`

- **@purpose** Indica se o modo instalação está habilitado (chave `install_mode` com `enabled=true`).
- **@contract** outputs: `bool` — `False` quando a chave não existe ou não está marcada.

### `apply_generation() -> int`

- **@purpose** Número monotônico de geração das mutações a partir do runtime_state (key `apply_gen`).
- **@contract** outputs: `int` — `0` quando nunca bumpado.

### `bump_apply_generation() -> None`

- **@purpose** Incrementa em 1 a geração de mutações — sinaliza que o estado desejado mudou.
- **@contract** outputs: `None`; errors: os de `set_runtime_state`.
- **@sideEffects** Escrita em `runtime_state`.
- **@constraints** A geração nunca decrementa: toda comparação é por `!=` (roda em `converge_state`/`apply_state`); numa corrida read-modify-write de duas mutações simultâneas o incremento pode resultar em +1 total — qualquer mudança em relação à geração de início de rodada já é sinal suficiente.

### `set_reconcile_pending(pending: bool) -> None`

- **@purpose** Marca a bandeira de reconciliação pendente (`reconcile_pending` em runtime_state) e, quando `pending=True`, também bumpa a geração de mutações.
- **@contract** inputs: estado da bandeira; outputs: `None`; errors: os de `set_runtime_state`.
- **@sideEffects** Escritas em runtime_state; quando `pending=True`, bump de geração.
- **@constraints** É o ponto único de bump de geração: todo endpoint de mutação (toggle, salvar sites, install-mode, boot) passa por aqui; limpar a bandeira (`pending=False`) NÃO bumpa.

### `reconcile_pending() -> bool`

- **@purpose** Lê a bandeira de reconciliação pendente.
- **@contract** outputs: `bool` — `False` quando a chave não existe ou está `pending=false`.

## Marcadores duráveis de progresso

### `apply_progress() -> dict | None`

- **@purpose** Snapshot do marcador de progresso do apply em andamento (`running=true`) ou do último interrompido (`running=false`); persistido em runtime_state, sobrevive a F5/restart da UI (o polling de `/status` reacende o indicador).
- **@contract** outputs: `dict` com as chaves `running`, `since`/`finished_at` (ISO UTC), `current`, `total`, `message` — formado e completado internamente por `_start_apply_marker`/`_tick_apply_marker`/`_finish_apply_marker`; `None` quando nunca houve apply.
- **@constraints** `total` é o nº de perfis (inativos + ativos) a processar; `current` é monotônico dentro da operação (começando de 0).

### `last_apply() -> dict | None`

- **@purpose** Relatório persistido da última reconciliação concluída/falha — alimenta a aba Resultante da UI após reload.
- **@contract** outputs: `dict` com `ts` (ISO UTC), `ok` (`bool`), `locked`/`unlocked`/`pending` (`int`), `failed` (`list[{"id", "label", "error"}]`) — `None` antes do primeiro apply.
- **@constraints** A escrita acontece no `finally` de `apply_state` (e novamente ao fim de `converge_state`), incluindo relatório de falhas; entidades são nomeadas por rótulo humano quando disponível.

## Cálculo de estado e planejamento

### `has_encrypted_active_profiles() -> bool`

- **@purpose** Indica se algum perfil ativo está cifrado (um `.aes` sem diretório correspondente) — condição de boot sem chave.
- **@contract** outputs: `bool`; errors: os de DB (`compute_effective_state`) e do filesystem.
- **@constraints** Consulta somente os perfis de `state.active_profiles`.

### `compute_effective_state() -> EffectiveState`

- **@purpose** Calcula o estado efetivo: sites ativos pela união de personas habilitadas (excluindo `all` do OU ativo, mas atuando como balde para sites cuja ÚNICA persona é `all` enquanto `all` estiver habilitada) e profiles derivados dos sites.
- **@contract** inputs: nada — lê o DB interno (`sites`, `persona_sites`, `personas`); outputs: `EffectiveState` preenchido; errors: erros de DB propagam.
- **@constraints** Em install mode (`install_mode=True`), TODOS os sites do catálogo são ativos e, consequentemente, todos os seus profiles. Fora do modo instalação: um site está ativo se QUALQUER persona habilitada (≠ `all`) o contém; um site cuja ÚNICA persona é `all` permanece ativo enquanto a persona `all` estiver habilitada — é o destino dos sites instalados fora do manager. `active_profiles` cobre profiles de sites ativos; `inactive_profiles` são os exclusivos de sites inativos (nunca um profile que também atende um site ativo).

### `plan_actions(state: EffectiveState) -> ActionPlan`

- **@purpose** Deriva ações comparando estado desejado × filesystem — idempotente e read-only.
- **@contract** inputs: estado efetivo; outputs: `ActionPlan` com listas de ids por ação; errors: nenhum — fs/registro ausentes são silenciosamente ignorados (ex: `.desktop` não encontrado → site não entra no plano; profile sem dir → não entra em encrypt; profile sem `.aes` → não entra em decrypt).
- **@constraints** Para visibilidade, a resolução do arquivo passa por `find_desktop` (resolve o prefixo real `FFPWA-<app_id>`); só entra no plano o `.desktop` cujo sufixo entrega a troca necessária (visível → `hide_sites`, oculto → `show_sites`).

## Pendências (app em uso)

### `get_pending() -> list[dict]`

- **@purpose** Lê os itens de pendência persistidos (runtime_state `pending_lock`), enriquecendo com `label`/`apps` humanos e recalculando `in_use` na leitura.
- **@contract** inputs: nada; outputs: `list[dict]`, cada item com ao menos `{"kind": "profile", "id", "app_id", "reason", "since", "profile_id", "apps": list[{"app_id", "name"}], "label", "in_use": bool}`; errors: nenhum tipado — DB/fs/leitura já normalizados internamente.
- **@sideEffects** Pode reescrever pendências persistidas para limpar (filtra perfis que se tornaram ativos desde o registro).
- **@constraints** Itens sem `label`/`apps` recebem backfill dos metadados derivados do estado efetivo; a lista é ordenada por `label` (casefold) — objetivo: o UI nunca exibe ULID (id de pasta), sempre nome humano.

### `clear_pending() -> None`

- **@purpose** Limpa a lista de pendências, escrevendo lista vazia no runtime_state.
- **@contract** outputs: `None`.

## Aplicação e convergência

### `apply_state(state: EffectiveState | None = None, vault_key: bytes | None = None, force: bool = False, progress_cb: Callable[..., None] | None = None) -> ApplyReport`

- **@purpose** Aplica o plano efetivo: cripta profiles inativos (se `vault_key` dado), descripta profiles ativos, oculta/exibe entradas `.desktop` e espelha sites inativos no catálogo do firefoxpwa.
- **@contract** inputs: estado (default: `compute_effective_state()`), chave de criptografia (default: `None` — pula a etapa de cripto/descripto), `force` (propagado a `lock_profile`/`unlock_profile`), callback de progresso `progress_cb(done, total, message, extra)`; outputs: `ApplyReport` consolidado; errors: nenhum tipado agregado — exceção por perfil/site entra em `report.failed` (`{"id", "error"[, "label"]}`), falha global de chave (`VaultKeyMismatch`) entra em `report.failed[0]` com `id="vault_key"` e pula esta etapa; exceção catastrófica propaga (o `finally` registra o relatório e mantém a bandeira).
- **@sideEffects** Roda sob `profile_ops()`; grava marcadores de progresso/relatório em runtime_state (via `_start/tick/finish_apply_marker`); remove a pendência do perfil desbloqueado com sucesso (`_remove_pending`), grava entradas de pendência para `status=pending`/`conflict` (`_add_pending`); chama `catalog.apply_catalog` (best-effort, erro em `failed` com `id="catalog"`).
- **@constraints** Guarda de chave: se há perfis inativos a cifrar e `assert_key_matches_archives` falha, NENHUM perfil é cifrado — visibilidade `.desktop` e catálogo continuam normalmente. Um app em uso adia SOMENTE a criptografia; a entrada de menu é ocultada imediatamente. A operação é abortável cooperativamente por geração: se `apply_generation()` mudar durante a rodada, os loops de perfil são interrompidos entre perfis (o perfil em curso termina inteiro) e o finish mantém `running=true` + bandeira `True` para replanejar (sem falso "concluído" para o polling de `/status`).

### `converge_state(vault_key: bytes | None = None, force: bool = False, progress_cb: Callable[..., None] | None = None) -> ApplyReport`

- **@purpose** Repete `apply_state` até estado estável — nenhuma mutação (bump de geração) durante uma rodada completa.
- **@contract** inputs: mesmos de `apply_state` menos `state`; outputs: `ApplyReport` mesclado de todas as rodadas (com `rounds` informando quantas foram necessárias; 1 = nenhuma mutação durante a execução); errors: exceção em qualquer rodada propaga (a bandeira já está `True` pelo finish).
- **@sideEffects** Emite, via `progress_cb`, aviso `"Mudanças detectadas — replanejando (rodada N)..."` entre rodadas quando há mutação; grava o relatório final em `last_apply`.
- **@constraints** Cada rodada adquire e libera `profile_ops()` independentemente (sem reentrada). Pendências legítimas (perfil em uso, falha por perfil) NÃO repetem a rodada — só mutação real do estado desejado. `pending`/`failed` são dedupe por `id` (last-wins) e listas de ids são união com dedupe.

### `retry_pending(vault_key: bytes | None = None, force: bool = False) -> ApplyReport`

- **@purpose** Reavalia pendências após o usuário fechar o app: roda `apply_state` sobre o estado efetivo atual.
- **@contract** inputs: chave e `force`; outputs: `ApplyReport` do apply; sem pendências persistidas devolve relatório vazio sem tocar nada.

## Lock global (encerramento de sessão)

### `lock_all(vault_key: bytes, force: bool = False, progress_cb: Callable[[int, int, str], None] | None = None, deadline_seconds: float | None = None) -> dict`

- **@purpose** Encerramento de sessão: criptografa TODOS os profiles reais (referenciados por sites), oculta TODAS as entradas de menu e esvazia o catálogo do firefoxpwa.
- **@contract** inputs: chave, `force`, callback de progresso `(done, total, message)`, deadline global em segundos; outputs: `dict` compatível com o payload do SSE — `{"encrypted": list[str], "failed": list[dict], "skipped": list[dict]}` (`skipped`: `{"id", "reason"}` com reason `in_use`/`archive_exists`/`deadline`); errors: falha de guarda de chave devolve `failed=[{"id": "vault_key", "error": ...}]` sem cifrar nada; falha por perfil vai para `failed`.
- **@sideEffects** Roda sob `profile_ops()`; a guarda de chave (`assert_key_matches_archives`) só é executada quando há algo a cifrar (`.aes` sem dir) — sem arquivos e sem sentinel, qualquer chave vale; grava pendências (`_add_pending`) para perfis em uso/conflito; chama `catalog.apply_catalog` com todos os sites (best-effort).
- **@constraints** Deadline: perfis não iniciados viram skipped com reason `"deadline"` (wall-clock global monotônico).

## Snapshot para a UI (aba Resultante)

### `effective_view() -> dict`

- **@purpose** Snapshot consolidado para a aba Resultante: lista de sites com inferência de personas, pendências de cripto/descripto com nomes humanos e resumo numérico.
- **@contract** outputs: `dict` com `{"install_mode": bool, "sites": list[dict], "pending_encrypt": list[dict], "pending_decrypt": list[dict], "summary": dict, "last_apply": dict | None}`.
- **@contract sites[i]** cada item tem `{"app_id", "name", "url", "profile_id", "profile_state", "active", "personas": list[str], "orphan": bool}` — `profile_state` é um dos `"decrypted" | "encrypted" | "both" | "missing"` conforme o filesystem; `orphan=True` quando o site tem apenas a persona `all` (badge "sem persona"); lista ordenada por `name` (casefold).
- **@contract pending_encrypt[i]** `{"profile_id", "label", "apps", "in_use": bool, "reason"}` — `in_use` marca perfil aberto que aceita "Tentar novamente"/"Fechar"/"Forçar fechar"; `reason` herda da pendência registrada quando existir.
- **@contract pending_decrypt[i]** `{"profile_id", "label", "apps"}` — metadados do perfil, sem `in_use`/`reason` (descripto nunca é bloqueada por uso).
- **@contract summary** `{"sites_total", "active", "inactive", "profiles_unicos", "decrypted", "encrypted", "both", "missing", "pending_encrypt", "pending_decrypt", "conflicts", "failed_last"}` — `conflicts` conta pendências de criptografia com `in_use=True`; `failed_last` é o nº de falhas de `last_apply`.
- **@constraints** As listas de pendências vêm de `plan_actions()` comparado com o filesystem e são ordenadas por `label` (casefold) dentro de cada grupo.
