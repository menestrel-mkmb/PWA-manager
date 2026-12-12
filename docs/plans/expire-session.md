# Expiração de sessão proativa e dura

> Origem: pedido do usuário (2026-10-28): o aviso "sessão expirada" só aparece
> na próxima requisição — "dependendo da ação demora". O Manager é de uso
> pontual, então a expiração pode ser **hard**. Quando expirar, o front deve
> avisar sozinho e impedir qualquer leitura de dados da aba (nem via inspect).
>
> Status: **implementado** — ver §6.

---

## 1. Diagnóstico (evidências, só-leitura)

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| ES-1 | Expiração só é descoberta na próxima requisição: `onSessionExpired` dispara apenas dentro do cliente HTTP quando chega `401`. Aba parada = nenhum aviso. | `ui/lib/pwa-manager.js:35-46`; nenhum timer de sessão em `ui/`. |
| ES-2 | Dois relógios independentes: JWT expira 15 min fixos desde o login; a chave AES expira `session_ttl_seconds` desde o *unlock*. | `adapter/routes/auth.py:17-18` (constantes) × `adapter/dependencies.py:17` + `adapter/session_store.py:13-29`. |
| ES-3 | Quando a chave morre antes do JWT (ou o servidor reinicia e apaga a RAM), `get_aes_key` devolve **403** — o front só trata **401** como expiração, então não há aviso. | `adapter/dependencies.py:66-71`; `maybeSessionExpired` só olha `status === 401` (`ui/lib/pwa-manager.js:44-46`). |
| ES-4 | O Dashboard permanece montado atrás do modal; o backdrop é só um véu `rgba(0,0,0,0.6)`, sem esconder o conteúdo. | `ui/app.js:27-31`; `ui/index.html:104-106`. |
| ES-5 | `currentView` cai no `default` = Dashboard; um novo estado precisa ser tratado explicitamente para não remontar a tela protegida. | `ui/stores/auth.js:19-28`. |

---

## 2. Decisões (fechadas com o usuário)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| ES-D1 | Semântica do prazo | **Absoluto e duro**: `session_ttl_seconds` desde a emissão do JWT, sem renovação por atividade. Uso pontual não justifica sessão deslizante. |
| ES-D2 | Enforcement na UI | A expiração **desmonta o Dashboard** e **limpa os dados das stores**; o modal fica sobre uma tela vazia. Blur seria cosmético (dado continua no DOM) e foi descartado. |
| ES-D3 | Onde roda o "background process" | **Timer no browser**, não thread no servidor. O servidor já conhece o `exp`; o timer acerta o instante sem SSE/WebSocket/polling. |
| ES-D4 | Fonte única do prazo | `Settings.session_ttl_seconds` (default 900 s) alimenta **JWT e cookie e store**. Fim do hardcode 15 min em `auth.py`. |
| ES-D5 | Fuso de relógio | O endpoint devolve `expires_in` (relativo). O browser calcula o deadline local — imune a relógio dessincronizado. |
| ES-D6 | 403 de chave ausente | Tratado como expiração no cliente (fail-closed). É o único 403 de rota e significa "refaça o login"; cobre também restart do servidor com JWT ainda válido. |
| ES-D7 | Falha de rede na checagem | Expira mesmo assim (fail-closed): nunca manter dados na tela por incerteza. |
| ES-D8 | `locking` em andamento | Expiração é ignorada durante o secure lock — o fluxo já termina no login e interromper a UI perderia o progresso. |

---

## 3. Fases

### F1 — Backend: prazo único + endpoint de sessão

1. `adapter/dependencies.py`: extrair `get_session_payload()` com o decode/validação hoje embutido em `get_session_id`; `get_session_id` passa a consumi-lo (contrato inalterado; `unlock` continua usando o mesmo).
2. `adapter/routes/auth.py`:
   - remover `JWT_TTL_MINUTES`/`COOKIE_MAX_AGE_SECONDS` e derivar ambos de `get_settings().session_ttl_seconds`;
   - novo `GET /api/auth/session` → `{ "expires_in": <int segundos> }`, calculado do claim `exp` (mínimo 0), autenticado por `get_session_payload`.
3. Nenhuma rota existente muda de contrato.

**Aceite:** `max_age` do cookie continua `900` no default; `/auth/session` responde `expires_in` ≤ TTL; JWT vencido → `401 "Sessão expirada"`.

### F2 — Frontend: limpeza da aba

`ui/stores/dashboard.js`: novo `reset()` exportado que:

- chama `stopExternalPolling()` e zera `pollTimer`;
- zera `personas`, `sites`, `pending`, `resultante`, `log`, `toasts`, `scripts`, `addonsList`, `addonCapture`, `scriptStatus`, `scriptRun`;
- zera seleção/edição (`activePersonaId`, `editingPersonaId`, `selectedScriptId`, `selectedAddonId`), `currentMode`, `mainTab`, `personaPage`, `reconcilePending`, `firefoxpwaOk`, `error`, `loaded`;
- reseta `activity` para o estado vazio;
- **preserva** `installMode`, `lockOnLogout`, `addonInstallMode` e `silentConsent` (preferências persistidas, não dados da aba).

**Aceite:** após `reset()`, nenhum dado de persona/site/script/addon permanece em memória no cliente.

### F3 — Frontend: timer, estado `expired` e 403

`ui/stores/auth.js`:

- refs `expiresAt` e handle do timer;
- `scheduleExpiry(seconds)` → `expiresAt = Date.now() + seconds*1000` e `setTimeout(checkSession, restante)`;
- `checkSession()`: `GET /auth/session`; `200` reagenda (cobre nova sessão em outra aba); `401`/`403` ou erro de rede → `hardExpire()`;
- `hardExpire()`: `useDashboardStore().reset()`, `state = "expired"`, `sessionExpired = true`; idempotente; ignorado em `login`/`bootstrap`/`setup`/`expired`/`locking`;
- `handleSessionExpired()` (401/403 de qualquer chamada) → `hardExpire()`;
- `ackSessionExpired()` limpa o timer e leva a `login`;
- `finishUnlock()` agenda a expiração antes de entrar no Dashboard;
- listeners `visibilitychange`/`focus`/`pageshow` revalidam na volta para a aba (timer é estrangulado em segundo plano);
- `currentView`: `case "expired": return null`.

`ui/lib/pwa-manager.js`: `maybeSessionExpired` passa a tratar `403` como expiração (exceto `/auth/login`).

`ui/components/SessionExpiredModal.js` e `ui/index.html`: sem mudança funcional — o backdrop existente já é full-screen e não há dismiss fora do OK.

**Aceite:** parado no Dashboard, o modal aparece no instante da expiração sem nenhuma ação; o DOM não contém dados; o OK leva ao login; o lock em andamento não é interrompido.

### F4 — Testes

- `tests/test_auth_flow.py`: `/auth/session` com JWT válido devolve `expires_in` dentro do TTL; JWT vencido continua `401 "Sessão expirada"`.
- `tests/test_ui_static.py`: `auth.js` assina `visibilitychange`, chama `checkSession`/`reset`, trata `"expired"` no `currentView`; `dashboard.js` exporta `reset`; `pwa-manager.js` trata `403`.

**Aceite:** `pytest` verde (suíte completa).

### F5 — Documentação de referência

- `docs/reference/modules/ui-auth.md`: estado `expired`, timer, `checkSession`, `hardExpire`.
- `docs/reference/modules/adapter.md`: `get_session_payload` e `GET /auth/session`.
- `docs/reference/api.md`: linha do novo endpoint.
- `docs/reference/modules/config.md`: `session_ttl_seconds` como fonte única (JWT + store).
- Registrar o resultado em §6 deste plano.

---

## 4. Checklist de completude

- [ ] Prazo de JWT, cookie e chave AES vêm da mesma setting.
- [ ] `GET /api/auth/session` autenticado, retorna `expires_in` relativo.
- [ ] Modal aparece sem ação do usuário ao expirar.
- [ ] Dashboard desmontado e stores limpas na expiração.
- [ ] Nenhuma informação visível/inspecionável atrás do modal.
- [ ] `403` de chave ausente força re-login.
- [ ] Lock em andamento não é interrompido.
- [ ] Volta para a aba revalida imediatamente.
- [ ] Suíte de testes verde; docs de referência atualizados.

---

## 5. Fora do escopo

- Thread/task de background no servidor (`cleanup_expired` periódico): o store
  já expira on-access e uma thread não informa o browser.
- SSE/WebSocket de expiração.
- Cifrar profiles na expiração (só o lock explícito faz isso).
- Sessão deslizante por atividade (ES-D1).
- Tratamento de múltiplos usuários (o Manager é single-user).

Tradeoff conhecido: expirar no meio de um `apply` em andamento desmonta a UI de
progresso; o servidor conclui o trabalho.

---

## 6. Resultado da execução

**Status: implementado em 2026-10-28** (branch `feat/expire-session`), commits
por fase: plano · backend · limpeza da store · timer/estado `expired` ·
testes · docs.

### Entregue

| Fase | Arquivo | Entrega |
| :-- | :--- | :--- |
| F1 | `adapter/dependencies.py` | `get_session_payload()` extraído; `get_session_id` inalterado por fora. |
| F1 | `adapter/routes/auth.py` | `session_ttl_seconds` é a única fonte (JWT + `max_age` + store); `GET /auth/session` → `{expires_in}` com `ceil` (mínimo 1). |
| F2 | `ui/stores/dashboard.js` | `reset()` limpa dados/seleções/log/toasts/scripts/addons e para o polling; preferências persistidas permanecem. |
| F3 | `ui/stores/auth.js` | `scheduleExpiry`/`checkSession`/`hardExpire`, estado `expired`, `reset()` da store, revalidação em `visibilitychange`/`focus`/`pageshow`, guarda de `locking`. |
| F3 | `ui/lib/pwa-manager.js` | 401 **e** 403 (exceto `/auth/login` e `/auth/unlock`) disparam expiração. |
| F4 | `tests/test_auth_flow.py`, `tests/test_ui_static.py` | Endpoint novo, timer, `reset` e tratamento de 403 cobertos. |
| F5 | `docs/reference/*` | `ui-auth`, `adapter`, `api`, `config` e `state-machines` atualizados. |

Suíte completa: **verde** (`.venv/bin/python -m pytest -q`).

### Descobertas durante a execução (mudaram o plano)

1. **`POST /auth/unlock` também devolve 401 para senha mestre errada.** O
   cliente antigo já exibia o modal de expiração nesse caso (bug pré-existente:
   o guard só cobria `/auth/login`). Com `hardExpire` isso passaria a limpar a
   UI e matar o formulário de unlock. **Plano ajustado:** o filtro de "não é
   expiração" passou a cobrir `/auth/login` **e** `/auth/unlock`; um 401 de
   cookie morto nessa tela mostra a mensagem e o usuário volta pelo "Voltar".
2. **`expires_in` truncado podia ser 0 com o token ainda vivo**, causando loop
   de checagem imediata. **Plano ajustado:** `math.ceil` com piso 1 no servidor.
3. **O filtro `isLoginPath` era público no cliente** — mantido o nome para não
   quebrar o contrato; só a descrição passou a citar os dois endpoints.
4. **`reset()` não deve zerar `addonInstallMode`/`silentConsent`/`installMode`/
   `lockOnLogout`**: são preferências persistidas (`localStorage`/DB), não
   dados da aba. **Plano ajustado:** explicitado em §3-F2.

Nenhuma outra divergência: o restante foi executado como planejado.
