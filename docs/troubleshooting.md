# Troubleshooting Guide — PWA Manager v2

> Cada fluxo abaixo foi executado ao menos uma vez durante a Fase 5.
> Docs desatualizados são pior que ausência de docs (armadilha nº 5).

## Sistema não inicia após update

O `ExecStartPre=recovery --full-scan --strict` bloqueia o start quando a
**integridade do DB** falha (anomalias normais não bloqueiam — vão para a UI).

```bash
# 1. Veja o motivo exato
journalctl --user -u pwa-manager.service -n 50

# 2. Confirme a integridade manualmente
.venv/bin/pwm db verify-integrity

# 3. DB quebrado? Isole-o e reconstrua os metadados do último snapshot:
mv data/persona_manager.db data/persona_manager.db.broken
.venv/bin/pwm db rebuild-from-snapshot data/config.last_valid.json
#    (ou config.complete.json — contém personas/sites/vínculos)

# 4. Perfis .aes continuam intactos; suba e reconcilie pela RecoveryView
systemctl --user restart pwa-manager.service
```

## Servidor não sobe: `deps-check` falhou

O 1º `ExecStartPre` é `pwm deps-check` — ele **aborta o start** se o binário
`firefoxpwa` (PWAsForFirefox) não estiver no PATH. Sem ele o manager subiria
verde, mas Sync/Apply virariam no-op silencioso
(`docs/firefoxpwa-guard-and-fresh-start.md`, Parte A).

```bash
# 1. Confirme o motivo exato no journal
journalctl --user -u pwa-manager -n 50 | grep -i 'firefoxpwa'

# 2. O runtime existe pro SEU usuário?
command -v firefoxpwa || echo "AUSENTE"
pwm deps-check                       # exit 1 = ausente

# 3. Corrija: instale o PWAsForFirefox
#    https://pwasforfirefox.filips.si/installation
#    (binário + extensão no Firefox + wizard de runtime)

# 4. Ou, deliberadamente, libere o start (dev / máquina sem Firefox):
#    na unit, dentro de [Service]:
#      Environment=PWM_SKIP_DEP_FIREFOXPWA=1
systemctl --user daemon-reload && systemctl --user start pwa-manager
```

> `PWM_SKIP_DEP_FIREFOXPWA` é **env de processo**, só na unit. **Nunca** no
> `.env` — `Settings` é `extra="forbid"` e derruba o boot (RP-10).

Sintomas relacionados (mesma causa, caminhos diferentes):

```bash
./scripts/smoke-test.sh              # falha em "firefoxpwa ausente"
grep -o 'firefoxpwa_ok[^,}]*' -r .   # UI: banner vermelho no Dashboard
```

> Payloads de perfis **nunca** estiveram no DB/snapshot — só em `.aes`.
> Metadados perdidos são recuperáveis; payload só via backup do `.aes`.

## `Escrita bloqueada em store externo do host` (ES-D7)

A guarda de `docs/external-stores-isolation.md` recusa escrita nos **4 stores
que vivem fora de `DATA_DIR`** — profiles reais do firefoxpwa, catálogo
(`config.json`), launchers (`.desktop`) e config vivo. Sem isso uma segunda
instância com `PWM_DATA_DIR` próprio apaga o store de verdade (incidente de
29/09/2026). O `deps-check` é o hard block: imprime os 4 caminhos e dá
**exit 1** enquanto nada autorizar.

```bash
# 1. Confirme o motivo e veja os caminhos resolvidos
pwm deps-check          # ✗/✓ por store + "sem autorização" = exit 1
journalctl --user -u pwa-manager -n 50 | grep -i 'bloqueado\|autoriza'

# 2a. Raiz única — resolve os 4 de uma vez (ES-D1)
#     na unit, dentro de [Service]:
#       Environment=PWM_EXTERNAL_HOME=%h
# 2b. Ou autorize os stores do host (é o que a unit instalada já usa, ES-D8)
#       Environment=PWM_HOST_STORES=1
systemctl --user daemon-reload && systemctl --user start pwa-manager
```

- **CLI fora do systemd**: `PWM_HOST_STORES=1 pwm lock` — ou use o shim
  `~/.local/bin/pwm`, que já exporta as duas envs (`ES-D8`).
- **Dev server**: `./scripts/dev.sh` já exporta `PWM_HOST_STORES=1`; para
  `uvicorn` na mão, exporte antes.
- **Nunca** no `.env`: `PWM_HOST_STORES`/`PWM_EXTERNAL_HOME` são env de
  processo — `Settings` é `extra="forbid"` e chave desconhecida derruba o
  boot (RP-10/ES-D5).
- Override fino por store (`PWM_REAL_PROFILES_DIR`, `PWM_FIREFOX_CONFIG`,
  `PWM_APPS_DIR`, `PWM_LIVE_CONFIG`) **não** substitui a autorização: um
  path fora da raiz declarada continua barrado.

## Lock falha com "Perfil em uso"

1. Identifique o processo: `lsof +D data/profiles/<id>`
2. Feche o Firefox/app associado, ou force: `pwm lock --force`
3. Deadline curto no shutdown? Perfis viram `skipped` com motivo `deadline` — rode o lock novamente com a sessão aberta
4. Verifique pós-operação: `pwm sync`

## UI mostra "Sessão expirada" repetidamente

A UI agora intercepta o 401 e abre o modal **"Sua sessão expirou / Por favor,
entre novamente"** — clique em **OK** e entre de novo
(`docs/firefoxpwa-guard-and-fresh-start.md`, Parte C).

1. TTL padrão: 15 min (`session_ttl_seconds` em `.env`) — re-login é o fluxo normal
2. Clock do sistema adiantado/atrasado invalida JWT — verifique `timedatectl`
3. `--workers 1` é obrigatório: múltiplos workers = session stores separados = chave "perdida"
4. Modal **não** aparece? Confirme a assinatura: `grep -c onSessionExpired ui/lib/api.js`
5. Reinicie: `systemctl --user restart pwa-manager.service`

## Recovery loop infinito

1. Exporte o manifesto: `pwm recovery --full-scan | tee /tmp/manifest.json`
2. Identifique a anomalia persistente
3. Resolva offline pela CLI (mesmas ações da UI):
   ```bash
   pwm resolve --type orphan_archive      --id <id> --action archive
   pwm resolve --type unmanaged_decrypted --id <id> --action archive        # pede master password
   pwm resolve --type unmanaged_decrypted --id <id> --action import
   pwm resolve --type missing_profile     --id <id> --action relink --target <dir-atual>
   pwm resolve --type missing_profile     --id <id> --action restore_archive
   pwm resolve --type missing_profile     --id <id> --action forget
   pwm resolve --type pending_decrypt     --id <id> --action complete       # pede master password
   pwm resolve --type pending_decrypt     --id <id> --action discard
   pwm resolve --type config_drift                  --action regenerate|restore_snapshot
   ```
4. Persistindo após resolução correta → bug confirmado; anexe manifesto no issue

## Página em branco na UI

1. Hard refresh (`Ctrl+Shift+R`) — index e módulos ficam em cache
2. Console (F12): `Failed to resolve module specifier` = import map desatualizado
3. O validador cobre isso: `./scripts/validate_phase4.sh` (verifica CDN + fechamento transitivo)

## Performance degrada com muitos perfis

1. Baseline: `python scripts/benchmark_phase5.py` (75 perfis: lock ≈ 4-6s)
2. PBKDF2 domina o custo (~0,06 s/perfil nesta máquina) — CPU-bound, não I/O
3. Discos lentos afetam pouco; não há tuning esperado além de CPU

## Serviço não sobe no reboot (runtime de produção)

`systemd --user` só existe com sessão ativa **ou** `Linger=yes`
(`docs/runtime-production.md`, F2).

```bash
loginctl show-user "$USER" -p Linger     # deve ser Linger=yes
systemctl --user status pwa-manager -l   # ActiveState + mensagem
journalctl --user -u pwa-manager -n 50
```

1. `Failed to start` + nada nos logs → linger ausente:
   `loginctl enable-linger "$USER"` (para outro user só via `sudo`)
2. Falha logo após o start → a primeira linha do log diz a causa real
   (ver próximo tópico)

## `extra fields not permitted` no boot (RP-10)

O `Settings` tem `extra="forbid"` e o `load_dotenv` carrega **qualquer**
chave do `.env`. Chave sobrando (ex.: `PWM_PORT` que você editou no `.env`)
derruba o boot inteiro.

```bash
journalctl --user -u pwa-manager -n 20 | grep -i fora
grep -n '=' ~/.config/pwa-manager/.env     # deve conter só ADMIN_PASSWORD_HASH
```

Correção: apague a chave do `.env` e ponha a variável na **unit**
(`Environment=PWM_PORT=...`), que é onde porta/log/dados vivem.
A porta do serviço é lida de `PWM_PORT` — não edite `--port` na unit.

## `Read-only file system` na UI (ReadWritePaths)

O `ProtectHome=read-only` da unit nega qualquer escrita fora dos furos:

```bash
journalctl --user -u pwa-manager -n 50 | grep -i 'somente para leitura\|read-only'
grep '^ReadWritePaths=' ~/.config/systemd/user/pwa-manager.service
```

1. Conferindo por fora (sem systemd) o mesmo comando escreve? → o path
   está faltando nos furos de `%h` da unit; acrescente e
   `systemctl --user daemon-reload && systemctl --user restart pwa-manager`
2. O caminho real é outro (DATA_DIR customizado)? → o furo `%h` não cobre;
   use `%h` relativo ou acrescente o path absoluto escolhido no install
3. Flatpak/`firefoxpwa` ainda parou? → furos `-.../flatpak` são opcionais
   (o `-` prefixado ignora path inexistente)
