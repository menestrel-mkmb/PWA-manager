# Roteiro manual — reproduzir os achados no navegador

Usa o sandbox isolado `./demo/run.sh` (`.demo/`, porta `8766`, senha
`pwa-demo-2026`, dados fictícios). Nada toca dados reais.

## M1 — Fechar a aba durante o lock (achado 2)

1. `./demo/run.sh` e abra `http://127.0.0.1:8766`.
2. Login com `pwa-demo-2026` (o unlock automático entra no dashboard).
3. Clique em **Travar** (Secure lock) e, quando a barra de progresso
   aparecer, feche a aba (ou aborte a requisição SSE no DevTools).
4. Reabra `http://127.0.0.1:8766`.

- **Bug:** o dashboard abre logado, sem pedir senha (a chave ficou na RAM).
- **Corrigido:** a tela de login aparece e exige senha de novo.

## M2 — Criar persona e relogar (achado 3)

1. Personas → criar persona `QA`.
2. Recarregue a página e faça login de novo.

- **Bug:** cai na tela de Recuperação com uma anomalia `missing_profile`
  apontando o id da persona `QA`.
- **Corrigido:** entra direto no dashboard, sem anomalia.

## M3 — Apagar persona habilitada (achado 4)

1. Desligue a persona `All` (toggle; aguarde o apply terminar).
2. Crie a persona `QA`, atribua um site a ela, ative `QA` e aguarde o apply.
3. Apague `QA` pelo botão de excluir.

- **Bug:** nenhum apply/progresso roda depois de excluir; o perfil do site
  continua descriptografado em `.demo/home/.local/share/firefoxpwa/profiles/`
  e o launcher `FFPWA-*.desktop` segue visível.
- **Corrigido:** excluir dispara o apply; o perfil vira `.aes` e o launcher
  vira `.deskcrypt`.

## M4 — Script com parêntese em string (achado 5)

1. Aba Scripts → novo script `QA paren` com a pref `qa.paren` do tipo string
   e valor `open ( paren`.
2. Aplique o script em um site.

- **Bug:** falha com `Edit failed, rollback applied: Unbalanced parentheses
  after edit`.
- **Corrigido:** o site fica com status `applied`.

## M5 — Trocar senha de admin preserva `.env` (achado 6)

1. Anexe `SESSION_TTL_SECONDS=300` em
   `.demo/home/.config/pwa-manager/.env`.
2. Aba Segurança → troque a senha de administrador pelo wizard.
3. No terminal:
   `cut -d= -f1 .demo/home/.config/pwa-manager/.env`.

- **Bug:** a linha `SESSION_TTL_SECONDS` some.
- **Corrigido:** a linha continua no arquivo (só `ADMIN_PASSWORD_HASH` muda).

## M6 — Manifesto de recuperação (achado 10, terminal)

```bash
PWM_DATA_DIR=$PWD/.demo/data .venv/bin/pwm recovery --full-scan
ls -l /tmp/pwm-recovery-manifest.json .demo/data/recovery-manifest.json
```

- **Bug:** o arquivo aparece em `/tmp/pwm-recovery-manifest.json` com modo
  0644; não existe sob `DATA_DIR`.
- **Corrigido:** existe somente `.demo/data/recovery-manifest.json` com modo
  0600.

## Achados sem sintoma visual

- **#1 (oplock):** prova no teste
  `tests/test_oplock.py::test_nested_profile_ops_holds_interprocess_flock`.
- **#7 (event loop):** prova em `tests/test_event_loop_io.py`.
- **#8, #11, #13:** provas em `tests/test_hygiene.py`.
- **#9:** gate `mypy pwm adapter`.
- **#12:** coberto na Etapa 1 (`resolve_lang` com `q=0`).
- **#14, #15:** provas em `tests/test_addons.py` e `tests/test_vault_v4.py`.
