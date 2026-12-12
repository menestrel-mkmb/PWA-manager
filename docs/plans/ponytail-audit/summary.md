# Auditoria ponytail — repositório completo

> Data: 2026-10-28 · Escopo: repositório inteiro (`pwm/`, `adapter/`, `ui/`,
> `scripts/`, `systemd/`, `tests/`, `docs/reference`) · Modo: somente leitura —
> nenhum código foi alterado · Baseline: **755 testes passam**, `ruff check .`
> limpo; `mypy` não foi executado nesta auditoria (gate do repo, não medido).
> Correções: Must fix e Should fix **implementados** na branch
> `misc/audit-security` — ver [must-fix.md](must-fix.md) §6 e
> [should-fix.md](should-fix.md) §6 (commits por fase). Nice to have continuam
> propostos.

---

## 0. O que este repositório faz e carga assumida

Gerenciador de PWAs do Firefox (`firefoxpwa`) para **um usuário Linux**.
Criptografa perfis de navegador em repouso, reconcilia quais PWAs devem estar
abertos/fechados e publica o catálogo do firefoxpwa. Três camadas: `pwm/`
(domínio), `adapter/` (FastAPI em `127.0.0.1`, um worker) e `ui/` (Vue 3 + Pinia,
sem build). Não há servidor remoto, multi-tenant ou fluxo de dinheiro.

Carga assumida: **um** serviço `systemd --user`, `uvicorn --workers 1`, ~90
perfis, poucas abas concorrentes, tudo em disco local. Os riscos de escala abaixo
são medidos nessa carga, não em servidor compartilhado.

---

## 1. Método e o que foi lido

- **Mapa:** `pyproject.toml`, `systemd/pwa-manager.service`,
  `docs/reference/README.md`, `architecture.md`, `runtime.md`, `operations.md`,
  `scripts/install-service.sh` (até a linha ~420), `dev.sh`, `smoke-test.sh`.
  Não existe `README.md` na raiz.
- **Leitura completa:** `pwm/{crypto,vault,session,db,effective,meta,addons,
  policy,merge,sync,scripts,userjs,desktop,catalog,profiles,profiles_io,
  external,oplock,config,security,recovery,warmup}.py`, `adapter/main.py`,
  `adapter/{dependencies,session_store,warmup}.py` e todas as rotas de
  `adapter/routes/`.
- **UI:** `index.html`, `app.js`, `lib/{api,pwa-manager,crypto}.js`,
  `stores/{auth,dashboard}.js`, trechos de `SetupView` e
  `ChangePasswordWizard`. Grep de `innerHTML`/`v-html`/`insertAdjacentHTML`:
  nenhum; links externos só com `rel="noopener"`.
- **Greps:** símbolos sem referência, `subprocess`/`shell=True` (nenhum),
  comentários `shortcut:`/`ponytail:` (**nenhum** — nada foi tratado como
  decisão por essa regra), envs `PWM_*`.
- **Testes:** `pytest -q` (755 passed), `ruff check .` (clean). Não revisei
  individualmente os 755 testes; ver "Não verificado".

---

## 2. Placar

| Severidade | Qtde | IDs |
| :--- | :---: | :--- |
| Must fix | 7 | PA-01 … PA-07 |
| Should fix | 6 | PA-08 … PA-13 |
| Nice to have | 4 | PA-14 … PA-17 |

---

## 3. Must fix

### PA-01 — Troca da senha de admin é ignorada até reiniciar · `pwm/config.py:40,55-84`, `adapter/routes/vault.py:246-260`

- **O que é:** `load_dotenv(ENV_FILE)` copia `ADMIN_PASSWORD_HASH` para
  `os.environ` no import. `Settings` lê env antes do arquivo `.env`.
  `overwrite_admin_hash()` regrava o arquivo e limpa o cache, mas não atualiza o
  ambiente.
- **Problema:** depois da troca, `get_settings().admin_password_hash` continua
  devolvendo o hash antigo (reproduzido). A senha nova recebe 401 e a antiga
  continua válida até o processo reiniciar. O teste atual
  (`test_admin_password_change`) não pega porque o fixture apaga
  `ADMIN_PASSWORD_HASH` do ambiente. No wizard "trocar as duas", o usuário é
  forçado a relogar e não consegue usar a senha nova.
- **Correção:** em `_persist_admin_hash`, atualizar
  `os.environ["ADMIN_PASSWORD_HASH"] = hashed` antes do `cache_clear()`.
  Opcional: parar de exportar o `.env` para `os.environ` (remover
  `load_dotenv`); o `Settings(_env_file=...)` já lê o arquivo.
- **Se pular:** toda troca de senha de admin falha silenciosamente no processo
  atual e a credencial antiga permanece válida — o oposto do que a UI informa.

### PA-02 — `vault.json` ilegível é sobrescrito e perde o único salt do DB cifrado · `pwm/vault.py:65-75,113-135`

- **O que é:** `load_vault()` devolve `None` tanto para "arquivo ausente" quanto
  para "ilegível/JSON inválido". `load_or_create_vault()` então cria um salt
  novo; a guarda de `.aes` só protege quando existem archives.
- **Problema:** com DB SQLCipher, zero `.aes` (estado normal após ciclo de senha
  ou restore) e `vault.json` truncado/sem permissão, a próxima chamada
  (`crypto-params`, `pwm init`, `pwm lock`) substitui o arquivo por um salt novo.
  A `db_key` deriva do salt perdido e o DB fica inabrível. Reproduzido:
  vault malformado → `load_or_create_vault()` regrava; a chave correta deixa de
  abrir o DB.
- **Correção:** distinguir ausente de ilegível. Se o caminho existe e o parse
  falhou, levantar `VaultMissingError`; se `db.db_file_encrypted()`, recusar
  criar salt novo. Mapear o erro para 409 em `crypto-params`/`setup/initialize`
  (mensagem genérica `VAULT_MISSING`).
- **Se pular:** um problema transitório de disco/permissão durante a recuperação
  transforma um cofre recuperável em perda permanente do DB.

### PA-03 — Unlock aceita qualquer chave sem sentinel e envenena o sentinel · `adapter/routes/auth.py:190-196`

- **O que é:** o ramo `elif body.confirmed` só prova a chave contra arquivos
  `.aes`. Com zero archives, chama `create_sentinel(aes_key)` para quaisquer 32
  bytes postados. O DB nunca é consultado.
- **Problema:** estado: sentinel ausente, 0 `.aes`, DB SQLCipher presente (por
  exemplo após remover `key-sentinel.aes` seguindo o runbook). Um erro de
  digitação na senha mestre recebe 204, a chave errada entra na RAM, o warm-up
  engole a falha do DB e um sentinel com a chave errada é gravado. A senha
  correta passa a receber 401 até alguém apagar o sentinel à mão.
- **Correção:** no caminho sem sentinel, quando `db.db_file_encrypted()`, exigir
  `db.key_opens_database(db.derive_db_key(aes_key))` antes de criar o sentinel
  (o helper já existe e já é usado em `_key_is_replaceable`).
- **Se pular:** um erro de digitação tranca o usuário para fora da própria
  instalação e uma chave errada é temporariamente confiada.

### PA-04 — Metadados são selados com uma chave que o `lock_all` acabou de recusar · `pwm/meta.py:246-292`, `adapter/routes/actions.py:294`, `adapter/main.py:155`, `pwm/cli.py:611`

- **O que é:** `lock_all()` valida a chave contra sentinel/archives e devolve
  `failed=[{"id":"vault_key"}]` em divergência. Os três call sites chamam
  `meta.seal_all(key)` incondicionalmente. `seal_all` deriva `meta_key` dessa
  chave e apaga o plaintext depois de cifrar.
- **Problema:** uma sessão velha (PA-05) ou chave errada no shutdown sela config,
  envelopes e backups de add-on sob uma chave que ninguém vai derivar de novo.
  O `.aes` fica, o plaintext some e o próximo unlock com a senha correta falha no
  unseal. `config.*` é regenerável; envelopes e backups de add-on não.
- **Correção:** validar a chave dentro de `seal_all` com
  `assert_key_matches_archives(vault_key)`; em divergência, devolver
  `failed=[{"id":"vault_key"}]` sem selar (mesma assinatura, callers já tratam).
- **Se pular:** uma única chave errada/velha apaga metadados em claro e guarda a
  única cópia sob uma chave morta.

### PA-05 — Troca da senha mestra limpa só a sessão atual; outras abas mantêm a chave antiga · `adapter/routes/vault.py:320-326`, `adapter/session_store.py:44-56`

- **O que é:** `run_password_switch` conclui e o código chama
  `store.wipe(session_id)` — apenas a sessão que rodou o wizard. Outras sessões
  do mesmo processo guardam a chave AES até o TTL de 15 min. O shutdown usa
  `store.any_key()`, que devolve a primeira entrada arbitrária.
- **Problema:** depois da troca, uma aba antiga continua com chave funcional. No
  shutdown, `any_key()` pode devolver a chave velha; `lock_all` aborta e
  `seal_all` sela os metadados com ela (PA-04). O runbook diz que a sessão
  anterior morre; só uma morre.
- **Correção:** chamar `store.wipe()` (todas) ao concluir a troca. Com isso a
  pré-condição de PA-04 deixa de existir; nenhuma mudança extra em `any_key` é
  necessária.
- **Se pular:** "trocar a senha mestra" não encerra as outras sessões, e o lock
  de emergência no shutdown pode virar no-op + corrupção de metadados.

### PA-06 — Restore lê o bundle inteiro na RAM · `adapter/routes/setup.py:96,147`

- **O que é:** `/setup/inspect` e `/setup/restore-backup` fazem
  `data = await bundle.read()` e depois `src.write_bytes(data)`. O bundle contém
  os `.aes` de perfil, os maiores arquivos do produto.
- **Problema:** com `MemoryMax=512M`, um backup real de alguns GB precisa dos
  bytes duas vezes (buffer do UploadFile + arquivo temporário) e o serviço é
  morto por OOM. É o caminho de recuperação de desastre, exatamente quando o
  usuário não pode perder a aplicação. Nenhum teste cobre upload grande.
- **Correção:** gravar o upload em streaming (`bundle.read(1 << 20)` em loop, ou
  `shutil.copyfileobj` em `to_thread`) num helper único usado pelas duas rotas.
- **Se pular:** restaurar um backup realista mata o serviço em vez de restaurar.

### PA-07 — O instalador nunca reinicia o serviço; upgrade continua rodando o código antigo · `scripts/install-service.sh:379`

- **O que é:** depois do `pip install`, o script roda
  `systemctl --user disable` (remove o symlink, não para a unit) e
  `systemctl --user enable --now` (`start` é no-op se já está ativo). Não há
  `restart` nem `stop`.
- **Problema:** o wheel novo está no disco, o processo antigo continua servindo.
  O healthcheck `is-active` passa e o instalador reporta sucesso. Reproduzível em
  todo upgrade: nada muda até reboot/restart manual.
- **Correção:** `systemctl --user enable pwa-manager.service` seguido de
  `systemctl --user restart pwa-manager.service` (restart inicia se estiver
  parado). Atualizar `tests/test_enable_on_boot.py`, que hoje procura a string
  `enable --now`.
- **Se pular:** todo upgrade é um no-op silencioso, pior que um upgrade que falha
  visivelmente.

---

## 4. Should fix

### PA-08 — UI carrega Vue/Pinia/Bootstrap de CDN público, sem SRI nem CSP · `ui/index.html:8-22`

- **O que é:** o import map aponta para `unpkg.com` e os estilos para
  `jsdelivr.net`; não há cópia local nem build. O `--offline` cobre só o pip.
- **Problema:** em máquina sem rede a aplicação é uma página em branco, embora o
  install offline seja anunciado. E a página que recebe a senha mestra executa
  código buscado de terceiros a cada load; comprometimento de CDN/MITM lê a
  senha e a chave derivada.
- **Correção:** vendorizar os quatro arquivos ESM/CSS em `ui/vendor/` e apontar
  o import map para eles. Mesmos arquivos em dev e prod.
- **Se pular:** uma ferramenta "offline-first" depende da internet para abrir, e
  o campo de senha é controlado por uma origem remota.

### PA-09 — Login sem rate limit nem atraso · `adapter/routes/auth.py:115-135`

- **O que é:** `POST /auth/login` roda `bcrypt.checkpw` e devolve 401 na hora;
  sem contador nem backoff. O bind é loopback, então qualquer usuário/processo
  local alcança a porta.
- **Problema:** em máquina compartilhada, outro usuário pode fazer brute-force
  da senha de admin. Como o onboarding padrão usa uma senha única (admin +
  mestra), um acerto mais o salt público entrega a chave do cofre. O mínimo do
  servidor é 8 (`PasswordBody`), menor que o 10 da UI.
- **Correção:** contador pequeno em RAM por processo (ex.: 5 falhas → atraso
  exponencial) e alinhar o mínimo ao da UI. Sem persistência num serviço
  single-user.
- **Se pular:** o único portão online do cofre não tem throttle.

### PA-10 — Config vivo é escrito sem atomicidade e fora do `profile_ops` · `pwm/merge.py:131-133`, `adapter/routes/system.py:120-134`

- **O que é:** `publish_config()` faz `shutil.copy2(out, live)`;
  `_sync_live_config()` faz `LIVE_CONFIG_PATH.write_text(...)`. Nenhum pega o
  lock de perfis, enquanto `meta.seal_all()` move os mesmos arquivos para
  `.aes` sob esse lock.
- **Problema:** crash/queda de energia no meio do copy deixa
  `~/.config/pwa-manager/config.json` truncado, que o firefoxpwa lê. Um lock
  concorrente a um toggle pode selar a versão antiga e apagar o plaintext novo
  (a checagem `aes.exists()` acontece só antes de cifrar), ou fazer o copy falhar
  com `FileNotFoundError` e devolver 500 depois de o DB já ter mudado.
  `config_drift` torna recuperável, mas a janela existe.
- **Correção:** usar o padrão atômico tmp+replace que já existe para o snapshot e
  envolver `publish_config`/`_sync_live_config` em `profile_ops()` (ordem
  documentada `profile_ops → get_connection`).
- **Se pular:** um logout normal correndo com um toggle normal pode perder a
  config viva até um sync manual.

### PA-11 — Senha acima de 72 bytes derruba bcrypt com HTTP 500 · `adapter/routes/setup.py:171-173`, `adapter/routes/vault.py:100-102`, `pwm/cli.py:280-286`

- **O que é:** os models limitam a 72 **caracteres**, não bytes.
  `bcrypt.hashpw` levanta `ValueError` acima de 72 bytes (verificado).
  `_check_admin_password` captura; os caminhos de hash não.
- **Problema:** uma senha de 30 caracteres com emoji (120 bytes) passa na UI e
  no pydantic, e `/setup/initialize`, `/vault/admin-password` e `pwm init`
  falham com 500/traceback. O usuário vê erro de servidor sem explicação no
  onboarding.
- **Correção:** validar `len(value.encode("utf-8")) <= 72` no model
  compartilhado/`overwrite_admin_hash` e devolver 400 com mensagem clara.
- **Se pular:** uma senha forte legítima pode impedir o first-run.

### PA-12 — Restore de bundle com salt diferente sobrescreve o vault local e pode isolar o DB · `pwm/vault.py:967-1013`, `adapter/routes/setup.py:125`

- **O que é:** a rota HTTP chama `import_bundle(..., confirm=True)`
  incondicionalmente; a guarda de salt divergente é pulada. O bundle contém
  `vault.json`, mas nunca o DB SQLCipher.
- **Problema:** numa instalação existente com DB cifrado e 0 `.aes`, um bundle
  plaintext de outra instalação sobrescreve o salt local. A UI avisa do salt,
  mas deixa passar. O DB local passa a precisar do salt antigo que acabou de ser
  substituído. A CLI tem confirmação para exatamente isso; a rota web não.
- **Correção:** antes de extrair, copiar o `vault.json` local para um backup
  datado e recusar (ou exigir um campo `confirmed` explícito) quando
  `db_file_encrypted()` e a chave postada não abrir o DB local.
- **Se pular:** um "restaurar meu backup" normal pode inutilizar um DB saudável
  sem rollback automático.

### PA-13 — Backups de add-on e de `user.js` crescem sem limite · `pwm/addons.py:534-575`, `pwm/profiles.py:41-46`

- **O que é:** cada import de add-on copia o store inteiro para uma pasta
  timestamped; cada apply de script copia o `user.js` inteiro para `.backups`.
  Não há retenção (`HISTORY_LIMIT=20` limita só o JSON de estado).
- **Problema:** um store de 20 MB importado 50 vezes vira 1 GB de backups,
  selado e incluído no bundle de resgate. Backups de `user.js` entram em cada
  `.aes` de perfil, então os archives também crescem. Nada apaga.
- **Correção:** manter os últimos N (ex.: 5) por addon/perfil e gravar backup de
  `user.js` só quando o conteúdo realmente mudou (o código já detecta no-op).
- **Se pular:** disco e tamanho de backup crescem para sempre com uso normal.

---

## 5. Nice to have

### PA-14 — Cerca de 200 linhas são só de teste ou não têm chamador · `pwm/session.py:67,91,182,297,622`, `pwm/warmup.py:29`, `pwm/desktop.py:58`, `pwm/addons.py:1312`

- **O que é:** `secure_lock` e `restore_profiles` não têm chamador de produção
  (só testes); `_pack_profile`/`_unpack_profile` são helpers de teste enquanto a
  produção usa as variantes streaming; `_verify_pack`, `warmup_pending`,
  `desktop_path` e `xpi_cache_path` não têm chamador nenhum.
- **Problema:** código morto esconde o contrato real. Em especial, `secure_lock`
  é a única função que sela o namespace do manager e ninguém a chama — não dá
  para saber se `data/profiles/` deveria ser cifrado no lock.
- **Correção:** mover helpers para `tests/`, apagar as funções sem uso e
  documentar (ou apagar) o ciclo do namespace do manager.
- **Se pular:** o próximo mantenedor "corrige" um ramo que nunca executa e não
  vê o que executa.

### PA-15 — `/status` e `/effective/state` fazem I/O síncrono no event loop · `adapter/routes/system.py:412-434`, `pwm/effective.py:810-916`

- **O que é:** ambos são `async def` mas chamam `get_pending()`,
  `compute_effective_state()`, `is_profile_in_use()` (flock + scan de `/proc`),
  `plan_actions()` e `find_desktop()` direto. A UI faz polling de `/status` a
  cada 2,5 s durante um apply.
- **Problema:** com 90 perfis e disco lento, cada poll bloqueia o loop que
  também precisa emitir heartbeat SSE a cada 0,5 s. O apply em si está
  corretamente numa thread; o stream pode travar.
- **Correção:** envolver os dois handlers em `await asyncio.to_thread(...)`,
  como as outras rotas pesadas já fazem.
- **Se pular:** o progresso congela sob carga e a UI parece travada.

### PA-16 — Sem README na raiz · raiz do repositório

- **O que é:** existem `cmds.txt` e um ótimo `docs/reference/`, mas nenhum
  `README.md` no topo.
- **Problema:** um mantenedor novo vê 30 módulos, 46 planos e uma unit systemd
  antes de saber o que é o produto, como rodar, ou que `firefoxpwa` é
  obrigatório. A própria auditoria teve de reconstruir isso de
  `docs/reference/architecture.md`.
- **Correção:** README de ~30 linhas: um parágrafo, install, `./scripts/dev.sh`,
  comando de teste, link para `docs/reference/`.
- **Se pular:** o onboarding continua caro e os docs são lidos na ordem errada.

### PA-17 — Rollback de add-on confia no `ts` e devolve 500 em backup vazio · `pwm/addons.py:1053-1076`

- **O que é:** `chosen = root / to` com `to` vindo da API/CLI, sem checagem de
  contenção, e `candidates[-1]` sem checar lista vazia.
- **Problema:** `ts="../../.."` escapa da raiz de backups do add-on; diretório
  vazio levanta `IndexError` (500). `restore_backup` depois confia em cada
  `manifest["path"]` ao escrever no perfil. Exige manifest craftado para escrever
  fora, então o impacto é baixo, mas é entrada de usuário chegando a caminhos.
- **Correção:** validar `ts` com regex estrita, exigir
  `chosen.resolve().is_relative_to(root.resolve())`, levantar `AddonError` sem
  candidato e validar os paths do manifest do mesmo jeito.
- **Se pular:** um typo vira 500 e um backup editado à mão pode escrever fora do
  perfil.

---

## 6. Veredito

O desenho é cuidadoso e a suíte de testes é real. Na auditoria, dois caminhos
podiam perder o material que torna os dados legíveis (PA-01/PA-02), um selava
metadados sob uma chave morta (PA-04) e um upgrade normal nunca carregava o
código novo (PA-07). **Todos os Must e Should foram corrigidos** na branch
`misc/audit-security`, com teste de regressão por fase; os Nice continuam como
dívida consciente. Nenhuma correção exigiu camada ou dependência nova.

**Lean: −200 linhas, −0 dependências possíveis.** As 13 dependências de runtime
são usadas; o código morto está concentrado em helpers de teste e numa função de
lock órfã.

---

## 7. Não verificado

- O codec binário de add-ons foi lido, mas não validado contra stores reais do
  Firefox (snappy/structured clone).
- Os componentes Vue foram varridos por XSS/auth, não revisados linha a linha.
- Os 46 arquivos históricos de `docs/plans/` não foram lidos.
- O restante de `scripts/install-service.sh` (após ~linha 420) e os
  `validate_phase*.sh` não foram auditados a fundo.
- O comportamento real do hardening do systemd na distro alvo
  (`MemoryDenyWriteExecute`, `ProtectHome`, `ReadWritePaths`).
- Cada um dos 755 testes individualmente (a suíte foi executada, não revisada).
- `mypy pwm adapter` não foi executado nesta auditoria.
