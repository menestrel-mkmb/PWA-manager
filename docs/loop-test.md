# Loop de teste web — telas reais da UI (mesmo origin)

> Origem: pedido do dono — "vá pelo plano, use o web como testes simples" +
> "por que, para DENTRO DA MESMA UI, ter um projeto separado? Não é só
> adicionar as páginas necessárias, usando a mesma arquitetura, estilização
> e afins que o projeto JÁ possui?". Este doc define o loop (não existia no
> repo). Decisão fechada: **sem projeto/servidor paralelo** — o loop percorre
> as telas reais da `ui/` (Vue via importmap CDN + Bootstrap + stores),
> servidas pelo próprio adapter, mesmo origin da API.

## 1. Arquitetura

| Peça | Papel |
|---|---|
| Adapter (porta **8765**) | API + UI real montada em `/` — mesma origem do cookie `pwm_session` |
| `ui/` (Vue + Bootstrap, sem build) | As telas do teste: `SetupView` (onboarding), `UnlockView` (guias), `ChangePasswordWizard` (troca), dashboard |
| Sandbox (`PWM_DATA_DIR`/`PWM_ENV_FILE` temporários) | Instalação de teste — **nunca** o cofre real do usuário |
| `scripts/first-run-node.mjs` (opcional) | Mesmo fluxo em Node via `ui/lib/transport-node.js` — prova que trocar o transport basta |

- Tudo same-origin (UI e API no 8765): zero CORS novo, cookie strict
  funciona como em produção.
- "Testes simples" = percorrer os fluxos pelas **telas reais**; payloads e
  status ficam no devtools (Network). Não existe painel de diagnóstico
  separado (decisão do dono).

## 2. Subida (sandbox)

```bash
# sandbox de teste (paths temporários — apagar depois)
export PWM_DATA_DIR="$(mktemp -d)/data"
export PWM_ENV_FILE="$(mktemp -d)/.env"

.venv/bin/uvicorn adapter.main:app --port 8765
```

Abrir: **<http://127.0.0.1:8765/>** — a UI real (o FSM de `ui/stores/auth.js`
cai no estado `bootstrap` → tela de onboarding num estado virgem).

## 3. Checklist (fluxos pelas telas reais)

Numa instalação **virgem** (S1):

| # | Fluxo (tela) | Esperado |
|---|---|---|
| 1 | Abrir a UI | onboarding (`SetupView`), sem exigir login |
| 2 | Senha única (medidor de força + confirmação) | medidor reage; initialize → unlock confirmed → dashboard |
| 3 | Logout + reabrir | **login** normal (D-c: stateless pós-onboarding) |
| 4 | Login + senha única | senha única segue valendo (auto-unlock) |

Em qualquer instalação:

| # | Fluxo (tela) | Esperado |
|---|---|---|
| 5 | Restore: senha **certa** (SetupView/restore, bundle de teste) | sobe com dados restaurados |
| 6 | Restore: senha **errada** (409) | guia "backup antigo restaurado, mas as senhas não coincidem…" — nunca avança às cegas |
| 7 | Restore: cara-crachá (salt fingerprint) divergente | aviso explícito antes de restaurar |
| 8 | Wizard de troca (Segurança, pós-login) | 3 fases visíveis (decrypt→rekey→reconfirm→reencrypt), progresso via SSE, `reauth_required` → novo login |
| 9 | Kill no meio da troca (retomada S9) | wizard retoma da fase registrada |
| 10 | Precondição bloqueada (perfil em uso / pending) | 409 estruturado com motivo legível na tela |

Prova da portabilidade do transporte (mesmo cliente, transport Node):

```bash
node scripts/first-run-node.mjs   # bootstrap→initialize→login→unlock num sandbox
```

## 4. Ciclo de iteração

1. Editar código (UI/client/API).
2. Recarregar a tela (F5) → repetir o fluxo afetado do checklist.
3. Coisas que mudam estado (senha, restore, troca) sempre no **sandbox**.
4. Opcional: automação/prints via `agent-browser` apontando para a mesma URL.

## 5. Gates antes de fechar o loop

```bash
.venv/bin/pytest -q          # inclui test_ui_static (contrato do api.js/pwa-manager)
.venv/bin/ruff check .
node --check ui/lib/pwa-manager.js ui/lib/transport-browser.js ui/lib/transport-node.js
node --check ui/lib/api.js ui/lib/crypto.js ui/lib/strength.js
node --check scripts/first-run-node.mjs
bash -n scripts/install-service.sh scripts/smoke-test.sh
```

## 6. Troubleshooting

| Sintoma | Causa provável |
|---|---|
| UI abre mas login/unlock 401 persistem | sandbox/adapter com `ENV_FILE`/DB de OUTRA instância — confira as envs exportadas |
| Onboarding não aparece (cai direto no login) | estado não é virgem (hash/cofre já existentes no sandbox) — esperado em S8 |
| Wizard recusa iniciar | precondição 409 (perfil em uso, pending, conflito D4) — a própria tela mostra o motivo |
| Troca concluiu e o resto da UI dá 401 | esperado: `reauth_required` — entre de novo (sessão antiga guarda a chave velha) |
| `first-run-node.mjs` falha com cookie | transport Node em `ui/lib/transport-node.js` (jar) — verifique porta/URL alvo |
