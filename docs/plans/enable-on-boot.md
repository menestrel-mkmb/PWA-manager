# Iniciar o PWA Manager no login — estado atual, alvo e plano

**Status:** implementado no branch `feat/enable-on-boot`; deploy local validado
**Data:** 2026-10-27
**Fontes:** `systemd/pwa-manager.service`, `scripts/install-service.sh`, `pwm/cli.py`,
`docs/reference/runtime.md`, `docs/reference/operations.md`, journal do usuário,
commit `fbed168`.

---

## 1. Resumo

O serviço está `enabled`, mas não inicia. Há duas causas independentes:

1. **Target errado.** A unit está em `WantedBy=graphical-session.target`, um alvo
   que o Cinnamon/GNOME não ativa. O `is-enabled` responde `enabled` porque o
   symlink existe, mas o alvo nunca é puxado.
2. **Home criptografado (ecryptfs) + linger.** Com `Linger=yes`, o
   `systemd --user` sobe no boot **antes** de o home ser montado e não enxerga
   `~/.config/systemd/user`. O manager não revarre o diretório depois do mount;
   só um `daemon-reload` posterior resolve.

**Correção proposta:** `WantedBy=default.target`, remover
`After=graphical-session.target`, reabilitar apagando o symlink antigo, instalar
um autostart XDG que roda `pwm service enable` depois do login e criar esse
comando para checagem/reparo. **Sem sudo.**

**Limite aceito:** com o home ecryptfs, boot sem login é impossível enquanto
código, venv, DB e vault estiverem dentro do home. O alvo é **login**.

---

## 2. Definições

| Termo | Significado neste documento |
|---|---|
| **login** | sessão do usuário inicia (gráfica ou SSH/TTY) |
| **boot** | antes de qualquer login |
| **linger** | mantém o `systemd --user` ativo após o logout e o inicia no boot |
| **"iniciar com o usuário"** | iniciar no login, não necessariamente no boot |

O `enable` do systemd cria o vínculo de inicialização automática. O `start`
inicia agora. São operações distintas — o problema atual está no primeiro.

---

## 3. Estado atual

### 3.1 Unit

`systemd/pwa-manager.service` (template renderizado pelo installer):

```ini
[Unit]
Description=PWA Manager v2 - Secure Profile Manager
After=network.target
StartLimitIntervalSec=60
StartLimitBurst=3
After=graphical-session.target

[Service]
Type=simple
...

[Install]
WantedBy=graphical-session.target
```

Pontos relevantes:

- O comentário do próprio arquivo (linha 13) diz `WantedBy=default.target`,
  contradizendo o `[Install]` real.
- `After=graphical-session.target` foi adicionado no commit `fbed168`
  (13/10/2026) junto com a troca do target.
- O commit aplicou a ressalva da pesquisa ("se a app precisar de interface
  gráfica, use `graphical-session.target`"). O PWA Manager é um servidor HTTP
  em `127.0.0.1`; não depende de sessão gráfica.
- Cópia instalada: `~/.config/systemd/user/pwa-manager.service`. Ela só é
  regravada quando o installer roda de novo.

### 3.2 Instalador

`scripts/install-service.sh`:

```bash
systemctl --user daemon-reload
systemctl --user enable --now pwa-manager.service
```

- `enable` cria os symlinks do `[Install]` atual, mas **não remove** symlinks de
  um `[Install]` anterior. Depois da troca para `graphical-session.target`, o
  symlink antigo de `default.target.wants` continuou no disco.
- Não há `systemctl --user disable` antes do `enable`, então uma atualização
  mantém o vínculo velho.
- Não há autostart XDG. O installer depende exclusivamente do `systemd --user`.
- Linger não é habilitado pelo installer (decisão registrada em
  `docs/plans/install-service-messages.md` e no teste
  `test_installer_does_not_enable_linger`).
- `--uninstall` remove a unit e o shim, mas não removeria um autostart (que
  ainda não existe).

### 3.3 Runtime observado nesta máquina

```
$ systemctl --user is-enabled pwa-manager.service
enabled

$ systemctl --user is-active pwa-manager.service
inactive

$ systemctl --user is-active graphical-session.target
inactive

$ systemctl --user show pwa-manager.service -p WantedBy
WantedBy=graphical-session.target

$ loginctl show-user "$USER" -p Linger
Linger=yes
```

Symlinks existentes:

```
~/.config/systemd/user/default.target.wants/pwa-manager.service
    -> ~/.config/systemd/user/pwa-manager.service   (criado em 27/09)
~/.config/systemd/user/graphical-session.target.wants/pwa-manager.service
    -> ~/.config/systemd/user/pwa-manager.service   (criado em 13/10)
```

O symlink de `default.target` é sobra da configuração anterior ao commit
`fbed168`. Ele só passou a ser lido depois de um `daemon-reload` manual.

Linha do tempo do boot de 27/10 (journal):

```
09:41:18  boot
09:41:52  user@1000 iniciado (Linger=yes)
          "Signature not found in user keyring"
          "Perhaps try the interactive 'ecryptfs-mount-private'"
          wireplumber: failed to create /home/user/.local/state: Permissão negada
09:42:18  pam_ecryptfs: Passphrase file wrapped   (home montado)
09:42:19  cinnamon-session inicia
```

O `systemd --user` chegou ao `default.target` sem ler nenhuma unit do home:

```
Queued start job for default target default.target
Reached target default.target - Main User Target.
```

Nem `pwa-manager`, nem `appimagelauncherd`, nem `cyclone2-linux` (os três em
`default.target.wants`) foram iniciados. Só subiram units de
`/usr/lib/systemd/user` (pipewire, etc.).

Depois de `systemctl --user daemon-reload`, o manager passou a listar a unit:

```
$ systemctl --user show default.target -p Wants
Wants=... pwa-manager.service ...
```

Isso confirma: o manager não revarre `~/.config/systemd/user` sozinho após o
mount do ecryptfs.

Ordem do PAM (`/etc/pam.d/common-session`):

```
session optional pam_systemd.so      # linha 29
session optional pam_ecryptfs.so     # linha 30
```

Ou seja, a mesma corrida (manager antes do mount) também existe no login
comum, não só no boot com linger.

### 3.4 Documentação atual

- `docs/reference/runtime.md:36` afirma
  `WantedBy=graphical-session.target`, o que está errado.
- `docs/reference/runtime.md:130` diz que "sem linger o serviço nasce no login".
  Isso é verdade em home normal, mas não é garantia no ecryptfs.
- `docs/reference/operations.md` ("Serviço não sobe no reboot") orienta checar
  apenas linger/logs; não menciona target nem o caso ecryptfs.
- `docs/plans/runtime-production.md:192` está correto (`default.target`), mas
  `:237` e `:338` ainda descrevem o installer habilitando linger — comportamento
  que foi removido.
- Este arquivo substitui a pesquisa anterior, que era genérica e induziu a
  troca para `graphical-session.target`.

### 3.5 Testes atuais

`tests/test_deps_check.py`:

- garante que `pwm init` roda antes de `enable --now`;
- garante que o installer não contém `loginctl`;
- não valida o target da unit;
- não valida limpeza de symlink antigo;
- não valida autostart;
- não valida um comando de checagem/reparo.

---

## 4. Inconsistências

| ID | Inconsistência | Evidência | Efeito |
|---|---|---|---|
| EB-I1 | `[Install]` usa `graphical-session.target` | `WantedBy=graphical-session.target`; alvo `inactive` no Cinnamon | `enable` não inicia nada no login |
| EB-I2 | Comentário da unit diz `default.target` | linha 13 vs linha 95 | configuração ambígua para quem lê |
| EB-I3 | `is-enabled` não valida o alvo | responde `enabled` com symlink em alvo morto | falso positivo de saúde |
| EB-I4 | Installer não remove symlink antigo | `enable --now` sem `disable` | upgrade mantém vínculo velho |
| EB-I5 | `After=graphical-session.target` | unit linha 26 | acoplamento desnecessário; se o alvo existir, atrasa o start |
| EB-I6 | Linger assumido como boot garantido | `Linger=yes` + home ecryptfs | manager sobe cego; serviço não inicia |
| EB-I7 | Docs de referência repetem o target errado | `runtime.md:36` | quem reinstalar mantém o erro |
| EB-I8 | Plano de runtime descreve linger no installer | `runtime-production.md:237,338` | documentação não corresponde ao código |
| EB-I9 | Não há caminho de reparo em runtime | só `systemctl` manual ou reinstalar | usuário não sabe checar/habilitar |
| EB-I10 | Não há autostart pós-mount | manager não revarre o home | login em ecryptfs continua sem start |

Fora do escopo (registrado): o installer não reinicia um serviço já ativo durante
um update (`enable --now` não faz restart). Isso é um problema separado de
atualização de código, não de habilitação no login.

---

## 5. Causa raiz

1. **Target errado:** `graphical-session.target` não é ativado pelo
   Cinnamon/GNOME; o vínculo de `enable` fica inerte.
2. **Manager cego no boot:** com linger, o `systemd --user` inicia antes do
   mount do ecryptfs e não relê `~/.config/systemd/user` depois. Mesmo com o
   target correto, o primeiro boot não inicia o serviço.
3. **Ausência de gatilho pós-login:** não existe autostart nem comando de
   checagem que rode depois que o home está disponível.

---

## 6. Estado desejado

### 6.1 Requisitos funcionais

| ID | Requisito |
|---|---|
| EB-A1 | Em instalação nova, `systemctl --user show -p WantedBy` retorna `default.target` |
| EB-A2 | Não existe symlink em `graphical-session.target.wants` após install/update |
| EB-A3 | Após reboot + login gráfico, o serviço fica `active` sem ação manual |
| EB-A4 | Após logout/login (com linger), o serviço fica `active`; se estava parado, o autostart inicia |
| EB-A5 | Em login SSH/TTY, `pwm service enable` habilita e inicia o serviço |
| EB-A6 | `pwm service enable` é idempotente (duas execuções seguidas, exit 0) |
| EB-A7 | Unit desatualizada (target errado) produz erro acionável, não silêncio |
| EB-A8 | `--uninstall` remove unit, symlinks, shim e autostart |
| EB-A9 | Nenhum passo exige sudo |
| EB-A10 | Docs não prometem boot sem login em home ecryptfs |

### 6.2 Contrato do `pwm service enable`

Comportamento, em ordem:

1. Verifica `systemctl` e `systemd --user` disponíveis; se não, exit 1 com causa.
2. `systemctl --user daemon-reload` (necessário após o mount do ecryptfs).
3. Lê `is-enabled`. Se não for `enabled`, roda
   `systemctl --user enable pwa-manager.service`.
4. Lê o `FragmentPath` e o `WantedBy` da seção `[Install]` do arquivo
   instalado (não `systemctl show -p WantedBy`, que mistura o `[Install]` com
   symlinks antigos de `default.target.wants`). Se não contiver
   `default.target`, imprime aviso de unit desatualizada e orienta rodar o
   installer; exit 1.
5. Se não estiver `active`: `reset-failed` (ignora erro) + `start`.
6. Confirma `is-active`. Em falha, imprime a dica
   `journalctl --user -u pwa-manager -n 50 --no-pager` e exit 1.
7. Em sucesso, imprime `enabled`, `active`, `WantedBy` e `Linger`; exit 0.
8. Espelha o resumo no journal do usuário (`systemd-cat -t pwa-service`;
   `journalctl --user` filtra por UID), best-effort, no mesmo espírito do
   `jlog` do installer.

Regras:

- Nunca usa `sudo`, nunca habilita linger (`loginctl enable-linger`) e nunca
  usa `shell=True`. `loginctl show-user` só é usado em leitura para exibir
  `Linger`.
- Não abre DB, não pede senha, não depende de `PWM_DATA_DIR`.
- Não regrava a unit; isso é responsabilidade do installer.
- Pode ser chamado pelo autostart ou manualmente.

### 6.3 Autostart

Arquivo: `${XDG_CONFIG_HOME:-$HOME/.config}/autostart/pwa-manager.desktop`

```ini
[Desktop Entry]
Type=Application
Name=PWA Manager
Comment=Garante o serviço systemd --user no login
Exec=<VENV_BIN>/pwm service enable
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
```

- Roda depois do mount do home (o Cinnamon lê `~/.config/autostart` após a
  sessão iniciar; evidência no journal às 09:42:19).
- É idempotente: se o serviço já está ativo, só faz `daemon-reload` e `start`
  no-op.
- Cobre login gráfico. Para SSH/TTY, o caminho é o comando manual.

---

## 7. Justificativas

| ID | Decisão | Justificativa |
|---|---|---|
| EB-D1 | `WantedBy=default.target` | alvo padrão do `systemd --user`, ativado no login; a app é um servidor local sem dependência gráfica |
| EB-D2 | Remover `After=graphical-session.target` | não há dependência de GUI; evita acoplamento e atraso |
| EB-D3 | Manter `After=network.target` | inócuo no user manager (alvo de sistema); fora do escopo mexer |
| EB-D4 | Autostart XDG | único gatilho confiável pós-mount no ecryptfs, sem sudo, padrão de desktop |
| EB-D5 | Autostart chama `pwm service enable` | centraliza a lógica em um comando testável e reutilizável no SSH/TTY |
| EB-D6 | Não habilitar linger no installer | com ecryptfs é inútil (código/dados indisponíveis antes do login) e antecipa um manager cego; decisão já registrada em teste |
| EB-D7 | Não migrar para unit de sistema | exigiria sudo, quebraria o modelo por usuário e ainda dependeria do home desbloqueado |
| EB-D8 | Não mover código/dados para fora do home | mudaria o modelo de segurança e o layout XDG; só se boot sem login for requisito duro |
| EB-D9 | CLI avisa, não regrava a unit | o installer é a fonte de verdade do template; auto-edição criaria uma segunda renderização |
| EB-D10 | `disable` antes de `enable` no installer | remove symlink de `[Install]` antigo; `enable` sozinho não limpa |

Alternativas descartadas:

- **`graphical-session.target`:** não é ativado por Cinnamon/GNOME; foi a causa
  do bug.
- **Só linger:** não resolve ecryptfs e não inicia o serviço por si só.
- **Unit em `/etc/systemd/user`:** visível no boot, mas o `ExecStart` aponta
  para o home bloqueado; falharia e não repetiria no login.
- **Hook em `~/.profile`:** cobre SSH/TTY, mas não é lido por sessões gráficas
  de forma consistente; o autostart XDG é o padrão do desktop.
- **Reordenar PAM (`pam_ecryptfs` antes de `pam_systemd`)**: exigiria sudo e
  edição global do sistema; risco desproporcional.

---

## 8. Plano de implementação

### EB-F1 — Unit

**Arquivo:** `systemd/pwa-manager.service`

- Remover `After=graphical-session.target`.
- Trocar `[Install] WantedBy=graphical-session.target` por
  `WantedBy=default.target`.
- Ajustar o comentário para explicar a escolha:
  `default.target = login; graphical-session.target não é ativado por Cinnamon/GNOME`.
- Não mexer em `After=network.target`, hardening, `ExecStartPre` ou `ExecStart`.

### EB-F2 — Installer

**Arquivo:** `scripts/install-service.sh`

No bloco "unit + start":

```bash
systemctl --user daemon-reload
systemctl --user disable pwa-manager.service 2>/dev/null || true
systemctl --user enable --now pwa-manager.service
```

- O `disable` remove o symlink de `graphical-session.target.wants` de
  instalações antigas; `|| true` cobre instalação nova.
- Manter a checagem de `is-active` e o dump de journal em falha.

Novo bloco de autostart (depois do shim, ou usando `$VENV_BIN/pwm`):

```bash
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
AUTOSTART_DST="$AUTOSTART_DIR/pwa-manager.desktop"
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DST" <<EOF
[Desktop Entry]
Type=Application
Name=PWA Manager
Comment=Garante o serviço systemd --user no login
Exec=$VENV_BIN/pwm service enable
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF
chmod 644 "$AUTOSTART_DST"
```

No `--uninstall`:

```bash
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/pwa-manager.desktop"
```

- `--dev`: gravar o autostart também (o serviço já é habilitado nesse modo).
- O caminho `$VENV_BIN/pwm` é absoluto e não depende do shim; se o prefixo tiver
  espaços, o `Exec` precisa de quoting — o installer já assume caminhos sem
  espaços no restante do script.

### EB-F3 — Comando `pwm service enable`

**Arquivos:** `pwm/service.py` (lógica) + `pwm/cli.py` (comando fino).

- `service_app = typer.Typer(...)`, `app.add_typer(service_app, name="service")`.
- `@service_app.command("enable")`.
- Funções pequenas e testáveis: `status()`, `ensure()` com um runner injetável
  (`subprocess.run` mockável).
- Sem imports de DB/vault; sem `_ensure_db_key`.
- Implementar o contrato da seção 6.2.
- Mensagens em en-US, seguindo o padrão do installer (`enabled`, `active`,
  `WantedBy`, `Linger`).
- Não usar `sudo`; se `systemctl` não existir, orientar instalar systemd.
- Se a unit não existir, mensagem: "run scripts/install-service.sh first".

### EB-F4 — Testes

**Arquivo novo:** `tests/test_enable_on_boot.py` (ou extensão de
`tests/test_deps_check.py` para os guards de texto).

Casos:

1. Unit contém `WantedBy=default.target` e não contém
   `After=graphical-session.target`.
2. Installer contém `systemctl --user disable pwa-manager.service` antes de
   `systemctl --user enable --now`.
3. Installer escreve `autostart/pwa-manager.desktop` com `service enable`.
4. `--uninstall` remove o autostart.
5. `pwm service enable` em estado `enabled` + `inactive`: chama `start`.
6. `pwm service enable` em estado `disabled`: chama `enable` e `start`.
7. `pwm service enable` com `[Install] WantedBy=graphical-session.target`
   (mesmo com symlink antigo em `default.target.wants`): exit 1 e mensagem para
   rodar o installer.
8. `pwm service enable` é idempotente: duas execuções, exit 0, sem `enable`
   redundante na segunda.
9. Guard existente `test_installer_does_not_enable_linger` continua passando
   (o installer não ganha `loginctl`).
10. Nenhum caminho do comando contém `sudo`.
11. Unit ausente e falha de `start` produzem exit 1 com dica de journal.

Mockar `subprocess.run` e, quando necessário, `shutil.which`; não tocar no
systemd real nos testes.

### EB-F5 — Documentação

- `docs/reference/runtime.md`
  - trocar `graphical-session.target` por `default.target`;
  - explicar login vs boot vs linger;
  - adicionar "Home criptografado (ecryptfs)": manager antes do mount,
    `daemon-reload` no login, autostart;
  - corrigir a tabela de "boot após reboot" (não prometer boot headless em
    ecryptfs).
- `docs/reference/operations.md`
  - "Serviço não sobe no reboot": passos `is-enabled`,
    `show -p WantedBy`, `pwm service enable`, autostart, journal;
  - nota de linger e ecryptfs.
- `docs/reference/cli.md`
  - documentar `pwm service enable` (o que checa, exit codes, sem sudo).
- `docs/plans/runtime-production.md` (histórico)
  - adicionar nota de que o linger foi removido do installer; não reescrever o
    plano inteiro.
- Este arquivo (`docs/plans/enable-on-boot.md`)
  - passa a ser o registro do caso real e do plano acima.

### EB-F6 — Migração de instalação existente

A unit instalada só muda quando o installer roda. Procedimento recomendado:

```bash
./scripts/install-service.sh
```

O installer re-renderiza a unit, faz `disable`/`enable --now` (limpando o
symlink velho), grava o autostart e valida o serviço.

Procedimento manual de emergência (apenas para a unit já instalada):

```bash
sed -i 's/^WantedBy=graphical-session.target$/WantedBy=default.target/' \
  ~/.config/systemd/user/pwa-manager.service
sed -i '/^After=graphical-session.target$/d' \
  ~/.config/systemd/user/pwa-manager.service
systemctl --user daemon-reload
systemctl --user disable pwa-manager.service
systemctl --user enable --now pwa-manager.service
```

Depois, criar o autostart manualmente com o conteúdo da seção 6.3.

---

## 9. Validação

| # | Cenário | Comando | Esperado |
|---|---|---|---|
| V1 | Instalação nova | `./scripts/install-service.sh` | `is-enabled` = enabled, `is-active` = active, `WantedBy` = default.target |
| V2 | Symlink antigo | `ls ~/.config/systemd/user/graphical-session.target.wants/` | sem `pwa-manager.service` |
| V3 | Autostart | `ls ~/.config/autostart/pwa-manager.desktop` | existe e aponta para `pwm service enable` |
| V4 | Reboot + login gráfico | reiniciar, logar, `systemctl --user is-active pwa-manager` | `active` sem ação manual |
| V5 | Logout/login com linger | deslogar/logar, `is-active` | `active`; se estava parado, autostart iniciou |
| V6 | SSH/TTY | `pwm service enable` | exit 0, serviço `active` |
| V7 | Idempotência | `pwm service enable` duas vezes | exit 0 nas duas, sem erro |
| V8 | Unit desatualizada | simular `WantedBy=graphical-session.target` | exit 1 com instrução de rodar o installer |
| V9 | Uninstall | `./scripts/install-service.sh --uninstall` | unit, shim e autostart removidos |
| V10 | Ecryptfs | `journalctl --user -b` após reboot | manager sobe cego; autostart do login faz reload/start |

Regressão mínima:

```bash
bash -n scripts/install-service.sh
pytest tests/test_enable_on_boot.py tests/test_deps_check.py tests/test_packaging.py
```

---

## 10. Riscos e limitações

| Risco | Mitigação |
|---|---|
| Autostart só roda em sessão gráfica | `pwm service enable` documentado para SSH/TTY |
| Boot sem login é impossível com ecryptfs | documentar explicitamente; só mudar arquitetura se virar requisito duro |
| Linger mantém um manager cego no boot | recomendar `loginctl disable-linger "$USER"`; o autostart cobre o login |
| `is-enabled` é um falso positivo | o comando valida `WantedBy` e `is-active`, não só o symlink |
| Falha do autostart silenciosa | CLI espelha o resumo em `journalctl --user -t pwa-service` |
| DE sem XDG autostart | fallback documentado (`pwm service enable` no perfil do shell); não implementado agora |
| Update não reinicia serviço ativo | fora do escopo; registrar como dívida separada |
| `ProtectHome=read-only` + ecryptfs | já funciona no runtime atual; não alterar |

---

## 11. Decisões e pendências

- **Objetivo:** login (decidido; boot sem login segue fora de escopo por
  ecryptfs).
- **Escopo:** pacote completo (decidido e implementado).
- **Linger:** segue `Linger=yes`; o autostart cobre o login. Desabilitar é
  opcional (`loginctl disable-linger "$USER"`) se o serviço não precisar
  sobreviver ao logout.
- **Plano histórico:** nota adicionada em
  `docs/plans/runtime-production.md`.
- **Reboot/login:** validação pendente (exige reiniciar a máquina).

---

## 12. Anexo — evidências do diagnóstico

Comandos executados durante a avaliação (somente leitura de arquivos; o único
efeito de runtime foi um `systemctl --user daemon-reload`):

```bash
systemctl --user is-enabled pwa-manager.service      # enabled
systemctl --user is-active pwa-manager.service       # inactive
systemctl --user is-active graphical-session.target  # inactive
systemctl --user show pwa-manager.service -p WantedBy
loginctl show-user "$USER" -p Linger                 # Linger=yes
journalctl --user -b --no-pager | grep -i pwa-manager
stat ~/.config/systemd/user/default.target.wants/pwa-manager.service
stat ~/.config/systemd/user/graphical-session.target.wants/pwa-manager.service
grep -n 'pam_systemd\|pam_ecryptfs' /etc/pam.d/common-session
```

Resultado-chave:

- `default.target.wants` (27/09) e `graphical-session.target.wants` (13/10)
  coexistem.
- No boot, o manager não leu nenhuma unit do home; depois do `daemon-reload`,
  passou a listar `pwa-manager.service` em `default.target`.
- O home é `ecryptfs`; o mount ocorre ~26 s depois do `user@1000` iniciar.

---

## 13. Resultado da implementação

**Branch:** `feat/enable-on-boot` (commits por fase: plano, unit, installer,
CLI, testes, docs e este registro).

| Item | Resultado |
|---|---|
| Suíte completa | `pytest -q` verde |
| Lint | `ruff check` verde nos arquivos alterados |
| Shell | `bash -n scripts/install-service.sh` ok; `--help` ok |
| Unit renderizada | `systemd-analyze --user verify` sem avisos |
| Deploy | `./scripts/install-service.sh` concluído (update) |
| `[Install]` instalado | `WantedBy=default.target` |
| Symlink antigo | `graphical-session.target.wants` removido |
| Autostart | `~/.config/autostart/pwa-manager.desktop` válido (`desktop-file-validate`) |
| `pwm service enable` | exit 0; `enabled/active/wanted-by/linger`; idempotente |
| HTTP | `http://127.0.0.1:8765/` → 200 |
| Journal | `journalctl --user -t pwa-service` recebe o resumo |

**Pendente:** validar o ciclo reboot → login gráfico (exige reiniciar a
máquina). O autostart é o gatilho pós-mount; o `Linger=yes` atual não é
necessário para login e pode ser desligado (`loginctl disable-linger "$USER"`)
se o serviço não precisar sobreviver ao logout.
