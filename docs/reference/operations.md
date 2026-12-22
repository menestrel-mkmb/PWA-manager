# Operações — troubleshooting

Runbook executável. Cada procedimento abaixo é executável via CLI/journalctl; comandos assumem o shim `~/.local/bin/pwm` (produção) ou `.venv/bin/pwm` (dev).

## Backup e troca de máquina

**O que salvar** (produção; com o serviço **parado** para DB/WAL e apply em curso):

| Pasta | Conteúdo | Sensibilidade |
|---|---|---|
| `~/.local/share/pwa-manager/` | Tudo do PWM: `persona_manager.db` (+WAL — **SQLCipher**, abre só com a `db_key` derivada da senha), `vault.json`, `key-sentinel.aes`, `profiles/*.aes` (cópia manager), `real-profiles/*.aes` (perfis reais), `backups/` (DBs cipher + órfãos `.aes` + `addon-store/<pid>/<aid>/<ts>/` **ou `<ts>.tar.aes` selados**), `addon-envelopes/` (`.json` ou **`.json.aes` selados**), `addon-state.json`, `addon-install.json`, `addon-policy.json` (idem — **selados quando o último ciclo foi lock**), `policy-backups/` (idem), `addon-xpi/`, `config.complete/last_valid.json` (idem) | exceto `pwm.log` (plaintext permanente, sem labels — v3 D6) |
| `~/.config/pwa-manager/.env` (0600) | `ADMIN_PASSWORD_HASH` | preserva a senha admin |
| `~/.config/pwa-manager/config.json` | config viva (espelho) — **ou `config.json.aes` quando selada** (v3) | recuperável |
| `~/.local/share/firefoxpwa/` (+ Flatpak) | runtime: `config.json`, perfis, `template/`, `runtime/distribution/policies.json` | exigido pelo firefoxpwa |
| `~/.local/share/applications/FFPWA-*.desktop` | launchers | — |

**A senha mestra não é salva** — por projeto, não existe em disco; o backup contém `vault.json` (salt/KDF) + `key-sentinel.aes` + `.aes`, e a chave nasce da senha (que vive só na cabeça do dono). **Nota v3 (selo dos metadados)**: envelopes, diários, snapshots e a config viva podem estar SELADOS no backup (`<nome>.aes` / `<ts>.tar.aes`) — colar as pastas com eles é válido: o primeiro unlock com a senha de origem desela tudo automaticamente (o estado do selo é o filesystem, não o banco).

**Máquina nova — ordem correta**:

```bash
systemctl --user stop pwa-manager.service
# 1. cole as pastas do backup nos destinos
# 2. instale o serviço (installer executa `pwm init`, que vê o estado restaurado)
# 3. primeiro login: unlock exige a senha mestra de ORIGEM (sentinela do backup
#    valida) — senha nova/diferente → 401 explícito, nada avança
```

**Fluxo catastrófico** (SO morto, Live USB, rsync de HD): colar as pastas e seguir o mesmo caminho — o `pwm init` bloqueia (`exit 1`) se existirem `.aes` sem `vault.json`/sentinela (backup parcial), instruindo a restauração dos dois arquivos antes. Nunca adianta criar cofre novo sob `.aes`.

**Export estruturado** (`pwm vault export [dest] [--plaintext]`): bundle com `manifest.json` (`{aes_manager, aes_real, salt_fp, sentinel}`), `vault.json`, `scripts.json`, envelopes (`addons/*.json`, em claro — leitura pós-unlock), README. `--plaintext` (fluxo otimista) recusa com `.aes>0` (exit 1); export padrão permite estado misto com contagem — legível só com a senha de origem. **v3**: o export passa pelo gate `_ensure_db_key()` (pede a senha mestre em TTY ou usa `PWM_INIT_MASTER_PASSWORD`) — desela metadados, inclui envelopes+scripts no bundle e re-sela o que deselou ao sair do processo; **sem chave e com metadado selado → exit 1 honesto**. `pwm vault import [src] [--yes]` reporta contagens e exige confirmação quando o `salt_fp` diverge do vault local; envelopes extraídos aterrissam em `addon-envelopes/` (inventário do selo — o lock seguinte os cobre); com salt divergente confirmado o re-selo do atexit é cancelado (plaintext fica para o lock seguinte, que já sela com a chave importada).

**Troca de senha (ciclo v3 — mestra e administrador)**: dois caminhos com o MESMO motor para a mestra (`run_password_switch`, fases decrypt → **rekey do SQLCipher** → reconfirm — **SEM re-encrypt de perfis**; ciclo v2 do plano `docs/plans/change-master-password-cycle.md` §10) e o MESMO **saga com backup forçado**. Modelo de **duas senhas** (plano `docs/plans/change-master-password-cycle-v3.md` §4): a de **administrador** (login, bcrypt no `.env` 0600) e a **mestra** (cofre, sentinel + SQLCipher); a checagem "é replicada?" é do CLIENTE — a mestra é provada no sentinel e o MESMO string no bcrypt do admin: passou nas duas = replicadas (1 prova vale pelas duas); falhou no admin = divergentes e as **DUAS** atuais são obrigatórias em **qualquer** caminho, inclusive "só admin". O caminho principal sempre grava o PAR (checkbox "mesma senha" → 1 ou 2 senhas novas); **"só admin"** é atalho separado, instantâneo e sem saga (toca só o hash; D-c). A execução no caminho principal é **admin primeiro** (a mestra invalida a sessão):

- **UI (recomendado)**: login → **Configuração → Trocar senhas** → wizard (`ChangePasswordWizard`): **Senhas atuais** (mestra → sentinel; replicada = o MESMO string passa no bcrypt do admin; divergente = pede a senha de admin e as **DUAS** são obrigatórias em qualquer caminho) → **Continuar** (par novo) ou **Trocar só a senha de administrador** (atalho instantâneo, sem saga) → **Backup** (só quando a mestra entra; personas+scripts → `data/backups/pre-switch-<ts>/`) → **Verificar** (sha256 + contagens) → **Nova(s) senha(s)** no mesmo formulário do setup (`PasswordPairFields`): checkbox "mesma senha" reflete o estado atual (replicadas → marcado; divergentes → desmarcado) e 1 ou 2 pares; aviso ao unificar/separar; SSE com **fases ao vivo** → **Conclusão** (mestra: `reauth_required`; admin-only: sessões continuam válidas). O 401 das provas de senha é **senha errada no wizard**, não "Sessão expirada" (o modal só abre para `/status`, `/backup` e `/verify-backup`). Pré-condições exibidas (`encrypted_profiles`, `profiles_in_use`, `pending`, `no_sentinel`, `db_migration`, `meta_conflict`); retomada automática se uma troca anterior parou (S9): em `stage=reconfirm` informe a senha ATUAL (a nova já está aplicada). Bloqueado por `encrypted_profiles`? O painel mostra os **2 botões de remediação** (§11 do plano v3 — **sem CLI e sem console**): **"Descriptografar tudo"** (habilitado só com site selado: `POST /personas/enable-all` + reconcile via SSE — ativa todas as personas e libera todos os sites, pré-requisito da troca) e **"Restaurar AES legados"** (habilitado só com os sites já descriptografados: `POST /actions/restore {all:true}` — consome os `.aes` restantes do namespace manager); a ordem A → B evita re-selo no meio do caminho.

**Matriz do wizard (UI)**:

| Estado atual | Provas | Caminho principal | Atalho "só admin" |
|---|---|---|---|
| Replicadas | 1 | checkbox marcado → 1 senha nova (iguais); desmarcado → 2 (diferentes) | 1 prova, re-hash do admin |
| Divergentes | 2 | checkbox desmarcado → 2 senhas novas (diferentes); marcado → 1 (unifica as duas) | **2 provas**, re-hash do admin |

**Setup com `.aes`**: `archives.manager + archives.real > 0` → "Perfis criptografados detectados — a migração de chaves anteriores deve ser feita."; a criação da mestra fica **bloqueada**; `admin_reset` (só hash) continua com aviso e o restore segue disponível.

- **CLI**: `pwm vault change-master-password` — "Senha mestra (atual)" (sentinel) → "Senha de administrador (atual)" (bcrypt) → [senha única = AS DUAS | menu 1/2/3] → mestra: backup (imprime **metade A** do código de autorização) → verificação (imprime **metade B**) → código A+B digitado unido → nova(s) senha(s) com teste de força → execução (admin re-hash, depois troca em fases); ao fim, **reinicie o serviço** (`systemctl --user restart pwa-manager`) e relogue. Retomável (reexecutar retoma do primeiro estágio incompleto).

Precondições (mestra — fonte única `pwm.vault.switch_precondition`): **nenhum perfil criptografado (`encrypted_profiles` — qualquer `.aes` em `real-profiles/`/`profiles/` bloqueia, inclusive retomadas; o REMÉDIO é o restore, que agora CONSUME o `.aes` após extração conferida — §10.3 do plano v3 —, e a UI expõe os 2 botões de remediação no próprio painel de bloqueio — §11.2, com flags do bloco `remediation` do status)**, nenhum perfil em uso, `pwm pending` vazio, sem reconciliação pendente, sentinel presente, **sem conflito de selo D4 não resolvido** (plaintext e `.aes` do mesmo metadado coexistindo — resolva desbloqueando o cofre antes). A troca de admin não exige precondição de cofre (não toca nele).

**Depois da troca (ciclo v2, decisão do dono)**: DB e sentinela ficam sob a chave nova; **os perfis NÃO são re-cifrados** — seguem desbloqueados (ciclo fresh-start pós-first-run): após o re-login, todas as personas ativas e perfis abertos. O lock normal re-sela tudo com a chave nova quando o dono quiser (o selo dos metadados deriva da vault key).

**Falha no meio da troca** (crash na decrypt/rekey/reconfirm — todas retomáveis com 0 `.aes`): a saga retoma do estágio gravado; para desastre total, restaure personas/scripts do backup pré-troca (`data/backups/pre-switch-*`) com `pwm persona import` + `pwm script import`. O backup pré-troca é a rede de segurança por projeto: sem ele a troca nem começa.

**Ciclo de vida da store de persona** (§10.6 do plano v3): `data/profiles/<id>/` (dir plaintext) e `data/profiles/<id>.aes` (selo) são estados excludentes — **nunca coexistem em repouso**. Symetria dos dois namespaces: lock (`archive_profile`/`lock_all`) empacota o dir → cifra com PROVA → apaga o dir; restore (`restore_profile`/`unlock_profile`) decifra o `.aes` → extrai com conferência de manifesto → **apaga o `.aes`** (F11-D2 — a extração conferida CONSUME o selo; falha na extração o preserva, I3). Nunca apague um `.aes` à mão: é a única cópia quando o dir não existe (guarda I3), e deletá-lo vira anomalia `missing_profile` no sync.

## Sistema não inicia após atualização

O gate `pwm recovery --full-scan --strict` (ExecStartPre #2) bloqueia o start quando a integridade do DB falha; anomalias normais não bloqueiam — vão para a UI. **FS-mode (Fase 2)**: com o DB em repouso CIPHER e sem chave, o recovery sai honesto (`fs_mode: true`, `db_ok: null`) e NÃO aborta — a conclusão roda pós-unlock. **First-run (web)**: DB ausente sem cofre também é honesto (`db verify-integrity` adia com exit 0 "First-run pending") — se o serviço falhar num fresh recém-instalado com "quick_check: missing", o código está velho: `systemctl --user reset-failed pwa-manager.service` e re-execute o instalador (repipa o venv).

```bash
journalctl --user -u pwa-manager.service -n 50        # motivo exato
pwm db verify-integrity                              # ok / quick_check / fk_violations (FS-mode → exit 0 "pós-unlock")
pwm db rebuild-from-snapshot data/config.last_valid.json   # ou config.complete.json
systemctl --user restart pwa-manager.service
```

Perfis `.aes` permanecem intactos: metadados são reconstruídos, payload só existe em `.aes`. Nota Fase 2/v3: o comando toca o DB cifrado → o gate `_ensure_db_key()` pede a senha mestra em TTY (**e desela o inventário de metadados — incl. o snapshot `config.last_valid.json.aes` selado** — re-selando ao sair; com `PWM_INIT_MASTER_PASSWORD` no ambiente, sem prompt).

## Servidor não sobe: `deps-check` falhou

O 1º ExecStartPre é `pwm deps-check`: aborta o start sem o binário `firefoxpwa` no PATH (o serviço subiria, mas Sync/Apply virariam no-op silencioso).

```bash
journalctl --user -u pwa-manager -n 50 | grep -i firefoxpwa
command -v firefoxpwa
pwm deps-check                                       # exit 1 = ausente
```

Correção: instalar PWAsForFirefox (https://pwasforfirefox.filips.si/installation — binário + extensão + wizard de runtime) **ou**, deliberadamente (dev): `Environment=PWM_SKIP_DEP_FIREFOXPWA=1` na unit. Sintomas correlatos: `scripts/smoke-test.sh` falhando em "firefoxpwa ausente"; banner vermelho no Dashboard (`firefoxpwa_ok`).

## Escrita bloqueada em store externo do host

A guarda de `pwm/external.py` recusa escrita nos 4 stores fora de `DATA_DIR` (perfis reais, catálogo, launchers, config viva) quando existe raiz sandbox declarada. O `deps-check` é o hard block: imprime os caminhos resolvidos e exit 1 enquanto nada autorizar.

```bash
pwm deps-check
# na unit, dentro de [Service]:
#   Environment=PWM_EXTERNAL_HOME=%h     # raiz única: resolve os 4 de uma vez
#   Environment=PWM_HOST_STORES=1        # ou authorize os stores do host
systemctl --user daemon-reload && systemctl --user start pwa-manager
```

- CLI fora do systemd: `PWM_HOST_STORES=1 pwm lock` — ou usar o shim `~/.local/bin/pwm`, que já exporta as envs.
- Dev: `scripts/dev.sh` já exporta `PWM_HOST_STORES=1`.
- `PWM_HOST_STORES`/`PWM_EXTERNAL_HOME` são env de processo — **nunca** no `.env` (`Settings` `extra="forbid"` derruba o boot).
- Sobreposição fina por store (`PWM_REAL_PROFILES_DIR`, `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR`, `PWM_LIVE_CONFIG`) **não** substitui a autorização: um path fora da raiz declarada continua barrado.

## Lock falha com "Perfil em uso"

1. Identificar o processo: `lsof +D data/profiles/<id>`
2. Fechar o app associado, ou `pwm lock --force`
3. Deadline: perfis viram `skipped` com motivo `deadline` — rodar o lock novamente com a sessão aberta (`pwm retry`)
4. Verificação pós-operação: `pwm sync`

## UI mostra "Sessão expirada" repetidamente

1. TTL padrão 15 min (`session_ttl_seconds`) — re-login é o fluxo normal
2. Clock do sistema adiantado/atrasado invalida o JWT — `timedatectl`
3. `--workers 1` é obrigatório: múltiplos workers = session stores separados = chave "perdida" (403)
4. Modal ausente? Verificar barramento: `grep -c onSessionExpired ui/lib/api.js`
5. Reinício: `systemctl --user restart pwa-manager.service`

## Loop de recovery

```bash
pwm recovery --full-scan | tee /tmp/manifest.json     # exportar manifesto
pwm resolve --type orphan_archive      --id <id> --action archive
pwm resolve --type unmanaged_decrypted --id <id> --action archive      # pede master password
pwm resolve --type unmanaged_decrypted --id <id> --action import
pwm resolve --type missing_profile     --id <id> --action relink --target <dir-atual>
pwm resolve --type missing_profile     --id <id> --action restore_archive
pwm resolve --type missing_profile     --id <id> --action forget
pwm resolve --type pending_decrypt     --id <id> --action complete    # pede master password
pwm resolve --type pending_decrypt     --id <id> --action discard
pwm resolve --type config_drift                 --action regenerate|restore_snapshot
```

Persistindo após resolução correta → bug confirmado; anexar manifesto no issue.

## Página em branco na UI

1. Hard refresh (`Ctrl+Shift+R`)
2. Console: `Failed to resolve module specifier` = import map desatualizado
3. Validador (dev): `scripts/validate_phase4.sh` (verifica vendor local + fechamento transitivo, sem rede)

## Performance com muitos perfis

1. Baseline: `python scripts/benchmark_phase5.py` — 75 perfis: lock ≈ 4–6 s
2. PBKDF2 domina o custo (~0,06 s/perfil clipado) — CPU-bound
3. Discos lentos afetam pouco

## Serviço não sobe no login/reboot

1. **Target errado** (causa mais comum):

```bash
systemctl --user is-enabled pwa-manager
UNIT="$(systemctl --user show pwa-manager -p FragmentPath --value)"
grep -H '^WantedBy=' "$UNIT"
```

O esperado é `enabled` e `WantedBy=default.target` no arquivo instalado. Se
aparecer `graphical-session.target`, a unit está velha:
`./scripts/install-service.sh`. (`systemctl show -p WantedBy` mistura o
`[Install]` com symlinks antigos; por isso o `grep` no `FragmentPath`.)

2. **Checagem/reparo no login:**

```bash
pwm service enable
systemctl --user status pwa-manager -l
journalctl --user -u pwa-manager -n 50
```

`pwm service enable` faz `daemon-reload`, habilita em `default.target` e
inicia o serviço (idempotente, sem sudo).

3. **Home criptografado (ecryptfs):** o `systemd --user` pode iniciar antes do
   mount e não ler `~/.config/systemd/user`. O autostart
   `~/.config/autostart/pwa-manager.desktop` roda `pwm service enable` no login
   gráfico. Para SSH/TTY, rode o comando manualmente depois do login. Linger
   não resolve esse caso: código e dados estão no home bloqueado.

Falha logo após o start: a primeira linha do log diz a causa.

## `extra fields not permitted` no boot

`Settings` tem `extra="forbid"` e carrega qualquer chave do `.env`. Chave sobrando (ex.: `PWM_PORT` no `.env`) derruba o boot.

```bash
journalctl --user -u pwa-manager -n 20 | grep -i fora
grep -n '=' ~/.config/pwa-manager/.env    # deve conter só ADMIN_PASSWORD_HASH
```

Correção: mover a chave para a unit (`Environment=...`); a porta é lida de `PWM_PORT` — não editar `--port` na unit.

## `Read-only file system` (ReadWritePaths)

`ProtectHome=read-only` nega escrita fora dos furos:

```bash
journalctl --user -u pwa-manager -n 50 | grep -i 'read-only'
grep '^ReadWritePaths=' ~/.config/systemd/user/pwa-manager.service
```

- Comando escreve fora do systemd mas a UI falha → path faltando nos furos `%h` da unit: acrescentar, `daemon-reload`, restart.
- DATA_DIR customizado → furo `%h` não cobre; acrescentar o path.
- Flatpak: furos com prefixo `-` são opcionais (path inexistente não falha a unit).
