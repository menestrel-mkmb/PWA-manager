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

> Payloads de perfis **nunca** estiveram no DB/snapshot — só em `.aes`.
> Metadados perdidos são recuperáveis; payload só via backup do `.aes`.

## Lock falha com "Perfil em uso"

1. Identifique o processo: `lsof +D data/profiles/<id>`
2. Feche o Firefox/app associado, ou force: `pwm lock --force`
3. Deadline curto no shutdown? Perfis viram `skipped` com motivo `deadline` — rode o lock novamente com a sessão aberta
4. Verifique pós-operação: `pwm sync`

## UI mostra "Sessão expirada" repetidamente

1. TTL padrão: 15 min (`session_ttl_seconds` em `.env`) — re-login é o fluxo normal
2. Clock do sistema adiantado/atrasado invalida JWT — verifique `timedatectl`
3. `--workers 1` é obrigatório: múltiplos workers = session stores separados = chave "perdida"
4. Reinicie: `systemctl --user restart pwa-manager.service`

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
