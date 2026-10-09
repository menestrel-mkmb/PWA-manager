# Add-ons UI v2 — dois grupos (instalado / não instalado), captura → injeção, seed install, rollback de stage 0

> Status: **PARCIALMENTE FUNCIONAL — a instalação de add-on pelo seed NÃO
> funciona de verdade (e2e reprovado pelo usuário em 2026-10-09).** O que
> funciona: chips instalados, grupos congelados, captura/injeção mecânica
> (sqlite), rollback de seed. O que NÃO funciona: abrir o PWA depois de um
> install/install+config não mostra o add-on — a Gecko nunca adota o que o
> seed planta. Detalhes, diagnóstico e correções acordadas na **§0 abaixo**.
> D14 (diálogo × silenciosa) foi implementado em 2026-10-09, mas o **launch
> do modo diálogo pelo serviço crasha** (`MemoryDenyWriteExecute` → SIGSEGV
> no Gecko, prova + probes na §0 "Incidente"). **Fase 2 IMPLEMENTADA**
> (2026-10-09 noite): launch via `systemd-run` fora da cgroup +
> `KillMode=process`, swap de `start_url` sempre, reason/toast honestos e
> acordeão em 2ª linha — pendente de **restart do serviço + aceite manual**.
> Bug do **ciclo de consentimento** relatado na sequência (limpeza de
> localStorage silencia o modal; re-validação no login) — **CORRIGIDO**
> (sync no disco + invariante no login; ver seção própria abaixo).
> Histórico do v2: Etapas 1–5 implementadas em 2026-10-08 (seed
> `seed_install`/`uninstall_seed`, rotas `/install` `/uninstall`,
> `apply.install`, validação D12, store D13, `AddonsView.js` v2), gates
> verdes (pytest 525) e bugs de sessão corrigidos (rows congeladas,
> chips, registro em `storage.sqlite`) — mas a hipótese central do seed
> (F4/D6: "a Gecko adota store+XPI plantados") **provou-se falsa**.

## 0 · Estado real: por que a instalação NÃO funciona (2026-10-09)

Teste e2e do usuário (instalar → **abrir o PWA** → conferir o add-on na
aplicação): falhou nos três add-ons testados, ambos os modos (install
simples e install+config; config-only em perfis já instalados também).

### Diagnóstico (evidências de logs/disco/pesquisa)

| # | Fato | Evidência |
|---|---|---|
| E1 | **Sideload foi descontinuado no Firefox 74** (2020): XPI jogado no `extensions/` do perfil não é mais "instalado" — e com `extensions.startupScanScopes` default **0**, o Firefox 157 **nem escaneia** o local do perfil: o XPI dropado é **ignorado totalmente**, sem sequer registrar desabilitado | Mozilla Add-ons Blog "Firefox to discontinue sideloaded extensions"; Bugzilla 1602839/1602840; `XPIProvider.sys.mjs` (`scanForChanges` pula scopes fora de `startupScanScopes`) |
| E2 | Perfil real de teste (`01KW4A08`) tinha `extensions/uBlock0@…xpi` (pelo seed) e **não tinha nenhuma entrada em `extensions.json`** (mtime intacto de antes do teste) — provando que a Gecko nunca registrou/adotou | inspeção do disco do perfil |
| E3 | O template do firefoxpwa só tem XPI de **uBlock + langpacks**. Os testes do usuário com `enhancerforyoutube`, `redgifs-downloader` e `{b9db16a4-…}` logaram `template sem XPI … a política instalará na abertura` — e essa "política" **só existe para uBlock** (AMO). Resultado: nada foi copiado/instalado | `journalctl -u pwa-manager` (19:24, 19:31, 10:28) + `runtime/distribution/policies.json` |
| E4 | A instalação **silenciosa via policy é global ao runtime**: `policies.json` só é lido em `distribution/` (não há policy por perfil). O uBlock presente em 67/68 sites vem **da policy pré-existente** (`normal_installed` + AMO), instalada na abertura de qualquer perfil | política oficial (`firefox-admin-docs.mozilla.org/guides/policies-configuration/`); config do runtime local |
| E5 | FF153+: `install_url` é **opcional** em `ExtensionSettings` para add-ons da AMO — `{id: {installation_mode: "normal_installed"}}` basta | `firefox-admin-docs.mozilla.org/reference/policies/extensionsettings/` |
| E6 | Config-only "falhou" sem nenhum log de import no serviço ⇒ provável `skipped` (perfil "em uso" — os PWAs estavam abertos no teste e2e) **silenciado na UI**: `absorbApply` ignora `r.skipped`; só o toast genérico informa "N pulado(s)", sem motivo na linha | journal + `AddonsView.js:162-187` |
| E7 | XPIs assinados dos add-ons do catálogo **existem em outros perfis** (enhancer ×3, redgifs ×2) — o seed podia resolvê-los e não resolve (só olha o template) | varredura `profiles/*/extensions/*.xpi` |

### Correções acordadas com o usuário (plano da próxima rodada)

Decisão central (**D14**): instalação passa a ter **dois modos**, com um
switch de configuração e prioridade de entrega em **fazer a instalação
funcionar primeiro**; config reentra numa fase depois (o botão "Injetar
add-on com config" fica escondido até lá, pois depende do seed).

1. **Modo padrão — instalação via diálogo (simula a loja, autorização 1 a 1)**:
   resolve o XPI (template → qualquer perfil conhecido → erro honesto
   "XPI indisponível", ver E3/E7), copia para cache
   (`PWM_DATA_DIR/addon-xpi/`) e lança o PWA na URL do XPI
   (`firefoxpwa site launch --url file:///…xpi <site_id>`; fallback sem
   display: `firefoxpwa site update --start-url` + restauração após
   detecção). A Gecko mostra **"Adicionar X?"** e, no clique do usuário, a
   instalação é real e completa (`extensions.json`+prefs+store criados pela
   própria Gecko). A linha só **migra para INSTALADO com prova em disco**
    (uuid no `prefs.js` após o perfil fechar) — **D1 revisada**: migração por
    evidência, nunca por mutação de memória.
    ⚠ **Mecânica de launch superada** pelo Incidente (§0 abaixo): o O1 direto
    crashava no serviço (MDWX) e o fallback O2 não era disparado junto — a
    **Fase 2 (implementada 2026-10-09)** substitui por `systemd-run …
    KillMode=process` + swap **sempre** (`via=launch+start-url`).
2. **Modo silencioso — policy (enterprise)**: novo `pwm/policy.py` faz
   merge idempotente + backup de `runtime/distribution/policies.json`
   (`ExtensionSettings[id] = {installation_mode: "normal_installed"}`, sem
   `install_url` para add-ons da AMO, E5). A instalação concreta acontece
   quando cada PWA abrir — igual ao comportamento do uBlock hoje (E4).
   Rollback silencioso = remover a entrada (fases de remoção via
   `Extensions.Uninstall` a testar).
3. **Switch de modo + modal de aviso** (texto do usuário, **verbatim**):
   > "A instalação silenciosa configura o policy AMO dos perfis para evitar
   > aparecer 1 diálogo com sua autorização explícita por perfil, entenda
   > que esse é o comportamento 'enterprise', que impede a remoção do add-on
   > por considerar como 'uma regra corporativa', esse também é o comportamento
   > 'bloatware' que softwares indesejados podem usar, ao ativar isso você
   > entende que a instalação silenciosa pode ocorrer, e é preferível que
   > você autorize 1 a 1 via diálogo."
   Botões: **"Eu entendo e quero continuar"** / **"Cancelar, voltar a
   autorização individual"**.
4. **Fonte de XPI honesta**: ordem template → perfis conhecidos → erro
   claro, sem a promessa falsa de "política instalará na abertura" (E3).
5. **Transparência de skipped/failed (E6)**: motivo na linha, antes da
   fase de config.
6. **Seed aposentado para novas instalações**; `uninstall_seed` permanece
   para desfazer os seeds já criados nos testes de 2026-10-08/09
   (Proton `01KZWHZN…`, `01KVNDG3…`, `01M1HM6…`, `01KW4A08…`).

### Validações empíricas (Fase 0) — status 2026-10-09 (tarde)

1. ~~`systemctl --user show-environment` — o serviço tem `DISPLAY`?~~
   **✔ Confirmado**: serviço tem `DISPLAY=:0` + `XAUTHORITY` + `DBUS` (iguais
   aos de um PWA que funciona — `systemctl --user show-environment` e
   `/proc/<uvicorn>/environ`). O problema do launch NÃO era ambiente X.
2. ~~`file:///…xpi` mostra o diálogo de instalação no FF157/LibreWolf?~~
   **✔ Confirmado**: `firefoxpwa site launch --url file://…xpi <site>` na
   sessão do usuário abriu o diálogo "Adicionar" — e a instalação foi real
   (7TV/`moz-addon-prod@7tv.app` instalado no perfil Kick `01KVB0KYVHXB9…`,
   uuid no `prefs.js`). O que impedia o launch em produção era o **sandbox
   da unit** (Incidente abaixo), não a URL.
3. **Pendente**: policy aceita `install_url` local
   (`http://127.0.0.1:…`)? Necessário para add-ons fora da AMO no modo
   silencioso (senão caem no diálogo).

### Perguntas abertas (de onde paramos, 2026-10-09)

| Q | Pergunta | Resposta do usuário (2026-10-09) |
|---|---|---|
| Q1 | **Escopo da policy**: entrada **permanente** (todo perfil que abrir ganha o add-on — igual uBlock hoje) ou **temporária** (removida quando os selecionados forem detectados instalados, com janela de corrida para não-selecionados)? | **Entrada temporária** (recomendada): removida quando TODOS os selecionados forem detectados instalados |
| Q2 | Add-ons **fora da AMO** no modo silencioso (ex.: `redgifs-downloader`): tentar `install_url` local ou cair no diálogo com aviso? | **Servir `install_url` local** (`http://127.0.0.1:<port>/api/addons/xpi/<id>`, rota pública sem auth — bind localhost; o Gecko não manda credenciais). Obs.: add-ons próprios também podem ser assinados via **AMO unlisted** (submissão manual na web) e aí a policy por ID dispensa o `install_url` |
| Q3 | Lote no modo diálogo: fila guiada 1-a-1 (um PWA por vez) ou abrir todas as janelas e confirmar uma a uma? | **Fila guiada 1-a-1** (recomendada) |
| Q4 | Persistência do switch/consentimento: `localStorage` (por navegador) ou config do serviço? | **localStorage** (`pwm.addons.installMode` / `pwm.addons.silentConsent`) — com **re-validação no login** e invariante regenerativo ("silenciosa exige consentimento em disco", senão rebaixa para diálogo), ver seção "Bug do ciclo de consentimento" abaixo |

### Status D14 (deliver 2026-10-09)

**IMPLEMENTADO** (pytest 539, gates verdes):

- `pwm/policy.py` (novo): merge/remoção idempotente de
  `ExtensionSettings` em `runtime/distribution/policies.json` com backup
  (`data/policy-backups/`), registro de entradas gerenciadas
  (`data/addon-policy.json`) — entradas de terceiro (uBlock) **nunca**
  tocadas/repassadas.
- `pwm/addons.py`: `resolve_xpi_source` (template → perfis → erro honesto),
  `ensure_xpi_cache` (`data/addon-xpi/`), `launch_dialog_install`
  (Fase 2: swap **sempre** + launch via `systemd-run` fora da cgroup —
  `_spawn_launch`/`_launch_site` retornam `launch+start-url`|`launch`|
  `start-url` com restauração registrada em `data/addon-install.json`),
  `install_silent` (`install_url` local), `install_status` (prova em disco +
  conclusão + auto-remoção da policy), `install_cancel`.
- Rotas: `POST /api/addons/install` (`mode: dialog|silent|seed` — default
  `seed` para compat CLI; **UI sempre passa o modo explícito**),
  `POST /install-status`, `POST /install-cancel`,
  `GET /xpi/{addon_id}` (pública, `application/x-xpinstall`).
- UI: switch **Diálogo × Silenciosa** no header do detalhe; modal de
  consentimento (texto verbatim + botões "Eu entendo e quero continuar" /
  "Cancelar, voltar a autorização individual"); grupo 2 com ações por
  modo, fila 1-a-1 no diálogo (polling de 2s no `/install-status`,
  timeout 5min com cancelamento automático), **Cancelar pendente** para
  awaiting; **"Injetar add-on com config" escondido** até a fase de config;
  badges `aguardando`/`cancelado`.
- Estados novos: `awaiting` (pendente, grupo 2), `cancelled`; migração
  para INSTALADO só com prova em disco (uuid no prefs do perfil fechado).

**Aceite manual até aqui:** (a) ~~diálogo do Gecko com `file://…xpi`~~
**✔ CONFIRMADO** (sessão do usuário; instalação real — 7TV no Kick);
(b) policy com `install_url http://127.0.0.1` aceita pelo Gecko —
**pendente**; (c) ~~serviço tem DISPLAY/WAYLAND~~ **✔ CONFIRMADO**.

### Incidente 2026-10-09 (tarde) — launch do modo diálogo crasha no serviço

**Sintoma relatado:** fila 1-a-1 entrou em "Instalação 1/1: aguardando
confirmação no PWA" e ficou em loop — **a janela nunca abriu**; o usuário
abriu o PWA à mão e **não havia diálogo**; ao fechar, a fila cancelou
(`Fila: '…' fechou o PWA sem confirmar` — o detector `seen_open` agiu
correto). Causa combinada de **dois** problemas:

**P1 — UI antiga em cache (resolvido com hard refresh).** O navegador
servia módulos ESM de uma resposta anterior ao `Cache-Control: no-cache`
(cache heurístico sem validador não revalida sozinha). O DOM do usuário
tinha o label `"Instalar add-on nos selecionados"`, que **não existe em
nenhum arquivo atual** (só no commit `44d4679`). Consequência: o primeiro
"teste de diálogo" do usuário na verdade disparou o **seed legado** (a UI
antiga posta `/install` **sem `mode`** → default `seed`) — por isso o
add-on "começou desabilitado" (proteção de sideload do Firefox, E1) e não
houve prompt. Com `Ctrl+Shift+R` o switch **Diálogo × Silenciosa**
apareceu e o teste real passou a rodar.

**P2 — o Gecko crasha ao ser spawnado pelo serviço.** Com a UI nova, a
fila registrou `via=launch` (`pwm.log` 15:55:22: `firefoxpwa site launch
--url file://…`), mas sem janela. Coredump **15:55:22**:

```
PID 159113 (firefox) SIGSEGV — runtime/librewolf
Command Line: …/runtime/firefox --class FFPWA-01KVB0KYWMXDBGGXG9QX4J5JH8
              --url file:///…/addon-xpi/moz-addon-prod%407tv.app.xpi
Control Group: …/app.slice/pwa-manager.service
Stack: raise → libxul.so + 0xadf9f5b
```

O ambiente X/D-Bus do serviço é idêntico ao de processos que funcionam
(`DISPLAY=:0`, `XAUTHORITY=/home/user/.Xauthority`, `DBUS_SESSION_BUS_ADDRESS`)
→ culpado é o **sandbox da unit**. Probes A/B (`systemd-run --user`,
2026-10-09 16:1x–16:2x):

| # | Probe (`-p KillMode=process`) | Janela/diálogo | Core (SIGSEGV) |
|---|---|---|---|
| 1 | base — sem restrição (controle) | **abriu, diálogo ok** | — |
| 2 | full — espelho da unit (MDWX+PrivateTmp+MemoryMax+…) | não abriu | **×4** (16:18) |
| 3 | **só `MemoryDenyWriteExecute`** | não abriu | **16:19:55 — stack idêntico ao do serviço** (`raise → libxul+0xadf9f5b`) |
| 4 | só `PrivateTmp` | **abriu, diálogo, instalou** | — |

**Descobertas secundárias dos probes:**

- **Rodada 1 (sem `KillMode=process`) deu falso-negativo em todos**, até o
  controle: `firefoxpwa site launch` **desacopla** (pai sai, Firefox fica —
  journal: `Unit process (firefox) remains running after unit stopped`) e a
  unit transitória, ao parar, derruba a cgroup inteira (SIGKILL, sem core).
  **Toda unidade transitória de launch precisa de `-p KillMode=process`.**
- `MemoryMax=512M` não causa o SEGV, mas derrubaria o Firefox depois
  (SIGKILL ao estourar) → o launch precisa sair da cgroup do serviço.

**Correções do incidente (Fase 2) — IMPLEMENTADAS 2026-10-09 (pytest 546,
gates verdes; deploy + restart pendentes):**

1. **(A) `systemd-run` no launch** — `pwm/addons.py:_spawn_launch`: a
   alternativa (B) "relaxar a unit" foi descartada (manteria
   `MemoryMax=512M` e enfraqueceria o hardening do serviço inteiro):
   `systemd-run --user --collect --unit=pwm-launch-<uniq8>
   -p KillMode=process firefoxpwa site launch --url …` — unidade transitória
   **sem** MDWX/MemoryMax/PrivateTmp (o user manager já tem
   `DISPLAY`/`XAUTHORITY`); fallback Popen direto (logado) se
   `systemd-run` falhar. A unit do serviço permanece dura.
2. **Swap de `start_url` sempre junto** com o launch
   (`via="launch+start-url"`): se a janela não abrir, **abrir o PWA à mão
   mostra o diálogo** (caminho manual garantido — era exatamente o buraco
   do incidente: `via=launch` puro não trocava a URL). Restauro estendido
   aos 3 destinos (`install_status` instalado/cancelado + `install_cancel`,
   condição `"start-url" in via`).
3. **Sem silêncio**: stderr do `systemd-run` logado; falha do spawn →
   reason honesto **"janela não abriu — abra o PWA manualmente"** (nunca
   "aguardando" cego); toast na fila (`runDialogInstall`): "abra o PWA
   pelo atalho — ele abre no instalador do add-on".
4. **Bug de layout relatado**: `.app-row` em `ui/index.html` ganhou
   `flex-wrap: wrap` + `.app-row > details { flex-basis: 100% }` → o
   `<details>detalhes</details>` do grupo 2 vira **2ª linha** sem espremer
   os botões; teste estático `test_app_row_wraps_details_to_second_line`.

Testes novos: `test_launch_site_combinations`,
`test_spawn_launch_uses_systemd_run_transit_unit`,
`test_spawn_launch_falls_back_to_popen`,
`test_dialog_install_restores_start_url_when_launch_and_swap` (restauro nos
3 destinos), `test_dialog_install_manual_fallback_toast` — e
`test_install_dialog_launch_fila` agora faz monkeypatch de `_spawn_launch`
(nunca spawnar unit/binário real num teste).

**Teste restante do usuário (não feito ainda):** **restart do serviço**
(deploy Fase 2 já no venv? — ressincronizar `pip install "$PWD"` antes);
fila 1-a-1 **pelo serviço** (janela + diálogo aparecem sem crash; se a
janela faltar, o toast leva ao fallback manual via `start_url`); acordeão
do grupo 2 em 2ª linha; modo **silencioso** e2e (policy → abrir PWA →
addon instala sem prompt → auto-remoção da entrada); policy com
`install_url http://127.0.0.1` (validação Fase 0 nº 3);
**consentimento pós-limpeza** (após a correção do ciclo: limpar
localStorage ⇒ clique em "Silenciosa" reabre o modal mesmo sem reload, e
o login rebaixa modo divergente para Diálogo);
**"Remover policy AMO"** (registrar policy → botão nos **4 pontos**:
cabeçalho e linha do grupo Instalado, cabeçalho e linha do grupo Não
instalado → remove a entrada global, add-on instalado permanece, rows
pendentes viram cancelado).

### Bug do ciclo de consentimento (2026-10-09 noite) — limpeza de localStorage silencia o modal

**Sintoma relatado:** usuário testou diálogo (ok) e silencioso (ok, modal
aceito); quis **rever o texto do aviso** e limpou o localStorage — o modal
**não reapareceu** ao voltar para o modo silencioso. Risco declarado:
após uma limpeza de cache/dados locais o usuário troca diálogo →
silencioso **sem o modal de aviso**, e o ciclo deixa de ser previsível.

**Diagnóstico (evidências):**

| # | Fato | Evidência |
|---|---|---|
| C1 | `addonInstallMode` e `silentConsent` são lidos do localStorage **uma única vez**, na criação da store — limpar com a SPA aberta não mexe nos refs em memória | `ui/stores/dashboard.js:732-737` |
| C2 | O guard do modal é o ref **em memória**: `if (store.silentConsent) return true` → ainda `true` ⇒ sem modal | `ui/components/AddonsView.js:232` |
| C3 | Caminho 2 do bug: com o modo `"silent"` **velho** em memória, o clique em "Silenciosa" é *early-return* (`mode === store.addonInstallMode`) — nem chega no consentimento | `ui/components/AddonsView.js:244` |
| C4 | `dialog.confirm` não tem persistência (o "não reapareceu" NÃO é o modal; é o guard) | `ui/stores/dialog.js:48` |
| C5 | Ninguém ressincroniza nem valida invariante no login/boot/session-expired; `load()` só busca dados do **servidor** | `ui/components/Dashboard.js:33` (`onMounted → load`) |
| C6 | Limpar **e recarregar** a página mostraria o modal no clique (refs relidos do disco) — o buraco real é confiar na memória + não regenerar no login | fluxo de C1 |

**Correção acordada com o usuário (2026-10-09 noite) — decisão de UX:
rebaixar para Diálogo (não interromper o login com modal):**

1. **`syncAddonInstallMode()` novo em `ui/stores/dashboard.js`** — fonte de
   verdade é o disco: lê `pwm.addons.installMode` +
   `pwm.addons.silentConsent` na hora; **invariante regenerativo**: modo
   `silent` sem consentimento `==="1"` ⇒ **rebaixa para `"dialog"`**
   (corrige o localStorage, idempotente); atualiza os refs; retorna
   `{ mode, consent, corrected }` (log via `addLog` quando corrigiu).
2. **Check no login**: chamada no **topo de `load()`** (síncrono, antes do
   `Promise.all`) — `load()` roda em todo `onMounted` do Dashboard, ou
   seja, em toda entrada pós-login/unlock/expiração de sessão (o
   `currentView` do auth troca o componente ⇒ remonta).
3. **Decisão sempre com dado fresco** em `ui/components/AddonsView.js`:
   `toggleMode()` sincroniza **antes** do early-return de igualdade ( mata
   C3 ) e `consentSilent()` sincroniza **antes** do guard ( mata C2;
   cobre também as instalações `:300`/`:319` ).
4. **Testes estáticos** (`tests/test_ui_static.py`): helper existe com a
   regressão do invariante; `load()`/`toggleMode`/`consentSilent`
   sincronizam antes de decidir; `setAddonInstallMode("silent")` só é
   chamado após consentimento.

**Efeito prático:** limpar dados locais a qualquer momento (com ou sem
reload) ⇒ a próxima decisão de modo revalida do disco ⇒ o modal verbatim
volta a aparecer; no login, estado divergente volta ao default seguro
(Diálogo). Para **rever o texto do aviso** sem esperar limpeza: basta
remover a chave `pwm.addons.silentConsent`.

**Status: IMPLEMENTADO 2026-10-09 noite (pytest 554, gates verdes) —
testes `test_addon_install_mode_sync_invariant`,
`test_addon_mode_synced_at_login_and_before_decisions`,
`test_silent_mode_only_set_after_consent_path`.**

### Remoção manual da policy — "Remover policy AMO" (2026-10-09 noite)

**Pergunta do usuário:** como remover add-ons instalados via policy?
(hoje a entrada só saía automática quando 100% dos alvos detectados —
Q1 — ou via "Cancelar pendente" por row; não existia forma explícita de
derrubar a entrada à mão.)

**Semântica acordada e implementada — remover policy ≠ desinstalar:**

- **`remove_policy_entry(addon_id)`** (`pwm/addons.py`): remove da
  `runtime/distribution/policies.json` **somente entradas gerenciadas
  por nós** (`data/addon-policy.json` — uBlock e afins intactos);
  **add-ons já instalados permanecem instalados** no perfil; pendentes
  silenciosos ainda não instalados viram `cancelled` (motivo "policy
  removida pelo usuário (sem desinstalar)") — os já instalados ficam
  `done`/`installed`.
- **Rota**: `POST /api/addons/policy-remove` `{addon_id}` →
  `{policy_removed, cancelled, done}`.
- **`install_status`** agora expõe **`policy_active`**
  (`policy.managed_entry(...)`): a UI sabe quando a entrada está viva.
- **UI (acordado com o usuário em 2026-10-09 noite, após ele ver o
  botão só no grupo pendente): 4 pontos de exibição**, todos
  condicionados a `policyActive` e todos disparando a MESMA ação
  global:
  1. **Grupo 1 (Instalado) — cabeçalho/lote** ("Remover policy AMO"
     ao lado de "Injetar config nos selecionados"; único, sem depender
     dos checkboxes — a remoção é global);
  2. **Grupo 1 — linha** (ao lado de Capturar/Injetar/Rollback,
     `:disabled="running"` — não depende de `in_use`/`archived`, não
     toca o perfil);
  3. **Grupo 2 — linha** (ao lado de "Registrar na policy"/"Cancelar
     pendente");
  4. **Grupo 2 — cabeçalho** (já existente).
  Botão `btn-outline-danger` + `bi-shield-x`; confirmação deixa
  explícito que a ação é **GLOBAL (todos os perfis)**; o detalhe
  **sempre** sincroniza o status na abertura (antes só quando havia
  row `awaiting`) para casar `policy_active`.
  **Nota de escopo:** `policies.json` é lido por TODOS os perfis do
  runtime (Firefox não aceita policy por perfil — limitação oficial) —
  "remover do perfil X" não existe; o botão é individual na linha,
  mas o efeito é o da entrada única do add-on.
- **Desinstalar de verdade** continua sendo about:addons (não faz parte
  deste escopo — decisão explícita do usuário: só remover a policy;
  a policy removida destrava qualquer travamento).

**Testes:** `test_remove_policy_entry_only_removes_managed`,
`test_remove_policy_entry_keeps_installed`,
`test_remove_policy_entry_foreign_untouched` (serviço),
`test_policy_remove_route` (API), `test_remove_policy_button_and_action`
(UI estática — 4 pontos de exibição + rota na store).

## 1 · Contexto (estado atual e por que muda)

A aba Add-ons hoje (`ui/components/AddonsView.js`) mostra **uma lista plana**
de perfis do add-on selecionado, com:

- `Capturar config` global (captura sempre do **primeiro** perfil instalado,
  `AddonsView.js:90-96`);
- um único botão de lote `Importar nos selecionados` (`AddonsView.js:321-324`);
- ações por linha `Verify` e `Rollback` (`AddonsView.js:343-351`).

### Dor

1. **`Verify` não significa nada como ação genérica de linha.** Ele compara o
   store contra um **envelope capturado** (`pwm/addons.py:950`,
   `_load_envelope_file` → `:932-940`); sem captura prévia retorna 400
   `"Sem envelope para verificar: passe o arquivo ou capture/importe antes"`.
   Evidência real do ambiente (2026-10-08): `data/addon-envelopes/` e
   `data/addon-state.json` **não existem** — nenhuma captura nunca rodou, todo
   clique em Verify dá 400. O import em si **já se auto-verifica**
   (`import_addon` passo 8, `pwm/addons.py:893-909`), então o botão é
   redundante mesmo quando existe envelope.
2. **Não há noção de "instalado vs. não instalado".** `GET /api/addons` já
   retorna `installed` por linha (`pwm/addons.py:1100`), mas a UI junta tudo
   e só desabilita o checkbox (`AddonsView.js:337-338`).
3. **Não existe instalação do add-on** — está explicitamente em "Fora de
   escopo" (`docs/addon-tab.md:217-221`). Quem não tem o add-on não tem
   nenhuma ação disponível.
4. **`Rollback` hoje restaura o último backup, não o estado da entrada da
   página** (`AddonsView.js:165-174` → `rollback_addon` sem `ts`), e aparece
   para linhas tocadas em sessões anteriores.

### Fatos do ambiente (verificados em 2026-10-08, read-only)

| Fato | Evidência |
|---|---|
| 67 de 68 sites têm o uBlock instalado (uuid em `prefs.js` + `idb`); **1 site não tem** (`Proton michaelkevinmb`, `01KZWHZNNW8FK35R75S7G9T9A2`) | varredura nos 91 dirs de `~/.local/share/firefoxpwa/profiles` |
| 2 perfis sem site têm uuid mas **sem store** (`01KVNDFM6JDBAR0MCG4AXJF7F9`, `01KVNDHTEXB9Y4ZQEVF0FBGF2C`); 1 sem `prefs.js`; 1 sem uuid | idem |
| O **política** já força o add-on: `runtime/distribution/policies.json` → `ExtensionSettings["uBlock0@raymondhill.net"] = normal_installed` (install_url AMO) | `pwm` doc `scripts-tab-enhanced-v2.md:37-42` |
| O **template do firefoxpwa** traz o XPI local: `.../firefoxpwa/template/*.template/extensions/uBlock0@raymondhill.net.xpi` | `external.template_dir()` (`pwm/external.py:96-115`) |
| Nome do arquivo do store `webExtensions-storage-local` é **constante entre perfis**: `3647222921wleabcEoxlt-eengsairo.sqlite` | todos os perfis reais; também `tests/addons_fixtures.py:DB_NAME` |
| `database.origin` dentro do store carrega o uuid do perfil: `moz-extension://<uuid>^userContextId=4294967295` — precisa ser reescrito num seed | `SELECT name, origin FROM database` em store real |
| Schema Gecko real inclui tabelas `database`/`file`/`index_*` + triggers que citam `update_refcount()` (função registrada em runtime pela Gecko) | `sqlite_master` de store real |
| `_write_keys` grava `file_ids = NULL` (`pwm/addons.py:819-829`) ⇒ os triggers **não disparam** em imports normais | leitura do código |
| ts do backup tem resolução de **1 s** (`pwm/addons.py:494`, `%Y%m%dT%H%M%SZ`) — duas ações no mesmo perfil no mesmo segundo colidem (`base.mkdir` falharia) | leitura do código |

### Falhas achadas na revisão do plano (2026-10-08, já incorporadas)

| # | Falha | Onde o plano corrige |
|---|---|---|
| **F1** | O slot de captura (`store.addonCapture`) **vaza entre add-ons**: o `watch(selectedAddonId)` (`AddonsView.js:85-88`) limpa `importedEnvelope` mas não a captura — trocar de add-on deixava os botões "Injetar" ativos com o envelope do add-on anterior; e `_apply_batch` hoje ignora `body.addon_id` (usa `env["addon_id"]`, `pwm/addons.py:869-872`). | D12 + §4.2 (validação no route) + §5 (limpeza no watch) |
| **F2** | O baseline (grupos + stage 0) pode nascer **stale**: `onMounted` só recarrega se `selectedAddonId` já está setado (`AddonsView.js:203-208`) — trocar de add-on não recarrega o overview; após ações, os grupos do cache estão velhos. | D13 + §5 (reload na entrada do detalhe) |
| **F3** | Merge do `prefs.js` sem backup do arquivo: um erro de escape **corrompe o mapa de uuids de todos os add-ons** do perfil, sem caminho de volta (o uninstall só remove a nossa entrada). | §4.1 passo 4: snapshot do pref dentro do marker `seeded` + restauro no uninstall |
| **F4** | O seed (D6) pressupõe que a Gecko adota um store criado por nós — não há teste de unidade que prove; só a abertura real confirma. | Critério de aceite **manual** da Etapa 1 (§7): perfil copiado/descartável aberto no Firefox com o store semeado; sem confirmação, D6 não avança |

## 2 · Decisões (confirmadas com o usuário, 2026-10-08)

| # | Decisão |
|---|---|
| D1 | Detalhe do add-on passa a ter **dois grupos fixos na entrada da página**: `Instalado (N)` (linhas `installed=true`) e `Não instalado (M)` (`installed=false`). Linhas **não migram** de grupo durante a sessão. |
| D2 | **Captura por linha** no grupo 1 (`Capturar config` em qualquer perfil instalado e fechado). O botão global de captura do header sai. |
| D3 | Indicador na tela após capturar: `Config capturada de: <site> · N chave(s)` — **a última captura vence** (captou site 1 e depois site 2 ⇒ mostra site 2). `Carregar JSON` de arquivos alimenta o mesmo slot (precedência do arquivo sobre a captura, como hoje em `AddonsView.js:137-159`). |
| D4 | Grupo 1, **só depois de capturar**: aparece `Injetar config` por linha + lote `Injetar config nos selecionados`. |
| D5 | Grupo 2: `Instalar add-on` por linha (sempre) + lote `Instalar add-on nos selecionados`; **só depois de capturar** aparece `Injetar add-on com config` por linha + lote `Injetar add-on com config nos selecionados`. *(2026-10-09: a parte "Instalar" é revogada p/ D14; o `Injetar add-on com config` fica **escondido** até a fase de config do novo fluxo.)* |
| D6 | ~~**Instalação = seed completo** (D1 do Q&A): copiar o XPI do template + fazer merge do uuid em `extensions.webextensions.uuids` + criar o store IDB Gecko vazio ⇒ a linha fica instalada e injetável **na hora**.~~ **REVOGADA em 2026-10-09 (§0)** — a Gecko não adota store/XPI plantados (E1/E2/E3); instalação agora é via **diálogo** ou **policy** (D14). |
| D7 | **Seleção por grupo**: cada grupo tem o seu `Selecionar todos (N)` e os seus botões de lote (o lote age só no seu grupo). |
| D8 | **Rollback = só ações desta sessão, sempre volta ao stage 0** (estado em que a página foi aberta). Botão some depois do rollback. Backups de sessões anteriores são ignorados. |
| D9 | **`Verify` sai da UI** (rota fica para CLI/testes); `Baixar JSON` / `Carregar JSON` / badges de estado / `<details>` ficam como informação secundária. |
| D10 | A injeção envia o **envelope capturado** (snapshot) no `apply`, não re-exporta a origem na hora da ação. |
| D11 | Linhas de perfis sem site (ULID) continuam aparecendo (R6 de `docs/addon-tab.md`). |
| D12 | 〔F1〕 O slot de config (captura **ou** arquivo carregado) é **válido por add-on**: trocar de add-on no catálogo/sidebar **zera o slot** (`addonCapture` na store + `importedEnvelope` na view) e, sem slot, os botões de injeção somem; o backend **valida** `envelope.addon_id == body.addon_id` (400 caso contrário) — a UI nunca vira canal do add-on errado. |
| D13 | 〔F2〕 O baseline (grupos + stage 0) é calculado do overview **recarregado na entrada** do detalhe (`loadAddons()` ao abrir). O congelamento de D1/D8 vale **só durante a sessão** (nenhum reload depois da primeira ação). |
| D14 | **Dois modos de instalação com switch** (2026-10-09, revoga D6): **padrão = diálogo** (simula loja, autorização 1 a 1 por perfil — o Gecko registra de verdade) e **silencioso = policy** AMO/`ExtensionSettings`
 (`normal_installed`, comportamento enterprise — e também o usado por bloatware: modal de aviso com consentimento explícito, texto em §0.3). Linha migra de grupo **só com prova em disco**. Instalação tem prioridade; config reentra depois. Perguntas abertas Q1–Q4 (§0). |

## 3 · Contrato de UX (detalhe do add-on)

### 3.1 Header

`Voltar` · nome do add-on · `Baixar JSON` · `Carregar JSON`. Linha de
indicador abaixo:

- `Config capturada de: <site ou ULID> · N chave(s)` (+ aviso
  `(cache ignorada — o addon recompila)` quando parcial);
- ou `envelope carregado de arquivo (perfil de origem: …)`.

### 3.2 Grupo 1 — `Instalado (N)`

- **Linha**: checkbox · nome · badge de estado · `Capturar config` ·
  `Injetar config` (só após captura) · `Rollback` (só após ação da sessão) ·
  `<details>`.
- **Cabeçalho**: `Selecionar todos (N)` +
  `Injetar config nos selecionados (n)` (só após captura).

### 3.3 Grupo 2 — `Não instalado (M)`

> ⚠️ **Superseded por §0/D14**: os botões abaixo (baseados em seed) saem;
> o grupo 2 passa a ter as ações dos **dois modos de instalação**
> (diálogo / policy-escolhido) por linha + lote, com migração para o
> grupo 1 só com prova em disco. Mantido por referência histórica.

- **Linha**: checkbox · nome · badge · `Instalar add-on` (some/fica
  disabled ao instalar nesta sessão) · `Injetar add-on com config` (só após
  captura) · `Rollback` (só após instalação da sessão) · `<details>`.
- **Cabeçalho**: `Selecionar todos (N)` + `Instalar add-on nos selecionados (n)`
  (sempre) + `Injetar add-on com config nos selecionados (n)` (só após captura).

### 3.4 Regras de stage 0 (D8)

| Situação | Marker na UI | `Rollback` faz |
|---|---|---|
| Grupo 1, 1ª injeção OK (ou falha **com** backup criado) | `stage0Backup[pid] = backup_ts` retornado pela 1ª ação (nunca sobrescrito) | `POST /rollback {ts: stage0Backup[pid]}` ⇒ bytes do momento da entrada |
| Grupo 1, 2ª+ injeção | novo backup criado pelo backend, **ignorado** na UI | idem (sempre o 1º) |
| Grupo 2, instalação (com ou sem config) OK nesta sessão | `seededInSession[pid] = true` | `POST /uninstall` ⇒ remove XPI/pref/store criados pelo seed = "não instalado" do momento da entrada |
| Nenhuma ação nesta sessão | — | botão **não aparece** (mesmo com backups antigos) |
| Rollback executado com sucesso | marker apagado | botão **some** (stage 0 = de novo) |
| Re-entrar na página (trocar de aba/add-on) | refs zeradas (`watch(selectedAddonId)`) + **`loadAddons()` na entrada** (D13) | baseline nova, recarregada do disco (estado real, não o cache) |

- Grupos são congelados **após** a entrada: `loadAddons()` roda **uma vez**
  ao abrir o detalhe (D13, baseline fresca do disco) e **nenhuma vez**
  depois da primeira ação; badges são atualizados localmente a partir das
  respostas (state/reason **e** `backup_ts` empurrado para `row.backups`,
  para o `<details>` refletir a última ação). Recarregar ao re-entrar é o
  que move a linha instalada para o grupo 1.
- **Contagens por grupo** (D7): `Selecionar todos (N)` conta só linhas
  **acionáveis** do grupo — `!in_use && !archived` e, no grupo 1, também
  `has_store`; checkboxes idem (senão in_use/cifrado inflam o N e o lote
  termina todo em `skipped`).
- **Slot de config é por add-on** (D12): trocar de add-on zera a captura e o
  arquivo carregado; o indicador nunca sobrevive à troca de catálogo.
- `in_use` / `archived`: botões disabled + alerta de aviso existente
  (guards do backend continuam autoritativos — `guard_profile`,
  `pwm/addons.py:674-681`).
- Linha `installed=true` **sem store** (os 2 perfis reais): `Capturar`/
  `Injetar` disabled com nota `store ausente — abra o PWA uma vez`
  (campo novo `has_store` no overview).
- Diálogos continuam na `dialog.store` (regra `NATIVE_DIALOG`); guard de
  reentrada via `store.activity.running` (espelho atual).

## 4 · Backend

### 4.1 `pwm/addons.py`

> **Aposentado para novas instalações (2026-10-09, §0/D14)**: o mecanismo
> abaixo segue no código **apenas** para (a) desfazer os seed existentes
> (`uninstall_seed`) e (b) suportar o import de config (store/uuid debris).
> As descrições mantêm o texto original por referência histórica. O passo 3
> "a política + AMO instalam na abertura" era **falso** para add-ons fora
> do template (E3).

- **`seed_install(profile_id, addon_id) -> dict`** — dentro de
  `guard_profile` + `with profile_ops():` + `external.assert_writable`
  (mesmo molde de `import_addon`, `:883-884`):
  1. uuid já em `prefs.js` ⇒ `AddonError("já instalado")` (o lote converte em
     `skipped`);
  2. criar `storage/default/moz-extension+++<uuid4>^userContextId=4294967295/idb/3647222921wleabcEoxlt-eengsairo.sqlite`
     com o **schema Gecko real embutido como constante** (tabelas
     `database`/`object_store`/`object_data`/`file`/`index_*` + triggers),
     `database.origin = moz-extension://<uuid>^userContextId=4294967295`,
     `PRAGMA journal_mode=WAL`, uma linha
     `object_store (1, 'storage-local-data')`;
  3. copiar `external.template_dir()/extensions/<addon_id>.xpi` →
     `<profile>/extensions/` (sem template ⇒ não fatal, só `xpi_copied=false`
     — a política + AMO instalam na abertura); registrar
     `created_extensions_dir` quando o dir foi criado por nós;
  4. **merge** do uuid na linha existente de
     `extensions.webextensions.uuids` (parse do mapa JSON → add → re-escape
     do literal prefs.js; `prefs.js` ausente ⇒ criar), com **snapshot do
     texto original do pref dentro do marker `seeded`** 〔F3〕 — o restauro
     do uninstall é **byte a byte da linha original** (mais seguro que o
     merge reverso: um escape errado no merge não pode corromper o mapa dos
     outros add-ons); o próprio merge é escrito atomicamente
     (`tempfile` + `os.replace`) e é o ponto sem volta: falha anterior ⇒
     rmtree do que foi criado;
  5. `record_state(..., "installed", seeded={uuid, xpi_copied,
     created_extensions_dir, prefs_snapshot, prev_entry})` (`record_state`
     já aceita `**extra`, `pwm/addons.py:608-633`).
- **`uninstall_seed(profile_id, addon_id)`**: exige o marker `seeded` (sem
  ele ⇒ `AddonError("instalação não foi feita por este gerenciador")`); com
  marker, **restaura o texto original do pref do snapshot** 〔F3〕 (não faz
  merge reverso), rmtree de `moz-extension+++<uuid>*`, apaga o XPI /
  `extensions/` se fomos nós que criamos, **restaura `prev_entry`** (ou
  apaga a entrada ⇒ badge volta a `sem ciclo` = stage 0).
- **`overview()`** (`:1066`): ganha `has_store` por linha (barato: existe
  `idb/*.sqlite`); só é computado para perfis **não-cifrados** (dir nem
  existe quando o perfil está em `.aes`).
- **Hardening**:
  - ts de backup colisão (`:494`): se o dir existir, sufixar `-1`, `-2`… (o
    rollback recebe o nome exato, então sufixo é compatível);
  - registrar `con.create_function("update_refcount", 2, noop)` nas conexões
    de escrita (triggers Gecko; `_write_keys` nunca dispara com
    `file_ids=NULL`, mas um alvo com `file_ids` legado em chave do envelope
    derrubaria o import hoje);
- Vocabulário de estado ganha `installed` (label `instalado`).

### 4.2 `adapter/routes/addons.py`

| Rota | Body | Comportamento |
|---|---|---|
| `POST /install` **(nova)** | `{addon_id, targets[]}` | por alvo: **uuid já presente ⇒ `skipped {reason: "já instalado"}`** (não `failed` — install é re-executável); fechado e sem uuid ⇒ `seed_install`; perfil em uso/cifrado/ausente ⇒ `skipped` (guard); outro `AddonError` ⇒ `failed` ⇒ `{installed:[{profile_id, uuid, xpi}], skipped, failed}` |
| `POST /apply` (muda) | + `install: bool = false` | **validação nova 〔F1〕**: `body.envelope` presente com `envelope.addon_id != body.addon_id` ⇒ **400** (o slot da UI nunca injeta o add-on errado); por alvo: se `install` e sem uuid ⇒ `seed_install` antes do import; `applied`/`failed` passam a carregar **`backup_ts`** (basename do dir de backup) |
| `POST /uninstall` **(nova)** | `{addon_id, targets[]}` | `uninstall_seed` por alvo ⇒ `{restored, skipped, failed}` |
| `capture` / `verify` / `rollback` | inalteradas | `verify` fica para CLI/testes — só o botão da UI some (elimina o 400 do usuário) |

### 4.3 `ui/stores/dashboard.js` (seção addons, `:720-882`)

- `applyAddons(addonId, targets, {envelope, install})` — envia o **envelope
  capturado** (snapshot, D10); retorna `backup_ts` por alvo;
- novos `installAddons(addonId, targets)` e `uninstallAddons(addonId, targets)`
  — todos com o progresso da casa (`activity` `{running, phase: "addons"}`,
  espelho de `captureAddon`/`applyAddons` existentes);
- `selectAddon(id)` **zera `addonCapture`** 〔F1〕 (o slot de config é por
  add-on, D12) — sem isso, os botões de injeção do próximo add-on nascem
  "habilitados" com o envelope do anterior;
- `verifyAddon` permanece na store (teste estático `tests/test_ui_static.py:466`
  exige) — só a UI para de chamar.

## 5 · UI — `ui/components/AddonsView.js` (rework principal)

- **Entrada do detalhe = baseline fresca** 〔F2〕: `loadAddons()` roda ao
  abrir o detalhe (watch de `selectedAddonId` ou `onMounted`); os grupos são
  computados da resposta e **congelados** para a sessão (D13);
- Refs de sessão: `selInstalled`, `selNotInstalled` (seleção por grupo, D7),
  `stage0Backup = {}`, `seededInSession = {}`, `importedEnvelope` — zeradas no
  `watch(() => store.selectedAddonId)` (`:85`), que também **zera o slot de
  config** (D12/F1: sem captura recém-feita e sem arquivo carregado, nenhum
  botão de injeção aparece);
- computeds `groupInstalled` / `groupNotInstalled` a partir de `profiles`
  (nunca recalculados no meio da sessão);
- `capture(p)` por linha → `store.captureAddon(addon_id, p.profile_id)`;
  indicador mapeia `source_profile` → `site_name` (fallback ULID);
- handlers por linha + lote com `dialog.confirm`, `:disabled="running"` e
  atualização local do badge a partir da resposta (`state`/`reason` +
  `backup_ts` em `row.backups`);
- **removido** `doVerify`; mantidos badges, `<details>`, catálogo em cards,
  input de arquivo oculto, `cardSummary`, `profileLabel`;
- comentários de cabeçalho do arquivo (`:1-8`) reescritos com o novo ciclo.

## 6 · Testes

- `tests/test_ui_static.py:457-496` — trocar o assert
  `"Importar nos selecionados"` (`:485`) pelos novos rótulos (títulos de
  grupo, `Instalar add-on`, `Injetar config`, texto do indicador) + assert de
  **ausência** de `Verify`/`doVerify` na view; os asserts de store
  (`function verifyAddon`, `Api.post("/addons/verify"`) continuam válidos;
  asserts novos: `loadAddons()` no watch/onMounted de entrada 〔F2〕,
  `addonCapture = null` (ou equivalente) no `selectAddon` 〔F1〕;
- `tests/test_addons.py` — unidade: merge do pref roundtrip (add/remove,
  preserva outros addons, `prefs.js` ausente), `seed_install` →
  `resolve_store` acha o store → roundtrip de `import_addon`,
  `uninstall_seed` desfaz tudo + restaura `prev_entry`, **restauração
  byte a byte da linha original do pref** 〔F3〕, sufixo de ts colidido;
- `tests/test_addons_api.py` — 401/400/404 de `/install` e `/uninstall`;
  **400 quando `envelope.addon_id != body.addon_id`** 〔F1〕;
  **`/install` em alvo já instalado ⇒ `skipped` (não `failed`)**;
  `apply` com `install:true`; `backup_ts` presente em `applied`; ciclo
  completo: install → apply(com config) → rollback(uninstall) → overview de
  volta a `installed:false`;
- gates: `ruff` + `pytest` completo (baseline atual: 500 passed) +
  `node --check` na UI.

## 7 · Etapas (sequência)

| # | Etapa | Entrega |
|---|---|---|
| 1 | Backend seed (`seed_install`/`uninstall_seed` + schema constante + merge de pref **com snapshot** 〔F3〕) + testes de unidade | instalação real possível pela CLI/código |
| 1.5 | **Aceite manual (bloqueia as próximas)** 〔F4〕: copiar um perfil descartável, rodar `seed_install` + `import_addon` nele e **abrir o PWA no Firefox/LibreWolf** — confirmar que a Gecko adota o store semeado (config visível no add-on, uuid preservado, sem recreate do db). Falha ⇒ repensar o seed antes de expor na UI |
| 2 | Rotas `POST /install`, `POST /uninstall`, `apply.install` + `backup_ts` + `has_store` no overview + validação de `envelope.addon_id` 〔F1〕 + testes de API | superfície HTTP completa |
| 3 | Store (`installAddons`/`uninstallAddons`/assino de `applyAddons`/zero de `addonCapture` em `selectAddon`) | prontidão da UI |
| 4 | `AddonsView.js` (dois grupos, indicador, ações, stage 0, reload na entrada 〔F2〕) + `test_ui_static` | ciclo completo pela tela |
| 5 | Gates + deltas nos docs (`addon-tab.md`, nota em `scripts-tab-enhanced-v2.md`) + este doc → `implementado` | ship |

## 8 · Riscos / verificações

- **R1 — seed × Firefox real**: o pref e o store são nossos, mas quem
  "oficialmente" registra a extensão é o Firefox na próxima abertura
  (política `normal_installed` + XPI). Se o perfil abrir entre install e
  inject, o Firefox pode reescrever `prefs.js`/`extensions.json` — por isso
  todos os guards exigem perfil **fechado**; a origem `database.origin` já é
  escrita com o nosso uuid para bater.
- **R2 — rollback de instalação não é permanente**: a política do LibreWolf
  re-instala o uBlock na próxima abertura do perfil; o rollback desfaz o que
  **nós** criamos, no horizonte da página (stage 0), não um "uninstall
  eterno".
- **R3 — dois grupos com 1 linha no grupo 2 hoje** (só
  `Proton michaelkevinmb` + dirs sem site): a estrutura é pro futuro, não
  esconde erro — o catálogo continua mostrando `X de Y instalado(s)`.
- **R4 — envelope no body do `apply`** (~80 kB do uBlock): já é o formato
  atual (R3 de `docs/addon-tab.md`); snapshot em vez de re-export muda só a
  origem dos bytes.
- **R5 — ts de backup em 1 s**: corrigir na etapa 1 senão duas injeções
  rápidas no mesmo alvo quebram com `FileExistsError` (verificado no código).
- **R6 — `has_store` barato** (só checa `idb/*.sqlite`), o backend continua
  sendo o autoritativo (`resolve_store`) no momento da ação; só é computado
  para perfis não-cifrados.
- **R7 — corrupção do `prefs.js` no merge** 〔F3〕: um escape errado no
  literal destruiria o mapa de uuids de **todos** os add-ons do perfil.
  Mitigado em dupla camada: o pref original vai no snapshot do marker
  `seeded` (restaurável byte a byte pelo uninstall) e o merge é escrito
  atomicamente + testado por roundtrip; o pref é o ponto sem volta, por isso
  qualquer falha anterior é limpa (rmtree).
- **R8 — install abandonado fica sem undo pela UI**: consequência
  **intencional** do D8 (rollback só de ações da sessão). Quem instala e
  sai da página sem rollback não desinstala mais pela UI (só CLI/manual,
  via marker `seeded` em `addon-state.json`). Explicitado aqui para não ser
  confundido com bug.

## 9 · Fora de escopo (deste plano)

- Instalação "oficial" gerida pelo Firefox (escrever `extensions.json`,
  `addonStartup.json.lz4`, `.metadata-v2`) — o seed cria só o que a UI
  precisa (XPI + pref + store); o Firefox completa o registro na abertura;
- Editar/criar chaves de config à mão, `storage.sync`/`managed`,
  presença completa de add-on (A6) — seguem fora como em
  `docs/addon-tab.md:217-225`;
- Remover `Verify` da API/CLI (só sai da UI);
- Refresh automático do overview durante a sessão (D8: baseline congelada).
