# Módulos — contratos

Índice dos contratos por módulo. Cada arquivo documenta os símbolos públicos (funções, classes, constantes importáveis) com assinaturas exatas copiadas do código-fonte. Convenção global para todos os arquivos deste diretório:

```
### `nome(assinatura-exata)`

- **@purpose** verbo + resultado observável
- **@contract** inputs / outputs / errors (Tipo + condição) / sideEffects (somente se houver)
- **@constraints** invariantes e limites, quando existirem
- **@example** código executável correto, apenas para símbolos complexos ou multiestado
```

Regras: assinaturas e tipos são o contrato (o texto não os repete, explica porquê/quando); parâmetros opcionais documentam comportamento de omissão; enums documentam variante a variante; proibidos marcadores temporais e subjetividade.

## Arquivos

| Módulo | Arquivo |
|---|---|
| `pwm/effective` — motor de convergência | [effective.md](effective.md) |
| `pwm/session` — ciclo lock/unlock/restore | [session.md](session.md) |
| `pwm/crypto` — AES-GCM PWM2 | [crypto.md](crypto.md) |
| `pwm/vault` — chave, sentinela, cofre | [vault.md](vault.md) |
| `pwm/db` — SQLite/schemas/estados | [db.md](db.md) |
| `pwm/scripts` — scripts declarativos de prefs | [scripts.md](scripts.md) |
| `pwm/personas` — backup portátil de personas | [personas.md](personas.md) |
| `pwm/userjs` — parser/gravador de user.js | [userjs.md](userjs.md) |
| `pwm/addons` — storage Gecko e instalação | [addons.md](addons.md) |
| `pwm/sync` — anomalias e resoluções | [sync.md](sync.md) |
| `pwm/runtime_sync` — sync automático runtime ↔ DB e eventos | [runtime_sync.md](runtime_sync.md) |
| `pwm/runtime_profiles` — perfis do runtime e extração dedicada | [runtime_profiles.md](runtime_profiles.md) |
| `pwm/runtime_sync` — sync automático do runtime/eventos | [runtime_sync.md](runtime_sync.md) |
| `pwm/runtime_profiles` — perfis reais e extração dedicada | [runtime_profiles.md](runtime_profiles.md) |
| `pwm/external` — guarda dos stores do host | [external.md](external.md) |
| `pwm/profiles` — edição de user.js | [profiles.md](profiles.md) |
| `pwm/profiles_io` — perfis reais, in-use, kill | [profiles_io.md](profiles_io.md) |
| `pwm/catalog` — lock/resgate do catálogo | [catalog.md](catalog.md) |
| `pwm/desktop` — visibilidade de launchers | [desktop.md](desktop.md) |
| `pwm/merge` — snapshot de config | [merge.md](merge.md) |
| `pwm/policy` — installation_mode do Gecko | [policy.md](policy.md) |
| `pwm/firefoxpwa` — leitura da config do runtime | [firefoxpwa.md](firefoxpwa.md) |
| `pwm/recovery` — manifesto de scan completo | [recovery.md](recovery.md) |
| `pwm/config` — settings e raízes | [config.md](config.md) |
| `pwm/oplock` — lock de operações de perfil | [oplock.md](oplock.md) |
| `pwm/logging_config` — raiz de logs | [logging_config.md](logging_config.md) |
| `pwm/security` — segredo JWT | [security.md](security.md) |
| `adapter` — app FastAPI/sessão | [adapter.md](adapter.md) |
| `ui/stores/auth` | [ui-auth.md](ui-auth.md) |
| `ui/stores/dashboard` | [ui-dashboard.md](ui-dashboard.md) |
| `ui/stores/dialog` | [ui-dialog.md](ui-dialog.md) |
