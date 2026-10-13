# Fase 9 — Catálogo real, pendências acionáveis e fallback

> Origem: teste e2e na máquina real (2026-09-20) após a Fase 8, em que:
> 1. **A lista dentro do Firefox PWA e `firefoxpwa profile list` continuam
>    completas** mesmo com personas desativadas — o manager nunca escreve no
>    catálogo do firefoxpwa.
> 2. **Forçar a abertura de um PWA arquivado recria a MESMA pasta**
>    (`profile_id` do `config.json`), vazia — gerando `real_pending_decrypt`.
> 3. **Pendências obsoletas** permanecem listadas (app já fechado) e não há
>    como encerrar PWAs que ficam em segundo plano.
> 4. **O nome humano não aparece** em pendências legadas (gravadas antes do
>    Fase 8, sem `label`/`apps`): o UI cai no ULID da pasta.
>
> Nada disso é regressão da Fase 8; são lacunas de escopo. A Fase 9 fecha as
> três frentes: **catálogo do firefoxpwa**, **higiene/ações das pendências** e
> **resolução segura do fallback**.

---

## 0. Causa-raiz (evidências)

| ID | Problema | Evidência |
| :-- | :--- | :--- |
| Q1 | Lista do Firefox PWA e `firefoxpwa profile list` completas | `~/.local/share/firefoxpwa/config.json` (87 sites / 89 profiles) é lido por `pwm/firefoxpwa.py` mas **nunca escrito**; `plan_actions` (`pwm/effective.py:104`) só renomeia `.desktop`; `lock_profile` (`pwm/session.py:205`) só criptografa a pasta. |
| Q2 | `LIVE_CONFIG_PATH` enganoso | `pwm/config.py:27` aponta para `~/.config/pwa-manager/config.json`, não para o config do firefoxpwa. Desativar persona muda só o derivado do manager. |
| Q3 | Fallback recria a pasta | `config.json` → `sites["01M0ZTJ19PB7QWMMAT5SSCQ1P6"].profile = "01M0ZTJ180T7WR6TKBPA8YYJJ0"`; pasta recriada em 20/09 13:10, `config.json` intacto (mtime 11/09). O `.aes` real (101 MB) permanece. |
| Q4 | Pendência obsoleta | `pending_lock` do IndieGala criado 15:20; `is_profile_in_use("01M0ZTJ180...") == False` agora. Nada reavalia até um `retry`. |
| Q5 | Nome humano ausente | `get_pending()` (`pwm/effective.py:136`) devolve o item salvo cru; registro legado sem `label`/`apps` → UI/CLI cai no ULID (`pwm/cli.py:405`). |

**Causa-raiz comum:** o manager trata o catálogo do firefoxpwa como
read-only e as pendências como um aviso passivo. A Fase 9 assume o catálogo
de forma reversível e transforma as pendências em ações.

---

## 1. Decisões de arquitetura (fechadas)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| F9-D1 | Controle do catálogo | **Catalog lock reversível**: o manager passa a editar `~/.local/share/firefoxpwa/config.json` (com backup integral + escrita atômica + restauração). |
| F9-D2 | Escopo do lock no catálogo | Suspende entradas de `sites`; remove `profiles` que ficarem **vazias e inativas**; **nunca** toca o `Default` (`00000000000000000000000000`). |
| F9-D3 | Fallback `real_pending_decrypt` | **Descartar a pasta recriada e manter o `.aes`** (a pasta nova não tem dados). Sem merge. |
| F9-D4 | Guarda de segurança | `discard` de `real_pending_decrypt` (e `kill`) **recusam** se o profile estiver em uso. |
| F9-D5 | Nome humano | `get_pending()` faz **backfill em tempo de leitura** (`apps`/`label`) e anota `in_use` atual. |
| F9-D6 | Encerrar PWA | Dois estágios: **Fechar** = SIGTERM + espera + `retry`; **Forçar fechar** = SIGKILL (aparece só se persistir). |
| F9-D7 | UI das pendências | Banner com **altura limitada + scroll** e modal "Ver todas"; ações por linha com **cooldown de 3s**. |
| F9-D8 | Drift do catálogo | `firefoxpwa site update/install` recriar entrada suspensa → `catalog_drift` + resolução `reapply`. |

---

## 2. F1 — Nome humano + `in_use` nas pendências

**Módulo:** `pwm/effective.py` (`get_pending`).

```python
def get_pending() -> list[dict]:
    """Itens de pending_lock com apps/label/in_use sempre atualizados."""
    # 1. lê itens persistidos;
    # 2. compute_effective_state() UMA vez;
    # 3. para cada item: backfill de apps/label via _profile_meta
    #    (mesmo se já existirem? não: só quando ausentes, preservando histórico);
    # 4. adiciona in_use = profiles_io.is_profile_in_use(id).
```

**Regras:**
- Preserva `label`/`apps` já gravados (histórico) e só preenche os ausentes.
- `in_use` é sempre recalculado (estado volátil).
- `pwm pending` e `GET /api/actions/pending` passam a exibir "em uso"/"obsoleto".

**Guardas:** `tests/test_pending.py`
- `test_get_pending_backfills_human_label` (item legado sem `label` → nome do site);
- `test_get_pending_annotates_in_use` (mock de `is_profile_in_use`).

---

## 3. F2 — Catalog lock (`pwm/catalog.py`)

**Novo módulo** `pwm/catalog.py`:

```python
CATALOG_BACKUP_SUFFIX = ".pwm.bak"   # ao lado do config.json
DEFAULT_PROFILE_ID = "00000000000000000000000000"

def catalog_path() -> Path | None: ...          # reusa firefoxpwa.find_config_path
def load_catalog() -> dict: ...                 # {} se ausente/ilegível
def save_catalog(data: dict) -> None: ...       # tmp + replace, modo 0600
def backup_catalog() -> Path | None: ...        # só se ainda não existir backup
def suspend_sites(app_ids: set[str]) -> dict: ...  # {suspended, profiles_removed}
def restore_catalog() -> bool: ...              # restaura backup (idempotente)
def catalog_drift(expected_inactive: set[str]) -> list[str]: ...
```

**Semântica de `suspend_sites`:**
1. backup integral (`config.json.pwm.bak`) **antes** da primeira escrita;
2. remove `sites[app_id]` dos `app_ids` suspensos;
3. remove o `app_id` da lista `profiles[pid].sites`;
4. remove entradas de `profiles` que ficaram sem sites **e** estão inativas
   (preserva `Default`);
5. escrita atômica.

**Semântica de `restore_catalog`:** copia o backup por cima do config
(byte-a-byte). Idempotente; no-op se não houver backup.

**Integração:**
- `pwm/effective.py`:
  - `apply_state`: após cripto/visibilidade → `suspend_sites(inactive_sites)`
    e `restore_catalog()` + re-suspensão quando houver ativos (ou aplicar
    diff: restaurar backup e suspender o conjunto inativo atual);
  - `lock_all`: `suspend_sites(todos os sites)`.
- `adapter/routes/system.py` (install-mode ON): `restore_catalog()`.
- Escape hatch: `pwm catalog status|restore`.

**Detecção de drift:** `catalog_drift(expected_inactive)` retorna os app_ids
suspensos que reapareceram em `sites` → `AnomalyType.CATALOG_DRIFT`
(`pwm/sync.py`), resolvido por `--action reapply` (re-suspende).

**Riscos e mitigação:**

| Risco | Mitigação |
| :--- | :--- |
| firefoxpwa reescrever o arquivo | backup + `catalog_drift` + `reapply` |
| Remover profile errado | nunca o `Default`; só vazio **e** inativo |
| Corrupção na escrita | tmp + replace atômico, `0600`, backup prévio |
| Usuário perder o catálogo | `restore_catalog()` e backup ao lado do original |
| `site install/uninstall` concorrente | lock de arquivo best-effort + drift no próximo sync |

**Guardas:** `tests/test_catalog.py`
- `test_suspend_removes_site_and_empty_profile`;
- `test_suspend_never_touches_default`;
- `test_restore_is_idempotent`;
- `test_backup_created_once`;
- `test_catalog_drift_detects_recreated_site`;
- `test_save_is_atomic_preserves_permissions`.

---

## 4. F3 — Resolução segura do fallback

**Módulos:** `pwm/sync.py`, `adapter/routes/recovery.py`, `ui/components/RecoveryView.js`.

- `resolve_real_pending_discard` passa a **recusar** (`PermissionError`/
  `HTTPException 409`) quando `profiles_io.is_profile_in_use(id)` — evita
  `rmtree` de profile rodando (F9-D4).
- Rótulos claros na RecoveryView:
  - `discard` → "Descartar pasta nova (manter backup)";
  - `complete` → "Manter pasta atual e apagar backup".
- Fluxo recomendado (documentado): fechar o app → `discard` (mantém `.aes`)
  → se a persona for ativa, `pwm restore <id>`/`apply_state` re-descriptografa.

**Guardas:** `tests/test_sync.py`
- `test_real_pending_discard_refuses_when_in_use`;
- `test_real_pending_discard_removes_dir_keeps_aes`.

---

## 5. F4 — Encerrar PWA em segundo plano

**Core:** `pwm/profiles_io.py`

```python
def profile_processes(profile_id: str) -> list[int]:
    """PIDs com `--profile <dir>` no cmdline (reusa o scan de /proc)."""

def terminate_profile(profile_id: str, force: bool = False,
                      timeout: float = 3.0) -> dict:
    """SIGTERM; espera `timeout`; se `force`, SIGKILL. Retorna {pids, closed, forced}."""
```

**API:** `POST /api/actions/close` `{app_id|profile_id, force: bool}`
- resolve `profile_id` (via `sites` se vier `app_id`);
- `terminate_profile(...)`;
- em seguida `retry_pending(aes_key)` (chave da sessão);
- retorna `{pids, closed, forced, report, pending}`.

**CLI:** `pwm kill <id> [--force]` (mesma lógica, pede master password para o retry).

**Guardas:** `tests/test_profiles_io.py`
- `test_profile_processes_finds_pid` (fake `/proc`);
- `test_terminate_sigterm_then_sigkill` (mock de `os.kill`/`SIGTERM`/`SIGKILL`);
- `test_close_endpoint_retries_after_terminate` (API).

---

## 6. F5 — UI de pendências acionável

**Arquivos:** `ui/stores/dashboard.js`, `ui/components/PendingPanel.js`,
`ui/components/PendingModal.js` (novo), `ui/components/Dashboard.js`.

- `store.pending` já enriquecido por F1 (`label`, `apps`, `in_use`).
- `store.closePending(item, force)` → `POST /api/actions/close`.
- **Banner:** `max-height` + `overflow:auto`; resumo "N pendência(s)" +
  botão "Ver todas" (abre modal).
- **Linha:** nome humano + badge (`em uso` / `obsoleto`) + botão **Fechar**
  (SIGTERM) com **cooldown de 3s** (spinner); se persistir, botão
  **Forçar fechar** (SIGKILL).
- Recarrega `pending` após cada ação.

**Guardas:** `scripts/validate_phase4.sh` (sintaxe JS + serving) e teste de
store (mock de `Api.post`).

---

## 7. Ordem de execução e commits

| Ordem | Conteúdo | Commit |
| :-- | :--- | :--- |
| 1 | F1 nome humano + `in_use` | `fix(effective): backfill human labels + in_use on pending` |
| 2 | F2 catalog lock | `feat(catalog): suspend/restore firefoxpwa catalog entries` |
| 3 | F3 guarda do discard | `fix(sync): guard real_pending_discard against in-use profile` |
| 4 | F4 encerrar PWA | `feat(actions): close/kill PWA processes + retry` |
| 5 | F5 UI | `feat(ui): actionable pending panel with close/force-close` |
| 6 | Docs | `docs(phase9): catalog lock, actionable pending and fallback` |

Cada commit: guardas **antes** do fix, suíte verde + `ruff` + `mypy`.

---

## 8. Critérios de aceite

1. `pwm pending` / UI exibem **nome humano** para pendências legadas e um
   indicador `in_use` (em uso vs obsoleto).
2. Com personas desativadas, os sites inativos **somem** de
   `~/.local/share/firefoxpwa/config.json` e, portanto, da lista do Firefox
   PWA e do `firefoxpwa profile list`; `pwm catalog restore` reverte
   byte-a-byte.
3. Lançar um PWA suspenso não recria pasta vazia (entrada removida do
   catálogo); `catalog_drift` cobre recriações externas.
4. `real_pending_decrypt` resolve por `discard` (pasta nova descartada,
   `.aes` mantido) e **recusa** se o app estiver aberto.
5. Botão **Fechar** (SIGTERM) encerra o PWA em segundo plano e reaplica o
   lock; **Forçar fechar** (SIGKILL) só aparece se persistir; cooldown de 3s.
6. Suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% nos módulos core.

---

## 9. Riscos residuais

| Risco | Mitigação |
| :--- | :--- |
| Extensão Firefox PWA cachear o catálogo em memória | validar no host; documentar reinício da extensão se necessário |
| `SIGKILL` perder estado do perfil | exigir segundo clique explícito; preferir SIGTERM + retry |
| Backup do catálogo divergir do real | sempre backup antes da 1ª escrita; drift detecta divergência |
| Pendências órfãs após remoção de site | `retry_pending`/`apply_state` limpam por profile |

---

## 10. Status de implementação

| Item | Status | Guardas |
| :-- | :-- | :--- |
| F1 nome humano + `in_use` | ✅ | `tests/test_pending.py::test_get_pending_backfills_human_label_for_legacy_item`, `::test_get_pending_annotates_in_use` |
| F2 catalog lock | ✅ | `tests/test_catalog.py` (suspend/restore/idempotência/Default/atômico/drift/integração) |
| F2 anomalia + resolução | ✅ | `pwm/sync.py::AnomalyType.CATALOG_DRIFT`, `resolve_catalog_reapply`; `adapter/routes/recovery.py`; `pwm/cli.py resolve` |
| F3 guarda do discard | ✅ | `tests/test_sync.py::test_real_pending_discard_refuses_when_in_use` |
| F4 encerrar PWA | ✅ | `tests/test_profiles_io.py::test_terminate_*`, `tests/test_pending.py::test_close_endpoint_terminates_and_retries` |
| F5 UI acionável | ✅ | `scripts/validate_phase4.sh` (sintaxe/serving) + `ui/components/PendingPanel.js` |
| Isolamento de testes | ✅ | `tests/conftest.py` exporta `PWM_FIREFOX_CONFIG` (nunca toca o config real do HOME) |
| Docs | ✅ | este documento + `cmds.txt` + `poc-validation-final.md` |

**Verificação final:** suíte completa verde, `ruff`/`mypy` limpos, cobertura
total 87% (`pwm/catalog.py` 94%).
