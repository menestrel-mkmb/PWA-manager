# Demo isolado para screenshots do README

> **Status: PLANEJADO (atualizado 2026-12-15)** — alinhado ao i18n; nenhuma
> execução iniciada.
> **Origem:** pedido do usuário para capturar a UI do PWA Manager para o
> README sem expor dados reais.
> **Escopo:** somente `demo/`, `docs/screenshots/` e `.gitignore`. Nenhuma
> alteração em `pwm/`, `adapter/` ou `ui/`.

## 0 · Resultado esperado

- Um sandbox descartável em `.demo/`, criado e populado por `demo/run.sh`.
- UI disponível em `http://127.0.0.1:8766` com a senha `pwa-demo-2026`.
- 8 personas (7 reais + `All`), 29 sites fictícios, todas as personas ativas.
- 29 perfis fake em plaintext, 0 pendências de criptografia.
- 3 capturas em `docs/screenshots/`, todas em **pt-BR** (o seletor PT/EN
  visível na dashboard inicial já demonstra o locale; não há capturas em
  en-US nem da CLI):
  - `01-catalogo.png`
  - `02-persona-familiar.png`
  - `03-estado-atual.png`
- Nenhum dado real lido ou escrito.
- Nenhuma alteração de comportamento do app de produção.

## 1 · Contexto

O app já expõe o isolamento necessário para uma segunda instância
(`docs/plans/external-stores-isolation.md` e `docs/reference/runtime.md`):

| Variável | Efeito |
|---|---|
| `PWM_DATA_DIR` | move DB, cofre, sentinela, perfis gerenciados e backups |
| `PWM_EXTERNAL_HOME` | ancora os 4 stores do host: perfis reais do firefoxpwa, `config.json`, launchers e config vivo |
| `PWM_ENV_FILE` | move o `.env` lido pelo `Settings` (hash admin) |
| `PATH` | permite um stub de `firefoxpwa` só no processo do demo |

Com `PWM_EXTERNAL_HOME` declarado, `external.assert_writable()` libera escrita
apenas dentro da raiz declarada. Não é necessário `PWM_HOST_STORES=1`.

O demo é, portanto, uma segunda instância completa do manager — não um modo
especial do código.

## 2 · Decisões

| # | Decisão |
|---|---|
| D1 | Namespace único e descartável: `<repo>/.demo/`, sempre ignorado pelo git. |
| D2 | `demo/run.sh` recria `.demo/` do zero a cada execução (sem `--keep`). |
| D3 | Todas as 7 personas nascem **ativas**; o estado esperado é 29 ativos / 0 pendências. |
| D4 | O catálogo do firefoxpwa, os 29 perfis reais e os 29 launchers são **fakes**, gerados pelo seed. |
| D5 | A fixture usa o envelope `pwm-personas` v1; também serve para importar manualmente pela UI. |
| D6 | IDs legíveis e determinísticos (`demo-govbr`, `prof-govbr`) em vez de ULIDs. O app trata IDs como strings opacas. |
| D7 | O seed usa as funções reais do app (`import_personas`, `generate_config`, `converge_state`), sem reimplementar regras. |
| D8 | Vínculos redundantes do balde `all` são removidos depois do import para o config gerado ficar correto. |
| D9 | Porta fixa `8766` (produção/dev usam `8765`); o script aborta se ela estiver ocupada. |
| D10 | 3 capturas: catálogo, persona **Familiar** e **Estado atual**, em 1440×900 @2x. |
| D11 | Não criar `README.md`; entregar apenas os PNGs e o snippet Markdown. |
| D12 | Favicons/logos ficam fora de escopo: a UI atual não renderiza `icon_url`. |
| D13 | Capturas em **pt-BR**: contexto Playwright com `locale: "pt-BR"` (ou `localStorage["pwm.locale"] = "pt-BR"`) e checagem de `<html lang>`. Não há capturas en-US nem da CLI. |
| D14 | O i18n não traduz dados do usuário (nomes de personas/sites/URLs e o balde `All`); a fixture não muda. |

## 3 · Contrato de isolamento

### 3.1 · Variáveis do demo

```bash
PWM_DATA_DIR="$REPO/.demo/data"
PWM_EXTERNAL_HOME="$REPO/.demo/home"
PWM_ENV_FILE="$REPO/.demo/home/.config/pwa-manager/.env"
PATH="$REPO/.demo/bin:$PATH"
```

### 3.2 · Caminhos resolvidos

| Store | Caminho no demo |
|---|---|
| DB / cofre / perfis gerenciados | `.demo/data/` |
| Catálogo firefoxpwa | `.demo/home/.local/share/firefoxpwa/config.json` |
| Perfis reais fake | `.demo/home/.local/share/firefoxpwa/profiles/<pid>/` |
| Launchers `.desktop` | `.demo/home/.local/share/applications/` |
| Config vivo | `.demo/home/.config/pwa-manager/config.json` |
| `.env` do demo | `.demo/home/.config/pwa-manager/.env` |
| Stub do binário | `.demo/bin/firefoxpwa` |

### 3.3 · Limpeza de ambiente

Antes de qualquer import Python, `demo/run.sh` remove variáveis herdadas que
poderiam escapar do sandbox:

- todo `PWM_*`;
- `ADMIN_PASSWORD_HASH`;
- `PBKDF2_ITERATIONS`;
- `AES_KEY_SIZE`;
- `SESSION_TTL_SECONDS`.

`PWM_HOST_STORES` deve permanecer ausente.

A limpeza de `PWM_*` já cobre `PWM_LANG` (novo no CLI). As variáveis
`LANGUAGE`, `LC_ALL`, `LC_MESSAGES` e `LANG` só afetam o CLI — não a UI nem a
API. O idioma da UI é resolvido no navegador (`localStorage["pwm.locale"]` →
`navigator.languages` → `en-US`) e o da API vem do header `Accept-Language`
enviado pela UI. Não usar `PWM_LANG`/`LANG` para tentar controlar as
capturas.

### 3.4 · Guardas no seed

`demo/seed.py` aborta antes de escrever se:

- a raiz do demo não for exatamente `<repo>/.demo`;
- `external.external_home_declared()` for falso;
- `PWM_HOST_STORES=1` estiver presente;
- qualquer caminho abaixo sair de `.demo/`:
  - `config.DATA_DIR`, `PROFILES_DIR`, `BACKUP_DIR`, `DB_PATH`;
  - `ENV_FILE`, `VAULT_PATH`, `SENTINEL_PATH`, `REAL_ARCHIVE_DIR`;
  - `LIVE_CONFIG_PATH`;
  - `profiles_io.REAL_PROFILES_DIR`;
  - `desktop.APPS_DIR`;
  - todos os `external.store_paths()`.

O `run.sh` também valida que `DEMO_DIR` é exatamente `$REPO/.demo` antes de
remover a pasta.

## 4 · Estrutura de arquivos

```text
demo/
├── personas.json   # fixture versionada (pwm-personas v1)
├── seed.py         # cria o sandbox e popula o DB
└── run.sh          # reseta, exporta env, roda seed e sobe o uvicorn

.demo/              # runtime gerado (gitignored)
├── data/
│   ├── persona_manager.db
│   ├── vault.json
│   ├── key-sentinel.aes
│   ├── config.complete.json
│   ├── config.last_valid.json
│   ├── profiles/<persona-id>/
│   └── real-profiles/
├── home/
│   ├── .local/share/firefoxpwa/
│   │   ├── config.json
│   │   └── profiles/<profile-id>/
│   ├── .local/share/applications/
│   │   └── FFPWA-<app-id>.desktop
│   └── .config/pwa-manager/
│       ├── config.json
│       └── .env
└── bin/
    └── firefoxpwa
```

Adicionar ao `.gitignore`:

```gitignore
.demo/
```

## 5 · Fixture `demo/personas.json`

### 5.1 · Envelope

```json
{
  "format": "pwm-personas",
  "version": 1,
  "personas": [],
  "sites": [],
  "all_enabled": true
}
```

Cada persona terá `id`, `name`, `enabled: true`, `sort_order` e `site_ids`.
Cada site terá `app_id`, `name`, `url` e `icon_url` (vazio).

### 5.2 · Personas

| Persona | ID | Ordem | Sites |
|---|---|---|---|
| Familiar | `familiar` | 1 | gov.br, Gmail, Notion, IRPF, Banco do Brasil, WhatsApp |
| Empresa 1 | `empresa1` | 2 | Microsoft Teams, Slack, Jira, GitHub, WhatsApp 2 |
| Freelance | `freelance` | 3 | Linear, Doop, GitLab |
| Gamer | `gamer` | 4 | Steam, Humble Bundle, EA, Ubisoft |
| Compras | `compras` | 5 | Mercado Livre, AliExpress, Shopee, Shein, Magalu |
| Igreja | `igreja` | 6 | Bíblia Online, Canção Nova |
| Redes Sociais | `redes` | 7 | Instagram, Twitter, Facebook, TikTok, WhatsApp |

### 5.3 · Sites

| Nome | `app_id` | URL |
|---|---|---|
| gov.br | `demo-govbr` | `https://www.gov.br/` |
| Gmail | `demo-gmail` | `https://mail.google.com/` |
| Notion | `demo-notion` | `https://www.notion.so/` |
| IRPF | `demo-irpf` | `https://www.gov.br/receitafederal/pt-br/assuntos/meu-imposto-de-renda` |
| Banco do Brasil | `demo-bancodobrasil` | `https://www.bb.com.br/` |
| WhatsApp | `demo-whatsapp` | `https://web.whatsapp.com/` |
| WhatsApp 2 | `demo-whatsapp2` | `https://web.whatsapp.com/` |
| Microsoft Teams | `demo-teams` | `https://teams.microsoft.com/` |
| Slack | `demo-slack` | `https://app.slack.com/` |
| Jira | `demo-jira` | `https://www.atlassian.com/software/jira` |
| GitHub | `demo-github` | `https://github.com/` |
| Linear | `demo-linear` | `https://linear.app/` |
| Doop | `demo-doop` | `https://doop.design/` |
| GitLab | `demo-gitlab` | `https://gitlab.com/` |
| Steam | `demo-steam` | `https://store.steampowered.com/` |
| Humble Bundle | `demo-humblebundle` | `https://www.humblebundle.com/` |
| EA | `demo-ea` | `https://www.ea.com/` |
| Ubisoft | `demo-ubisoft` | `https://www.ubisoft.com/` |
| Mercado Livre | `demo-mercadolivre` | `https://www.mercadolivre.com.br/` |
| AliExpress | `demo-aliexpress` | `https://www.aliexpress.com/` |
| Shopee | `demo-shopee` | `https://shopee.com.br/` |
| Shein | `demo-shein` | `https://www.shein.com/` |
| Magalu | `demo-magalu` | `https://www.magazineluiza.com.br/` |
| Bíblia Online | `demo-bibliaonline` | `https://www.bibliaonline.com.br/` |
| Canção Nova | `demo-cancaonova` | `https://www.cancaonova.com/` |
| Instagram | `demo-instagram` | `https://www.instagram.com/` |
| Twitter | `demo-twitter` | `https://twitter.com/` |
| Facebook | `demo-facebook` | `https://www.facebook.com/` |
| TikTok | `demo-tiktok` | `https://www.tiktok.com/` |

### 5.4 · Totais

- 29 sites únicos.
- 30 vínculos site↔persona.
- WhatsApp compartilhado entre Familiar e Redes Sociais.
- 29 perfis reais fictícios (um por site).

## 6 · `demo/seed.py`

### 6.1 · Ordem de execução

1. Resolver a raiz do demo e aplicar as guardas do §3.4.
2. `config.ensure_directories()`.
3. Ler e validar `demo/personas.json`.
4. Gerar o catálogo fake, os 29 perfis, os 29 launchers e o stub `firefoxpwa`.
5. `vault.load_or_create_vault()`.
6. Derivar `key = vault.derive_vault_key(PASSWORD.encode())`.
7. `db.set_database_key(db.derive_db_key(key))`.
8. Se o DB já existir, confirmar que `db.key_opens_database(...)`; senão abortar.
9. `db.initialize_db()`.
10. Criar/verificar a sentinela (`vault.create_sentinel` / `verify_sentinel`).
11. `config.overwrite_admin_hash(PASSWORD)`.
12. Chamar `_import_sites_from_config()`.
13. Chamar `import_personas(payload, replace=True, key=key)`.
14. Remover vínculos redundantes do balde `all`.
15. Criar `data/profiles/<persona-id>/` para todas as personas.
16. `publish_config()`.
17. `converge_state(key)` uma vez.
18. Validar contagens e caminhos.
19. `db.clear_database_key()` no `finally`.
20. Imprimir o resumo e encerrar com exit 0.

### 6.2 · Catálogo fake do firefoxpwa

Gerar `.demo/home/.local/share/firefoxpwa/config.json` no formato lido por
`pwm.firefoxpwa.read_sites()`:

```json
{
  "sites": {
    "demo-govbr": {
      "ulid": "demo-govbr",
      "profile": "prof-govbr",
      "config": {
        "name": "gov.br",
        "document_url": "https://www.gov.br/",
        "icon_url": ""
      },
      "manifest": {
        "name": "gov.br",
        "start_url": "https://www.gov.br/",
        "icons": []
      }
    }
  },
  "profiles": {
    "prof-govbr": {
      "ulid": "prof-govbr",
      "name": "gov.br",
      "description": null,
      "sites": ["demo-govbr"]
    }
  }
}
```

O arquivo deve ser escrito com modo `0600`.

### 6.3 · Perfis reais e launchers

Para cada site:

- `.demo/home/.local/share/firefoxpwa/profiles/<profile_id>/`
  - `prefs.js` mínimo;
  - `times.json`;
  - `storage/default/`.
- `.demo/home/.local/share/applications/FFPWA-<app_id>.desktop`:

```ini
[Desktop Entry]
Name=gov.br
Exec=firefoxpwa site launch demo-govbr
Type=Application
StartupWMClass=FFPWA-demo-govbr
```

### 6.4 · Stub do `firefoxpwa`

`.demo/bin/firefoxpwa` (modo `0755`) responde:

- `profile list` → imprime os IDs dos 29 perfis;
- demais comandos → saída neutra e exit 0.

Objetivo: `GET /api/status` devolver `firefoxpwa_ok: true` e a UI não exibir o
banner vermelho de runtime ausente.

### 6.5 · Cofre, admin e banco

- Senha única do demo: `pwa-demo-2026`.
- `vault.json` e `key-sentinel.aes` criados dentro de `.demo/data/`.
- DB criado já como SQLCipher (chave na RAM no momento da criação).
- `.demo/home/.config/pwa-manager/.env` contém **somente**:

```dotenv
ADMIN_PASSWORD_HASH=<bcrypt>
```

Nenhuma variável `PWM_*` pode entrar nesse `.env` (`Settings` usa
`extra="forbid"`).

### 6.6 · Import de sites e personas

1. `_import_sites_from_config()` cria os 29 sites, a persona `all` e o
   diretório `data/profiles/all/`.
2. `import_personas(payload, replace=True, key=key)` cria as 7 personas e os
   vínculos.
3. Limpeza necessária:

```sql
DELETE FROM persona_sites
WHERE persona_id = 'all'
  AND app_id IN (
    SELECT app_id FROM persona_sites WHERE persona_id != 'all'
  );
```

Motivo: `pwm.merge.generate_config` deduplica por `sort_order`; `all` tem
`sort_order = 0`. Sem a limpeza, todos os sites iriam para `all` no config
gerado e as personas reais ficariam vazias.

4. Criar `data/profiles/<persona-id>/` para as 7 personas (o `all` já existe),
   para o `run_sync` não reportar `missing_profile`.

### 6.7 · Reconciliação inicial

`converge_state(key)` deve:

- não criptografar nenhum perfil;
- marcar os 29 sites ativos como visíveis;
- gravar `last_apply` com `ok: true`;
- deixar `reconcile_pending` falso e `apply_progress.running` falso.

Sem isso, a aba “Estado atual” não mostraria “Última reconciliação: concluída”.

### 6.8 · Autoverificação

Abortar se qualquer condição falhar:

- 8 personas no total (7 + `all`);
- 29 sites;
- 29 perfis distintos;
- todos os diretórios de perfil existem;
- todos os sites têm ao menos uma persona real;
- nenhum site está apenas em `all`;
- nenhum `.aes` em `data/real-profiles/`;
- nenhum caminho escrito fora de `.demo/`.

### 6.9 · Saída do seed

Imprimir:

- caminho de `.demo/`;
- URL `http://127.0.0.1:8766`;
- senha `pwa-demo-2026`;
- contagem de personas, sites e perfis;
- confirmação de que os dados são fictícios.

## 7 · `demo/run.sh`

### 7.1 · Fluxo

1. `set -euo pipefail`.
2. Calcular `REPO_DIR` e `DEMO_DIR`.
3. Garantir que `DEMO_DIR == "$REPO_DIR/.demo"`.
4. Verificar a porta `8766` com socket Python; se ocupada, abortar.
5. Limpar variáveis de ambiente herdadas.
6. Exportar as variáveis do §3.1.
7. Escolher `.venv/bin/python` ou `python3`.
8. Executar `demo/seed.py`.
9. `exec` no uvicorn:

```bash
"$PYTHON" -m uvicorn adapter.main:app \
  --host 127.0.0.1 --port 8766 --workers 1
```

### 7.2 · Reset

`rm -rf "$DEMO_DIR"` logo após as validações de caminho e porta. O script
nunca remove `data/`, `~/.local/share/firefoxpwa` ou `~/.config/pwa-manager`.

## 8 · Capturas

### 8.1 · Preparação

- Subir com `demo/run.sh`.
- Abrir `http://127.0.0.1:8766` em um contexto novo com `locale: "pt-BR"`
  (ou gravar `localStorage["pwm.locale"] = "pt-BR"` antes do carregamento — o
  valor salvo vence o locale do navegador).
- Aguardar `initI18n()` + mount do app (o `ui/app.js` só monta depois de
  carregar os dois catálogos) e confirmar `<html lang="pt-BR">`.
- Login com `pwa-demo-2026`.
- Aguardar o carregamento do Dashboard e o sumiço de toasts.

### 8.2 · Sequência

1. **Catálogo**: tela inicial com os cards All + 7 personas.
2. **Persona Familiar**: clicar no card “Familiar” e aguardar os 6 sites.
3. **Estado atual**: clicar em “Estado atual” na sidebar (escopar o seletor —
   o texto também existe na sub-aba da Resultante) e aguardar o resumo.

### 8.3 · Especificação

- Navegador: Playwright.
- Viewport: `1440x900`.
- `deviceScaleFactor: 2`.
- Locale do contexto: `pt-BR` (obrigatório — o Playwright tende a `en-US` e a
  UI sairia em inglês).
- Tema escuro nativo.
- PNG.
- Sem hover, modal, toast ou erro visível.
- Conferir `document.documentElement.lang === "pt-BR"`, seletor **PT** ativo e
  nenhuma chave crua (`nav.*`, `resultante.*`) ou warning
  `[i18n] missing key`.
- Destino: `docs/screenshots/`.

Arquivos:

- `docs/screenshots/01-catalogo.png`
- `docs/screenshots/02-persona-familiar.png`
- `docs/screenshots/03-estado-atual.png`

### 8.4 · Conferência visual

- Catálogo com 8 cards: All + 7 personas.
- Familiar com 6 sites.
- WhatsApp com badge “2 personas”.
- Estado atual com 29 ativos, 0 inativos, 0 pendências.
- Seletor de idioma PT/EN visível no header do Dashboard, com **PT** ativo
  (basta a dashboard inicial em pt-BR para demonstrar o locale).
- Nenhuma chave crua de i18n (`nav.*`, `resultante.*`) nem texto em inglês.
- Nenhum banner vermelho ou de reconciliação.
- Nenhum dado real visível.

### 8.5 · Snippet para o README

```markdown
## Screenshots

| Catálogo de personas | Persona Familiar | Estado atual |
|---|---|---|
| ![Catálogo de personas](docs/screenshots/01-catalogo.png) | ![Persona Familiar](docs/screenshots/02-persona-familiar.png) | ![Estado atual](docs/screenshots/03-estado-atual.png) |
```

## 9 · Validação

### 9.1 · Estática

- `python -m json.tool demo/personas.json`
- `bash -n demo/run.sh`
- `ruff check demo/seed.py`
- `git check-ignore .demo`
- `git status` contendo apenas os arquivos previstos.

### 9.2 · Runtime

- `demo/run.sh` termina o seed com exit 0.
- `GET http://127.0.0.1:8766/` responde 200.
- Login e unlock automático funcionam.
- `GET /api/personas` → 8 personas.
- `GET /api/sites` → 29 sites.
- `GET /api/effective/state`:
  - 29 ativos;
  - 0 inativos;
  - 29 descriptografados;
  - 0 cifrados;
  - 0 faltantes.
- `GET /api/status`:
  - `firefoxpwa_ok: true`;
  - `reconcile_pending: false`.
- `GET /api/sync` sem anomalias.
- `/locales/pt-br.json` e `/locales/en-us.json` carregam (200); UI em pt-BR
  com `<html lang="pt-BR">` e sem chaves cruas.
- Nota i18n para chamadas diretas à API: sem `Accept-Language` a resposta é
  `en-US`; enviar `Accept-Language: pt-BR` se a validação conferir texto. O
  envelope de erro pós-i18n é `{detail: {code, message, params, ...}}` (não
  string) — validar por `detail.code`.

## 10 · Riscos e observações

| Risco | Mitigação |
|---|---|
| Escrever no `data/` real | env explícito + guardas de caminho no seed e no `run.sh` |
| Ler o `.env` real | `PWM_ENV_FILE` dentro de `.demo` |
| Sobrescrever perfis reais do firefoxpwa | `PWM_EXTERNAL_HOME` em `.demo`; nunca `PWM_HOST_STORES` |
| Porta 8765 ocupada pelo serviço real | demo usa 8766 e aborta se estiver ocupada |
| UI sem favicons | capturas serão baseadas em nome + domínio; ícones ficam para outro plano |
| Shutdown criptografar perfis | próximo `demo/run.sh` recria o sandbox; ou login/unlock reconcilia |
| Balde `all` roubar os sites do config | limpeza SQL documentada no §6.6 |
| Contexto do navegador em en-US deixar a UI em inglês | fixar `locale: "pt-BR"` em contexto novo (ou `localStorage["pwm.locale"]`) e conferir `<html lang>` |
| Envelope de erro i18n (`detail` objeto) e API default en-US | validar `detail.code`; enviar `Accept-Language: pt-BR` em chamadas diretas |

## 11 · Fora de escopo

- Alterar a UI para renderizar favicons/logos.
- Criar `README.md`.
- Adicionar automação de screenshots ao repositório.
- Simular execução real dos PWAs no Firefox.
- Popular Add-ons/Scripts além dos seeds padrão.
- Testar o fluxo contra o serviço real.
- Capturas em en-US (a dashboard inicial em pt-BR já demonstra o locale).
- Capturas da CLI.
- Traduzir nomes fictícios de personas/sites (i18n não traduz dados do usuário).

## 12 · Checklist de execução

- [ ] Criar `demo/personas.json` com 7 personas e 29 sites.
- [ ] Criar `demo/seed.py` com guardas, catálogo fake, cofre, DB e import.
- [ ] Criar `demo/run.sh` com reset, env, porta e uvicorn.
- [ ] Adicionar `.demo/` ao `.gitignore`.
- [ ] Rodar `demo/run.sh` e validar os endpoints.
- [ ] Conferir a UI: 8 personas, 29 sites, 0 pendências.
- [ ] Fixar contexto em `pt-BR`, conferir `<html lang="pt-BR">`, seletor PT ativo e ausência de chaves cruas.
- [ ] Capturar os 3 PNGs em `docs/screenshots/`.
- [ ] Entregar o snippet Markdown e o resumo final.
