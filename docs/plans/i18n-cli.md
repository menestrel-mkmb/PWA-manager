# i18n do CLI — `pwm` (en-US + pt-BR)

> **Status: IMPLEMENTADO (2026-12-12)** — C0–C5 no branch `feat/i18n-cli`.
> Origem: continuação de `docs/plans/i18n-front.md` e
> `docs/plans/i18n-backend.md`; a UI e a API já estão traduzidas.
>
> **Escopo:** todo o CLI `pwm` (`pwm/cli.py`), incluindo help, opções,
> prompts, mensagens de execução, erros e textos de progresso. JSONs de
> máquina ficam intocados.

---

## 1 · Contexto e diagnóstico

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| CLI-I18N-1 | Não existe camada de i18n no CLI. | `pwm/cli.py` imprime textos literais em pt-BR. |
| CLI-I18N-2 | O CLI é grande e tem muitos comandos. | 2116 linhas, 44 comandos/subcomandos, ~194 `console.print`. |
| CLI-I18N-3 | Há muitos `help`/docstrings/opções. | 57 `help=`, 23 com texto acentuado; 44 comandos com docstring. |
| CLI-I18N-4 | Há muitos erros e prompts. | 34 blocos `except`, 61 prints vermelhos, 19 `typer.prompt`. |
| CLI-I18N-5 | O backend já tem tradução reutilizável. | `pwm/i18n.py`, `pwm/locales/*.json`, `PwmError.code/params`. |
| CLI-I18N-6 | Parte do domínio ainda não tem `code`. | crypto, sync, profiles, service, policy, desktop, userjs, config. |
| CLI-I18N-7 | Saídas JSON são contrato de automação. | 7 `print_json` + exports via `json.dumps`. |
| CLI-I18N-8 | Testes dependem de texto em pt-BR. | `tests/test_cli.py`, `test_cli_v4.py`, `test_phase5_cli.py`, `test_phase6_cli.py`. |
| CLI-I18N-9 | Typer/Click gera erros de uso em inglês antes do callback. | Argumento faltando, opção inválida e uso incorreto. |

### 1.1 · Comandos e grupos

- **Raiz:** `init`, `crypto-test`, `deps-check`, `recovery`, `merge`,
  `sync`, `lock`, `resolve`, `restore`, `pending`, `retry`, `kill`.
- **service:** `enable`.
- **db:** `verify-integrity`, `backup`, `rebuild-from-snapshot`.
- **catalog:** `status`, `restore`.
- **profile:** `edit`.
- **script:** `list`, `show`, `create`, `delete`, `apply`, `remove`,
  `export`, `import`, `doctor`.
- **persona:** `export`, `import`.
- **addon:** `export`, `import`, `rollback`, `verify`, `status`.
- **desktop:** `toggle`, `doctor`, `fix-kde`.
- **vault:** `export`, `import`, `change-master-password`,
  `resume-pre-switch`, `restore-pre-switch`, `discard-pre-switch`.

### 1.2 · Saídas de máquina (não traduzir)

- `recovery --full-scan`
- `db verify-integrity`
- `catalog status` / `catalog restore`
- `script show`
- `script export` / `script import`
- `persona export` / `persona import`
- `addon export` / `addon import`
- `desktop doctor --json`
- `vault resume-pre-switch` / `vault restore-pre-switch`

Chaves, status, `reason`, `stage`, `id`, `error` e `details` dentro desses
payloads são contrato de máquina e permanecem exatamente como estão.

---

## 2 · Decisões fechadas

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| D1 | Escopo | Todo o CLI: help, opções, prompts, execução, erros e progresso. |
| D2 | Resolução de idioma | `--lang` > `PWM_LANG` > `LANGUAGE` > `LC_ALL` > `LC_MESSAGES` > `LANG` > `en-US`. |
| D3 | `--lang` | Opção global `pwm --lang <tag> ...`, antes do subcomando. |
| D4 | Help | `--lang` é pré-lido de `sys.argv` antes do Typer montar o help; help, docstrings e opções respeitam `--lang` e as variáveis de ambiente. |
| D5 | JSON | Intocado. Nenhuma chave/status/valor de máquina é traduzido. |
| D6 | Exceções sem `code` | Mensagem genérica localizada (`cli.error.unexpected`) + `str(e)` no log. |
| D7 | Testes | Fixture autouse `PWM_LANG=pt-BR` com `LANG` controlado; testes novos para `en-US`/default/help/invalid tag. |
| D8 | Rich markup | Markup (`[red]`, `[green]`, ✅, emojis) fica no código; o catálogo contém só texto. |
| D9 | Help/docstrings/opções | Incluídos na tradução. |
| D10 | Nomes de comandos/opções | Permanecem em inglês e estáveis. |
| D11 | Logs | Permanecem em inglês; não entram no catálogo. |
| D12 | Reuso | Mesmos catálogos `pwm/locales/*.json`, com namespace `cli.*`. |
| D13 | Tag inválida | Ignorada silenciosamente; a resolução continua para o próximo fallback (sistema → `en-US`). |
| D14 | Erros do Click/Typer | Permanecem em inglês, mas com prefixo `[DEPS] CLICK ERROR:` no stderr, deixando claro que vêm do framework. |
| D15 | JSON providers | `--lang`/env não alteram o payload; testes comparam estrutura e valores nos dois idiomas. |
| D16 | Diagnósticos humanos dinâmicos | Enums/status conhecidos são localizados; detalhes técnicos crus ficam como diagnóstico. |

---

## 3 · Resolução de idioma

### 3.1 · Ordem

1. `--lang <tag>` (global, antes do subcomando).
2. `PWM_LANG`.
3. `LANGUAGE`.
4. `LC_ALL`.
5. `LC_MESSAGES`.
6. `LANG`.
7. `en-US`.

`pt`, `pt-BR`, `pt_BR.UTF-8` → `pt-BR`; `en*` → `en-US`; `C`/`POSIX` e
desconhecidos são ignorados. Se uma fonte tem tag inválida, a resolução
continua para a próxima; `en-US` só entra no fim.

### 3.2 · Help versus execução

O Typer monta o help no import. Para alinhar help e execução, `pwm/cli.py`
pré-lê `--lang` de `sys.argv` antes de construir o app:

```bash
pwm --lang pt-BR sync              # execução em pt-BR
pwm --lang pt-BR --help            # help em pt-BR
PWM_LANG=pt-BR pwm --help          # help em pt-BR
LANG=pt_BR.UTF-8 pwm --help        # help em pt-BR
```

`--lang` só é aceito **antes** do subcomando (`pwm --lang pt-BR sync`), não
depois (`pwm sync --lang pt-BR` não é suportado).

---

## 4 · Arquitetura

### 4.1 · `pwm/cli_i18n.py` (novo)

```python
def cli_lang() -> str
def set_cli_lang(tag: str | None) -> None
def cli_tr(key: str, **params) -> str
def cli_tr_map(key: str, params: dict) -> str
```

- Estado de processo (`_current_lang`) inicializado no import com a cadeia
  `PWM_LANG` > `LANGUAGE` > `LC_ALL` > `LC_MESSAGES` > `LANG` > `en-US`.
- `bootstrap_argv_lang(argv)` lê `--lang`/`--lang=` antes do Typer montar o
  help e chama `set_cli_lang()`.
- `set_cli_lang()` também é chamado pelo callback global em runtime.
- Help/opções usam `cli_tr()` no import (com o idioma já pré-lido).
- Comandos usam `cli_tr()` em tempo de execução.

### 4.2 · Helpers no `pwm/cli.py`

```python
def _cli_command(app, key, **kwargs)
def _print_error(exc, *, prefix_key=None)
def _prompt(key, **params)
```

- `_cli_command` injeta `help=cli_tr(key)` no `app.command(...)`, mantendo os
  nomes e parâmetros atuais.
- `_print_error`:
  - `PwmError` → `cli_tr_map(exc.code, exc.params)`;
  - `maintenance.MaintenanceBlocked/Locked` → código específico;
  - exceção comum → `cli.error.unexpected` + `log.exception`.
- `_prompt` envolve `typer.prompt(cli_tr(key, **params), ...)`.
- Tokens de confirmação (`RESTAURAR`, `DESCARTAR`) permanecem tokens de
  máquina; só o texto ao redor é traduzido.
- Diagnósticos dinâmicos (`sync` details, `pending.reason`, `failed[].error`)
  usam enums/status conhecidos quando houver; detalhes crus ficam como estão.

### 4.3 · Catálogo

Adicionar ao `pwm/locales/en-us.json` e `pt-br.json`:

```json
"cli.app.help": "PWA Manager v2 CLI",
"cli.group.db.help": "Database operations",
"cli.command.sync.help": "Run the read-only tripartite reconciliation.",
"cli.option.full_scan.help": "Run a full scan",
"cli.prompt.master_password": "Master password (encrypted database)",
"cli.error.unexpected": "Unexpected error.",
"cli.status.synced": "System consistent."
```

- Flat keys, namespace `cli.`.
- Markup nunca entra no valor.
- Códigos de erro reutilizam os catálogos existentes (`auth.*`,
  `vault.*`, etc.); `cli.*` cobre textos próprios do CLI.

### 4.4 · Erros do Click/Typer

- `pyproject.toml` passa de `pwm = "pwm.cli:app"` para
  `pwm = "pwm.cli:main"`.
- `main()` chama o app Typer em `standalone_mode=False` e captura
  `click.exceptions.ClickException`/`UsageError`.
- A mensagem do framework vai para stderr como:

```text
[DEPS] CLICK ERROR: Missing argument 'TARGET'.
```

- `--help` e `typer.Exit` normais continuam sem prefixo.
- Os testes de CLI que usam `CliRunner.invoke(app)` continuam válidos para
  comandos; o prefixo é coberto por um teste de integração que chama
  `main()`/entrypoint.

---

## 5 · Fases de execução

### C0 — Fundação e shell

- Criar `pwm/cli_i18n.py` e a pré-leitura de `--lang`.
- Adicionar `--lang` ao `@app.callback`.
- Traduzir help do app raiz e dos sub-apps.
- Criar `_cli_command`, `_print_error`, `_prompt`.
- Criar `main()` e trocar o entrypoint para `pwm.cli:main`.
- Testes básicos de resolução de idioma, help por `--lang` e prefixo do Click.

### C1 — Comandos raiz

- `init`, `crypto-test`, `deps-check`.
- `service enable`.
- `recovery` (sem tocar no JSON de `--full-scan`).
- `db verify-integrity`, `db backup`, `db rebuild-from-snapshot`.
- `catalog status`, `catalog restore`.
- `merge`, `sync`, `lock`.
- Help/opções de todos.

### C2 — Scripts, personas e add-ons

- `script` (list/show/create/delete/apply/remove/export/import/doctor).
- `persona export/import`.
- `addon export/import/rollback/verify/status`.
- Preservar os exports JSON e os nomes de arquivos.

### C3 — Profiles, desktop, vault e pendências

- `profile edit`.
- `desktop toggle/doctor/fix-kde`.
- `vault export/import/change-master-password/resume/restore/discard`.
- `resolve`, `restore`, `pending`, `retry`, `kill`.
- Prompts de senha/confirmação e erros específicos.

### C4 — Auditoria de erros e prompts

- Substituir os 61 prints vermelhos/34 `except` pelo helper onde fizer
  sentido.
- `PwmError` codificado → mensagem específica localizada.
- Exceção comum → genérica + log.
- Garantir que nenhum `str(e)` em pt-BR apareça no stdout humano.
- Revisar diagnósticos dinâmicos conforme D16.

### C5 — Testes, guards e docs

- Fixture autouse `PWM_LANG=pt-BR` nos testes de CLI, com `LANG` controlado.
- Testes novos:
  - `--lang en-US`;
  - `PWM_LANG=pt-BR`;
  - `LANGUAGE`/`LC_ALL`/`LANG=pt_BR.UTF-8`;
  - sem env → `en-US`;
  - `--lang pt-BR --help`;
  - tag inválida em `--lang`/`PWM_LANG` → próximo fallback;
  - JSON idêntico nos dois idiomas;
  - `PwmError` localizado;
  - exceção comum → genérica + log;
  - erro de uso do Click com `[DEPS] CLICK ERROR:` no stderr.
- Guard estático:
  - nenhum `console.print("...")` humano sem `cli_tr` nas mensagens migradas;
  - nenhum `typer.prompt("...")` literal;
  - JSON providers não contêm `cli_tr`.
- Atualizar `docs/reference/cli.md` e este plano.

---

## 6 · Testes

### 6.1 · Estratégia

- Fixture autouse em `tests/conftest.py`:
  ```python
  monkeypatch.setenv("PWM_LANG", "pt-BR")
  ```
  e `LANG` controlado (ex.: `C.UTF-8`) para determinismo.
- Testes novos usam `monkeypatch.setenv`/`CliRunner` com `--lang`/env para
  inglês.
- Testes de JSON comparam a estrutura antes/depois; não comparam
  mensagens humanas.

### 6.2 · Casos obrigatórios

- `pwm --help` em `pt-BR` e `en-US` via env e via `--lang`.
- `pwm --lang en-US sync` e `PWM_LANG=pt-BR pwm sync`.
- `LANGUAGE=pt_BR`, `LC_ALL=pt_BR.UTF-8`, `LANG=pt_BR.UTF-8`.
- `--lang` inválido → fallback para o sistema; sem sistema válido → `en-US`.
- `init` com help/prompt/erro em ambos.
- `script`/`persona`/`addon` com mensagens de sucesso/erro em ambos.
- `vault change-master-password` com prompts em ambos.
- JSON de `recovery --full-scan`, `script show/export`, `persona export`,
  `addon export` idêntico em `en-US` e `pt-BR`.
- `PwmError` com código (`vault.*`, `auth.*`) localizado.
- Exceção comum sem código → `cli.error.unexpected` + log.
- Erro de uso do Click (`pwm kill`) → `[DEPS] CLICK ERROR:` no stderr.

---

## 7 · Critérios de aceite

- [ ] `--lang` > `PWM_LANG` > `LANGUAGE` > `LC_ALL` > `LC_MESSAGES` >
      `LANG` > `en-US` funciona; tags inválidas são ignoradas.
- [ ] `pwm --lang pt-BR --help` sai em português.
- [ ] `pwm --help` respeita `PWM_LANG`/`LANGUAGE`/`LC_*`/`LANG`.
- [ ] Execução respeita `--lang`.
- [ ] `--lang` só é aceito antes do subcomando.
- [ ] Nenhum texto humano em pt-BR aparece no modo `en-US` (exceto
      detalhes técnicos de JSON/log).
- [ ] Nenhum texto humano em inglês aparece no modo `pt-BR` para mensagens
      já migradas.
- [ ] JSONs de máquina permanecem idênticos.
- [ ] Comandos/opções/aliases existentes não mudam; entrypoint `main()`
      mantém o comando `pwm`.
- [ ] Prompts e confirmações traduzidos; tokens `RESTAURAR`/`DESCARTAR`
      intactos.
- [ ] Erros de uso do Click saem em inglês com `[DEPS] CLICK ERROR:`.
- [ ] Testes de CLI completos, `ruff` e `node --check` verdes.
- [ ] `docs/reference/cli.md` atualizado.

---

## 8 · Riscos e mitigação

| Risco | Impacto | Mitigação |
| :--- | :--- | :--- |
| 194 prints/57 helps: diff grande | Revisão difícil | Fases por grupo de comando + commits semânticos |
| Pré-leitura de `--lang` no import | Pode conflitar com parsing do Click | Ler apenas `--lang`/`--lang=` antes do primeiro subcomando; testes |
| `--lang` depois do subcomando não funciona | Expectativa frustrada | Documentar; env como alternativa |
| Entrypoint `pwm.cli:main` | Pode quebrar scripts que importam `app` | Manter `app` exportado; testar wheel/console script |
| JSON com strings humanas | Automação quebra | Não traduzir JSON; testes de snapshot estrutural |
| Exceções sem `code` | Texto cru em pt-BR | `_print_error` genérico + log; migrar códigos depois |
| Markup no catálogo | Formatação quebrada | Markup no código, só texto no catálogo |
| Testes acoplados a pt-BR | Falhas em massa | Fixture autouse `PWM_LANG=pt-BR`; testes en-US novos |
| Prefixo do Click | Pode confundir scripts que parseiam stderr | Prefixo só em erro de uso; stderr; documentar |

---

## 9 · Fora de escopo

- Traduzir JSONs de máquina/status/reason.
- Traduzir logs internos.
- Mudar nomes/aliases de comandos e opções.
- Traduzir mensagens internas do Click/Typer; elas ficam em inglês com o
  prefixo `[DEPS] CLICK ERROR:`.
- Suportar `--lang` depois do subcomando.
- Traduzir mensagens de domínio que ainda não têm `code`; elas caem no
  fallback genérico até serem codificadas.
- Completions/shell scripts gerados.

---

## 10 · Deltas de implementação

- `pwm = "pwm.cli:main"`: o wrapper captura erros de uso do Click/Typer
  (inclusive `typer.Exit` em `standalone_mode=False`) e prefixa
  `[DEPS] CLICK ERROR:` no stderr; `pwm` sem argumentos continua mostrando o
  help e saindo com 0.
- A cadeia de idioma é reavaliada no callback de cada invocação
  (`refresh_lang`), então `CliRunner` e chamadas embutidas também respeitam o
  ambiente; o estado de import continua servindo ao help.
- `pwm/strength.py` passou a devolver códigos estáveis
  (`strength.too_short`, `strength.too_simple`, `strength.common`,
  `strength.invalid`) traduzidos como `cli.strength.*`.
- Erros de domínio já codificados (`ScriptError`, `PersonaError`,
  `AddonError`, `Bundle*`, `Maintenance*`) passam por `_print_error`; detalhes
  crus por item (ids, `reason`, `error`, anomalias) permanecem técnicos.
- Progresso do `lock` (`Criptografando ...`/`Deadline atingido ...`) é
  traduzido no callback do CLI via `progress.*`.
- O progresso durável do `apply_progress` também é localizado na leitura:
  `pwm/progress.py` centraliza o mapeamento e `/api/status` traduz
  `apply.message` pelo `Accept-Language` (`progress.starting` e
  `progress.replanning_plain` cobrem o marcador).
- Todos os templates de log de `pwm/` e `adapter/` (176 chamadas) foram
  padronizados em inglês, sem catálogo e sem alterar níveis/formato; a guarda
  AST em `tests/test_logs_en_us.py` impede o retorno de pt-BR. As mensagens de
  exceção também são em inglês (`PwmError` resolve `en-US`; `raise`s e
  `default_message` traduzidos), inclusive quando interpoladas em logs ou
  tracebacks.
- Testes de CLI usam fixture autouse `PWM_LANG=pt-BR` + `LANG=C.UTF-8`; os
  casos de `en-US`, cadeia de ambiente, JSON idêntico e guardas estáticos
  ficam em `tests/test_cli_i18n.py`.
- Resíduos pt-BR fora dos catálogos removidos: prints de serviço do
  `adapter/main.py`, campos técnicos `reason`/`details`/`hints`, README do
  bundle, override KDE, erros de console/transporte da UI e mensagens
  internas de progresso (agora canônicas em en-US). Seeds de scripts ganharam
  a migração v3 para inglês preservando edições do usuário. A guarda em
  `tests/test_logs_en_us.py` também cobre `print` e literais fora de
  catálogo.

## 11 · Próximo passo

1. Revisar os commits locais de `feat/i18n-cli`.
2. Rodar a suíte completa e o build do wheel antes de mergear.
3. CLI, API e UI compartilham `pwm/i18n.py` e os mesmos catálogos.
