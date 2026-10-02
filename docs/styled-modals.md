# Plano: diálogos internos — eliminar modais nativos do navegador

> **Status: EXECUTADO (2026-10-01) — 402 testes, ruff/mypy/node verdes.**
> **Pendente: deploy (`./scripts/install-service.sh`) — pelo usuário.**
> Data: 2026-10-01 · Origem: pergunta do usuário — "existe algum modal
> nativo do navegador (alert e afins)? Quero trazer todos para dentro da
> interface, no estilo da aplicação, impedindo que o usuário marque
> 'impedir que este site exiba caixas de diálogos adicionais' e tenha
> falhas silenciosas."
> Execução: §1 (`ui/stores/dialog.js`), §2 (`ui/components/DialogModal.js`
> montado na raiz), §3 (5 sites migrados — `LockOnLogoutToggle` virou
> toast), §4 (4 testes em `tests/test_ui_static.py`), §5 (delta em
> `docs/Fase4.md`).

---

## 0. Inventario (verificado no código)

5 diálogos nativos em `ui/` — nenhum `beforeunload`/`Notification` nativo:

| # | Onde | Nativo | Contexto |
| :--- | :--- | :--- | :--- |
| 1 | `ui/stores/dashboard.js:270` | `confirm(...)` | Excluir persona (destrutivo, sem desfazer) |
| 2 | `ui/components/RecoveryView.js:121` | `window.prompt(...)` | Nome atual da pasta (relink de perfil sumido) |
| 3 | `ui/components/RecoveryView.js:111` | `alert(...)` | "Falha ao resolver" |
| 4 | `ui/components/RecoveryView.js:135` | `alert(...)` | "Falha ao restaurar snapshot" |
| 5 | `ui/components/LockOnLogoutToggle.js:13` | `alert(...)` | "Falha ao alternar lock no logout" (reverte o checkbox) |

São esses os gatilhos do aviso nativo "Impedir que este site exiba
caixas de diálogos adicionais": depois que o usuário marca, os `alert`
seguintes morrem em silêncio (exatamente a falha silenciosa relatada).

## 1. Novo `ui/stores/dialog.js` (Pinia, API com Promise)

```js
alert(message, {title, icon})             -> Promise<void>        // só OK
confirm(message, {title, danger, label})  -> Promise<boolean>     // true/false
prompt(message, {title, placeholder})     -> Promise<string|null> // null = cancelar
```

- Estado: `open, mode, title, message, input, danger, _resolve`.
- O componente resolve o Promise no botão / Esc — semântica idêntica ao
  nativo (`Esc` = `false`/`null`; `alert` só fecha no OK).

## 2. Novo `ui/components/DialogModal.js` (raiz)

- Reusa o CSS existente `pwm-modal-backdrop` / `pwm-modal`
  (`ui/index.html:73-84`) — mesmo visual do `SessionExpiredModal`;
- Montado na **raiz** em `ui/app.js`, ao lado de `<SessionExpiredModal />`
  (essencial: precisa funcionar também no `RecoveryView`, que fica fora
  do Dashboard);
- Semântica por modo:
  - **alert**: botão OK; Esc/backdrop **não** fecha (obriga reconhecer);
  - **confirm**: Cancelar (outline) + ação em `btn-danger` quando
    `danger` (label tipo "Excluir");
  - **prompt**: input com foco automático (padrão `LoginView`),
    Enter confirma, Esc/vazio cancela;
- Acessibilidade: `role="alertdialog"` / `aria-modal`, como o modal
  existente.

## 3. Migração dos 5 call sites

| Site | Vira |
| :--- | :--- |
| `dashboard.js:270` | `if (!await dlg.confirm(...)) return;` — `deletePersona` já é `async`; caller `PersonaSidebar.js:85` só faz `@click` |
| `RecoveryView.js:121` | `target = await dlg.prompt(...)`; `if (!target) return;` preservado (cancela com `null`, vazio também sai) |
| `RecoveryView.js:111` e `:135` | `await dlg.alert(...)` — o RecoveryView fica **fora** do Dashboard, onde o `Toaster` não alcança; alert modal é o adequado |
| `LockOnLogoutToggle.js:13` | **`store.pushToast(msg, "danger")`** + revert (recomendado) — mesmo padrão do `InstallModeToggle` (erro via toast + revert) e o componente vive **dentro** do Dashboard, onde o Toaster existe. Alternativa aceitável: `dlg.alert` (mesmo custo) |

Resultado: **zero** `alert(` / `confirm(` / `window.prompt(` em `ui/` →
o navegador nunca mais mostra a caixa de "bloquear" e nenhuma falha
morre em silêncio.

## 4. Testes (`tests/test_ui_static.py`, estilo existente)

- `DialogModal` importado **e** montado no `app.js`;
- `dialog.js` expõe `function alert`, `function confirm`,
  `function prompt` (Promise/resolve);
- negativos dirigidos (padrão de asserção do arquivo):
  - `window.prompt` ausente de `RecoveryView.js`;
  - `alert(` ausente de `RecoveryView.js` e `LockOnLogoutToggle.js`;
  - `confirm(` ausente de `dashboard.js`;
- `LockOnLogoutToggle.js` contém `pushToast`.

## 5. Delta documental (após execução)

- `docs/Fase4.md` — árvore de componentes (§2.1) + nota curta: modais
  nativos proibidos; UI usa `DialogModal` (alert/confirm/prompt) e
  `Toaster` para erros com recuperação automática.

## 6. Ordem de execução

1. `ui/stores/dialog.js` (API Promise);
2. `ui/components/DialogModal.js` + montagem no `ui/app.js`;
3. Migração dos 5 call sites;
4. `tests/test_ui_static.py` (gate parcial);
5. Gates completos: `node --check` em todos os `.js` da UI → `ruff` →
   `mypy pwm adapter` → `pytest` → delta do doc (§5) → Status deste
   arquivo.

## 7. Deploy (após implementação — executado pelo usuário)

`./scripts/install-service.sh`.

---

## Não-escopo

- Mover o `Toaster` para a raiz do app (hoje só existe dentro do
  `Dashboard`) — evolução futura para toasts globais;
- `beforeunload` (não existe hoje);
- modais já internos (`SessionExpiredModal`, `PendingActions`,
  `RecoveryView` etc.) — inalterados.
