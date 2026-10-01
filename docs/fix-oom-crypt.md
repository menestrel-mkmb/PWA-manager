# Plano: fix OOM no pipeline de crypto (pack/cifra de perfis) + foco/Enter na UI

> **Status: EXECUTADO — gates verdes (ruff, mypy, 366 testes, node --check).**
> Deploy pendente: `./scripts/install-service.sh` (seção 6, executado pelo usuário).
> Data: 2026-10-01 · Origem: investigação do incidente de 2026-10-01 11:39 (toggle de
> modo instalação derrubou o serviço) + pedido do usuário (autofocus/Enter nas telas de auth).
> Decisões fechadas com o usuário:
> **(B) streaming de crypto + excluir caches do pack** · **telas: login + unlock** ·
> **modo instalação: só investigar (não desligar nesta rodada)**.

---

## 0. Diagnóstico do incidente (já verificado — sem ação necessária)

### 0.1 Timeline (horário local -03, 2026-10-01)

| Hora | Evento |
| :--- | :--- |
| antes | `install_mode=true` já estava gravado no DB de uma sessão anterior (o `runtime_state` não guarda histórico — só a última escrita). O usuário não ativou agora. |
| 11:38:54 | 1º clique = **desativar** (`Watcher parado`). O POST **nunca retornou**: o handler entrou em `apply_state` e começou a cifrar 13 perfis inativos (69 MB…322 MB), um por um. |
| 11:38:56 | 2º clique (UI sem estado "busy"; o store só atualiza na resposta) = **ativar** → gravou `install_mode=true` e ficou **esperando o lock** `profile_ops` do 1º request. |
| 11:39:39 | Chegou no perfil de **1,17 GB** (`01KWW1R57FQ9ZHD05XNTZS68YA`, o qual é 93% `cache2`) → `_pack_profile` (tar em RAM) + `aesgcm.encrypt` + `header+ciphertext` ≈ **3,5 GB de pico**. |
| 11:39:52 | `MemoryMax=512M` + swap 1,9G estourou → **OOM-kill no uvicorn** (`Failed with result 'oom-kill'`). |
| 11:39:52 / :56 | Os 2 POSTs de desativação do usuário → servidor morto/reiniciando → `fetch` falha → `alert()` de `ui/components/InstallModeToggle.js:13` = o "modal nativo do navegador". |
| 11:39:58 | systemd reiniciou; o boot leu `install_mode=true` → subiu o watcher → UI presa em "Instalação". |

### 0.2 Conclusões

- **Nada foi ativado sozinho**: só o `POST /settings/install-mode` escreve a flag.
  Ficou ON pela combinação "estado antigo + duplo-clique de 11:38:56".
- **Zero perda de dados**: o perfil interrompido está integro no disco (sem `.aes`,
  sem `.aes.tmp` órfão); os 13 `.aes` gerados são atômicos e válidos; `recovery` no
  boot passou limpo.
- **Causa-raiz**: pipeline in-memory ≈ **3× o tamanho do perfil**
  (`_pack_profile` → `BytesIO`, `AESGCM.encrypt` one-shot, `header + ciphertext`)
  contra `MemoryMax=512M` (`MemorySwapMax=infinity`, swap só 1,9G).
- Enquanto a memória não mudar, **qualquer** desativação de modo instalação / apply
  que cifre o perfil de 1,17 GB (e o de 4,2 GB existe na fila) mata o serviço de novo.
- Mesmo padrão observado antes do incidente de perda de dados (que foi o bug de
  isolamento, corrigido em `6081446`) — é um bug antigo que só agora foi evidenciado.
- Lateral: os horários do ActionLog vêm do relógio do **browser**
  (`toLocaleTimeString`, `ui/stores/dashboard.js:73`) e o browser está em UTC
  enquanto o sistema é -03 — por isso "2:39 PM" vs 11:39.

---

## 1. Escopo

### ✅ Nesta rodada

1. UI — autofocus + Enter nas telas de **login** (senha administradora) e **unlock**
   (master password).
2. `pwm/crypto.py` — cifra/descifra **streaming** (arquivo→arquivo), formato PWM2 preservado.
3. `pwm/session.py` — pack/restore **streaming** (tar em disco) + **exclusão de caches**
   do pack (`cache2`, `startupCache`, `shader-cache`).
4. Testes novos/atualizados + gates do repo (`ruff`, `mypy`, `pytest`, `node --check`).

### ❌ Fora de escopo (decisão do usuário)

- Desligar o modo instalação (flag fica ON, watcher ativo) — remediação futura à parte.
- Mudar `MemoryMax=512M` (o streaming mantém o hardening da Fase 5).
- Excluir `storage/` do pack (3,6 GB em um perfil — mantido; streaming absorve).
- (Opcional, pendente de aprovação) estado "busy" no `InstallModeToggle` para evitar
  duplo-clique — 3 linhas; incluir só se o usuário pedir.

---

## 2. Mudança 1 — UI: autofocus + Enter

### `ui/components/LoginView.js`

- Adicionar `const field = ref(null)` e no `<input>`: `ref="field"`, `autofocus`.
- `import { onMounted, ref } from "vue"` e `onMounted(() => field.value?.focus())`.
- Enter já dispara a ação: `<form @submit.prevent="submit">` + `<button type="submit">`
  (só faltava o foco).

### `ui/components/UnlockView.js`

- Mesma receita no input da master password (o arquivo já importa `onMounted`).
- Cobertura de montagem: entrar → login → unlock; erro de senha (input mantém foco);
  OK do modal de sessão expirada → `LoginView` remonta → foco via `onMounted`.

### `tests/test_ui_static.py`

- Asserções novas no estilo do arquivo: `onMounted` + `.focus()` presentes nos dois
  componentes.

---

## 3. Mudança 2 — crypto streaming (`pwm/crypto.py`)

**Formato PWM2 preservado**: header `PWM2|v|salt|nonce` (33 B) + `ciphertext‖tag`.
AES-GCM one-shot (`AESGCM.encrypt`) e incremental (`Cipher(AES, GCM).encryptor()`
com `update()`/`finalize()`/`.tag`) produzem **bytes idênticos** — interoperável nos
dois sentidos com os `.aes` já existentes.

### Funções novas (núcleo file→file)

```python
def encrypt_profile_from_file(src: Path, password: bytes, dest: Path) -> None:
    # valida/deriva; escreve header; loop de read(1MB) -> encryptor.update(chunk)
    # -> finalize() + tag; grava em dest.with_suffix(".aes.tmp"), replace atômico,
    # chmod 600 (mesmas garantias da Fase 1); log de timing como hoje.

def decrypt_profile_to_file(src: Path, password: bytes, dest: Path) -> None:
    # lê e valida header (magic/version/salt/nonce); stream com tail-buffering
    # de 16 B (a tag vem NO FIM do arquivo); finalize() -> authenticate_tag(tag);
    # InvalidTag -> PermissionError (mesma semântica de hoje); escrita atômica.
```

### Funções existentes

- `encrypt_profile(data: bytes, ...)` / `decrypt_profile(...) -> bytes` **mantidas**
  (one-shot) — usadas por `pwm crypto-test` (`pwm/cli.py:69-70`) e pela base de
  testes; implementadas sobre a mesma lógica (sem divergência de formato).

---

## 4. Mudança 3 — pack streaming + exclusão de caches (`pwm/session.py`)

### 4.1 Exclusão de caches

- Reusar `CACHE_DIRS = ("cache2", "startupCache", "shader-cache")` de
  `pwm/profiles.py:12` (mesma lista que o `clean_cache` já trata como regenerável).
- Aplicar em `_pack_profile` (relpath de primeiro nível; ex.:
  `if parts[0] in CACHE_DIRS: continue`).
- Ganho: perfil de 1,17 GB → ~60 MB; perfil de 4,2 GB → ~650 MB
  (`storage/` permanece incluído).
- Observação: `shutil.rmtree(src)` após o lock apaga os caches junto — correto,
  são regeneráveis; o restore não os recria (nunca saíram do tar).

### 4.2 Pack file→file

```python
def _pack_profile_to(profile_dir: Path, dest_tar: Path) -> None:
    # tarfile.open(dest_tar, "w", format=PAX_FORMAT); mesma iteração
    # ordenada de _pack_profile, com exclusão de CACHE_DIRS.
```

- Temp de tar: mesmo filesystem do `.aes` de destino
  (`<aes_dir>/.pack-<profile_id>.tar.tmp`), removido em `finally`.
  Ignorado pelo recovery: não casa com `*.glob("*.aes")` nem com
  `is_dir()` (`pwm/recovery.py:85-95`).

### 4.3 Invariante de manifesto (o detalhe delicado)

Hoje: `_verify_pack(blob, before[0], id)` compara o manifesto do TAR com
`_snapshot_dir(dir)[0]` (conta **todos** os arquivos). Com caches excluídos do pack
isso passaria a dar falso `ProfileIntegrityError`. Regras:

| Contexto | Manifesto do disco | Critério |
| :--- | :--- | :--- |
| **lock** (verificação do pack) | nova `_pack_manifest(dir)` | **mesmas exclusões** de `_pack_profile` |
| **lock** (detecção de mutação) | `_snapshot_dir(dir)` antes/depois | **sem exclusão** (inalterado — pega cache sujo no meio do pack) |
| **restore** (verificação da extração) | `_dir_manifest(tmp)` | **sem exclusão** (o dir extraído = exatamente o conteúdo do TAR) |

- `_dir_manifest` continua full: **arquivos `.aes` legados (que contêm caches) seguem
  validando no restore** — sem migração de dado existente.
- A docstring de `_dir_manifest` ("espelha `_pack_profile`") passa a valer para o
  conteúdo extraído; atualizar o texto.

### 4.4 Call sites adaptados

**Lock (pack → verify → cifra → rmtree):**

| Função | Linha | Store |
| :--- | :--- | :--- |
| `archive_profile` | `session.py:262-275` | ES-1 (`data/profiles`) |
| `lock_profile` | `session.py:328-351` | ES-3→ES-2 (perfis reais / host) — **o caminho do OOM** |
| `secure_lock` (bulk) | `session.py:455-475` | ES-1 |

Fluxo novo (mesma ordem de garantias de integridade da Fase 11/F12):

```text
before = _snapshot_dir(src)                # contagem full (mutação)
_pack_profile_to(src, tar_tmp)             # tar EM DISCO, memória ~1 MB
after  = _snapshot_dir(src)                # abort se mudou durante o pack
_verify_pack_file(tar_tmp, _pack_manifest(src), id)   # manifesto com exclusões
encrypt_profile_from_file(tar_tmp, key, aes_path)     # streaming, .aes.tmp -> replace
if _snapshot_dir(src) != before: unlink aes; abort    # mudou após cifrar
tar_tmp.unlink(finally)                   # limpeza sempre
shutil.rmtree(src)
```

**Decrypt (descifra → unpack → verify):**

| Função | Linha |
| :--- | :--- |
| `restore_profile` | `session.py:154-165` |
| `unlock_profile` | `session.py:380-395` |

```text
decrypt_profile_to_file(aes_path, key, plain_tar_tmp)   # streaming p/ disco
_unpack_profile(plain_tar_tmp, tmp_dir)                 # tarfile abre path
expected = _tar_manifest(plain_tar_tmp)  ·  got = _dir_manifest(tmp_dir)  # full
tmp.replace(dest) · plain_tar_tmp.unlink(finally)
```

- `_unpack_profile` / `_tar_manifest` ganham suporte a `Path | bytes` (ou variantes
  `_from_file`) para os testes que continuam passando `bytes` continuarem verdes.
- `_unpack_profile_legacy` (formato pré-Fase 6 → erro explícito) inalterado.

---

## 5. Testes

### Novos

| Teste | O que cobre |
| :--- | :--- |
| round-trip streaming ⇄ one-shot | interop de formato (cifra one-shot → descifra stream e vice-versa; bytes idênticos) |
| senha errada / arquivo truncado no stream | `PermissionError` / erro explícito, mesmo contrato de hoje |
| pack com `cache2/` presente | manifesto do tar **exclui**; `_pack_manifest` bate; `storage/` segue dentro |
| **restore de archive legado com caches** | regressão da tabela 4.3: `_dir_manifest` full valida tar antigo |
| foco/Enter | `tests/test_ui_static.py`: `onMounted` + `.focus()` em Login/Unlock |

### Gates (repo)

```bash
ruff check .
mypy pwm adapter
pytest                      # completo (356+); afetados: test_crypto,
                            # test_session_integrity, test_restore, test_session,
                            # test_effective, test_vault, test_ui_static, chaos
node --check ui/components/LoginView.js ui/components/UnlockView.js
```

---

## 6. Deploy (após implementação — executado pelo usuário)

```bash
./scripts/install-service.sh       # reinstala no venv do serviço + restart
# ou mínimo:  <venv>/bin/pip install . && systemctl --user restart pwa-manager
```

- Boot seguro com `install_mode=true`: o start só sobe o watcher, **não** roda
  `apply_state`.
- Smoke: login (ver foco + Enter), unlock (idem), `systemctl --user status pwa-manager`,
  `pwm db verify-integrity`.

## 7. Pendências futuras (fora desta rodada)

1. **Desligar o modo instalação** (flag ON desde o incidente): UI após este fix —
   o plano de desativação cifrará o perfil de 1,17 GB (agora viável com streaming +
   caches excluídos) e convergerá os 13 perfis recém-cifrados via `apply_state`.
2. **Busy-state no `InstallModeToggle`** (desabilita o checkbox durante o POST) —
   evita o duplo-clique que bagunçou o estado do incidente.
3. Ajustar o timestamp do ActionLog para o relógio local do sistema (hoje usa o
   relógio do browser; divergência TZ -03 vs UTC).
