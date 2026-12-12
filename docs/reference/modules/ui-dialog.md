# Módulo `ui/stores/dialog.js` — `useDialogStore`

Store Pinia (setup style) de diálogos internos no estilo da aplicação; substitui `alert`/`confirm`/`prompt` nativos. API com Promise, semântica idêntica à nativa. Ícones por modo (Bootstrap Icons): `alert` → `bi-exclamation-circle`, `confirm` → `bi-question-circle`, `prompt` → `bi-pencil-square`.

## Estado exportado (refs)

| Ref | Tipo | Valor inicial | Contrato |
|---|---|---|---|
| `open` | `Ref<boolean>` | `false` | Diálogo visível. |
| `mode` | `Ref<"alert"\|"confirm"\|"prompt">` | `"alert"` | Modo corrente. |
| `title` | `Ref<string>` | `""` | Título; default vazio quando `opts.title` ausente. |
| `icon` | `Ref<string>` | `""` | Ícone; default `MODE_ICON[mode]` quando `opts.icon` ausente. |
| `message` | `Ref<string>` | `""` | Corpo da mensagem. |
| `input` | `Ref<string>` | `""` | Valor do input (modo `prompt`); default `opts.value ?? ""`. |
| `placeholder` | `Ref<string>` | `""` | Placeholder do input; default `""`. |
| `danger` | `Ref<boolean>` | `false` | Estilo destrutivo; `Boolean(opts.danger)`. |
| `confirmLabel` | `Ref<string>` | `"OK"` | Rótulo do botão de confirmação. |
| `cancelLabel` | `Ref<string>` | `"Cancelar"` | Rótulo do botão de cancelamento. |

## Actions (API Promise)

### `alert(message, opts)`

- **@purpose** Exibe diálogo informativo; resolvido apenas no OK.
- **@contract**
  - **inputs** mensagem; `opts {title, icon, label, cancelLabel, danger, value, placeholder}` (todos com default quando ausentes — ver defaults em `_show`).
  - **outputs** `Promise<void>` — resolve com `undefined` no `accept()`. `cancel()` não resolve (alert só fecha no OK).
- **@example**
  ```js
  const dialog = useDialogStore();
  await dialog.alert("Perfil restaurado.", { title: "Restore" });
  ```

### `confirm(message, opts)`

- **@purpose** Exibe diálogo de confirmação.
- **@contract**
  - **inputs** mensagem; `opts` idem `alert`.
  - **outputs** `Promise<boolean>` — `true` no `accept()`, `false` no `cancel()`.
- **@example**
  ```js
  const ok = await useDialogStore().confirm(
      "Excluir persona 'Trabalho'? Esta ação não pode ser desfeita.",
      { danger: true, label: "Excluir" },
  );
  if (!ok) return;
  ```

### `prompt(message, opts)`

- **@purpose** Exibe diálogo de entrada de texto.
- **@contract**
  - **inputs** mensagem; `opts` idem `alert` + `value` (valor inicial do input) e `placeholder`.
  - **outputs** `Promise<string|null>` — string digitada no `accept()` (resolve `null` se input vazio: `input.value || null`); `null` no `cancel()`.

### `accept()`

- **@purpose** Botão primário — resolve a Promise pendente.
- **@contract** `prompt` resolve com o valor do input (`null` se vazio); `confirm` resolve `true`; `alert` resolve `undefined`. Fecha o diálogo (`open = false`).

### `cancel()`

- **@purpose** Botão secundário — resolve a Promise pendente com negação.
- **@contract** `alert` retorna sem fazer nada (só o OK fecha); `prompt` resolve `null`; `confirm` resolve `false`. Fecha o diálogo.

## Semântica de reentrância (`_show(nextMode, msg, opts)`)

- **@contract**
  - Se já existe diálogo aberto (`open.value === true`), a Promise pendente anterior é resolvida imediatamente com `false` (`_finish(false)`) — o diálogo pendente cancela em vez de ficar pendurado.
  - Em seguida preenche as refs com os defaults descritos acima e registra o novo resolver.
  - `confirmLabel` default: `opts.label` quando presente; senão `"Confirmar"` para `confirm`, `"OK"` nos demais modos.

Fonte: contrato de sessão expiração consome `confirm`/`alert` nos fluxos de `dashboard.js`; máquina de estados de navegação/mode em [../state-machines.md](../state-machines.md).
