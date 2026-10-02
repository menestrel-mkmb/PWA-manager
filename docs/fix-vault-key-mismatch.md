# Prova de abertura da chave (sentinel + guarda de cifragem)

> **Status: P1 + P2 IMPLEMENTADOS (2026-10-02) — gates verdes**
> (`ruff check .` · `mypy pwm adapter` · `pytest` 418 passed).
> P3 (`pwm vault reset-sentinel`), P4 (delta de docs) e P1b continuam
> **ADIADOS** — ver decisões (2)/(3).
> Data: 2026-10-02 · Origem: incidente em produção — a persona **Buy** reportava
> "28 oculto(s) do menu; 62 exibido(s); 8 falha(s)" e nada mudava, mesmo
> re-digitando a senha.
> Decisões fechadas com o usuário:
> **(1) escopo = P1 (prova de abertura na criação do sentinel) + P2 (guarda do
> lado da cifragem)** · **(2) sem prova quando o sentinel já existe e bate
> (P1b fora)** · **(3) `pwm vault reset-sentinel` e o delta de docs
> (troubleshooting + troca de senha) ADIADOS** · **(4) este doc primeiro;
> código só após autorização explícita.**

---

## 0. Incidente de 2026-10-02 (já resolvido — registro)

### 0.1 Sintoma

Ao logar e reconciliar, a UI mostrava `28 oculto(s) do menu; 62 exibido(s);
8 falha(s)` e os 8 sites da persona Buy ficavam presos em "Pendentes de
descriptografia". Nenhum erro na tela; trocar a senha não mudava nada.

### 0.2 Provas (só leitura)

| Checagem | Resultado |
| :--- | :--- |
| Senha **A** (admin, `.env`) abre os `.aes` | **0/36** |
| Senha **B** (mestre) abre os `.aes` | **36/36** |
| `key-sentinel.aes` (criado 02/10 12:00:29, caminho `confirmed=true`) | bate com a chave derivada de **A** |
| `journalctl` | 8× `pwm.crypto: Decrypt failed … senha incorreta ou corrompido` por rodada |
| `last_apply.failed` (DB) | exatamente os 8 ids da persona Buy |
| Tamanho de cada `.aes` | = plaintext + 49 bytes (header PWM2 + tag) → arquivos íntegros |
| `vault.json` (salt/iterações) / hash admin / `/config/crypto-params` | inalterados desde 20/09, 24/09 e 01/10 |
| `plan.encrypt_profiles` / `lock_on_logout` | `0` / `false` → nenhuma cifragem armada |
| Arquivo re-cifrado com chave errada? | **nenhum** |

Conclusão: na transição de 2 senhas para 1, a tela de confirmação recebeu a
senha **A**; os arquivos estavam sob **B**.

### 0.3 Causa-raiz

`adapter/routes/auth.py:120` cria o sentinel validando **só "32 bytes"**.
O sentinel é um ciphertext de um texto fixo com a própria chave — ele prova
"é a mesma chave que você confirmou da última vez", nunca "é a chave que
abre os seus arquivos". Aceitação otimista: `docs/misc-one-pass-tp-rule-them-all.md`
§0.2 existe justamente para evitar isso no caminho automático, mas o caminho
de **confirmação explícita** (`confirmed=true`) não teve a mesma cautela.

### 0.4 Por que ninguém avisou

- `adapter/dependencies.py:66-71` — `get_aes_key` checa só **presença**;
- cifrar **nunca** falha com chave errada (`pwm/effective.py:502,710`);
- falha de descriptografia vira 8 entradas genéricas em `report.failed`
  (`pwm/effective.py:531`);
- depois do sentinel envenenado, todo login seguinte faz auto-unlock com
  **sucesso** → mesmo resultado e zero erro, sempre.

### 0.5 Recuperação executada (2026-10-02)

1. `rm ~/.local/share/pwa-manager/key-sentinel.aes` (sem restart —
   `verify_sentinel` lê o arquivo a cada chamada, `pwm/vault.py:167`);
2. login com **A** → 409 → tela de unlock → senha **B** → sentinel correto;
3. Aba Recuperação → `real_pending_decrypt` → **Descartar dir parcial**;
4. ativar as 7 personas desabilitadas (deixa `plan.encrypt_profiles == 0`);
5. Sync → 36 descriptografações, `last_apply.failed == []`;
6. `rm` do sentinel de novo → confirmação com **A** → auto-unlock de volta a 1 prompt.

Ordem obrigatória: tudo em claro → reset do sentinel → só então re-cifrar.

### 0.6 Achado lateral: AliExpress em estado "both"

O dir recriado (02/10 12:32, 326 arquivos) era uma pasta nova sem dados; o
`.aes` (01/10, 2099 arquivos, com extensões) tinha o perfil real.
`unlock_profile` faz `noop` quando o destino já existe (`pwm/session.py:473`),
então nunca sozinho. Resolução correta: **Descartar dir parcial**
(`resolve_real_pending_discard`, `pwm/sync.py:347`, regra F9-D3) —
"Concluir restauração" apagaria o `.aes` (`pwm/sync.py:343`).

---

## 1. Decisão de design

A senha precisa **provar** que abre o que já existe. Nada muda de formato de
arquivo nem de KDF: a prova é descriptografar de verdade um `.aes` existente.
Corre barato porque só roda em dois momentos raros (confirmação de unlock e
início de uma operação de cifragem em lote).

---

## 2. P1 — prova de abertura na criação do sentinel

### 2.1 `pwm/vault.py` (logo após `invalidate_sentinel`, linha 181)

- `archived_profiles() -> list[Path]` — globs de `config.REAL_ARCHIVE_DIR`
  **e** `config.PROFILES_DIR` (os dois namespaces que `restore_all` cobre,
  `pwm/session.py:291`), ordenados por tamanho crescente. `config.*` lido em
  tempo de chamada para respeitar o monkeypatch de `tests/conftest.py:38-39`.
- `key_opens_any_archive(vault_key, paths, *, limit=3) -> bool` — tenta
  `decrypt_profile` (`pwm/crypto.py:138`) nos menores até abrir 1; qualquer
  exceção (`PermissionError` = senha, `ValueError` = header) pula para o
  próximo; nenhum abre → `False`.
- `VaultKeyMismatch(PermissionError)` — já convertido em 409 por
  `adapter/routes/recovery.py:136`.

### 2.2 `adapter/routes/auth.py:120`

Só no ramo `elif body.confirmed:` (o ramo `verify_sentinel` da linha 118
**não muda** — decisão (2)):

```python
elif body.confirmed:
    archives = await asyncio.to_thread(archived_profiles)
    if archives and not await asyncio.to_thread(
        key_opens_any_archive, aes_key, archives
    ):
        raise HTTPException(409, ARCHIVE_KEY_MISMATCH)
    await asyncio.to_thread(create_sentinel, aes_key)
```

Ordem: a rejeição acontece **antes** de `create_sentinel` **e** antes de
`store.set_key` → nem sentinel novo, nem chave na RAM (rota protegida
continua 403). Com **0 `.aes`** o fluxo atual fica intacto (install fresh e
o estado pós-recuperação da §0.5).

### 2.3 Custo

0 quando já existe sentinel (auto-unlock intocado); ~0,35 s
(PBKDF2 600k + leitura do menor arquivo) só na confirmação explícita da tela
de unlock.

---

## 3. P2 — guarda do lado da cifragem

Sem isto, o `pwm lock` da CLI continua cifrando com qualquer senha —
`lock_all` não valida nada (`pwm/effective.py:710`) e é o caminho de maior
dano: 54 dirs em claro virariam arquivos inabriráveis.

### 3.1 `assert_key_matches_archives(vault_key)` em `pwm/vault.py`

- há `.aes` → a chave precisa abrir ao menos 1, senão `VaultKeyMismatch`;
- senão, há sentinel → `verify_sentinel(vault_key)` precisa passar;
- senão → ok.

A 2ª regra fecha o último buraco: sem `.aes`, o sentinel é a única referência
— cifrar com outra senha criaria um vault misto que o P1 não pegaria (a
criação do sentinel já tinha acontecido).

### 3.2 Os 4 pontos que cifram

| Arquivo:linha | Inserir | Comportamento na falha |
| :--- | :--- | :--- |
| `pwm/effective.py:484` | antes do `for pid in inactive_ids`, só se algum tiver `profile_path(pid).is_dir()` | 1 entrada agregada em `report.failed` (`id: "vault_key"`); **cripto pulada, visibilidade segue** |
| `pwm/effective.py:668` (`lock_all`) | antes de `profile_ops()`, só se houver dir a cifrar | `{"encrypted": [], "failed": [{"id": "vault_key", …}], "skipped": []}` → `pwm lock` sai com exit 1 |
| `pwm/session.py:525` (`secure_lock`) | antes do loop, só se `decrypted_dirs` não vazio | idem, preenche `results["failed"]` |
| `pwm/session.py:342` (`archive_profile`) | já dentro do `if profile_dir.is_dir()` | `VaultKeyMismatch` → 409 na `/recovery/resolve` |

A condição "só se houver dir a cifrar" evita o probe em toda apply que não
vai cifrar nada (hoje `plan.encrypt_profiles == 0`).

---

## 4. Mensagens (texto literal)

**`ARCHIVE_KEY_MISMATCH`** (409 em `/unlock`; também a razão de
`VaultKeyMismatch`):

> Essa senha não abre os perfis já criptografados. Para trocar a senha mestre,
> é preciso descriptografar todos os perfis antes (ative todas as personas e
> rode o Sync até não restar nenhum arquivo `.aes`) e então confirmar a nova
> senha.

**`SENTINEL_MISMATCH`** (P2, ramo sem `.aes`; única orientação disponível
enquanto o reset não existir — decisão (3)):

> A chave desta sessão não é a que está no sentinel da primeira execução.
> Se você não trocou de senha, feche e abra a sessão de novo. Se trocou,
> remova `key-sentinel.aes` do diretório de dados e confirme a nova senha
> no próximo login.

---

## 5. Testes

**`tests/test_vault.py`** (unitários, `app_env` já isola `SENTINEL_PATH`,
`REAL_ARCHIVE_DIR`, `PROFILES_DIR`; helper `_write_aes`):

1. `archived_profiles()` vazio sem `.aes`; com um em cada namespace, ordena
   por tamanho; `key_opens_any_archive` → `True` com a chave certa e `False`
   com outra, sem reescrever o arquivo;
2. `assert_key_matches_archives`: aes+certa ok · aes+errada levanta ·
   0 aes+sentinel ok · 0 aes+sentinel divergente levanta · sem aes e sem
   sentinel ok;
3. `VaultKeyMismatch` é subclasse de `PermissionError` (é o que
   `adapter/routes/recovery.py` já converte em 409) e as duas mensagens são
   as literais aprovadas.

**`tests/test_auth_flow.py`** (bloco "prova de abertura", depois do fluxo de
senha única):

4. `.aes` cifrado com chave X + `confirmed` com `KEY_B64` → **409**,
   `detail` contém "não abre os perfis", `sentinel_exists()` falso, rota
   protegida **403**;
5. `.aes` cifrado com `KEY_B64` + `confirmed` com `KEY_B64` → **204** + sentinel;
6. 0 `.aes` + `confirmed` → **204** (regressão do install fresh);
7. sentinel existente + `.aes` que a chave não abre + `confirmed` → **204**
   (a decisão (2) respeitada: nada é provado contra o cofre quando o sentinel
   já bate).

**`tests/test_effective.py`** (guarda do lado da cifragem):

8. `apply_state` com chave errada + `.aes` presente → `report.failed` com 1
   item `vault_key` (mensagem literal), `locked`/`pending` vazios e o dir em
   claro intacto;
9. `apply_state` sem nenhuma referência de chave (0 `.aes`, 0 sentinel) →
   cifra normalmente (instalação nova não é travada);
10. `lock_all` com chave errada + `.aes` → `encrypted == []`,
    `failed[0]["id"] == "vault_key"`, dir intacto e nenhum `.aes` novo;
11. `lock_all` com a chave certa → cifra normalmente (a prova é um
    aborto pontual, não um bloqueio permanente).

### 5.1 Fixtures de 7 testes existentes ajustadas

A prova vale para todo `unlock` sem sentinel e para toda cifragem em lote,
então 7 testes que montavam um cenário impossível em produção (ao mesmo tempo
sem sentinel e com um `.aes` que a chave da sessão não abria) foram
corrigidos — o `_auth`/`apply_state` passou a rodar antes de criar o `.aes`
órfão, ou o `.aes` passou a ser cifrado com a chave da sessão:

- `tests/test_pending.py::test_lock_refuses_to_overwrite_existing_archive` e
  `::test_lock_force_overwrites_existing_archive` (o placeholder `b"ORIGINAL"`
  virou um `.aes` legítimo cifrado com `derive_vault_key(b"pw")`);
- `tests/test_phase4_api.py::test_resolve_orphan_moves_to_backup` e
  `::test_resolve_real_pending_decrypt_complete`;
- `tests/test_phase5_resolutions.py::test_pending_decrypt_complete_uses_session_key`
  (`_auth` antes do `.aes`, que passou a ser cifrado com a chave da sessão —
  exatamente o que um ciclo real interrompido teria deixado) e
  `::test_pending_decrypt_discard_keeps_archive`;
- `tests/chaos/test_chaos.py::test_resolve_offline_pending_complete` (o setup
  cifra `stuck.aes` com `derive_vault_key(b"nova-senha")`, a mesma senha que o
  `pwm resolve` pede em seguida).

`tests/test_ui_static.py` não ganhou teste: a UI já renderiza
`auth.errorMessage` (`test_unlock_view_renders_server_message_and_back`), e o
texto aprovado é assegurado pelos itens 3 e 4 acima.

---

## 6. Gates e deploy

`ruff check .` → `mypy pwm adapter` → `pytest` → `./scripts/install-service.sh`
(deploy obrigatório: a produção roda do `~/.local/lib/pwa-manager/venv`, não
editável).

---

## 7. Riscos e não-escopo

- **Falso negativo**: se os 3 menores `.aes` estiverem corrompidos com a
  senha certa, a confirmação é recusada. Mitigado por `limit=3` e por uma
  mensagem que já cobre "senha incorreta **ou** arquivo corrompido".
- **Sem P3** (`pwm vault reset-sentinel`) o escape de um sentinel divergente
  continua sendo o `rm` manual — hoje só aparece na mensagem do P2.
- **Sem P4** não há entrada em `docs/troubleshooting.md` nem procedimento
  documentado de troca de senha.
- **Sem P1b**: um vault já misto (criado por um `pwm lock` com outra senha)
  só será pego quando for cifrar de novo (P2) — não no login.
- Fora: bump de formato (`PWM3` com fingerprint no header) — verificação
  O(1), mas exigiria migrar todos os `.aes` para economizar 0,35 s em duas
  checagens por sessão. Descartado.
- Fora: comando `pwm vault change-master` — a troca segue como procedimento.

---

## 8. Delta documental (adiado junto com o P4)

- `docs/misc-one-pass-tp-rule-them-all.md` §0.1/§0.2 — registrar que o
  sentinel só se valida contra ele mesmo e que `confirmed=true` era o ponto
  otimista; atualizar o Status.
- `docs/troubleshooting.md` — seção para "N oculto(s) / N exibido(s) /
  N falha(s)" com causa, diagnóstico e correção.
- `docs/fresh-start.md` + `cmds.txt` — procedimento de troca de senha entre
  instalações (descriptografar tudo → reset do sentinel → confirmar a nova →
  recifrar).
