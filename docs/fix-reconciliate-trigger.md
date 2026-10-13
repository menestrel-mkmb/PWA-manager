# Plano: geração + retriger convergente do apply (estado estacionário)

> **Status: EXECUTADO (2026-10-01) — 390 testes, ruff e mypy verdes.**
> **Pendente: deploy (`./scripts/install-service.sh`) — pelo usuário.**
> Origem: relato do usuário — ao desativar várias personas em
> rajada, a reconciliação "para na metade" e só termina ao clicar em
> "Reconciliar agora". Causa verificada no código (seção 0).
> Decisões fechadas com o usuário:
> **(1) convergente no backend — loop dentro do SSE, sem debounce** ·
> **(2) aborto cooperativo entre perfis** ·
> **(3) relatório mesclado entre rodadas**.
> Execução: §§2–3 (effective + rotas), §6 (`tests/test_converge.py`,
> 5 testes), §8 (delta em `docs/uxui-enhance-loading-state.md`).
> Ajuste sobre o texto: a estabilidade é avaliada **por rodada**
> (`gen_start` relido no topo do loop) — `gen_0` fixo fora do loop
> impediria o término após a primeira mutação.

---

## 0. Diagnóstico (três gaps verificados)

### 0.1 Plano congelado no início da rodada

- `pwm/effective.py:384` — `state = state or compute_effective_state()`:
  snapshot único do estado desejado; mutações que chegam **durante** a
  execução não entram na rodada.
- `pwm/oplock.py:60` — `profile_ops()` é `fcntl.LOCK_EX` exclusivo: nada roda
  em paralelo de verdade; a "fila" é apenas o segundo `apply_state` esperando
  o `flock`.

### 0.2 UI descarta re-execuções em silêncio

- `ui/stores/dashboard.js:401` — `if (activity.value.running) return` no
  `runApply`: o 1º toggle dispara a SSE; os toggles seguintes fazem o POST
  (rápido e correto) mas o `runApply` correspondente retorna sem nada, e
  ninguém reasseta depois — a bandeira `reconcile_pending` fica para o
  usuário clicar manualmente.

### 0.3 Corrida na bandeira

- `pwm/effective.py:106` — `_finish_apply_marker` faz
  `set_reconcile_pending(not ok)` **incondicionalmente** no `finally`: um
  toggle que chega durante a rodada tem a sua bandeira apagada quando ela
  termina. Dependendo da interleaving, o banner some e o sistema não avisa
  que falta coisa.

### 0.4 Debounce descartado (opção do usuário não adotada)

- Decide só **quando começar** — não muda nada para mutações que chegam
  **durante** a execução (cripto/descripto leva minutos).
- Janela de silêncio = o sintoma "parece que nada acontece".
- A própria rodada é janela de coalescência natural: o replan no início de
  cada rodada agrupa todos os toggles acumulados — debounce seria
  redundante.

---

## 1. Escopo

### ✅ Nesta rodada

1. **Geração durável** (`runtime_state`): mutações bumpam um contador; o
   apply converge repetindo enquanto a geração mudar.
2. **Loop de convergência** dentro do SSE (`converge_state`): `complete`
   só dispara no estado estável.
3. **Finish consciente de geração**: bandeira/marcador coerentes entre
   rodadas (sem falso "concluído", sem bandeira perdida).
4. **Aborto cooperativo** entre perfis na rodada com geração mudada.
5. `POST /sites/sync` bumpa geração (hoje um sync durante um apply é
   silenciosamente perdido).
6. Testes novos + suíte atual verde (385).

### ❌ Fora de escopo

- Debounce/janela de silêncio antes da 1ª rodada (decisão 1).
- Cancelamento de um perfil **em curso** (nunca — perfil termina inteiro).
- Retry/shutdown/CLI: seguem single-pass (`apply_state`), serializados pelo
  mesmo `flock`.
- Recontrole de dois clientes SSE simultâneos (limitação pré-existente;
  segunda rodada é idempotente).

---

## 2. Mecanismo (`pwm/effective.py`)

### 2.1 Geração durável

```python
APPLY_GEN_KEY = "apply_gen"          # runtime_state, monotônico
bump_apply_generation() -> None      # write gen + 1
apply_generation() -> int            # leitura
```

- **Ponto único de bump**: dentro de `set_reconcile_pending(pending=True)`
  (`pwm/effective.py:27`) — toggle/save (`personas.py:24`),
  install-mode (`system.py:165`) e boot (`main.py:45`) já passam por ali;
  nenhuma rota de mutação precisa mudar. `set_reconcile_pending(False)`
  **não** bumpa.
- Comparação sempre por `!=` (nunca decrementa): a corrida
  read-modify-write de dois toggles simultâneos é inofensiva — basta a
  geração mudar em relação ao `gen_start` da rodada.
- `POST /sites/sync` (`system.py:368`) passa a bumpar mesmo com
  `reconcile=false` (a UI chama `runApply` em seguida; se um apply já está
  em curso, o bump garante a próxima rodada).

### 2.2 `_finish_apply_marker` consciente de geração

`apply_state` lê `gen_start = apply_generation()` na entrada e repassa ao
`_finish_apply_marker` (`:81`):

| Situação | Marcador | `reconcile_pending` | `last_apply` |
| :--- | :--- | :--- | :--- |
| exceção (propaga) | `running=false` | `True` | gravado, `ok=false` |
| sucesso, geração **alterada** durante a rodada | **permanece `running=true`** (msg "replanejando…") | **`True`** | gravado (rodada) |
| sucesso, geração **estável** | `running=false` | `False` | gravado (rodada; ver §2.4) |

- `running=true` entre rodadas elimina a janela em que o polling de
  `/status` enxergaria um falso "concluído".
- Bandeira `True` em rodada não-final elimina a perda de banner se o
  processo cair no meio (boot força `running=false` em `main.py:57` e o
  auto-`runApply` do mount converge).

### 2.3 Aborto cooperativo

Nos loops de cripto de `apply_state` (`:410` e `:433`), **após cada perfil
concluído**:

```python
if apply_generation() != gen_start:
    break    # rodada com plano que já virou: para cedo
```

- O perfil em curso **sempre termina inteiro** (nunca se corta no meio).
- A fase de visibilidade `.desktop` da rodada segue (rápida e idempotente;
  a próxima rodada corrige).

### 2.4 `converge_state` — o loop (novo, fica **fora** de `apply_state`)

```python
def converge_state(vault_key=None, force=False, progress_cb=None) -> ApplyReport:
    rounds, merged = 0, ApplyReport()
    while True:
        gen_start = apply_generation()   # relido a cada rodada
        rounds += 1
        report = apply_state(None, vault_key, force, progress_cb)  # replan por rodada
        _merge_reports(merged, report)
        if apply_generation() == gen_start:
            break                      # estado estável: mutação não houve DURANTE esta rodada
        progress_cb(0, 0, f"Mudanças detectadas — replanejando (rodada {rounds + 1})...",
                    {"action": "replan", "iter": rounds + 1})
    _write_last_apply(merged, ok=True) # last_apply = relatório mesclado
    return merged
```

- Fica **fora** de `apply_state` → nunca reentra no `flock` de
  `profile_ops()` (cada rodada adquire e libera normalmente).
- **Estado estacionário = nenhuma mutação nova durante uma rodada completa**
  — *não* "lista de pendências vazia": perfil em uso adiado é pendência
  legítima (não é mutação) e falha por perfil não re-loopa.
- **Mesclagem (decisão 3)**: `locked/unlocked/hidden/shown` = união com
  dedupe; `pending`/`failed` = dedupe por `id` com *last-wins*.
- Exceção em qualquer rodada propaga (encerra a convergência; SSE emite
  `error`; bandeira fica `True`).

---

## 3. Rotas

| Rota | Mudança |
| :--- | :--- |
| `POST /actions/apply` SSE (`actions.py:133`) | executor chama `converge_state`; payload `complete` += `"rounds": N` |
| `POST /sites/sync` (`system.py:368`) | bump de geração sempre; **remover** o `set_reconcile_pending(False)` manual de `:390` (o finish gen-aware já cobre — senão ele clobber a bandeira) |
| demais | inalteradas — `set_reconcile_pending(True)` das mutações bumpa sozinho (§2.1) |

---

## 4. UI — inalterada

- O guard silencioso do `runApply` (`dashboard.js:401`) **passa a estar
  correto**: a SSE em curso cobre os toggles seguintes; nenhum retriger
  manual.
- A linha "Mudanças detectadas — replanejando (rodada N)…" chega pelo
  `progress` existente → log da Atividade + refresh do Estado Atual
  (`handleProgress`/`loadResultante`) sem tocar em componente.
- Banner "Reconciliar agora" vira apenas fallback de crash/restart
  (bandeira sobrevive — §2.2).

---

## 5. Casos de borda

| Caso | Comportamento |
| :--- | :--- |
| 3 toggles em 5s | rodada 1 inicia no 1º; toggles 2/3 bumpam geração; rodada 2 cobre os três; estável → `complete` (`rounds=2`). Nenhum clique manual. |
| Crash no meio da convergência | bandeira ficou `True` (finish de rodada não-final) + boot força `running=false` → auto-apply no mount converge. |
| F5 / outro cliente | marcador permanece `running=true` entre rodadas → polling de `/status` reacende o indicador certo. |
| Mutação na janela entre o check final e o `complete` | bandeira já está `True` → o `load()` do `finally` do `runApply` mostra o banner (degradação aceitável; sem loop infinito). |
| Perfil em uso | pendência legítima, **não** mutação: estacionário sem bandeira; `PendingPanel`/aba Pendentes seguem responsáveis. |
| Dois clientes SSE | serializados pelo `flock`; rodada extra idempotente (limitação pré-existente). |
| `retry`/`close`/`sync?reconcile=true`/CLI | single-pass `apply_state`; finish gen-aware mantém a bandeira se houve mutação durante a passada. |

---

## 6. Testes

**Novo `tests/test_converge.py`:**

1. `set_reconcile_pending(True)` bumpa geração; `False` não.
2. Mutação via hook no `progress_cb` no meio da rodada →
   `converge_state` roda 2 rodadas (`rounds=2`), estado final converge,
   bandeira `False`, `last_apply` mesclado.
3. `apply_state` single-pass com mutação no meio → finish **mantém**
   bandeira `True` e marcador `running=true`.
4. Aborto cooperativo: 3 perfis inativos, mutação no 1º progresso →
   rodada 1 para cedo (não cifra os perfis restantes); convergência final
   completa tudo.
5. `POST /sites/sync` bumpa geração (mesmo `reconcile=false`).

**Regressão:** suíte atual (385) permanece verde — `apply_state` muda só
por dentro (single-pass preservado).

---

## 7. Gates (repo)

```bash
ruff check .
mypy pwm adapter
pytest                      # 385+; novos em tests/test_converge.py
node --check ui/stores/dashboard.js   # UI intocada; só confirmação
```

---

## 8. Impacto na documentação (delta ao executar)

`docs/uxui-enhance-loading-state.md` (descreve o estado atual do sistema)
precisa receber, **após a execução**:

- §2.1b: `finally` passa a ser consciente de geração (tabela da §2.2 deste
  doc vira o contrato do marcador).
- §2.2: SSE `complete` = estado estável + campo `rounds`;
  `POST /sites/sync` bumpa geração.
- §3.1: `runApply` — `complete` só dispara na convergência; linha de
  replan chega pelo `progress`.

---

## 9. Deploy (após implementação — executado pelo usuário)

```bash
./scripts/install-service.sh       # reinstala no venv do serviço + restart
```

---

## 10. Ordem de execução

1. `pwm/effective.py`: geração + choke point → finish gen-aware →
   aborto cooperativo → `_merge_reports`/`_write_last_apply` →
   `converge_state`.
2. Rotas: SSE → `converge_state` + `rounds`; sync bump + remoção do
   `set_reconcile_pending(False)` manual.
3. `tests/test_converge.py` + suíte completa (gate parcial).
4. Gates completos → delta no `docs/uxui-enhance-loading-state.md` (§8) →
   deploy (§9).
