# Plano: indicadores de reconciliação + aba "Resultante"

> **Status: PLANO — não executado.**
> Data: 2026-10-01 · Origem: teste pós-deploy do fix OOM (`fix-oom-crypt.md`) —
> usuário clicou em "desligar modo instalação" e não viu **nenhuma** indicação de
> processamento; reconciliação rodou silenciosamente (77 → 67 perfis) e ele não
> conseguiu conferir o estado resultante.
> Decisões fechadas com o usuário:
> **(1) aba "Estado atual" fica OCULTA no modo instalação** ·
> **(2) progresso persistido no DB + polling de `/status`** ·
> **(3) toggle de persona / salvar sites entra no MESMO padrão nesta rodada**.

---

## 0. Diagnóstico (o que explica o observado)

### 0.1 "Cliquei e nada aconteceu"

- `POST /settings/install-mode` roda `apply_state` **inline**
  (`adapter/routes/system.py:160`): o POST só retorna quando **todos** os
  perfis terminam (minutos para 90 perfis).
- A store (`setInstallMode`, `ui/stores/dashboard.js:263`) só atualiza
  `installMode` **na resposta** → zero log, zero spinner, indicador de
  atividade (`activity.running`) nunca sobe.
- O input continua clicável durante o POST → é exatamente o duplo-clique que
  gravou `install_mode=true` no incidente de 2026-10-01 11:39.

### 0.2 "77 dos 90 → 67 perfis"

- Comportamento **esperado**: desligar o modo instalação dispara
  `apply_state` com a inferência por personas → perfis inativos são
  **criptografados** (`dir` vira `.aes` e some da listagem de diretórios).
- Os ~13 que faltavam dos 90 são os **ainda cifrados / faltantes** — hoje
  invisíveis. A nova aba *Pendentes → Descriptografia* é a conferência deles.
- Não há contagem de "perfis vs sites vs profiles únicos" em lugar nenhum da
  UI — o resumo novo resolve isso (`summary` no §2.1).

### 0.3 Mesmo bug silencioso em outros endpoints

- Toggle de persona e "salvar sites" chamam `_apply_effective_state`
  (`adapter/routes/personas.py:15`, usada em `:151` e `:169`) — POST
  bloqueante inline, sem progresso. Entra nesta rodada (decisão 3).

---

## 1. Escopo

### ✅ Nesta rodada

1. Toggle de modo instalação: POST rápido + reconciliação via SSE **com
   indicador** (toggle desabilitado, spinner, log na Atividade, erros).
2. Progresso **durável**: marcador no `runtime_state` + `/status` + polling
   leve da UI (sobrevive a F5/restart).
3. Nova aba **Resultante** (no content-card): sub-abas *Estado atual*
   (oculta em modo instalação) e *Pendentes* (criptografia / descriptografia,
   com Tentar novamente / Fechar / Forçar fechar).
4. Mesmo tratamento (POST rápido → `runApply`) no toggle de persona e em
   "salvar sites".
5. Testes novos/atualizados + gates do repo (`ruff`, `mypy`, `pytest`,
   `node --check`).

### ❌ Fora de escopo

- Desligar modo instalação automaticamente / mudar `MemoryMax`.
- Alterar regras de pack/crypto (fix OOM já executado).
- Remoção de `.pack-*.tar` órfãos pelo recovery (decisão do plano anterior).

---

## 2. Backend

### 2.1 `pwm/effective.py`

**a) `apply_state` — progresso estruturado**

```python
progress_cb(done, total, message, extra)
# extra = {"profile_id": pid, "action": "encrypt"|"decrypt", "label": <humano>}
```

- `label` vem de `_profile_meta(state, pid)` — a Atividade mostra
  *"Criptografando WhatsApp, Nota (13/23)"*, nunca ULID.
- Compatibilidade: callbacks existentes de 3 argumentos são atualizados
  (`tests/test_pending.py:376`; rotas SSE em `adapter/routes/actions.py`).
  `lock_all`/`secure_lock` mantêm 3-arg (fora desta rodada).

**b) Marcador durável (decisão 2)**

- `runtime_state["apply_progress"]`:
  - início (após adquirir `profile_ops()`): `{running: true, since, total, message}`;
  - a cada perfil: `{current, message}`;
  - `finally`: `{running: false}` + grava **`runtime_state["last_apply"]`** =
    `{ts, ok, locked, unlocked, pending, failed: [{id, label, error}]}`.
- Helper `apply_progress()` (leitura para `/status`).
- `set_reconcile_pending(False)` **passa para o `finally` de sucesso do
  próprio `apply_state`** (hoje vive no handler SSE — conexão cai → flag
  nunca limpa); em exceção, força `set_reconcile_pending(True)` (banner de
  recuperação).

**c) Novo `effective_view()`**

Fonte única para a aba Resultante:

- `state = compute_effective_state()` — em runtime a inferência **é** a
  regra por personas (com balde `all`); em modo instalação a aba fica oculta
  (decisão 1), então não há necessidade de dupla base.
- `plan = plan_actions(state)` + `get_pending()` + estado FS por perfil
  (`dir` / `.aes` / ambos / faltando, namespace real via `profiles_io`).

Payload:

```jsonc
{
  "install_mode": false,
  "sites": [
    {"app_id", "name", "url", "profile_id",
     "profile_state": "decrypted|encrypted|missing|both",
     "active": true, "personas": ["Pessoal"], "orphan": false}
  ],
  "pending_encrypt": [ {"profile_id", "label", "apps": [...],
                        "in_use": false, "reason": ""} ],
  "pending_decrypt": [ {"profile_id", "label", "apps": [...]} ],
  "summary": {"sites_total", "active", "inactive", "profiles_unicos",
              "decrypted", "encrypted", "missing",
              "pending_encrypt", "pending_decrypt", "conflicts", "failed_last"},
  "last_apply": { ... } | null
}
```

- `pending_encrypt` = `plan.encrypt_profiles` + conflitos de `get_pending()`
  (perfil inativo com dir aberto: `in_use`/`reason` na mesma row).
- `pending_decrypt` = `plan.decrypt_profiles` (ativos ainda com `.aes`) — é
  ele que responde "77 dos 90" num relance.
- `orphan` = site sem persona real (só balde `all`) — badge "sem persona".

### 2.2 Rotas

| Rota | Mudança |
| :--- | :--- |
| **novo** `GET /api/effective/state` (`adapter/routes/effective.py`, registrar no `main.py`) | devolve `effective_view()`; auth `get_aes_key` |
| `POST /settings/install-mode` (`system.py:143`) | **remove `apply_state` inline**: flag + watcher + import/sync + `set_reconcile_pending(True)` → `{enabled, reconcile_pending: true}` (contrato `enabled` preservado) |
| `GET /status` (`system.py:404`) | += `apply` (marcador) e `last_apply` |
| `POST /actions/apply` SSE (`actions.py:106`) | evento `progress` inclui `profile_id`/`action`/`label` |
| `personas.py` `_apply_effective_state` | vira só `set_reconcile_pending(True)` → `{"reconcile_pending": true}`; `publish_config()` segue inline (toggle `:169` e save `:151`) |

### 2.3 `adapter/main.py`

- No startup (junto ao `set_reconcile_pending` de `:43`): forçar
  `apply_progress.running = false` — a task morre com o processo, senão o
  marcador fica "em uso" eterno.

---

## 3. Frontend

### 3.1 `ui/stores/dashboard.js`

- **`runApply({title, phase})`** (evolui o `runApply` atual):
  - `setActivity` com o título customizado (indicador + Toaster + Atividade);
  - `handleProgress` usa `extra` → linha de log com label humano + ação;
  - `complete`: **um `addLog` vermelho por falha** (label + erro),
    `pushToast` com resumo, `pending.value = data.pending`, refresh do
    resultante;
  - guarda `if (activity.running) return` mantido (anti duplo-clique).
- **`setInstallMode(enabled)`**:
  1. guarda de reentrada + `addLog("Alternando modo instalação…")`;
  2. **POST rápido** → `installMode`/`currentMode`/badge atualizam **na hora**;
  3. `await runApply({title: enabled
       ? "Modo instalação ATIVADO — descriptografando perfis…"
       : "Modo instalação DESATIVADO — criptografando perfis inativos…"})`;
  4. `finally: load()`.
- **`togglePersona` / `savePersonaSites`**: POST rápido → `runApply({title})`
  (o `reportSummary` do response inline não existe mais; o resumo vem do
  `complete` do `runApply`).
- **Estado externo (decisão 2)**: `load()` lê `st.apply`; se `running`,
  sobe o indicador em `phase: "externo"` e inicia **polling de `/status` a
  2,5s** até `running=false` → `addLog("Reconciliação concluída")` +
  `load()`. Assim F5/restart não cegam o usuário **e** o auto-`runApply` do
  mount não enfileira uma segunda aplicação (guard por `activity.running`).
- **`resultante` ref + `loadResultante()`** (`GET /effective/state`):
  refresh a cada evento de progress SSE (aba Resultante aberta), no
  `complete`, e após `closePending`/`retryPending`.

### 3.2 Componentes

- **`InstallModeToggle.js`**:
  - `:disabled="store.currentMode === 'edit' || store.activity.running"`;
  - spinner no label enquanto `activity.running`;
  - `alert(...)` → `store.pushToast(...)` (mantém o revert do `checked`).
- **Novo `ui/components/ResultanteView.js`** — sub-abas:
  - **Estado atual** — **`v-if="!store.installMode"`** (decisão 1; se estava
    ativa ao ligar o modo, cai para Pendentes). Chips de resumo
    (ativos/inativos/descifrados/cifrados/faltantes) + linhas dos sites
    ativos: personas ou badge "sem persona", estado
    (Descifrada ✓ / Cifrada → pendente / Sem perfil).
  - **Pendentes (n)** — duas seções:
    1. *"Pendentes de criptografia"*: label, apps, badge em uso/obsoleto e
       botões **Tentar novamente / Fechar / Forçar fechar** — extrair a
       lógica de cooldown do `PendingPanel.js` para um
       **`PendingActions.js` compartilhado** (evita duplicar ~30 linhas);
    2. *"Pendentes de descriptografia"*: label + apps (é a conferência
       "90 esperados vs X descifrados").
  - Atualização ao vivo: cada perfil concluído movimenta as seções (watch no
    `store.resultante` atualizado pelo progress/complete).
  - Vazio: "Nada pendente — estado convergido".
- **`Dashboard.js`**: barra de abas **Personas | Resultante** no topo do
  content-card (Bootstrap `nav-tabs`), escondida em modo edição; monta
  `ResultanteView`.
- **`PendingPanel.js`** (opcional, baixo churn): botão "Ver todas" também
  leva à aba Resultante/Pendentes; modal continua existindo.

---

## 4. Testes

### Backend

| Arquivo | Cobertura |
| :--- | :--- |
| **novo** `tests/test_effective_state_view.py` | ativo por persona; órfão só em `all` (on/off); dir inativo → `pending_encrypt`; `.aes` ativo → `pending_decrypt`; conflito `in_use`; `profile_state` missing/both; `summary`; flag `install_mode` |
| `tests/test_phase4_api.py` | instalação: POST **não cifra inline** (dir intacta logo após), devolve `reconcile_pending: true`; `/status` com `apply`/`last_apply`; SSE `progress` com `profile_id`/`action` (estende `:405`) |
| `tests/test_pending.py` | lambda de progresso vira 4-arg (`:376`); ciclo de vida do marcador (sobe no início, `finally` limpa **mesmo em exceção**, `last_apply` persistido); toggle/save respondem rápido sem `locked/unlocked` (`:201/:222` seguem verdes — só checam `publish_config`) |
| `tests/test_ui_static.py` | toggle com `:disabled` + spinner e **sem `alert`**; labels das abas/seções ("Estado atual", "Pendentes de criptografia", "Pendentes de descriptografia"); ocultação no modo instalação (`v-if`); botões Tentar novamente/Forçar fechar; polling e `GET /effective/state` no store |

### Gates (repo)

```bash
ruff check .
mypy pwm adapter
pytest                      # completo (366+); afetados: test_pending,
                            # test_phase4_api, test_ui_static, novo test_effective_state_view
node --check ui/components/InstallModeToggle.js ui/components/Dashboard.js \
             ui/components/ResultanteView.js ui/components/PendingActions.js \
             ui/stores/dashboard.js
```

---

## 5. Deploy (após implementação — executado pelo usuário)

```bash
./scripts/install-service.sh       # reinstala no venv do serviço + restart
```

---

## 6. Ordem de execução

1. Backend: `effective.py` (progresso estruturado + marcador +
   `effective_view`) → rotas (effective/status/install-mode/personas/SSE) →
   `main.py` (reset do marcador).
2. Testes backend (novos + atualizados) — gate parcial.
3. Store `dashboard.js` (`runApply` opções, `setInstallMode`, externo/polling,
   `resultante`).
4. Componentes: `InstallModeToggle` → `PendingActions` (extrair do
   `PendingPanel`) → `ResultanteView` → `Dashboard` (abas).
5. Testes UI → gates completos → deploy.
