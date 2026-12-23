# Referência técnica — PWA-manager

Diretório canônico da documentação técnica. Os planos de implementação permanecem históricos em [`docs/plans/`](../plans/) — em caso de divergência, este diretório reflete o comportamento efetivo do código (falso aqui = bug de doc).

## Convenções

- Protocolo agnóstico de documentação: **atemporal** (estado absoluto, sem marcadores temporais), **funcional** (comportamento observável sobre lógica interna), **neutro** (fatos, contratos, restrições), **contratos primeiro** (simerrabilidade de tipos/erros/estados; texto explica o porquê/quando).
- Contratos por módulo compilam assinaturas literais do código-fonte.

## Mapa

| Documento | Conteúdo |
|---|---|
| [architecture.md](architecture.md) | Camadas, modelo DB↔FS, camadas de bloqueio, pilha de segurança, invariáveis |
| [data-model.md](data-model.md) | Esquema do banco, registro de chaves `runtime_state`, mapa do filesystem |
| [state-machines.md](state-machines.md) | Autenticação, convergência, ações de perfil, anomalia×ação, add-on/pref/cooldown |
| [workflows.md](workflows.md) | Boot, login/unlock, reconciliação, lock seguro, recovery, scripts, add-ons, cofre |
| [api.md](api.md) | Superfície HTTP completa: rotas, schemas, erros, SSE |
| [cli.md](cli.md) | `pwm` — comandos, efeitos, exit codes |
| [runtime.md](runtime.md) | Unidade systemd, installer, env vars, constantes de operação |
| [ui.md](ui.md) | Arquitetura Vue3/Pinia, stores, componente, endpoint map |
| [operations.md](operations.md) | Runbook: diagnóstico e correção operacionais |

## Contratos por módulo — [modules/](modules/)

| Grupo | Arquivos |
|---|---|
| Motor de convergência/segurança | `effective.md`, `session.md`, `crypto.md`, `vault.md`, `db.md`, `meta.md` |
| Funções de domínio | `scripts.md`, `userjs.md`, `addons.md`, `sync.md`, `runtime_sync.md`, `runtime_profiles.md` |
| Arquivos/system files | `external.md`, `profiles.md`, `profiles_io.md`, `catalog.md`, `desktop.md`, `merge.md`, `policy.md`, `firefoxpwa.md`, `recovery.md` |
| Infraestrutura | `config.md`, `oplock.md`, `logging_config.md`, `security.md` |
| Adapter HTTP | `adapter.md` (lifespan, dependências, sessão) |
| Frontend | `ui-auth.md`, `ui-dashboard.md`, `ui-dialog.md` |
