# Fase 8 — Correções da integração real (e2e)

> Origem: teste e2e via interface (2026-09-20) em que **nada foi
> ocultado/criptografado**, pendências só apareciam no log do uvicorn, e o
> login com o "fluxo otimista" caía na RecoveryView por `config_drift`.
>
> Raízes encontradas:
> 1. **Detector de "em uso" com falso positivo em 87/87 profiles reais** —
>    o firefoxpwa deixa `.parentlock` (vazio) + `lock` (symlink quebrado
>    `-> 127.0.1.1:+<porto>`) em TODO profile já aberto. O código tratava
>    qualquer existência desses marcadores como app aberto → tudo virou
>    `pending` → nem criptografava, nem ocultava.
> 2. **UI ignora a resposta do toggle** → pendências nunca apareciam.
> 3. **Config vivo nunca era republicado nas mutações de persona** →
>    `config_drift` legítimo a cada login; e a resolução "Regenerar do DB"
>    não escrevia o config vivo, então não limpava o drift.
> 4. RecoveryView sem ações/labels para os tipos novos (Fase 7).
> 5. Shutdown usava `force=True` → faria `rmtree` de profile de app aberto.

## Decisões

| ID | Decisão |
| :-- | :-- |
| F8-D1 | **Detecção de "em uso":** primário = processo com `--profile <dir>` em `/proc`; secundário = `flock(LOCK_EX\|LOCK_NB)` em `.parentlock` (mecanismo nativo do Firefox); `lsof` (sem `+D` recursivo) como último recurso. Existência de marcador **não** indica uso. |
| F8-D2 | **D4 atualizado:** app em uso adia SOMENTE a cripto; a entrada de menu é ocultada imediatamente (objetivo macro nº 1 = esconder apps corporativos). |
| F8-D3 | **Pendências legíveis:** cada pendência carrega `label` + `apps[{app_id,name}]` (nome do PWA, não o ULID da pasta). UI exibe "aba de pendentes" com botão de retry. |
| F8-D4 | **Shutdown respeita uso:** `lock_all(force=False)`; apps abertos ficam pending. |
| F8-D5 | **Config vivo é derivado do DB**: toda mutação de persona re-publica `LIVE_CONFIG_PATH` (via `publish_config`); `regenerate` também. |
| F8-D6 | **`real_missing_profile` resolve**: profile real sem dir e sem .aes sai do DB (sites + persona auto) — antes prendia a UI na RecoveryView para sempre. |

## Implementação

| Item | Arquivos | Status |
| :-- | :-- | :-- |
| 1. Detector confiável | `pwm/profiles_io.py`, `tests/test_profiles_io.py` | ✅ |
| 2. D4 (ocultar menu sempre) | `pwm/effective.py`, `tests/test_effective.py`, `tests/test_pending.py` | ✅ |
| 3. Pendências com nome humano | `pwm/effective.py`, `adapter/routes/actions.py`, `pwm/cli.py`, `tests/…` | ✅ |
| 4. UI (toggle consome resposta; PendingPanel) | `ui/stores/dashboard.js`, `ui/components/PendingPanel.js`, `ui/components/Dashboard.js` | ✅ |
| 5. Config vivo em toda mutação | `pwm/merge.py`, `adapter/routes/personas.py`, `pwm/sync.py`, `tests/test_merge.py`, `tests/test_sync.py` | ✅ |
| 6. RecoveryView tipos novos | `ui/components/RecoveryView.js`, `adapter/routes/recovery.py`, `pwm/sync.py` | ✅ |
| 7. Shutdown seguro | `adapter/main.py` | ✅ |
| 8. Suíte completa | pytest + ruff + mypy | ✅ |

## Detector de "em uso" — especificação

```python
def is_profile_in_use(profile_id, use_lsof=False):
    d = profile_path(profile_id)
    if not d.is_dir():
        return False
    if d.resolve() in _running_profile_dirs():   # /proc scan, cache TTL 2s
        return True
    # flock nativo do Firefox em .parentlock
    if (d / ".parentlock").exists():
        if not _try_flock(d / ".parentlock"):
            return True
    if use_lsof:  # último recurso, sem +D recursivo
        ...
    return False
```

Semântica de cada fonte:
- `/proc` scan → **definitivo**. O firefoxpwa lança
  `.../firefox --profile <dir> --pwa <site>`; o único processo com
  `--profile <dir>` é o app aberto.
- `flock` em `.parentlock` → o Firefox segura esse lock exclusivo
  (`LOCK_EX|LOCK_NB`). Se não conseguimos adquirir, está aberto. `.parentlock`
  vazio/JÁ sem lock = stale (firefoxpwa não o remove ao fechar).
- `lsof` → só se o usuário/quem chama optar (ex.: `--strict`); sem o `+D`
  recursivo (lento em profiles com milhares de arquivos de cache).

**Procedimento de validação no host real (não-destrutivo):** rodar um scan
que lista `in_use` vs `not in_use` para `managed_profile_ids()` e conferir que
só os 2 apps abertos (Qwen/Twitch) aparecem como uso, antes de qualquer lock.

## D4 — comportamento esperado após o fix

- Persona desativada + app **fechado** → profile criptografado (`data/real-profiles/<id>.aes`) + menu oculto.
- Persona desativada + app **aberto** → menu oculto imediatamente; cripto adiada com pendência legível ("Twitch — feche o app"); `pwm retry` / botão da aba tenta de novo.
- Personas ativas (ex.: IA, Mídia) → nada muda (profiles ativos são descriptografados + exibidos).

## Config vivo

`publish_config()` em `pwm/merge.py`:
1. `generate_config()` → grava `data/config.complete.json` (backup `config.last_valid.json`) — snapshot/rescue;
2. grava o MESMO conteúdo em `LIVE_CONFIG_PATH` — config vivo consumido/validado pelo sync;
3. usado em `personas.py` (create/rename/delete/sites/toggle), `regenerate_config()` e `_sync_live_config()` (delega).

Com isso `config_drift` deixa de aparecer após cada toggle e a resolução
"Regenerar do DB" volta a limpar o drift.

## Critérios de aceite

- `pwm lock`/`lock_all` num sistema com `.parentlock`+`lock` obsoletos criptografa os **fechados** e só marca os abertos como pendentes.
- Após toggle na UI, `store.pending` mostra nomes de PWA (não ULIDs) e o menu ocultou os inativos mesmo com app aberto.
- Logar de novo após toggles **não** cai na RecoveryView por `config_drift`.
- Shutdown do adapter não remove profile de app aberto.
- Suíte completa verde; `ruff`/`mypy` limpos.