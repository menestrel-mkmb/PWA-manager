# pwm/recovery

- **@purpose** Executar o scan pós-boot do manager: verificar integridade do DB e do config vivo e reconciliar o filesystem de profiles com o DB, produzindo um manifesto de anomalias.

## Constantes

| Nome | Significado |
|---|---|
| `MANIFEST_PATH` | destino do manifesto temporário consumido pelo adapter/UI; constante de módulo para redirecionamento em testes; default `/tmp/pwm-recovery-manifest.json` |

## Funções

### `run_full_scan(strict: bool = False) -> dict`

- **@purpose** executar o scan completo pós-boot e emitir o manifesto de anomalias.
- **@contract** inputs: flag de rigor; outputs: manifesto `{"timestamp", "requires_auth": bool, "anomalies": {...}, "integrity": {"db_ok": bool | None, "config_ok": bool | None}}`; errors: `SystemExit(1)` quando `strict=True` e a integridade do DB falha (DB ausente, vazio, ilegível ou `quick_check` != `ok`); sideEffects: grava o manifesto em `MANIFEST_PATH`; `log.error` em falha de integridade; `log.warning` por anomalia detectada (labels humanos não vão ao log — v3 D6; ids/reasons).
- **@constraints**
  - chaves de `anomalies`: `unmanaged_decrypted`, `orphan_archives`, `missing_profiles`, `external_installs`, `pending_decrypt`, `config_drift`, `real_pending_decrypt`, `real_missing_profiles`;
  - `orphan_archives` = `.aes` sem diretório correspondente e fora do DB; `unmanaged_decrypted` = diretório sem `.aes` e fora do DB (ambos no namespace gerenciado `PROFILES_DIR`, cujos ids são persona ids via `managed_persona_ids`); `missing_profiles` = registrados no DB sem `.aes` nem diretório; `pending_decrypt` = `.aes` + diretório simultâneos (ciclo interrompido);
  - scan do store real (via `pwm/profiles_io`), por profile registrado no DB (`managed_profile_ids`): diretório + `.aes` → `real_pending_decrypt`; nenhum dos dois → `real_missing_profiles`;
  - diretórios iniciados por `.` são ignorados no scan do store gerenciado;
  - config vivo ilegível → `config_ok=False` e entrada em `config_drift` (drift semântico fica para o sync/UI); config vivo SELADO (par `.json.aes`, v3) → `config_ok=None` — não verificado, não é drift (o deselo acontece no warm-up pós-unlock);
  - DB fora do ar → seções que dependem do DB deixam de ser preenchidas; `requires_auth=True` quando qualquer lista de anomalias está não vazia;
  - anomalias comuns (orphan/unmanaged/missing/pending/drift) não abortam: existem para serem resolvidas com o usuário via RecoveryView.
- **@example**

```python
from pwm.recovery import run_full_scan
manifesto = run_full_scan()
if manifesto["anomalies"]["missing_profiles"]:
    ...  # requer resolução do usuário
```

## Interações

- Integridade do DB: `PRAGMA quick_check` via `pwm/db.get_connection` sobre `DB_PATH` (`pwm/config`).
- Namespaces: `managed_persona_ids` (store gerenciado `PROFILES_DIR`) × `managed_profile_ids` (store real, `pwm/profiles_io.profile_path`/`archive_path`).
- Config vivo: existência/parse de `LIVE_CONFIG_PATH` (`pwm/config`).
- Consumo: comando `pwm recovery` (`--full-scan --strict`); o manifesto alimenta a RecoveryView e o `pwm resolve`.
