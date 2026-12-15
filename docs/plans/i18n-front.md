# i18n da UI — pt-BR + en-US

> **Status: IMPLEMENTADO (2026-12-12)** — F0–F7 aplicados no branch
> `feat/i18n-front`; pendente apenas a revisão final do usuário nos dois
> idiomas.
> Origem: pedido do usuário — a UI mistura pt-BR e inglês de forma não
> intencional; o objetivo é desacoplar o texto das telas e disponibilizar
> `pt-BR` e `en-US` em arquivos JSON declarativos.
>
> **Escopo desta execução: somente a UI web.** Backend/API e CLI ficam
> mapeados como backlog neste documento, mas **não** entram na execução.

---

## 1 · Contexto e diagnóstico

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| I18N-1 | Não existe camada de i18n; todo texto é literal no código. | `ui/**/*.js`; `docs/reference/ui.md` declara “Todo texto é pt-BR.” |
| I18N-2 | Stack é Vue 3 + Pinia sem build step, com ESM vendorizado. | `ui/index.html` (importmap), `ui/vendor/`, `ui/app.js` |
| I18N-3 | Textos vivem em templates, em `setup()`/`computed` e em stores. | `ui/components/*.js`, `ui/stores/*.js`, `ui/lib/strength.js` |
| I18N-4 | Já existe mistura real de idiomas. | “Master password”, “Sync Sites”, “Add-ons” e “Backup” convivem com “Senha de administrador”, “Sincronizando…” e “Catálogo”. |
| I18N-5 | O `<html>` fixa o idioma em pt-BR. | `ui/index.html:2` — `<html lang="pt-BR">` |
| I18N-6 | O backend emite texto pt-BR exibido cru pela UI. | `HTTPException` no adapter, constantes de `pwm/vault.py`, progresso SSE de `pwm/effective.py` e `pwm/session.py`; UI usa `e.message` em `ui/lib/pwa-manager.js`. |
| I18N-7 | O CLI é outro contrato, também em pt-BR (com trechos em inglês). | `pwm/cli.py` (2116 linhas, 44 comandos/subcomandos, ~194 `console.print`). |
| I18N-8 | A suíte de UI é fortemente acoplada a texto em português. | `tests/test_ui_static.py` — 60 testes, ~122 asserts com literais pt-BR. |
| I18N-9 | As telas de autenticação/onboarding também precisam de troca de idioma. | `LoginView`, `SetupView`, `UnlockView`, `RecoveryView` são montadas antes do Dashboard. |

### 1.1 · Onde estão as strings

- **Templates Vue**: textos de botões, labels, títulos, placeholders,
  `aria-label`, mensagens vazias e confirmações.
- **`setup()`/`computed`**: fases (“Derivando chave…”), guias de bloqueio,
  listas de ações de recuperação, labels de status e mensagens montadas com
  variáveis.
- **Stores**: `ui/stores/dashboard.js` (logs, toasts, mensagens de apply,
  erros), `ui/stores/auth.js` (erros de login/unlock) e
  `ui/stores/dialog.js` (labels padrão de confirmar/cancelar).
- **Utilitário**: `ui/lib/strength.js` (labels de força, requisitos e
  motivos de rejeição de senha).

Comentários de código e documentação **não** entram na tradução; continuam
em pt-BR.

---

## 2 · Decisões fechadas

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| D1 | Escopo da execução | Somente UI web. Backend/API e CLI ficam mapeados como TODO (§7 e §8). |
| D2 | Idiomas | `pt-BR` e `en-US`, com o mesmo conjunto de chaves. |
| D3 | Idioma inicial | `localStorage["pwm.locale"]`; se ausente/inválido, detecta o navegador (`pt*` → `pt-BR`, resto → `en-US`); fallback final `en-US`. |
| D4 | Onde trocar | Seletor compacto com bandeiras SVG + código curto (`PT`/`EN`), visível desde login/setup e no header do Dashboard. |
| D5 | Engine | Camada própria em `ui/lib/i18n.js`, sem `vue-i18n`, sem build step e sem novo vendor. |
| D6 | Fonte/fallback | `pt-BR` é o catálogo-fonte dos textos atuais; `en-US` é o fallback de idioma e de chave. |
| D7 | Formato | Dois JSON declarativos, `ui/locales/pt-br.json` e `ui/locales/en-us.json`, com chaves flat e namespaced. |
| D8 | Conteúdo dinâmico | Nomes de personas/scripts/add-ons/sites, paths, códigos e dados do usuário **não** são traduzidos. |
| D9 | Markup | HTML/ícones continuam no template; a tradução cobre apenas o texto. Nunca `v-html` com valor de catálogo. |
| D10 | `<html lang>` | Acompanha o idioma ativo via `setLocale()`. |
| D11 | Backend/CLI | Fora desta execução; TODOs com inventário e abordagem futura em §7 e §8. |
| D12 | Carregamento | `initI18n()` assíncrono faz `fetch()` dos dois JSONs antes do mount; não há import de JSON no ESM. |
| D13 | Termos | Bloco `terms.*` para substantivos canônicos; labels de UI flexionados usam chaves próprias. |
| D14 | Revisão | Após a implementação inicial, o usuário revisa os dois JSONs e a UI alternando o idioma; ajustes finais antes do aceite. |

### 2.1 · Detecção e persistência

Ordem de resolução do idioma:

1. `localStorage["pwm.locale"]`, se existir e for um locale válido.
2. Sem escolha salva ou valor inválido: `navigator.languages` /
   `navigator.language`; qualquer variante que comece com `pt` → `pt-BR`;
   qualquer outro valor → `en-US`.
3. Fallback final: `en-US`.

Consequências:

- `pt-PT` cai em `pt-BR` até existir um catálogo `pt-PT`.
- Um navegador `es-*`, `fr-*`, etc. recebe `en-US`.
- A escolha manual sobrescreve a detecção e persiste entre recargas.
- Chave ausente no idioma ativo → tenta `en-US`; se também faltar → mostra a
  própria chave.
- Um dos JSONs falha ao carregar → usa o outro; se ambos falharem → monta com
  as chaves e registra o erro.
- `localStorage` deve ser acessado com `try/catch` (modo privado/restrições).

### 2.2 · Engine e contrato

`ui/lib/i18n.js`:

```js
export const locale = ref("en-US");           // fallback neutro até o fetch
export async function initI18n();             // fetch dos JSONs, detecção, <html lang>
export function installI18n(app);             // registra $t em globalProperties
export function t(key, params = {});          // interpolação {nome}
export function setLocale(next);              // valida, persiste, <html lang>
```

Regras:

- `initI18n()` busca `pt-br.json` e `en-us.json` em paralelo com `fetch()`;
  `ui/app.js` aguarda a resolução antes de montar o app.
- `t()` procura no catálogo ativo, depois em `en-US`, depois devolve a própria
  chave. Em desenvolvimento, loga chave ausente uma única vez.
- A interpolação suporta `{param}`; não há engine de plural. Onde plural for
  necessário, usar chaves explícitas (ex.: `_one` / `_other`).
- Templates usam `$t("...")`; stores e `strength.js` importam `t`
  diretamente. Como `t()` lê `locale.value`, o Vue acompanha a troca e
  re-renderiza sem reload.
- `dialog.js` traduz os labels padrão no momento de abrir o diálogo. Trocar
  o idioma com um diálogo já aberto não o retraduz (edge case aceito).
- Logs históricos não são retraduzidos; mensagens novas usam o idioma atual.

### 2.3 · Catálogos

```
ui/locales/pt-br.json
ui/locales/en-us.json
```

- São JSON declarativos, carregados via `fetch()`; não há geração de módulos
  JS nem import de JSON no ESM.
- Chaves flat, agrupadas por namespace no próprio nome:
  `"auth.login.title"`, `"nav.personas"`, `"terms.addon"`.
- O catálogo `pt-br` mantém os textos atuais; o `en-us` traduz todos.
- O bloco `terms` guarda os substantivos canônicos (§2.5); labels flexionados
  continuam com chave própria.
- Nenhum HTML dentro dos valores.
- Nomes de entidades e dados do servidor não entram nos catálogos.
- Os dois arquivos são os **únicos** artefatos de tradução; o usuário revisa
  ambos diretamente e pela interface.

### 2.4 · Seletor de idioma

Novo componente `ui/components/LocaleSwitch.js`:

- Dois botões compactos, cada um com **bandeira SVG inline** + código curto
  (`PT` / `EN`). A bandeira é o símbolo principal; o código evita ambiguidade.
- Bandeiras são SVGs inline (Brasil e EUA), sem novo vendor e sem depender de
  emoji do sistema.
- Bootstrap, sem dropdown (o JS do Bootstrap não está carregado).
- `aria-pressed` no botão ativo, `aria-label`/`title` com o nome completo do
  idioma ("Português (Brasil)", "English (US)").
- Montado em dois lugares:
  - **Telas de auth/onboarding**: no `ui/app.js` (raiz), visível quando
    `auth.currentView !== "Dashboard"`.
  - **Dashboard**: no header, ao lado das ações existentes.

### 2.5 · Glossário de termos

| pt-BR | en-US | Observação |
| :--- | :--- | :--- |
| Senha mestra | Master password | — |
| Senha de administrador | Administrator password | — |
| Cofre | Vault | — |
| Sentinela | Sentinel | — |
| Perfil | Profile | — |
| Persona | Persona | nome de entidade; valor igual nos dois |
| Script | Script | nome de entidade; valor igual nos dois |
| Add-on | Add-on | termo canônico; label da aba em pt-BR: “Extensões” |
| PWA Manager | PWA Manager | nome próprio; não traduzir |
| Estado atual | Current state | label de UI |
| Pendências | Pending | label de UI |
| Segurança | Security | label de UI |
| Desbloquear | Unlock | ação |
| Sincronizar | Sync | ação |
| Aplicar | Apply | ação |

O termo “Master password” hoje aparece no meio do pt-BR; a migração deve
unificar para “Senha mestra”.

### 2.5.1 · Bloco `terms` no JSON

O bloco `terms` existe para dar um nome estável a substantivos usados em
manuais, logs e referências, mesmo quando a tradução é idêntica. Em
`pt-br.json`:

```json
"terms.persona": "persona",
"terms.script": "script",
"terms.addon": "add-on",
"terms.pwaManager": "PWA Manager"
```

Em `en-us.json`:

```json
"terms.persona": "persona",
"terms.script": "script",
"terms.addon": "add-on",
"terms.pwaManager": "PWA Manager"
```

O valor é o termo canônico, não a chave completa: para termos sem tradução,
o valor repete o termo (`persona` → `persona`). O label visível da seção de
add-ons usa uma chave própria:

```json
"nav.addons": "Extensões"
```

em `pt-br.json`, e `"Add-ons"` em `en-us.json`. Frases como “Nova persona”,
“Adicionar script” e “Nenhuma extensão encontrada” usam chaves próprias, não
`terms.*`.

---

## 3 · Arquitetura de arquivos

| Arquivo | Ação |
| :--- | :--- |
| `ui/lib/i18n.js` | **Criar** — fetch dos JSONs, detecção, persistência, `t()`, `setLocale()`, plugin. |
| `ui/locales/pt-br.json` | **Criar** — catálogo-fonte. |
| `ui/locales/en-us.json` | **Criar** — tradução completa. |
| `ui/components/LocaleSwitch.js` | **Criar** — seletor com bandeiras SVG + código. |
| `ui/app.js` | `await initI18n()` antes do mount; `installI18n(app)`; seletor nas telas de auth. |
| `ui/index.html` | Manter `lang` como fallback inicial; CSS do seletor; sem novo vendor. |
| `ui/components/*.js` | Substituir literais visíveis por `$t("...")` ou `t("...")`. |
| `ui/stores/*.js` | Substituir mensagens locais por `t("...")`; manter mensagens do servidor cruas por enquanto. |
| `ui/lib/strength.js` | Passar a usar `t()` para labels/requisitos. |
| `GLOSSARY.md` | **Criar** — termos de domínio acordados (§2.5). |
| `tests/test_ui_static.py` | Atualizar asserts literais e adicionar guards de i18n. |
| `docs/reference/ui.md` | Atualizar o contrato “Todo texto é pt-BR” e documentar o i18n. |

Não há mudança em `ui/vendor/`, no importmap, em `pyproject.toml` ou em
`adapter/`, nem geração de módulos JS a partir dos JSONs.

---

## 4 · Fases de execução

### F0 — Fundação

1. Criar `ui/lib/i18n.js` com `initI18n()` assíncrono (`fetch` dos JSONs),
   detecção, persistência, `t()`, `setLocale()` e `installI18n()`.
2. Criar `pt-br.json`/`en-us.json` com `common` (OK, Cancelar, Voltar,
   Salvar, Confirmar, etc.) e o bloco `terms`.
3. Criar `LocaleSwitch` com bandeiras SVG + código e registrar no `app.js`.
4. `ui/app.js` aguarda `initI18n()` antes de montar.
5. Montar o seletor nas telas de auth e no header do Dashboard.
6. Sincronizar `<html lang>` e persistir `pwm.locale`.
7. Adicionar testes de parse dos JSONs, paridade e chaves usadas.

**Pronto quando:** os JSONs carregam, o seletor com bandeiras alterna os
idiomas, a escolha persiste, `<html lang>` acompanha e o fallback para
`en-US` funciona.

### F1 — Auth e onboarding

- `LoginView`, `UnlockView`, `RecoveryView`, `SetupView`,
  `SessionExpiredModal`.
- `PasswordPairFields`, `PasswordRequirements`, `strength.js`.
- Mensagens locais de `auth.js` (ex.: “Senha de administrador correta — a
  senha mestre é diferente”).
- Defaults de `dialog.js` e textos do `DialogModal`.

**Pronto quando:** todo o fluxo antes do Dashboard — incluindo primeira
execução, restore, bloqueios e recuperação — está traduzido e reage à troca
de idioma.

### F2 — Shell

- `Dashboard`: navbar, abas, banners, toolbar de edição, botões de sync.
- `ActionLog`, `Toaster`, `ActivityIndicator`.
- `CatalogView`, `EntitySidebar`, `PersonaSidebar`, `ScriptsSidebar`,
  `AddonsSidebar`.
- `SecureLockBtn`, `InstallModeToggle`, `LockOnLogoutToggle`,
  `PendingPanel`, `PendingActions`.

**Pronto quando:** a navegação inteira, os estados vazios, os toasts e o log
usam o catálogo — sem literais visíveis.

### F3 — Personas

- `PersonasView`, `AppChecklist`, `ResultanteView`.
- Bloco de personas em `ui/stores/dashboard.js` (CRUD, export/import,
  toasts e logs).

**Pronto quando:** catálogo, página interna, estado atual e ações de CRUD
estão traduzidos.

### F4 — Scripts

- `ScriptsView`, `ScriptsSidebar`.
- Bloco de scripts em `ui/stores/dashboard.js` (CRUD, lote, export/import,
  badges e status).

**Pronto quando:** catálogo/detalhe, wizard de import e mensagens de erro
locais estão traduzidos.

### F5 — Add-ons

- `AddonsView`, `AddonsSidebar`.
- Bloco de add-ons em `ui/stores/dashboard.js` (captura, apply, install,
  verify, rollback, policy e fila guiada).
- Modal de consentimento do modo silencioso e textos de “bloatware”.

**Pronto quando:** os dois grupos, o detalhe, as ações condicionais e o
consentimento estão traduzidos.

### F6 — Segurança

- `ChangePasswordWizard` (maior superfície: 1151 linhas).
- Bloco de vault/troca de senha em `ui/stores/dashboard.js`.
- Fases, avisos, confirmações, relatório de falha e retomada.

**Pronto quando:** o ciclo completo de troca de senha está traduzido nos dois
idiomas.

### F7 — Gate final

1. Atualizar `tests/test_ui_static.py`: trocar asserts de texto literal por
   asserts de chave e/ou valores nos catálogos.
2. Adicionar os guards de i18n (§5).
3. Atualizar `docs/reference/ui.md` e este plano com o status final.
4. Revisão do usuário: alternar os dois idiomas pela interface e revisar os
   dois JSONs; ajustar termos e textos.
5. Rodar smoke manual completo.

---

## 5 · Testes e gates

### 5.1 · Atualização da suíte existente

`tests/test_ui_static.py` tem ~60 testes e ~122 asserts com texto em
português. A migração deve preservar a intenção de cada teste:

- Estrutura de componente (`>Personas</button>`, modais, slots, CSS) passa a
  verificar a chave (`$t("nav.personas")`) e/ou a presença do componente.
- Mensagens específicas (“Sua sessão expirou”, “Nenhum add-on com storage”)
  passam a verificar a chave no componente e o valor nos dois catálogos.
- Testes de comportamento (ordem, reentrância, sem diálogo nativo, foco,
  `disabled`, etc.) continuam iguais.

Os ajustes devem acontecer **por fase**, junto com a tradução da superfície,
para a suíte não ficar vermelha por muito tempo.

### 5.2 · Novos testes

| Teste | O que verifica |
| :--- | :--- |
| `test_i18n_json_parse` | `pt-br.json` e `en-us.json` são JSON válidos e contêm o bloco `terms`. |
| `test_i18n_catalog_parity` | Os dois catálogos têm exatamente o mesmo conjunto de chaves. |
| `test_i18n_used_keys_exist` | Toda chave usada por `t("...")`/`$t("...")` em `ui/**/*.js` existe nos dois catálogos. |
| `test_i18n_fallback_en_us` | Código declara `en-US` como fallback de idioma e de chave. |
| `test_i18n_locale_persistence` | Código usa `pwm.locale`, valida o valor e atualiza `<html lang>`. |
| `test_locale_switch_mounted` | `LocaleSwitch` está no `app.js` (auth) e no header do `Dashboard`, com SVG e `aria-label`. |
| `test_i18n_no_html_values` | Nenhum valor de catálogo contém HTML/`v-html`. |
| `test_no_hardcoded_ui_text` | Guard focado: texto visível em templates/componentes fora dos catálogos, com allowlist explícita. |

### 5.3 · Gates existentes

- `pytest` completo.
- `ruff check`.
- `node --check` via `test_all_ui_js_parse_as_esm` (cobre os `.js`);
  `test_i18n_json_parse` cobre os dois `.json`.
- Smoke manual: setup → login → unlock → abas → wizard de segurança,
  alternando o idioma no meio do fluxo, recarregando a página e revisando
  os dois JSONs.

---

## 6 · Critérios de aceite

- [ ] Navegador novo com `pt*` abre em `pt-BR`; qualquer outro idioma abre em
      `en-US`.
- [ ] `localStorage["pwm.locale"]` inválido cai na detecção do navegador; se
      não houver catálogo, `en-US`.
- [ ] Seletor com bandeira SVG + código `PT`/`EN` visível no login, setup,
      unlock, recovery e Dashboard.
- [ ] Chave ausente no idioma ativo cai para `en-US`; se também faltar, mostra
      a chave.
- [ ] A troca de idioma atualiza a UI sem reload e persiste após refresh.
- [ ] `<html lang>` corresponde ao idioma ativo.
- [ ] Os únicos arquivos de tradução são `ui/locales/pt-br.json` e
      `ui/locales/en-us.json`.
- [ ] O bloco `terms` contém persona/script/add-on/PWA Manager; `nav.addons`
      em pt-BR é “Extensões”.
- [ ] Nenhum texto visível hardcoded nos componentes/stores fora dos
      catálogos. Exceções: “PWA Manager”, `PT`, `EN`, nomes de dados e a
      allowlist do guard.
- [ ] Os dois catálogos têm o mesmo conjunto de chaves.
- [ ] `pytest`, `ruff check` e `node --check` verdes; JSONs válidos.
- [ ] Revisão do usuário nos dois idiomas feita pela interface e nos JSONs.
- [ ] Mensagens de backend/CLI continuam mistas neste ciclo (aceito e
      documentado).
- [ ] Smoke manual completo aprovado.
- [ ] Nenhuma mudança em `adapter/`, `pwm/cli.py`, `pwm/*` ou
      `ui/vendor/`.

---

## 7 · Backlog mapeado — backend/API (não executar agora)

Levantamento por busca no código; números são ordens de grandeza, não um
inventário linha a linha.

| TODO | Superfície | Evidência | Abordagem futura |
| :--- | :--- | :--- | :--- |
| `I18N-API-AUTH` | `/auth/login`, `/auth/unlock`, `/setup/*` | 13 `HTTPException` em `adapter/routes/auth.py` + 16 em `setup.py`; constantes em `pwm/vault.py` (`ARCHIVE_KEY_MISMATCH`, `SENTINEL_MISMATCH`, `FIRST_RUN_CONFIRM_MESSAGE`); setup já mistura pt-BR/inglês | Adicionar `code` + `params` ao `detail`, mantendo `message`; o front traduz pelo código e usa `message` como fallback |
| `I18N-API-VAULT` | `/vault/password-switch`, senha admin, manutenção | 50 `HTTPException` em `vault.py`; 35 campos `"hint"` em pt-BR; já existem `reason` estáveis | Reutilizar `reason` como base; expor `hint_key` ou traduzir `hint` pelo `reason` no cliente |
| `I18N-API-DOMAIN` | personas, scripts, add-ons, actions, recovery, system | 33 `HTTPException` literais, 10 f-strings e 19 `str(e)` no adapter; 123 `raise *Error("...")` em `pwm/` (addons 23, vault 19, personas 19, scripts 18, crypto 14, sync 10…) | Taxonomia de códigos nas exceções de domínio; o adapter devolve `code` no `detail`; `str(e)` deixa de ser a mensagem final da UI |
| `I18N-API-SSE` | progresso de apply/lock e fases da troca | 6 mensagens em `pwm/effective.py` e `pwm/session.py`; a UI mostra `message` no Toaster/log | Enviar `message_key` + `params` no payload SSE, mantendo `message` para compatibilidade |
| `I18N-API-ANOMALY` | detalhes de `recovery/manifest` | `details` é exibido como JSON cru no `RecoveryView`; origem em `pwm/sync.py` | Tratar junto de `I18N-API-DOMAIN` |

### 7.1 · Contrato futuro (não implementar agora)

- `message` continua existindo para CLI, testes e compatibilidade.
- `code` e `params` são aditivos:
  `detail = { code: "auth.invalid_password", message: "Senha incorreta", params: {} }`.
- Onde já existe `{reason, hint}`, preservar as chaves e adicionar `code`/`hint_key`.
- A UI deve expor `err.code`/`err.params` no cliente HTTP e traduzir antes de
  exibir; sem código conhecido, mostra `err.message`.
- O backend pode continuar em pt-BR; a tradução é responsabilidade da camada
  de apresentação.

---

## 8 · Backlog mapeado — CLI (não executar agora)

| TODO | Superfície | Evidência | Abordagem futura |
| :--- | :--- | :--- | :--- |
| `I18N-CLI-ROOT` | `init`, `crypto-test`, `deps-check`, `recovery`, `service`, `merge`, `sync`, `lock`, `resolve`, `restore`, `pending`, `retry`, `kill` | ~194 `console.print`, 165 com markup Rich, 3 `typer.echo`; já há mistura pt-BR/inglês | Catálogo próprio de CLI; `--lang` ou `PWM_LANG`/`LANG`; manter saída legível no terminal |
| `I18N-CLI-SUB` | grupos `db`, `catalog`, `profile`, `script`, `persona`, `addon`, `desktop`, `vault` | 44 comandos/subcomandos; docstrings e `typer.Option(help=...)` majoritariamente em pt-BR | Namespaces por comando no catálogo; help e erros human-readable traduzidos |
| `I18N-CLI-JSON` | `print_json` e exports | 7 usos de `console.print_json` + `json.dumps` de export | **Nunca** traduzir chaves/status do JSON; se necessário, adicionar campos separados (`hint_localized`) para não quebrar scripts/automação |
| `I18N-CLI-DOCS` | mensagens de módulos compartilhados | textos de `pwm/vault.py`, `pwm/addons.py`, etc. usados pelo CLI | Traduzir na camada de apresentação, não nas exceções de domínio |

### 8.1 · Regra de ouro do CLI

Separar **canal humano** de **canal JSON**. Comandos como
`recovery --full-scan`, `db verify-integrity`, `script show`, exportações de
persona/add-on/script e `desktop doctor` são contrato de máquina; não podem
ter chaves ou status traduzidos.

---

## 9 · Fora de escopo

- Tradução de mensagens de erro/progresso do backend nesta execução.
- Tradução do CLI nesta execução.
- Tradução de conteúdo dinâmico (nomes de personas/scripts/add-ons/sites,
  paths, relatórios do servidor).
- Tradução de logs históricos já emitidos.
- Novos idiomas além de `pt-BR` e `en-US`.
- Persistência da escolha de idioma no servidor.
- Geração de módulos JS a partir dos JSONs.
- `vue-i18n` ou qualquer novo pacote/vendor.
- Alterações em `ui/vendor/`, no importmap ou no packaging do wheel.

---

## 10 · Riscos e mitigação

| Risco | Impacto | Mitigação |
| :--- | :--- | :--- |
| `test_ui_static.py` é fortemente acoplado a texto pt-BR | Alto custo de atualização; falsos negativos se for feito no final | Atualizar por fase; novo teste de paridade de chaves |
| UI `en-US` ainda exibe erro/progresso pt-BR do backend | Experiência mista no primeiro ciclo | Aceito e documentado; TODOs de API em §7 |
| Chave usada sem tradução em um dos catálogos | Texto ausente ou chave crua na tela | Teste `test_i18n_used_keys_exist` + fallback para `en-US` |
| JSON de idioma falha ao carregar | UI sem catálogo ou com chaves cruas | `fetch` dos dois; usa o que carregou; se ambos falharem, loga e monta com chaves |
| Tradução de termos técnicos inconsistente | UI confusa | `GLOSSARY.md` e bloco `terms`; revisão por superfície |
| Revisão do usuário vira gargalo | Atraso no aceite final | Revisão concentrada em F7, com os dois JSONs e a UI lado a lado |
| `localStorage` indisponível | Preferência não persiste | `try/catch`; detecção do navegador continua funcionando |
| Troca de idioma com diálogo aberto | Label antigo até fechar | Edge case aceito; diálogos são curtos |
| `strength.js` passar a depender de i18n | Perda de pureza do módulo | É um utilitário de UI; consumidores são computeds reativos |
| `pt-PT` receber bandeira brasileira | Pode parecer impreciso | Aceito neste ciclo; só existe catálogo `pt-BR`; futuro `pt-PT` separado |

---

## 11 · Sequência de execução

```
F0 (fundação)
  └─ F1 (auth/onboarding)
       └─ F2 (shell)
            ├─ F3 (personas)
            ├─ F4 (scripts)
            ├─ F5 (add-ons)
            └─ F6 (segurança)
                 └─ F7 (testes/docs/smoke)
```

F0 é pré-requisito de todas as fases. F2 deve vir antes de F3–F6 porque
introduz o seletor no Dashboard e os componentes compartilhados. F3–F6
podem ser feitas em sequência para evitar conflitos em
`ui/stores/dashboard.js`.

---

## 12 · Próximo passo

1. Revisar a UI nos dois idiomas e ajustar os textos dos dois JSONs.
2. Confirmar o aceite final deste corte (backend/API e CLI continuam em
   pt-BR e fora desta execução).

---

## 13 · Deltas de execução (2026-12-12)

- A camada `ui/lib/i18n.js` carrega os JSONs com `fetch()` antes do mount;
  o app usa top-level `await initI18n()` em `ui/app.js`.
- `ui/lib/strength.js` passou a importar `t()` para labels/requisitos; os
  consumidores são `computed` reativos.
- `LocaleSwitch` usa SVGs inline das bandeiras e código curto, como acordado.
- `GLOSSARY.md` foi criado na raiz com os termos de domínio.
- `tests/test_ui_static.py` ganhou os guards de paridade, chaves usadas,
  fallback `en-US`, persistência, seletor e texto hardcoded.
- A suíte completa, `ruff check` e o gate ESM (`node --check`) passaram.
- Textos do backend/CLI permanecem em pt-BR neste corte; a UI mistura apenas
  essas mensagens servidas pela API/SSE, como previsto em §7/§8.
