# Indicadores de reconciliação + aba "Estado Atual" (ex-"Resultante")

> **Status: EXECUTADO** — gates do repo verdes (`ruff`, `mypy`, 385 testes,
> `node --check`); deploy realizado.
> **Delta (docs/sidebar-reimagined.md)**: a barra de abas engloba agora
> sidebar + contêiner e a aba "Estado Atual" virou **página** da seção
> Personas (entrada fixa no menu lateral com badge de pendências); os toggles
> de instalação/cifra saíram do header para a toolbar da seção Personas.
> Os trechos abaixo foram ajustados para o estado pós-delta.
> Origem: teste pós-deploy do fix OOM (`fix-oom-crypt.md`) — em 2026-10-01 o
> clique em "desligar modo instalação" não exibiu **nenhuma** indicação de
> processamento; a reconciliação executou-se silenciosamente (77 → 67 perfis)
> e o estado resultante não tinha conferência.
> Decisões de projeto:
> **(1) sub-aba "Estado atual" fica OCULTA no modo instalação** ·
> **(2) progresso persistido no DB + polling de `/status`** ·
> **(3) toggle de persona / salvar sites usam o MESMO padrão de POST rápido +
> SSE**.

---

## 0. Contexto (problemas que definem as garantias abaixo)

### 0.1 "Cliquei e nada aconteceu"

- O endpoint de modo instalação executava `apply_state` **inline**: o POST só
  retornava quando **todos** os perfis terminavam (minutos para 90 perfis).
- A store só atualizava `installMode` **na resposta** → zero log, zero
  spinner, `activity.running` nunca subia; o input seguia clicável durante o
  POST (é o duplo-clique que gravou `install_mode=true` no incidente de
  2026-10-01 11:39).
- **Garantia resultante**: `POST /settings/install-mode` responde imediatamente
  (§2.2) e a reconciliação corre via SSE com indicador (§3.1).

### 0.2 "77 dos 90 → 67 perfis"

- Desligar o modo instalação criptografa os perfis **inativos**: `dir` vira
  `.aes` e some da listagem de diretórios — a contagem cai por design.
- Perfis ainda cifrados/faltantes ficam invisíveis na listagem de diretórios;
  não existe contagem de "sites vs profiles únicos vs estado FS" fora do
  backend.
- **Garantia resultante**: o `summary` de `effective_view()` (§2.1c) e a
  sub-aba *Pendentes → Descriptografia* (§3.2) respondem "X de Y" num relance.

### 0.3 Mesmo padrão nos demais endpoints de mutação

- Toggle de persona e "salvar sites" executavam o apply **inline** no POST.
  Ambos respondem com POST rápido que apenas sinaliza a reconciliação —
  `_request_reconcile()` (`adapter/routes/personas.py:14`, invocado em `:149`
  e `:167`) → `set_reconcile_pending(True)` → `{"reconcile_pending": true}` —
  e a aplicação acontece pelo mesmo SSE de §2.2 (decisão 3). `publish_config()`
  segue inline no POST.

---

## 1. Garantias e limites

### Garantias

1. Toda mutação (modo instalação, toggle de persona, salvar sites) = POST
   imediato + reconciliação assíncrona via SSE **com indicador** (toggle
   desabilitado durante a aplicação, spinner, log na Atividade, toast de
   erro).
2. Progresso **durável**: marcador no `runtime_state` + leitura em
   `/status` + polling leve da UI — sobrevive a F5/restart do serviço.
3. Página **Estado Atual** (antes aba; ex-"Resultante") na seção Personas:
   sub-abas *Estado atual* (oculta no modo instalação) e *Pendentes*
   (criptografia / descriptografia, com Tentar novamente / Fechar /
   Forçar fechar).
4. Cobertura de testes dos contratos de §2 e §3 (§4).

### Limites (não pertencem a este subsistema)

- Desligar modo instalação automaticamente / alterar `MemoryMax`
  (`fix-oom-crypt.md`).
- Regras de pack/crypto (`fix-oom-crypt.md`).
- Remoção de `.pack-*.tar` órfãos pelo recovery (decisão de
  `fix-oom-crypt.md`).

---

## 2. Backend

### 2.1 `pwm/effective.py`

**a) `apply_state` — progresso estruturado**

```python
progress_cb(done, total, message, extra)
# extra = {"profile_id": pid, "action": "encrypt"|"decrypt", "label": <humano>}
```

- `label` vem de `_profile_meta(state, pid)` — a Atividade exibe
  *"Criptografando WhatsApp, Nota (13/23)"*, nunca ULID.
- Callbacks existentes de 3 argumentos usam a mesma assinatura
  (`tests/test_pending.py`); rotas SSE repassam `extra` no payload do evento
  `progress`. `lock_all`/`secure_lock` mantêm 3-arg (subsistema de logout).

**b) Marcador durável consciente de geração (decisão 2)**

- `runtime_state["apply_progress"]`:
  - início (após adquirir `profile_ops()`): `{running: true, since, total, message}`;
  - a cada perfil: `{current, message}`;
  - `finally` (`_finish_apply_marker(report, ok, gen_start)`, `gen_start`
    lido na entrada da rodada) — contrato conforme a tabela do
    `docs/fix-reconciliate-trigger.md` §2.2:
    - **geração estável**: `{running: false}` + `set_reconcile_pending(False)`;
    - **geração alterada durante a rodada**: marcador **permanece
      `running: true`** com mensagem "replanejando…" + bandeira `True`
      (sem falso "concluído" para o polling de `/status`);
    - **exceção**: `{running: false}` + bandeira `True` (banner de recuperação).
  - em todos os casos grava **`runtime_state["last_apply"]`** =
    `{ts, ok, locked, unlocked, pending, failed: [{id, label, error}], rounds}`.
- Helpers `apply_progress()` (leitura para `/status`) e `last_apply()`.
- A mutação nunca é esquecida no `finally`: todo caminho de mutação passa por
  `set_reconcile_pending(True)`, que faz **bump da geração durável**
  (`runtime_state["apply_gen"]`, monotônico; `set_reconcile_pending(False)`
  não bumpa).

**c) `effective_view()`**

Fonte único da página Estado Atual:

- `state = compute_effective_state()` — a inferência **é** a regra por
  personas (com balde `all`); em modo instalação a aba fica oculta
  (decisão 1), então não há base dupla.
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
              "decrypted", "encrypted", "both", "missing",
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

| Rota | Contrato |
| :--- | :--- |
| **novo** `GET /api/effective/state` (`adapter/routes/effective.py`, registrado no `main.py:138`) | devolve `effective_view()`; auth `get_aes_key` |
| `POST /settings/install-mode` (`system.py:144`) | flag + watcher + import/sync + `set_reconcile_pending(True)` → `{enabled, reconcile_pending: true}`; **não** executa `apply_state` (resposta imediata; contrato `enabled` preservado) |
| `GET /status` (`system.py:403`) | `{reconcile_pending, pending, firefoxpwa_ok, apply, last_apply}` — `apply`/`last_apply` reacendem o indicador e mostram falhas após F5 |
| `POST /sites/sync` (`system.py:367`) | import/sync **é mutação**: `set_reconcile_pending(True)` sempre (bump, mesmo com `reconcile=false` — a UI chama `runApply` em seguida); com `reconcile=true` executa `apply_state` (rodada única, finish gen-aware limpa a bandeira se estável) |
| `POST /actions/apply` SSE (`actions.py:107`) | executor = `converge_state` (loop de replan até estado estável); evento `progress` inclui `profile_id`/`action`/`label` e pode trazer `action: "replan"`; **`complete` só em estado estável** e carrega relatório mesclado + `rounds` + `pending` |
| `personas.py` `_request_reconcile` | `set_reconcile_pending(True)` → `{"reconcile_pending": true}`; `publish_config()` permanece inline (toggle `:167` e save `:149`) |

### 2.3 `adapter/main.py`

- No startup (junto ao `set_reconcile_pending` condicional de `:45`): o
  marcador é forçado a `{running: false}` (`:57`) — a task do apply morre
  com o processo; sem o reset o marcador ficaria "em uso" eterno.

---

## 3. Frontend

### 3.1 `ui/stores/dashboard.js`

- **`runApply({title, phase})`**:
  - guarda `if (activity.running) return` (anti duplo-clique/reentrada);
  - `setActivity` com o título customizado (indicador + Toaster + Atividade);
  - `progress` → indicador + linha de log com a mensagem (contém o label
    humano) e atualização do Estado Atual quando `store.resultante` está
    carregado; eventos `action: "replan"` ("Mudanças detectadas —
    replanejando…") são exatamente essa linha — **não** abrem uma nova
    aplicação;
  - `complete` → só dispara quando o backend **convergiu** (estado
    estável); um `addLog` vermelho por falha (label + erro),
    `pushToast` com resumo, `pending.value = data.pending`, refresh do
    Estado Atual. `data.rounds` informa quantas rodadas foram necessárias.
- **`setInstallMode(enabled)`** (`:317`):
  1. guarda de reentrada + `addLog("Alternando modo instalação…")`;
  2. **POST rápido** → `installMode`/`currentMode`/badge atualizam na hora;
  3. `runApply({title})` com título conforme a direção (ativar →
     "descriptografando perfis…"; desativar → "criptografando perfis
     inativos…");
  4. `finally: load()`.
- **`togglePersona` (`:219`) / `savePersonaSites` (`:303`)**: POST rápido
  (resposta só `reconcile_pending`; sem resumo inline) → `runApply({title})`.
- **Estado externo (decisão 2)**: `load()` lê `st.apply`; se `running`,
  sobe o indicador em `phase: "externo"` e inicia **polling de `/status` a
  2,5s** até `running=false` → `addLog("Reconciliação concluída")` + `load()`.
  F5/restart não cegam o usuário e o auto-`runApply` do mount não enfileira
  uma segunda aplicação (guard por `activity.running`).
- **`resultante` ref + `loadResultante()`** (`GET /effective/state`):
  refresh a cada evento de progresso SSE, no `complete`, e após
  `closePending`/`retryPending`.

### 3.2 Componentes

- **`InstallModeToggle.js`**:
  - `:disabled="store.activity.running"` (guard de modo edição retirado —
    `docs/refactor-async-life-cycles.md` §2.2);
  - spinner no label enquanto `activity.running`;
  - erro via `store.pushToast(...)` com revert do `checked` (sem `alert`).
- **`ResultanteView.js`** — sub-abas:
  - **Estado atual** — presente apenas com `!store.installMode` (decisão 1;
    ao entrar no modo instalação, a sub-aba cai para Pendentes). Chips de
    resumo (ativos/inativos/descifrados/cifrados/faltantes) + linhas dos
    sites ativos: personas ou badge "sem persona", estado
    (Descifrada ✓ / Cifrada → pendente / Conflito / Sem perfil).
  - **Pendentes (n)** — duas seções:
    1. *"Pendentes de criptografia"*: label, apps, badge em uso/obsoleto e
       as ações compartilhadas via **`PendingActions.js`**
       (Tentar novamente / Fechar com cooldown SIGTERM → Forçar fechar
       SIGKILL — cooldown no escopo do módulo, sobrevive a abrir/fechar o
       modal);
    2. *"Pendentes de descriptografia"*: label + apps (é a conferência
       "90 esperados vs X descifrados").
  - As seções reagem ao ref `store.resultante`, atualizado pelo
    progresso/complete do apply.
  - Vazio: "Nada pendente — estado convergido".
- **`Dashboard.js`**: barra de abas **Personas | Scripts | Add-ons** ACIMA
  do `.body`, englobando menu lateral + contêiner (Bootstrap `nav-tabs`,
  oculta em modo edição); monta `ResultanteView` quando a seção Personas
  está na página **Estado atual** (`mainTab = "personas"` +
  `personaPage = "estado"` — a página inicial da seção, que substituiu a
  antiga aba "Estado Atual"). O badge de pendências mora na entrada fixa do
  menu lateral de personas; a toolbar da seção exibe os toggles de
  instalação/cifra (antes no header global). Personas abre no balde `all`,
  que incluiria personas desativadas — o estado efetivo é a visão
  confiável de casa.
- **`PendingPanel.js`**: banner + modal de pendências; o botão "Ver todas"
  também leva à página Estado Atual/Pendentes (o modal continua existindo);
  as ações por item vêm de `PendingActions.js`.

---

## 4. Testes

| Arquivo | Cobre |
| :--- | :--- |
| **`tests/test_effective_state_view.py`** | ativo por persona; órfão só em `all` (on/off); dir inativo → `pending_encrypt` com label humano; `.aes` ativo → `pending_decrypt`; conflito `in_use`; `profile_state` missing/both; `summary` (sites vs profiles únicos); flag `install_mode`; ciclo do marcador (sucesso e exceção); install-mode POST sem apply inline; `/status` com `apply`/`last_apply`; SSE com `profile_id`/`action`; toggle sem apply inline |
| `tests/test_pending.py` | progresso 4-arg com `extra` estruturado; ciclo de vida do marcador (sobe no início, `finally` limpa mesmo em exceção, `last_apply` persistido) |
| `tests/test_phase4_api.py` | contrato de install-mode (`enabled` preservado), auth das rotas novas |
| `tests/test_ui_static.py` | toggle com `:disabled` + spinner e **sem `alert`**; labels das abas/seções ("Estado atual", "Pendentes de criptografia", "Pendentes de descriptografia"); ocultação no modo instalação (`v-if`); botões Tentar novamente/Forçar fechar; polling e `GET /effective/state` no store |

### Gates (repo)

```bash
ruff check .
mypy pwm adapter
pytest                      # completo (385+); cobertura de §2/§3 nas tabelas acima
node --check ui/components/InstallModeToggle.js ui/components/Dashboard.js \
             ui/components/ResultanteView.js ui/components/PendingActions.js \
             ui/stores/dashboard.js
```
