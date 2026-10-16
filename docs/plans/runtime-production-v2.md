# Runtime de produção v2 — migração do checkout é opt-in e nunca destrutiva

> Status: **IMPLEMENTADO** (guards em `tests/test_deps_check.py`,
> verificação: `bash -n`, `pytest` + `ruff` limpos). Escopo: eliminar a
> migração silenciosa
> (`mv`) de `repo/data` e `repo/.env` para os paths de produção no
> `scripts/install-service.sh`. O checkout é fonte de **código**, não de
> dados — dados de produção nascem/apontam exclusivamente para os paths
> XDG escolhidos.

## Contexto (incidente)

Instalação de teste renomeou os dirs XDG (`*-bak`), mas o instalador
migrou automaticamente, via **MOVE**, o `data/` e o `.env` do checkout para
`~/.local/share/pwa-manager` e `~/.config/pwa-manager/.env`:

```
  [info]  migrating .../PWA-manager/data -> ~/.local/share/pwa-manager
  [info]  migrating .../PWA-manager/.env -> ~/.config/pwa-manager/.env
```

Efeitos: (1) checkout ficou vazio (dados "sumiram" de lá); (2) o serviço
passou a rodar em cima de dados velhos do dev sem nenhum aviso; (3) o
fluxo fresh esperado (prompts de senha admin/mestre) nunca aconteceu,
porque o `.env` migrado já trazia o hash e o `data/` migrado já trazia o
cofre. Nada foi apagado (há `--keep-original` como cópia), mas o default
`mv` é destrutivo e o conceito errado: **prod não deve consumir dados de
checkout**.

## Decisão

**Opt-in `--migrate-checkout`, sempre CÓPIA (`cp -a`), nunca `mv`.**

| Cenário | Comportamento |
|---|---|
| prod fresh + dados no checkout, **sem** flag | `warn` (checkout ignorado); DATA_DIR/ENV_FILE nascem vazios → prompts de senha admin/mestre aparecem (fresh de verdade) |
| prod fresh + `--migrate-checkout` | `cp -a repo/data/. → DATA_DIR`; `cp repo/.env → ENV_FILE` apenas se `ENV_FILE` não existir |
| prod update (DB já existe no DATA_DIR) + flag | `warn` de skip (migração só em base vazia) |
| `--dev` | inalterado: usa o layout do checkout (`repo/data` + `repo/.env`) direto, sem migração |

## Arquivos afetados

1. `scripts/install-service.sh`
2. `tests/test_deps_check.py`
3. `docs/reference/runtime.md`
4. `cmds.txt`

---

## 1. `scripts/install-service.sh`

### 1a. Flag nova e depreciação

- Parsing: `--migrate-checkout) FLAG_MIGRATE=1 ;;`.
- `--keep-original` vira **no-op aceito por compat** (comportamento único
  passa a ser cópia); sinalizado no usage como deprecated.
- Cabeçalho/`usage()` atualizados: flag nova, remoção da etapa de
  migração default do passo 6, nota de que `repo/data`/`repo/.env` são
  ignorados sem a flag.

### 1b. Bloco de migração reescrito (substitui o atual)

Posição: após a detecção de `UPGRADE` (que continua olhando **só** o estado
XDG) e antes do build.

```bash
REPO_DATA="$REPO_DIR/data"
if [ "$FLAG_MIGRATE" -eq 1 ]; then
  if [ -f "$DATA_DIR/persona_manager.db" ]; then
    warn "--migrate-checkout skipped: $DATA_DIR already has a DB"
  else
    if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ] && [ -n "$(ls -A "$REPO_DATA" 2>/dev/null)" ]; then
      info "copying $REPO_DATA -> $DATA_DIR"
      cp -a "$REPO_DATA/." "$DATA_DIR/"
    fi
    if [ -f "$REPO_DIR/.env" ] && [ ! -f "$ENV_FILE" ]; then
      info "copying $REPO_DIR/.env -> $ENV_FILE"
      cp -a "$REPO_DIR/.env" "$ENV_FILE"
      chmod 600 "$ENV_FILE"
    fi
  fi
else
  # Prod ignora o checkout por default — avisa, jamais move/copia.
  if [ -d "$REPO_DATA" ] && [ ! -L "$REPO_DATA" ] && [ -n "$(ls -A "$REPO_DATA" 2>/dev/null)" ]; then
    warn "checkout data/ found — ignored; production uses DATA_DIR (run with --migrate-checkout to copy)"
  fi
  if [ -f "$REPO_DIR/.env" ]; then
    warn "checkout .env found — ignored; production uses ENV_FILE (run with --migrate-checkout to copy)"
  fi
fi
```

Removidos junto com o bloco antigo:

- `mv`/`find ... -exec mv` (nunca mais move);
- pergunta de symlink `repo/data -> DATA_DIR` (fazia sentido no fluxo de
  move; com cópia, `repo/data` permanece como está e o dev que decida);
- linhas de "migration" em `UPGRADE` silencioso (não existem mais).

### 1c. Efeitos no fluxo fresh esperado

Sem dados migrados, `pwm init` vê `vault.json` ausente e 0 `.aes` →

```
Admin password (web UI):
Master password (creates the vault: it cannot be recovered without it):
Vault created, database encrypted at rest
```

…ou seja, os prompts obrigatórios documentados na amostra §A4 de
`docs/plans/install-service-messages.md` acontecem de fato.

## 2. `tests/test_deps_check.py` (guards novos)

- `test_installer_migrate_checkout_is_opt_in`:
  - `--migrate-checkout` presente no script;
  - warn `"checkout data/ found — ignored"` presente.
- `test_installer_never_moves_checkout_data` (regressão destrutiva):
  - script **não** contém `mv -t`;
  - script **não** contém a assinatura da migração antiga
    (`"migrando $REPO_DATA"`) — removida junto com o bloco.
- `test_installer_migrate_checkout_uses_copy`:
  - `cp -a "$REPO_DATA/." "$DATA_DIR/"` presente.

Guards existentes permanecem válidos (`pwm init` antes de
`enable --now`, `command -v firefoxpwa`, `PWM_HOST_STORES:-1` no shim,
sem `loginctl`, `systemd-cat`/`pwa-install`, sem emoji).

## 3. Docs

- `docs/reference/runtime.md` §Instalador: bandeiras — adicionar
  `--migrate-checkout` (cópia opt-in de `repo/data`+`repo/.env`, só em
  base vazia), deprecar `--keep-original`; frase explícita: "o instalador
  **nunca** move/apaga dados do checkout; sem a flag, `repo/data` e
  `repo/.env` são ignorados com aviso".
- `cmds.txt` §2.1:
  - linha de exemplo: `./scripts/install-service.sh --migrate-checkout`;
  - nota "prod nunca consome dados de checkout; para trazer dados de dev
    para prod, copie manualmente ou use --migrate-checkout (cópia)";
  - remover qualquer resquício que descreva migração automática.
- `docs/plans/install-service-messages.md`: apêndice A5 registrando esta
  decisão (opt-in/cópia) como amendamento.

## Verificação (após implementação)

1. `bash -n scripts/install-service.sh`.
2. `pytest` (suite inteira) + `ruff check`.
3. Simulação fresh real (recuperação incluída):

   ```bash
   systemctl --user disable --now pwa-manager
   mkdir -p ~/projects/personal/PWA-manager/data
   mv ~/.local/share/pwa-manager/* ~/.local/share/pwa-manager/.[!.]* \
      ~/projects/personal/PWA-manager/data/ 2>/dev/null || true
   rm -rf ~/.local/share/pwa-manager ~/.config/pwa-manager
   mv ~/.local/share/pwa-manager-bak ~/.local/share/pwa-manager
   mv ~/.config/pwa-manager-bak ~/.config/pwa-manager
   # então, para testar fresh de novo: renomear os XDG de novo e rodar o
   # instalador SEM a flag → esperar warn de checkout ignorado + prompts
   # de senha admin/mestre + mode: fresh.
   ```

4. Com a flag, sobre base vazia: copia íntegra (`diff -r`) e prompts
   ausentes (hash/cofre já presentes).
5. Com a flag, sobre base com DB: `--migrate-checkout skipped`.
