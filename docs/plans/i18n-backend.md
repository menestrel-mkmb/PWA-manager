# i18n do backend — API HTTP (en-US + pt-BR)

> **Status: IMPLEMENTADO (2026-12-12)** — B0–B6 aplicados no branch
> `feat/i18n-backend`; pendente revisão final de textos e smoke em navegador.
> Origem: continuação do plano `docs/plans/i18n-front.md`; o frontend já está
> traduzido e a API é a próxima superfície.
>
> **Escopo desta execução: apenas API/backend HTTP.** O CLI (`pwm/cli.py`) e
> seus comandos ficam fora deste plano e serão tratados separadamente.

---

## 1 · Contexto e diagnóstico

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| BE-I18N-1 | Não existe camada de i18n no backend. | `adapter/` e `pwm/` só têm strings literais em pt-BR. |
| BE-I18N-2 | O contrato de erro é misto. | `detail` pode ser string, `{message, replacable}`, `{reason, hint}` ou `{reason, hint, state}` (`adapter/routes/auth.py`, `adapter/routes/vault.py`, `adapter/main.py`). |
| BE-I18N-3 | O adapter concentra ~108 ocorrências de `HTTPException`: 33 com string literal, 10 com f-string, 19 com `str(e)` e o restante em constantes/objetos. | `adapter/routes/*.py`, `adapter/dependencies.py`, `adapter/main.py`. |
| BE-I18N-4 | O domínio tem ~123 `raise *Error("...")` em pt-BR. | `pwm/addons.py` (23), `pwm/vault.py` (19), `pwm/personas.py` (19), `pwm/scripts.py` (18), `pwm/crypto.py` (14), `pwm/sync.py` (10), entre outros. |
| BE-I18N-5 | O progresso SSE nasce em pt-BR no domínio. | 6 mensagens em `pwm/effective.py` e `pwm/session.py`. |
| BE-I18N-6 | O vault já tem `reason` estáveis, mas os `hint` são pt-BR. | 35 campos `"hint"` em `adapter/routes/vault.py`. |
| BE-I18N-7 | O frontend lê `detail.message` quando é objeto e `detail` quando é string. | `ui/lib/pwa-manager.js`; não envia `Accept-Language`. |
| BE-I18N-8 | A suíte depende de mensagens em pt-BR. | `tests/test_auth_flow.py`, `tests/test_vault_api.py`, `tests/test_addons_api.py`, `tests/test_personas_api.py`. |
| BE-I18N-9 | O CLI é outra superfície, com contrato próprio. | ~44 comandos/subcomandos, ~194 `console.print`, 7 `print_json`. Fora deste plano. |

### 1.1 · Onde as mensagens humanas vivem

- `adapter/routes/*.py`: erros de validação, conflito, autenticação e
  pré-condições.
- `adapter/dependencies.py`: 401/403 de sessão e chave.
- `adapter/main.py`: `DatabaseLockedError` e middleware de manutenção.
- `pwm/*.py`: exceções de domínio que o adapter devolve via `str(e)`.
- `pwm/effective.py` / `pwm/session.py`: progresso SSE exibido no Toaster/log.
- `adapter/routes/vault.py`: `reason` + `hint` do wizard de senha.

Logs internos e mensagens de diagnóstico não são interface humana e **não**
entram no catálogo; novos logs podem ser escritos em inglês.

---

## 2 · Decisões fechadas

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| D1 | Escopo | Somente API HTTP. CLI fora desta execução. |
| D2 | Onde traduzir | O backend localiza `message` e `hint`; `code`/`params` continuam estáveis em inglês. |
| D3 | Contrato de `detail` | Sempre objeto `{code, message, params, ...extras}`. |
| D4 | Idioma padrão | `en-US` sem header; fallback silencioso para `en-US`. |
| D5 | Cobertura | Todas as mensagens humanas do backend: rotas, dependências, domínio e SSE. |
| D6 | SSE | `message_key` + `params` no domínio; o adapter acrescenta `message` localizada. |
| D7 | Frontend | Envia `Accept-Language` em requests e SSE; exibe `detail.message`. |
| D8 | Códigos | Inglês, slug-safe, sem acento; namespace pontuado em lowercase. |
| D9 | Catálogos | JSON declarativos em `pwm/locales/`, carregados com `importlib.resources`. |
| D10 | Novos idiomas | Basta adicionar `pwm/locales/<lang>.json`; descoberta automática. |
| D11 | Erros de framework | 422/404/405/500 também usam o envelope localizado; `errors[]` técnico fica em inglês. |
| D12 | Fallback de chave | Se o idioma não tem a chave, troca silenciosamente para `en-US`; se também faltar, devolve `code`. |
| D13 | Logs | Não são traduzidos; logs de diagnóstico ficam em inglês. |
| D14 | Compatibilidade | `message` continua existindo; `reason`, `stage`, `state`, `replacable` e `errors` são preservados. |
| D15 | CLI | O `PwmError` mantém mensagem padrão em pt-BR para não alterar o CLI atual; a API ignora essa mensagem e usa o catálogo. |

---

## 3 · Contrato de erro

### 3.1 · Envelope

Toda resposta de erro humana passa a ser:

```json
{
  "detail": {
    "code": "auth.invalid_password",
    "message": "Incorrect password",
    "params": {}
  }
}
```

Com `Accept-Language: pt-BR`:

```json
{
  "detail": {
    "code": "auth.invalid_password",
    "message": "Senha incorreta",
    "params": {}
  }
}
```

### 3.2 · Regras

- `code`: identificador estável, inglês, slug-safe, lowercase e pontuado:
  `auth.invalid_password`, `vault.precondition_failed`, `personas.not_found`.
- `message`: texto localizado para o idioma da requisição.
- `params`: objeto flat com valores de interpolação (`{name}`, `{count}`,
  `{path}`, `{max_bytes}`).
- Extras existentes são preservados no mesmo objeto:
  `reason`, `hint`, `replacable`, `state`, `errors`.
- `hint` também é localizado. Quando depende de `reason`, usa a chave
  `vault.precondition.<reason>.hint`.
- `detail` deixa de ser string. Isso é uma quebra deliberada de contrato,
  coberta pela atualização de `docs/reference/api.md` e dos testes.
- Códigos e enums nunca são traduzidos. Apenas `message`, `hint` e labels
  humanos são.
- Erros de máquina (status HTTP, `reason`, `stage`, chaves de JSON) não mudam.

### 3.3 · Exemplos com extras

```json
{
  "detail": {
    "code": "vault.precondition_failed",
    "message": "The password switch is blocked.",
    "params": {},
    "reason": "encrypted_profiles",
    "hint": "Decrypt all profiles before changing the master password."
  }
}
```

```json
{
  "detail": {
    "code": "request.validation_error",
    "message": "Invalid request.",
    "params": {},
    "errors": [
      {"loc": ["body", "aes_key_b64"], "msg": "Invalid input", "type": "value_error"}
    ]
  }
}
```

---

## 4 · Arquitetura

### 4.1 · `pwm/i18n.py`

```python
DEFAULT_LANG = "en-US"
SUPPORTED = ("en-US", "pt-BR")

def resolve_lang(accept_language: str | None) -> str
def tr(code: str, lang: str, **params) -> str
def tr_for_request(request, code: str, **params) -> str
```

- Catálogos carregados com `importlib.resources` e cacheados por idioma.
- Descoberta de idiomas por `pwm/locales/*.json`.
- Interpolação `{param}` com substituição segura; sem dependência nova.
- `resolve_lang` entende `Accept-Language` com q-values, normaliza
  `pt`, `pt-BR`, `en`, `en-US` e cai em `en-US` para desconhecidos.
- Sem header: `en-US`.
- Se a chave não existe no idioma ativo: tenta `en-US` silenciosamente.
- Se também não existe: devolve o próprio `code` e registra warning de
  desenvolvimento.

### 4.2 · Catálogos

```
pwm/locales/en-us.json
pwm/locales/pt-br.json
```

- Flat keys, mesmo estilo do frontend.
- Chave = código da mensagem ou código + sufixo de contexto
  (`vault.precondition.encrypted_profiles.hint`).
- Sem HTML.
- Os arquivos são package data e entram no wheel; teste de empacotamento
  cobre `pwm/locales/*.json`.

### 4.3 · `adapter/errors.py`

```python
class ApiError(Exception):
    status_code: int
    code: str
    params: dict
    extra: dict
```

- Substitui `HTTPException` em rotas e dependências.
- O handler global resolve o idioma direto do header da `Request` e monta o
  envelope.
- `DatabaseLockedError`, manutenção e validação usam o mesmo envelope.

### 4.4 · `pwm/errors.py`

```python
class PwmError(Exception):
    code = "internal.unexpected"
    default_message = "..."
    def __init__(self, message=None, *, code=None, params=None, **extra)
```

- `PersonaError`, `ScriptError`, `AddonError`, `VaultKeyMismatch`,
  `MaintenanceBlocked` etc. herdam de `PwmError`.
- Cada `raise` recebe `code` + `params`; a mensagem padrão pode continuar em
  pt-BR para o CLI atual.
- O adapter mapeia tipo da exceção → status HTTP, como hoje, mas a mensagem
  final vem do catálogo pelo `code`.
- `str(e)` deixa de ser a mensagem final da API; fica como fallback
  interno/log.

### 4.5 · Handlers globais

| Situação | Código | Status |
| :--- | :--- | :--- |
| `ApiError` | code da rota | status da rota |
| `RequestValidationError` | `request.validation_error` | 422 |
| Rota inexistente | `request.not_found` | 404 |
| Método não permitido | `request.method_not_allowed` | 405 |
| `DatabaseLockedError` | `vault.db_locked` | 403 |
| Manutenção bloqueada | `maintenance.blocked` | 409 |
| Manutenção travada | `maintenance.locked` | 409 |
| Exceção não tratada | `internal.unexpected` | 500 + log cru |

### 4.6 · Strings humanas de sucesso

Não são só erros. `GET /vault/password-switch/status` devolve
`preconditions.hint` e o bloco `remediation`; esses textos também usam
`tr()` com o idioma da requisição. O mesmo vale para qualquer outro campo
humano que a API devolva em respostas 2xx.

---

## 5 · Taxonomia de códigos

Códigos são ingleses, slug-safe e estáveis. `reason`/`stage` existentes
continuam como estão (`encrypted_profiles`, `rekey`, `cancelled`) e não são
traduzidos.

| Prefixo | Exemplos |
| :--- | :--- |
| `auth.*` | `invalid_password`, `master_password_incorrect`, `invalid_token`, `session_expired`, `first_run_confirm`, `sentinel_mismatch`, `login_throttled`, `admin_hash_missing` |
| `setup.*` | `bundle_invalid`, `aes_key_invalid`, `restore_failed`, `already_initialized`, `admin_already_set` |
| `vault.*` | `precondition_failed`, `admin_hash_absent`, `admin_password_incorrect`, `master_password_incorrect`, `backup_required`, `backup_unknown`, `backup_corrupt`, `maintenance_blocked`, `maintenance_locked` |
| `personas.*` | `name_empty`, `all_protected`, `not_found` |
| `scripts.*` | `not_found`, `targets_required` |
| `addons.*` | `target_required`, `mode_unknown`, `xpi_unavailable` |
| `actions.*` | `target_required`, `not_found` |
| `recovery.*` | `target_required` |
| `request.*` | `validation_error`, `not_found`, `method_not_allowed` |
| `internal.*` | `unexpected` |

Códigos específicos de domínio serão adicionados por módulo durante as fases,
sempre com o mesmo formato.

---

## 6 · Progresso SSE

Hoje o domínio chama `progress_cb(current, total, msg)` com texto pt-BR.
O plano:

- Adicionar `message_key` + `params` ao callback de progresso, mantendo `msg`
  como fallback para o CLI atual.
- O adapter resolve o idioma da requisição e envia:

```json
{
  "current": 2,
  "total": 5,
  "message_key": "progress.encrypting_profile",
  "params": {"label": "Trabalho"},
  "message": "Encrypting Trabalho..."
}
```

- Eventos afetados: apply, lock e fases do password-switch.
- O frontend continua exibindo `message`; não precisa traduzir progresso.
- O CLI futuro pode usar `message_key`/`params` com o mesmo tradutor.

---

## 7 · Integração com o frontend

Mudança pequena e obrigatória:

- `ui/lib/api.js` envia `Accept-Language` com o locale ativo em `request` e
  `streamSSE`.
- A composição de headers deve preservar o caso multipart: quando o chamador
  passa `headers: {}`, o `Content-Type` continua omitido; o header de idioma é
  acrescentado.
- `ui/lib/pwa-manager.js` (núcleo transportável) recebe suporte a headers
  adicionais no `streamSSE`, sem importar Vue/`window`.
- O frontend continua lendo `detail.message`; não é necessário criar um
  catálogo de erros da API na UI.
- Nenhuma mudança de comportamento além do header.

---

## 8 · Fases de execução

| Fase | Escopo |
| :--- | :--- |
| **B0 — Fundação** | `pwm/i18n.py`, catálogos iniciais, `pwm/errors.py`, `adapter/errors.py`, handlers globais, testes de paridade/empacotamento. |
| **B1 — Auth/setup/deps** | `adapter/routes/auth.py`, `adapter/routes/setup.py`, `adapter/dependencies.py`; login, unlock, bootstrap, restore e reset de admin. |
| **B2 — Vault e segurança** | `adapter/routes/vault.py`, `pwm/vault.py`, `pwm/maintenance.py`; preconditions, hints, backup, password-switch, restore/discard/resume/cancel. |
| **B3 — Personas/Scripts/Add-ons** | Rotas e módulos de personas, scripts e add-ons; CRUD, export/import, policy, install, verify e rollback. |
| **B4 — Actions/Recovery/System** | `actions`, `recovery`, `system`, `sync`, `external`, `policy`, `desktop`, `service`, `db`, `session`; erros de domínio restantes. |
| **B5 — SSE** | `pwm/effective.py`, `pwm/session.py`, callbacks e payload do adapter. |
| **B6 — Frontend/Testes/Docs** | Header `Accept-Language`, testes en-US/pt-BR/fallback, guards, `docs/reference/api.md`, status deste plano. |
| **B7 — CLI** | Fora deste plano; mesma base de `pwm/i18n.py` pode ser reutilizada depois. |

A ordem é vertical: cada fase migra rota + exceções + catálogo juntos, para
evitar `str(e)` em pt-BR chegando à borda.

---

## 9 · Testes

### 9.1 · Estratégia

- O fixture `client` passa a enviar `Accept-Language: pt-BR` por padrão, para
  preservar os asserts históricos em português.
- `AsyncClient` criados diretamente nos testes recebem o mesmo header.
- Testes de domínio que chamam `pwm` diretamente continuam em pt-BR, porque a
  tradução acontece na borda.

### 9.2 · Novos casos

- Sem header → `en-US`.
- `Accept-Language: en-US` → inglês.
- `Accept-Language: pt-BR` → português.
- Idioma desconhecido → `en-US`.
- Código ausente no idioma pedido → fallback silencioso `en-US`.
- Envelope `detail.code/message/params`.
- Hints e preconditions localizados.
- Erros de domínio com `code`/`params`.
- 422/404/405/500.
- SSE com `message_key`/`params` e `message` localizada.
- Paridade de chaves entre `en-us.json` e `pt-br.json`.
- Wheel contém `pwm/locales/*.json`.

### 9.3 · Guards

- Nenhum `HTTPException` em rotas/dependências após a migração.
- Nenhum `raise *Error("...")` sem `code` nos módulos migrados.
- Nenhuma mensagem humana hardcoded em `/api` fora do catálogo.
- Nenhuma chave usada por `tr()` ausente nos dois catálogos.

---

## 10 · Critérios de aceite

- [ ] API sem header responde em `en-US`.
- [ ] `Accept-Language: pt-BR` responde em português.
- [ ] Idioma/código ausente cai silenciosamente para `en-US`.
- [ ] Todo erro humano tem `code`, `message` e `params` no envelope.
- [ ] Nenhum `detail` string sobra nas rotas.
- [ ] Hints e preconditions são localizados.
- [ ] SSE entrega `message_key`/`params` + `message` localizada.
- [ ] Frontend envia `Accept-Language` em requests e SSE.
- [ ] Catálogos têm as mesmas chaves e o wheel os inclui.
- [ ] `pytest`, `ruff` e `node --check` verdes.
- [ ] Nenhuma mudança de lógica de negócio, status HTTP ou contrato JSON de
      máquina.
- [ ] CLI não é alterado neste plano.

---

## 11 · Riscos e mitigação

| Risco | Impacto | Mitigação |
| :--- | :--- | :--- |
| 123 mensagens de domínio é o maior custo | Prazo e cobertura irregular | Fases por módulo + guards de `code` |
| Mudar `detail` de string para objeto quebra testes/clientes | Falhas em asserts e consumidores | Atualizar `api.md` e testes junto; UI já lê `message` |
| Default `en-US` altera clientes sem header | Comportamento novo | Fixture de teste com `pt-BR`; documentar o default |
| Mensagens dinâmicas perdem detalhe | Erros menos úteis | `params` explícitos; fallback `internal.unexpected` com log cru |
| SSE muda assinatura de callback | Quebra o CLI atual | Manter `msg` antigo e adicionar `message_key`/`params` |
| Catálogos fora do wheel | API sem tradução em produção | Teste de packaging com `importlib.resources` |
| Tradução técnica inconsistente | UI confusa | Catálogo separado da UI + revisão por código |
| Código novo sem tradução | Regressão silenciosa | Guards de chave e de `HTTPException` |

---

## 12 · Fora de escopo

- CLI (`pwm/cli.py`) e seus contratos de terminal/JSON.
- Tradução de logs internos; novos logs em inglês, sem catálogo.
- Tradução de mensagens de máquina/JSON (`reason`, `stage`, `status`, chaves
  de export).
- Novos idiomas além de `en-US`/`pt-BR` (a estrutura fica pronta para
  adicionar).
- Alterações de banco, migrations, regras de negócio ou status HTTP.

---

## 13 · Próximo passo

1. Revisar os textos `en-US`/`pt-BR` e validar o smoke em navegador.
2. Confirmar o aceite final da API.
3. CLI continua como plano separado.

---

## 14 · Deltas de execução (2026-12-12)

- `pwm/i18n.py` + `pwm/locales/*.json` implementam resolução de
  `Accept-Language`, fallback silencioso para `en-US` e interpolação
  `{param}`.
- `adapter/errors.py` padronizou `detail` como objeto e adicionou handlers
  globais para `ApiError`, `RequestValidationError`, 404/405 e 500.
- Rotas, dependências e erros de domínio de auth/setup/vault/personas/
  scripts/add-ons/actions/recovery/system usam `code`/`params`.
- O SSE entrega `message_key`/`params` + `message` localizada; a chave é
  derivada no adapter para preservar a assinatura de progresso do CLI atual.
- O frontend envia `Accept-Language` em requests e SSE (`ui/lib/api.js` e
  `ui/lib/pwa-manager.js`).
- Testes de API usam `Accept-Language: pt-BR` por padrão; há cobertura para
  `en-US` default, `pt-BR`, idioma desconhecido, 422, 404 e SSE.
- `docs/reference/api.md` documenta o novo envelope.
- Mensagens de diagnóstico/per-item (ex.: `failed[].error` de operações em
  lote) continuam detalhes técnicos; a mensagem principal do erro é
  localizada no envelope.
- Wheel inclui `pwm/locales/*.json` (verificado com `uv build --wheel`).
