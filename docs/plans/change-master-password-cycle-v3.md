# Ciclo v3 de troca de senha — verificação do ciclo de vida (mestra × admin)

> Status: **IMPLEMENTADO (2026-11-03)** — fases 0–3 na branch
> `refactor/change-master-password-v3.md`; backend intocado.
> **Commits:** Fase 0 `678744c`; Fase 1 `0a0ce2b`; Fase 2 `1cf6a58`;
> Fase 3 este commit (docs/gates).
> Origem: pedido do dono para verificar se o fluxo de troca chegou a um
> ponto estável e funcional, com quatro transições explícitas:
> iguais→iguais, iguais→diferentes, diferentes→iguais, diferentes→diferentes.
> **Rev. 2026-11-03:** teste no navegador do dono (mestra ≠ admin) revelou um
> bloqueio ANTERIOR aos bugs abaixo — o passo 1 morre em “Sessão expirada”
> (§2.5). O dono também fechou o alvo de produto: setup e troca equivalentes,
> com 1 ou 2 senhas (§4).
> **Rev. 2026-11-03 (2):** requisito duro das 2 senhas atuais no estado
> divergente (§4.2); aviso de perfis criptografados no setup (§4.4);
> recuperação via CLI registrada como fora de escopo (§10).
> Antecessores: `change-master-password-cycle.md` (v2),
> `change-master-password-cycle-v2.md` (v3 — duas senhas).
> Branch observada: `feat/expire-session`; reprodução em
> `refactor/change-master-password-v3.md`.

## 1. Veredito

**O ciclo NÃO está estável.** O backend e o CLI estão corretos para o que se
propõem, mas o **wizard da UI está quebrado em todo caminho que inclui a
mestra** (fora da retomada em `reconfirm`), e o passo 1 derruba a sessão
antes de qualquer troca quando as senhas são diferentes:

| # | Efeito |
|---|---|
| 0 | **Com senhas diferentes, o passo 1 morre em “Sessão expirada”** — o wizard nunca chega a pedir a senha de admin (§2.5) |
| 1 | O caminho **iguais→iguais** falha com **422** antes de trocar qualquer senha |
| 2 | **Diferentes→iguais** troca o admin e depois falha na mestra (400) — estado parcial |
| 3 | **Diferentes→diferentes** só funciona em “só a administrador”; “mestra” e “ambas” falham (400) |
| 4 | **Iguais→diferentes** não tem caminho nenhum (UI e CLI) |

Os itens 1–4 pressupõem que o wizard passou do passo 1; com o item 0, as
linhas “diferentes → *” nem chegam a existir na prática. O estado “2 iguais”
/ “2 diferentes” **não é flag persistida**: é inferido a cada troca provando
o mesmo string contra o sentinel (mestra) e o bcrypt (admin). Portanto não há
estado corrompido — as falhas são do wizard.

Além dos bugs, há uma **divergência de produto** entre o onboarding
(`SetupView`) e a troca (wizard): o onboarding cria 1 ou 2 senhas com um
checkbox; a troca não oferece a mesma escolha fora do estado divergente
(§2.6). O alvo fechado pelo dono está em §4.

## 2. Causas-raiz

### 2.1 A chave “nova” é derivada da senha ATUAL (crítico)

`ui/components/ChangePasswordWizard.js:347-350`:

```js
const newKey = await CryptoUtil.deriveKey(
    trimPasswordEdges(curMaster.value), params.salt_b64, params.iterations,
);
```

`curMaster` é a senha mestra **atual** (verificada no sentinel). Logo
`new_key == old_key`, e o backend recusa por contrato
(`adapter/routes/vault.py:309-310`):

> 400 — “A nova senha é idêntica à atual — nada a fazer.”

Isso invalida **todo** caminho com a mestra fora da retomada em `reconfirm`
(em `reconfirm`, atual == nova já aplicada, então `curMaster` está certo).
Regressão introduzida em `95a8b2b` (antes derivava do campo de senha nova).
Correção: `resumeMode ? curMaster : newM`.

### 2.2 No estado replicado o wizard envia a senha de admin vazia (crítico)

`ui/components/ChangePasswordWizard.js:326-330`:

```js
current_admin_password: trimPasswordEdges(curAdmin.value), // "" no replicado
```

No caminho “senha única”, `curAdmin` nunca é preenchido (o mesmo input da
mestra é reaproveitado no `verify-admin`). `AdminPasswordBody` exige
`min_length=1` (`adapter/routes/vault.py:100`) → **422**, que o cliente exibe
como “HTTP 422” (detail de validação é lista, sem `hint`).
Correção: `replicated ? curMaster : curAdmin`.

### 2.3 Falha parcial sem aviso honesto (agravante)

Quando a mestra falha **antes** do SSE — exatamente o 400 de §2.1 — o
`catch` externo (`:390-393`) não anexa o aviso “a senha de administrador JÁ
foi trocada”, que só existe no handler `error` do SSE (`:375-384`). Em
“ambas”, o admin já foi re-hasheado e o usuário não é informado.
Correção: flag `adminChanged` após o POST do admin e usar nos dois caminhos.

### 2.4 Pós-falha, o retry fica inconsistente

O estado em RAM continua com `curAdmin` = senha admin **antiga**. Como o
admin já foi trocado, um retry de “ambas” leva 401 no admin e a mestra nem
roda. O caminho correto após falha parcial é recomeçar o wizard informando a
senha admin **nova** e escolhendo só a mestra (resume) — a UI não guia isso.

### 2.5 401 de prova de senha vira “sessão expirada” (bloqueio total)

`ui/lib/pwa-manager.js:47-49` trata **todo** 401/403 fora de `/auth/login` e
`/auth/unlock` como sessão morta. Mas quatro rotas do ciclo devolvem 401 **por
contrato** quando a senha provada está errada:

| Rota | 401 de contrato |
|---|---|
| `POST /vault/password-switch/verify-master` | `master_password_incorrect` (`adapter/routes/vault.py:236`) |
| `POST /vault/password-switch/verify-admin` | `admin_password_incorrect` (`:222` e `:256`) |
| `POST /vault/admin-password` | `admin_password_incorrect` (`:256`) |
| `POST /vault/password-switch` (SSE) | `old_password_incorrect` (`:287-294`) |

O wizard depende do 401 de `verify-admin` como **ramo normal**: em
`ChangePasswordWizard.js:236-243` ele manda o MESMO string da mestra para
provar o admin; 401 = “senhas divergentes, informe a de admin”. Com senhas
diferentes — o caso do dono — a sequência é:

1. `verify-master` 200 → `masterOk = true` → alerta amarelo de divergência
   (`:564`) aparece;
2. `verify-admin` 401 → `maybeSessionExpired` emite → `hardExpire()`
   (`ui/stores/auth.js:180-193`) zera o dashboard e abre o modal;
3. o alerta amarelo some no mesmo frame e o usuário vê “Sessão expirada”.

Resultado: **nenhuma transição é alcançável** com senhas diferentes — nem
“só admin”, porque a tela de decisão só aparece depois de `adminOk`. O mesmo
vale para uma senha mestra errada digitada no passo 1, e para um typo no
campo separado de admin.

Mesma classe de bug já corrigida uma vez: `docs/plans/expire-session.md`
§“Descobertas” #1 estendeu o filtro para `/auth/unlock`; o ciclo v3 criou
quatro rotas de prova depois disso e não estendeu o filtro.

**Reprodução sem browser** (`createPwmClient` + transport que devolve 401):
dispara `onSessionExpired` para as quatro rotas acima; não dispara para
`/auth/unlock` (correto). `/vault/password-switch/status`, `backup` e
`verify-backup` **devem** continuar expirando — o filtro precisa ser por
caminho exato, não por prefixo de `/vault/password-switch`.

### 2.6 Onboarding e troca não são equivalentes (produto)

`SetupView.js` já tem o formulário-alvo: `samePassword` pré-marcado
(`:26`), validação por `passwordRequirements` nos dois pares (`:67-75`) e
um ou dois pares de senha (`:322-396`). O wizard não tem essa escolha:

- `scope` força `"both"` quando replicada (`ChangePasswordWizard.js:77-83`);
- o template mostra **um só campo** no estado replicado (`:680-701`);
- o radio mestra/admin/ambas só existe no ramo divergente (`:577-605`).

Consequência: **iguais→diferentes** não existe, **diferentes→iguais** só por
acidente (mesma string em “ambas”), e o rótulo “senhas novas distintas”
(`:596-601`) mente quando as duas strings coincidem. O onboarding permite
os dois estados desde o primeiro dia; a troca precisa permitir também (§4).

O `admin_reset` do setup (`SetupView.js:144-157`) é o equivalente do atalho
“só admin” da troca: muda só o hash, sem saga e sem tocar no cofre. Essa
assimetria é intencional e permanece.

## 3. Matriz do ciclo de vida

> **Rev. 2026-11-03:** as linhas “diferentes → *” não são observáveis hoje:
> o passo 1 morre em “Sessão expirada” (§2.5). O comportamento descrito na
> coluna “Hoje (antes do §2.5)” é o que aparece **depois** do fix do 401.

| De → Para | Hoje (antes do §2.5) | Alvo (§4) | Natureza |
|---|---|---|---|
| **Iguais → iguais** | Detecta replicada, pede 1 senha nova, submit morre no 422 do admin (§2.2). **Nada muda.** | Confirma 1 atual → checkbox marcado → 1 senha nova para as duas → `reauth_required`, re-login. | bug |
| **Iguais → diferentes** | **Impossível.** `scope` força `"both"`, o template mostra um só campo e o radio de decisão só existe no ramo divergente (§2.6). O CLI também força as duas (`pwm/cli.py:1490-1495`). | Confirma 1 atual → checkbox desmarcado → 2 pares novos → admin primeiro, saga da mestra → re-login. | lacuna de produto |
| **Diferentes → iguais** | Morre no 401 do `verify-admin` (§2.5). Depois do fix: só por acidente (“ambas” + a mesma senha nos dois campos); admin trocado primeiro, mestra falha no 400 (§2.1) → fica diferente com admin novo. | Confirma 2 atuais → checkbox marcado → 1 senha nova unifica as duas → re-login. | bug + lacuna |
| **Diferentes → diferentes** | Morre no 401 do `verify-admin` (§2.5). Depois do fix: “só admin” funciona (instantâneo, sem saga); “só mestra” e “ambas” falham no 400 (§2.1); em “ambas” o admin já foi trocado antes. | Confirma 2 atuais → checkbox desmarcado → 2 pares novos → admin primeiro, saga da mestra → re-login. | bug |

O atalho **“só admin”** (equivalente ao `admin_reset` do setup) permanece
como ação separada: grava só o hash, sem saga e sem re-login. Em estado
**divergente**, ele também exige as **DUAS** senhas atuais — a mestra é
provada mesmo sem ser usada (§4.2). Ele não substitui a equivalência de §4.

## 4. Alvo: setup e troca equivalentes (dono, 2026-11-03)

Regra única: **definir** (onboarding via UI) e **trocar** (aba Segurança)
usam o MESMO formulário e as MESMAS regras. A única diferença é que o fluxo
já autenticado confirma as senhas ATUAIS antes — sejam 1 ou 2.

### 4.1 O que é idêntico nos dois fluxos

| Item | Regra |
|---|---|
| Escolha 1 × 2 senhas | Checkbox **“usar a mesma senha para administrador e mestre”**. No onboarding vem pré-marcado (`D-d` do `web-first-run-setup.md`); na troca reflete o estado atual (marcado se replicadas, desmarcado se divergentes) e é sempre editável. |
| Senha única | 1 campo + confirmação; medidor e checklist (`PasswordRequirements`). |
| Duas senhas | 2 pares independentes (admin + mestra), cada um com medidor e checklist. |
| Política | `ui/lib/strength.js` (`scorePassword`/`passwordRequirements`); piso 8 / teto bcrypt 72 B no servidor; `trimPasswordEdges` em todo campo. |
| Derivação | PBKDF2 no browser (`/config/crypto-params`); a senha mestra nunca sai em claro. |
| Ordem | Admin primeiro (`/vault/admin-password`), mestra depois (SSE `/vault/password-switch`). |
| Falha parcial | Aviso explícito de que o admin já mudou (§2.3/§2.4). |

### 4.2 O que só a troca tem

1. **Prova das senhas atuais** — o “adendo” do dono: antes do formulário,
   confirmar **1 senha** (replicadas) ou **2** (divergentes), com prova real
   (sentinel + bcrypt; o servidor nunca compara strings).
   **Requisito não negociável:** no estado divergente, as **DUAS** senhas
   atuais são obrigatórias em **QUALQUER** caminho — inclusive “só admin” e
   “só mestra”, mesmo quando a prova não for usada pela troca. Não existe
   caminho que confirme só uma. No estado replicado, 1 prova vale pelas duas.
2. **Tudo descriptografado** — a troca da mestra só começa com
   `switch_precondition().ok`; `encrypted_profiles` bloqueia e a UI mostra a
   remediação da §11 do v2 (Descriptografar tudo / Restaurar AES legados). O
   onboarding não tem esse passo porque nasce sem perfis; se houver `.aes`,
   §4.4 bloqueia. O `admin_reset` também não toca no cofre.
3. **Backup forçado + verificação** antes do rekey da mestra.
4. **Re-login** quando a mestra muda (`reauth_required`).

### 4.3 Consequências para o wizard

- O passo “senhas atuais” decide apenas **quantas** senhas provar (1 ou 2),
  nunca o escopo do que será criado.
- O formulário novo passa a ser o do `SetupView`: `samePassword` + 1 ou 2
  pares. O radio “mestra/admin/ambas” sai do caminho principal.
- O checkbox começa no estado atual (replicadas → marcado; divergentes →
  desmarcado) para não surpreender, mas pode ser mudado nos dois sentidos.
- Trocar só a mestra deixa de ser um caminho próprio: as duas atuais são
  provadas e o par novo exige a admin também; repetir a admin atual no par
  novo é um no-op visível (re-hash do mesmo valor).
- O atalho “só admin” continua como ação separada (§3) e, em estado
  divergente, também prova as duas atuais.

### 4.4 Setup com perfis criptografados

Se o setup encontrar **qualquer** `.aes` (contagem `manager + real` maior
que zero em `/setup/state`), a tela mostra:

> **Perfis criptografados detectados — a migração de chaves anteriores deve
> ser feita.**

Regra por tela:

| Tela | Ação |
|---|---|
| Setup que define/altera a mestra | Aviso + **bloqueia** a criação até a migração; não mostra “Criar e entrar”. |
| `admin_reset` (só hash) | Aviso informativo; o reset continua permitido — não toca no cofre. |
| `blocked` (S5/S6) | O guia existente incorpora a mesma copy. |

Migração: restaurar backup ou abrir os `.aes` com a mestra antiga (CLI). A
UI não tem como descriptografar sem a chave antiga, então não oferece
“continuar assim mesmo”.

Esse aviso é a contraparte do guard `encrypted_profiles` da troca (§4.2) e
cobre restore parcial — a matriz S1–S6 já evita a maior parte dos casos, mas
o aviso é a rede de segurança.

## 5. O que já está sólido

- Backend: `verify-master`, `verify-admin`, `/admin-password`,
  `old_aes_key_b64` obrigatório, `switch_precondition`, backup obrigatório +
  verificação, ordem admin→mestra, wipe da sessão no sucesso.
- CLI: iguais→iguais, diferentes→mestra/admin/ambas — cobertos em
  `tests/test_meta_v3.py:646-742`.
- `SetupView` é a referência do formulário-alvo (1×2 senhas, mesma política
  de força e confirmação).
- Remediação do guard `encrypted_profiles` (§11 do plano v2) implementada.
- Gates verdes (`pytest` direcionado, `ruff`, `node --check`), mas
  `tests/test_ui_static.py` só verifica **strings** — a lógica do wizard não
  tem teste.

## 6. Plano de implementação

### Fase 0 — desbloquear o passo 1 (bug §2.5)

| # | Arquivo | Mudança |
|---|---|---|
| 0.1 | `ui/lib/api.js` | passar `isLoginPath` cobrindo as 4 provas de senha: `verify-master`, `verify-admin`, `admin-password` e `/vault/password-switch` **exato** (SSE). `status`/`backup`/`verify-backup` continuam expirando. |
| 0.2 | `tests/test_ui_static.py` | pinar as 4 exceções; um 401 em `/vault/password-switch/status` continua disparando expiração. |

Aceite: com mestra ≠ admin, o alerta amarelo permanece e o campo da senha de
admin aparece; “Sessão expirada” só aparece com cookie/chave mortos.

### Fase 1 — corrigir a gravação (bugs §2.1–§2.4)

| # | Arquivo | Mudança |
|---|---|---|
| 1.1 | `ChangePasswordWizard.js:347` | derivar de `resumeMode ? curMaster : newM` |
| 1.2 | `ChangePasswordWizard.js:329` | `replicated ? curMaster : curAdmin` |
| 1.3 | `ChangePasswordWizard.js` (submit) | flag `adminChanged`; avisar da troca parcial também no `catch` externo |
| 1.4 | `ChangePasswordWizard.js` (retry) | após falha parcial, guiar o recomeço com a senha admin NOVA |

### Fase 2 — equivalência setup × troca (§4) e as 4 transições

| # | Arquivo | Mudança |
|---|---|---|
| 2.1 | `ChangePasswordWizard.js` | passo “senhas atuais” só prova 1 ou 2; remove o radio mestra/admin/ambas do caminho principal |
| 2.2 | `ChangePasswordWizard.js` | formulário novo = `SetupView`: `samePassword` pré-marcado pelo estado atual + 1 ou 2 pares |
| 2.3 | `ChangePasswordWizard.js` | `scope` = `"both"` sempre que a mestra entra; “só admin” vira ação separada |
| 2.4 | `ChangePasswordWizard.js` | aviso ao unificar (senha nova igual para as duas) e ao separar; nada de rótulo “distintas” sem validar a diferença |
| 2.5 | `SetupView.js` / novo component | extrair o bloco de criação para os dois fluxos usarem a MESMA fonte (evita divergir de novo) |
| 2.6 | `tests/test_ui_static.py` | pinar 1×2 senhas, mesmas regras nos dois fluxos, o guard `encrypted_profiles` antes do formulário e a copy de §4.4 |
| 2.7 | `SetupView.js` | detectar `aesTotal > 0` e mostrar “Perfis criptografados detectados — a migração de chaves anteriores deve ser feita.”; bloquear a criação da mestra, manter `admin_reset` e o restore |

Sem mudança de backend: `admin-password` + `password-switch` já cobrem as 4
transições; `switch_precondition` já bloqueia `encrypted_profiles`.

### Fase 3 — docs e gates

| # | Arquivo | Mudança |
|---|---|---|
| 3.1 | `docs/reference/ui.md`, `operations.md`, `api.md`, `state-machines.md` | formulário único, matriz das 4 transições, 401 de prova ≠ sessão expirada |
| 3.2 | gates | `pytest` direcionado, `ruff`, `node --check` |

## 7. Decisões do dono (2026-11-03)

1. **Iguais→diferentes** passa a ser oferecido: checkbox desmarcado cria 2
   senhas distintas, como no onboarding.
2. **Diferentes→iguais** passa a ser oferecido: checkbox marcado unifica as
   duas em uma senha nova.
3. **Setup × troca** usam o mesmo formulário e as mesmas regras; a troca só
   acrescenta a prova das senhas atuais (1 ou 2) e os requisitos de cofre
   (tudo descriptografado + backup).
4. **Escopo**: a decisão mestra/admin/ambas sai do caminho principal; “só
   admin” permanece como atalho separado.
5. **Estado divergente**: as duas senhas atuais são obrigatórias em qualquer
   caminho, inclusive “só admin”/“só mestra”; nenhuma prova é dispensada.
6. **Setup com `.aes`**: mostrar o aviso de perfis criptografados e bloquear
   a definição de nova mestra até a migração das chaves antigas.

## 8. Riscos

- ~~Até o fix §2.5, não usar o wizard com senhas divergentes~~ — **resolvido
  na Fase 0 (`678744c`)**: o 401 de prova não abre mais “Sessão expirada”.
- ~~Até o fix §2.1, não usar o wizard para trocar a mestra~~ — **resolvido na
  Fase 1 (`0a0ce2b`)**: a chave nova vem da senha NOVA e o admin replicado é
  provado pelo mesmo string da mestra.
- O wizard agora cria os 4 estados; falta teste de comportamento (só há
  asserts estáticos): testar os 4 sentidos **e o login** (admin nova + unlock
  da mestra nova; admin antiga deve falhar).
- O aviso de §4.4 está implementado na Fase 2 (`1cf6a58`); sem ele, um setup
  com `.aes` aceitaria uma mestra nova e o unlock falharia — o bloqueio
  impede esse estado.
- Retomada pós-crash em `decrypt`/`rekey` continua frágil: o sentinel só
  muda em `reconfirm`; depois de um rekey interrompido o unlock exige a
  senha nova + substituição explícita do sentinel. Recuperável, mas hostil.
- A lógica do wizard não tem teste de comportamento; só asserts estáticos.

## 9. Aceite

| Transição | Critério |
|---|---|
| **Iguais→iguais** | Confirma 1 atual; checkbox marcado; 1 senha nova; as duas provam a nova; re-login. |
| **Iguais→diferentes** | Confirma 1 atual; checkbox desmarcado; 2 senhas novas; login com a nova admin + unlock com a nova mestra. |
| **Diferentes→iguais** | Confirma 2 atuais; checkbox marcado; 1 senha nova; as duas provam a nova; re-login. |
| **Diferentes→diferentes** | Confirma 2 atuais; checkbox desmarcado; 2 senhas novas; ambas provam a nova. |

Comuns a todos: nenhum caminho de troca de mestra prossegue com
`encrypted_profiles`; backup verificado antes do rekey; falha parcial avisa
que o admin já mudou; 401 de prova nunca abre “Sessão expirada”; em estado
divergente, **as duas senhas atuais são exigidas em todos os caminhos**,
inclusive “só admin”/“só mestra”.

Setup: com `archives.manager + archives.real` maior que 0, mostra a copy de
§4.4 (“Perfis criptografados detectados — a migração de chaves anteriores
deve ser feita.”) e não cria/troca a mestra; `admin_reset` (só hash) e o
restore continuam disponíveis.

Gates: `pytest tests/test_ui_static.py tests/test_vault_api.py
tests/test_meta_v3.py`, `ruff check`, `node --check` em cada `ui/**/*.js`
tocado.

**Resultado (2026-11-03):** `112 passed` nos três arquivos de teste;
suíte completa também verde; `ruff check` limpo; ESM gate (`node --check` de
todos os `ui/**/*.js`) verde.

## 10. Fora de escopo — recuperação via CLI (objetivo macro)

> **NÃO IMPLEMENTAR AGORA.** Registro de intenção do dono; não entra nas
> fases 0–3 nem no aceite desta entrega.

Cenário: a pessoa perdeu os arquivos de configuração (`vault.json`/`.env`),
mas ainda tem perfis `.aes` no disco. A CLI deve oferecer uma tentativa de
**recriar a MESMA senha mestra**, provando-a contra um perfil cifrado.

Desenho macro:

| Item | Direção |
|---|---|
| Oráculo | abrir um `.aes` (decrypt check em streaming). Já existe `pwm/vault.py::key_opens_any_archive` (`:291`) — não materializa plaintext. |
| Derivação sem `vault.json` | o salt (16 B) está no header PWM2 de cada `.aes`; as **iterações** não estão — recuperar do backup ou assumir o default e tratar falha como tentativa. |
| Rate limit | **3 tentativas por hora**; ledger de tentativas em um arquivo auxiliar (“wrapper”) ao lado dos dados. |
| Lockout | **3 falhas** no período bloqueiam novas tentativas até o próximo intervalo. |
| Recuperação | sucesso → recriar config/vault com a mesma mestra; falha → mensagem honesta, sem apagar nada. |

Perguntas abertas (não decididas):

1. Onde vive o ledger (arquivo do cofre, XDG, ao lado dos `.aes`?) e como
   sobrevive a cópia/restore.
2. Relógio e janela: “3 por hora” móvel ou por hora cheia; reset manual.
3. Iterações antigas: tentar uma lista de valores ou exigir o backup.
4. Qual perfil testar (menor? mais recente?) e como lidar com `.aes`
   corrompido — o oráculo não pode dar falso negativo.
5. Threat model: rate limit no CLI **não** impede ataque offline com cópia
   dos arquivos; o limite é dissuasão operacional, não segurança cripto.
6. Evitar lockout permanente quando o usuário erra 3 vezes e a máquina fica
   semanas parada.
