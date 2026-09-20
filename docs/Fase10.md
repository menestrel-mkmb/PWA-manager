# Fase 10 — Reconciliação, atividade visível e proteção contra sobrescrita

> Origem: sessão e2e na máquina real (2026-09-20) após a Fase 9. Três frentes:
> 1. **Perda de dados por sobrescrita de `.aes`**: o `lock_all` de shutdown
>    criptografou pastas-fantasma do fallback **por cima** dos arquivos reais
>    de `01KVKX8F…` (Notion Pessoal) e `01M0ZTJ1…` (IndieGala).
> 2. **Estado não reconcilia**: ao reiniciar o backend após o lock de
>    shutdown, a UI continua "normal" (personas iguais), mas tudo está
>    criptografado. O botão **Sync Sites** não faz nada e só um toggle de
>    persona ("All") dispara `apply_state`.
> 3. **Progresso invisível**: criptografia/descriptografia só aparece no log
>    do uvicorn; a UI não mostra `X/total`, e "Encerrar sessão" demora sem
>    feedback (parece travado).
>
> A Fase 10 corrige a causa-raiz da sobrescrita, reconcilia o estado em todas
> as portas de entrada e torna o progresso visível (sidebar + toaster + log).

---

## 0. Causa-raiz (evidências)

| ID | Problema | Evidência |
| :-- | :--- | :--- |
| P1 | `lock_profile` sobrescreve `.aes` existente | `pwm/session.py:221` escreve em `archive_path` sem checar dir+aes. `data/pwm.log`: Notion real (165.621.760 B) em `13:02:49`, sobrescrito em `13:08:53` (52.428.800 B) e `15:45:15` (75.509.760 B); IndieGala real (101.642.240 B) em `13:05:57`, sobrescrito em `15:45:36` (79.779.840 B). |
| P2 | Estado não reconcilia no boot/unlock | `adapter/main.py:22-30` só importa sites + sincroniza config vivo; `/auth/unlock` (`adapter/routes/auth.py:84`) só guarda a chave. |
| P3 | "Sync Sites" não reconcilia | `POST /api/sites/sync` (`adapter/routes/system.py:291`) só faz import + `_sync_live_config`; não chama `apply_state`. |
| P4 | Pendências de perfis ativos | Após `lock_all` (tudo criptografado), apps ativos abertos viram `pending`; no próximo login nada limpa até um toggle (`personas.py:166`). |
| P5 | Progresso só no uvicorn | `SecureLockBtn` usa SSE local, mas nada vai para `store.log`; `apply_state` não expõe `progress_cb`. |
| P6 | `catalog_drift` sem ação na UI | `ui/components/RecoveryView.js` não tem `case`/`TYPE_LABELS` para o tipo; 70 cards poluem a tela. |

**Causa-raiz comum:** o estado desejado (o que deve estar criptografado/oculto)
não é reconciliado de forma proativa — depende de um toggle manual — e a
criptografia não protege o arquivo existente contra sobrescrita.

---

## 1. Decisões de arquitetura (fechadas)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| F10-D1 | Sobrescrita de archive | **Nunca sobrescrever** `.aes` quando dir+aes coexistem (`real_pending_decrypt`); retornar `conflict` e virar pendência, salvo `force` explícito. |
| F10-D2 | Reconciliar no unlock | `/auth/unlock` dispara `apply_state` (descriptografa ativos, criptografa inativos) com progresso. |
| F10-D3 | "Sync Sites" | Importa **e** reconcilia, retornando o relatório; UI usa SSE `/actions/apply` para progresso. |
| F10-D4 | Boot sem chave | Não descriptografa; grava `runtime_state.reconcile_pending=true` para a UI sinalizar "sessão bloqueada — reconciliar". |
| F10-D5 | Encerrar sessão | Mantém o lock total (F8-D4/F9-D1); o próximo unlock reconcilia. |
| F10-D6 | Pendências | Só existem para perfil **inativo e em uso**; `get_pending()` descarta perfis ativos. |
| F10-D7 | Progresso | `apply_state(progress_cb)` + SSE `/actions/apply`; exibido em sidebar (`X/total`), toaster e `store.log`. |
| F10-D8 | `catalog_drift` na UI | Ação `reapply` + agregação dos itens num único card. |

---

## 2. F1 — Guarda anti-overwrite (corrige P1)

**Módulo:** `pwm/session.py`

```python
def lock_profile(profile_id, vault_key, force=False) -> ProfileActionResult:
    src = profiles_io.profile_path(profile_id)
    if not src.is_dir():
        return ProfileActionResult("noop", profile_id, "sem diretório")
    if not force and profiles_io.is_profile_in_use(profile_id):
        return ProfileActionResult("pending", profile_id, "in_use")
    aes_path = profiles_io.archive_path(profile_id)
    if aes_path.exists() and not force:
        # dir + .aes = real_pending_decrypt: resolver antes (discard/complete)
        log.warning("Lock recusado (archive existente): %s", profile_id)
        return ProfileActionResult("conflict", profile_id, "archive_exists")
    ...
```

**Integração:**
- `pwm/effective.py::apply_state`: `conflict` → `_add_pending(...)` com `reason="archive_conflict"` (nunca criptografa por cima).
- `lock_all`: `conflict` entra em `skipped` com motivo `archive_conflict`.
- Resolução já existe: `real_pending_decrypt --action discard|complete` (Fase 9).

**Guardas:** `tests/test_session.py` / `tests/test_pending.py`
- `test_lock_profile_refuses_to_overwrite_existing_archive`;
- `test_lock_profile_force_overwrites_existing_archive`;
- `test_apply_state_conflict_becomes_pending`.

---

## 3. F2 — Pendências de perfis ativos (corrige P4)

**Módulo:** `pwm/effective.py::get_pending`

- Após enriquecer `label`/`apps`/`in_use`, **descartar** itens cujo
  `id ∈ active_profiles` (não precisam de lock) e persistir a lista podada.
- Um perfil ativo nunca é pendência; um inativo em uso continua.

**Guardas:** `tests/test_pending.py`
- `test_get_pending_drops_active_profiles`;
- `test_get_pending_keeps_inactive_in_use`.

---

## 4. F3 — `progress_cb` em `apply_state` (corrige P5)

**Módulo:** `pwm/effective.py`

```python
def apply_state(state=None, vault_key=None, force=False,
                progress_cb: Callable[[int, int, str], None] | None = None) -> ApplyReport:
```

- Fases: "Descriptografando ativos (i/n)" e "Criptografando inativos (i/n)".
- `progress_cb(done, total, message)` no mesmo formato do SSE de `lock_all`.
- `lock_all` já tem o callback; unificar a semântica.

**Guardas:** `tests/test_pending.py::test_apply_state_progress_callback`
(ordem monotônica de `done` e `total` correto).

---

## 5. F4 — Reconciliar nas portas de entrada (corrige P2/P3)

**`adapter/routes/system.py`**
- `POST /api/sites/sync`: mantém import + `_sync_live_config` e adiciona
  `apply_state(aes_key)` em `to_thread`; retorna o relatório completo.
- Novo **`POST /api/actions/apply`** (SSE): roda `apply_state` com
  `progress_cb` e emite `progress` → `complete` (payload com
  `locked/unlocked/hidden/shown/pending/failed`).

**`adapter/main.py` (lifespan)**
- Sem chave, detecta perfis ativos criptografados
  (`archive_path(p).exists() and not profile_path(p).is_dir()` para
  `active_profiles`) e grava `runtime_state.reconcile_pending=true`.
- Limpa a flag quando um `apply` bem-sucedido roda.

**`ui/components/Dashboard.js`**
- No mount: `load()` → consulta `GET /api/status`; se `reconcile_pending`,
  dispara `runApply()` (SSE). Assim o unlock efetivamente reconcilia sem
  bloquear a rota `/auth/unlock` (que continua só guardando a chave).

**Guardas:** `tests/test_phase4_api.py`
- `test_sites_sync_applies_state`;
- `test_apply_sse_streams_progress_and_complete`;
- `test_status_reports_reconcile_pending`;
- `test_has_encrypted_active_profiles`.

---

## 6. F5 — UI de atividade (corrige P5)

**Arquivos:** `ui/stores/dashboard.js`, `ui/components/SecureLockBtn.js`,
`ui/components/ActivityIndicator.js` (novo), `ui/components/Toaster.js` (novo),
`ui/components/Dashboard.js`, `ui/components/PersonaSidebar.js`,
`ui/index.html`.

- `dashboard.js`: estado `activity {running, phase, current, total, message}`;
  `runApply()` consome `/actions/apply` (SSE) e alimenta `store.log`
  (throttled: 1 linha a cada N eventos, sempre mantendo o progresso atual).
- `ActivityIndicator` (sidebar): spinner + `X/total` + mensagem + barra.
- `Toaster` (global, fixo): início/progresso/fim/erro — visível mesmo com a
  sidebar oculta.
- `SecureLockBtn`: usa o `activity` compartilhado (remove o progresso local).
- Botão "Sync Sites": `POST /sites/sync` → `POST /actions/apply` (SSE) →
  recarrega personas/sites/pending.

**Guardas:** `scripts/validate_phase4.sh` (sintaxe/serving) + teste de store
(mock de `Api.streamSSE`).

---

## 7. F6 — `catalog_drift` na RecoveryView (corrige P6)

**Arquivos:** `ui/components/RecoveryView.js`, `pwm/sync.py` (opcional).

- `TYPE_LABELS.catalog_drift = "Catálogo do Firefox PWA dessincronizado"`.
- `case "catalog_drift"` → `[{ action: "reapply", label: "Reaplicar catálogo" }]`.
- **Agregação:** o `run_sync` pode emitir um único item
  (`entity_id: "*"`, `details.count`) para `catalog_drift`, evitando 70 cards.
  A resolução continua global (`resolve_catalog_reapply`).

**Guardas:** `tests/test_sync.py::test_catalog_drift_aggregated`.

---

## 8. Post-mortem da sobrescrita (Notion Pessoal / IndieGala)

**Linha do tempo (`data/pwm.log`):**

| Hora | Evento | Tamanho |
| :-- | :--- | :--- |
| 13:02:49 | Notion real criptografado | 165.621.760 B |
| 13:08:53 | Notion `.aes` sobrescrito (fallback) | 52.428.800 B |
| 13:05:57 | IndieGala real criptografado | 101.642.240 B |
| 15:45:15 | Notion `.aes` sobrescrito de novo (shutdown) | 75.509.760 B |
| 15:45:36 | IndieGala `.aes` sobrescrito (shutdown) | 79.779.840 B |

- A escrita é **atômica** (`temp.replace(dest)` em `pwm/crypto.py:60`): o inode
  antigo é desvinculado, não vai para a lixeira.
- Home em **ecryptfs** sobre **LUKS/ext4** em **SSD NVMe com discard** →
  recuperação em disco praticamente impossível.
- **Timeshift não cobre o home** (`exclude.list`: `/home/user/**`); sem bundles
  `.aes` em nenhum outro local; sem arquivos deletados abertos/`.aes.tmp`.

**Conclusão:** os dados reais dos dois perfis foram perdidos. A Fase 10
introduz a guarda (F1) para impedir recorrência. A única via de recuperação
seria backup externo.

### Apêndice — procedimento de carving (documentado, NÃO executado)

Probabilidade baixa; requer root, parar de escrever no disco e não garante
nada. Para referência futura:

1. Montar/abrir o LUKS e o ecryptfs com as chaves da sessão.
2. Identificar o device do `vgmint-root` e rodar `extundelete`/`photorec` em
   modo somente leitura (imagem com `dd` antes, se possível).
3. Filtrar por inodes do tamanho esperado; o conteúdo será ecryptfs (cifrado
   por arquivo) — inútil sem os metadados do inode original.

---

## 9. Estratégia de testes (guardas antes do fix)

- `tests/test_session.py`: recusa de sobrescrita (`conflict`), `force`.
- `tests/test_pending.py`: poda de ativos, `conflict` vira pendência,
  `progress_cb` monotônico.
- `tests/test_phase4_api.py`: `/sites/sync` reconcilia; `/actions/apply` SSE;
  `reconcile_pending` no boot; unlock dispara apply.
- `tests/test_sync.py`: agregação de `catalog_drift`.
- UI: `scripts/validate_phase4.sh`.

---

## 10. Ordem de execução e commits

| Ordem | Conteúdo | Commit |
| :-- | :--- | :--- |
| 1 | F1 guarda anti-overwrite | `fix(session): refuse to overwrite existing archive (dir+aes)` |
| 2 | F2 poda de pendências ativas | `fix(effective): drop pending for active profiles` |
| 3 | F3 `progress_cb` | `feat(effective): progress_cb in apply_state` |
| 4 | F4 reconcile nas portas de entrada | `feat(api): apply SSE, sites/sync reconciliation and boot reconcile flag` |
| 5 | F5 UI de atividade | `feat(ui): activity indicator, toaster and progress in log` |
| 6 | F6 `catalog_drift` na UI | `feat(ui): catalog_drift action and aggregation in RecoveryView` |
| 7 | Docs | `docs(phase10): reconciliation, activity UI and overwrite guard` |

Cada commit: guardas **antes** do fix, suíte verde + `ruff` + `mypy`.

---

## 11. Critérios de aceite

1. `lock_profile` **nunca** sobrescreve `.aes` existente com dir presente
   (a menos de `force`); vira `pending`/`conflict` legível.
2. Após reiniciar o backend com tudo criptografado, o unlock reconcilia
   automaticamente: ativos descriptografados, inativos criptografados,
   pendências de ativos removidas.
3. "Sync Sites" importa **e** reconcilia, mostrando o relatório; deixa de ser
   um no-op após o lock de shutdown.
4. Boot sem chave sinaliza `reconcile_pending`; a UI avisa e reconcilia no
   unlock.
5. "Encerrar sessão" mostra progresso `X/total` na sidebar, no toaster e no
   log de atividade.
6. `catalog_drift` é resolvível pela UI em um clique, sem 70 cards.
7. Suíte verde, `ruff`/`mypy` limpos, cobertura ≥ 85% nos módulos core.

---

## 12. Riscos e mitigações

| Risco | Mitigação |
| :--- | :--- |
| Reconciliar no unlock demorar (muitos perfis) | SSE + progresso; não bloqueia a UI |
| `conflict` travar a UI até resolução | aparece como pendência acionável (F9) |
| Detecção de "ativo criptografado" no boot custosa | varrer só `active_profiles` (17) |
| `apply` concorrente (unlock + sync) | guardar `activity.running` e serializar no backend |
| Flag `reconcile_pending` presa | limpar após `apply` bem-sucedido |

---

## 13. Status de implementação

| Item | Status | Guardas |
| :-- | :-- | :--- |
| F1 guarda anti-overwrite | ✅ | `tests/test_pending.py::test_lock_refuses_to_overwrite_existing_archive`, `::test_lock_force_overwrites_existing_archive` |
| F2 poda de pendências ativas | ✅ | `tests/test_pending.py::test_get_pending_drops_active_profiles` |
| F3 `progress_cb` | ✅ | `tests/test_pending.py::test_apply_state_progress_callback` |
| F4 reconcile nas portas de entrada | ✅ | `tests/test_phase4_api.py::test_sites_sync_applies_state`, `::test_apply_sse_streams_progress_and_complete`, `::test_status_reports_reconcile_pending`, `::test_has_encrypted_active_profiles` |
| F5 UI de atividade | ✅ | `ui/components/ActivityIndicator.js`, `ui/components/Toaster.js`, `ui/stores/dashboard.js`; `scripts/validate_phase4.sh` |
| F6 `catalog_drift` agregado + UI | ✅ | `tests/test_catalog.py::test_catalog_drift_aggregated`; `ui/components/RecoveryView.js` |
| Boot sinaliza reconciliação | ✅ | `adapter/main.py` + `pwm/effective.py::has_encrypted_active_profiles` |
| Docs | ✅ | este documento + `cmds.txt` |

**Verificação final:** suíte completa verde, `ruff`/`mypy` limpos,
`scripts/validate_phase4.sh` OK (sintaxe/serving).

> **Nota sobre a sobrescrita:** a guarda F1 impede a recorrência; os dados já
> perdidos (Notion Pessoal / IndieGala) dependem de backup externo. O
> procedimento de carving (§8) fica apenas documentado.
