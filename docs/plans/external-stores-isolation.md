# Isolamento dos stores externos do host + guarda de escrita

> Origem: pedido do usuário (2026-09-29), a partir de um **incidente real
> auto-infligido** no mesmo dia — divulgado e remediado antes deste doc:
> subi um servidor de verificação com `PWM_DATA_DIR=/tmp/opencode/pwm-sb`
> para testar o modal de sessão expirada (`docs/firefoxpwa-guard-and-fresh-start.md`,
> Parte C). A variável isola os dados do app, mas **não** os stores do
> firefoxpwa no HOME — o reconcile da sandbox leu os 90 profiles vivos,
> arquivou os `.aes` dentro do próprio `/tmp` e apagou os diretórios reais.
> `rm -rf /tmp/opencode/pwm-sb` levou os arquivos junto. **23 profiles
> ficaram sem cópia viva** (só o snapshot de 24/09), **78 launchers** foram
> renomeados e o `config.json` do firefoxpwa e o config vivo foram
> reescritos. Recuperado com `F0`–`F4` (tar 3,5 G + cópia do snapshot +
> reaplicação de visibilidade); restauro confirmou `run_sync()` e
> `run_full_scan()` em **0 anomalias**.
>
> Escopo fechado com o usuário (2026-09-29), por escolha explícita:
> **(1)** correção em **duas camadas — raiz única + guarda dura** (não só uma
> das duas); **(2)** gatilho da guarda em **opt-in universal
> `PWM_HOST_STORES=1`** — com o custo assumido de a instalação existente
> precisar de 1 re-run do `scripts/install-service.sh` (ou editar 1 linha na
> unit) quando o venv for atualizado.
>
> Status: **executado (2026-09-30)** — `E1`…`E9` + `T1`…`T8` implementados,
> gates verdes (`ruff` · `mypy pwm adapter` · **`pytest 356`** · `bash -n` ·
> `systemd-analyze --user verify` na unit renderizada · `node --check`).
> A implementação encontrou **erros de especificação neste doc** — corrigidos
> e registrados em **§0.6** (não era `archive_profile`/`clean_cache` que
> tocavam o host). Só resta o item operacional do §6 (re-rodar o installer
> junto com a atualização do venv).

---

## 0. Estado atual e evidências (só-leitura, máquina real 2026-09-29)

### 0.1 O app tem dois mundos de caminho — só um deles é isolável por `PWM_DATA_DIR`

| ID | Store | Caminho | Isola com `PWM_DATA_DIR`? | Override próprio |
| :-- | :--- | :--- | :--- | :--- |
| ES-1 | Dados do app | `data/` → DB, vault, `.aes`, backups, logs | ✅ `pwm/config.py:11` | `PWM_DB_PATH` (`:14`), `PWM_PROFILES_DIR` (`:12`), `PWM_BACKUP_DIR` (`:13`), `PWM_VAULT_PATH` (`:18`) |
| ES-2 | Arquivos `.aes` dos profiles reais | `data/real-profiles/` | ✅ `pwm/config.py:21-23` (deriva de `DATA_DIR`) | `PWM_REAL_ARCHIVE_DIR` |
| ES-3 | **Profiles reais (host)** | `~/.local/share/firefoxpwa/profiles` | ❌ `pwm/profiles_io.py:29` (ancora em `PWM_EXTERNAL_HOME`, nunca em `PWM_DATA_DIR`) | `PWM_REAL_PROFILES_DIR` |
| ES-4 | **Catálogo do firefoxpwa (host)** | `~/.local/share/firefoxpwa/config.json` | ❌ `pwm/firefoxpwa.py:19-40` | `PWM_FIREFOX_CONFIG` |
| ES-5 | **Launchers (host)** | `~/.local/share/applications` | ❌ `pwm/desktop.py:12` — derivava de `Path.home()` literal | ~~nenhum~~ → `PWM_APPS_DIR` (criado em E5) |
| ES-6 | **Config vivo (host)** | `~/.config/pwa-manager/config.json` | ❌ `pwm/config.py:31` | `PWM_LIVE_CONFIG` |

> 4 de 6 stores ficam **fora** de `DATA_DIR`; antes desta correção um deles
> (ES-5) nem tinha variável de override. `PWM_DATA_DIR` continua sem isolar
> nenhum dos quatro — quem isola agora é a raiz única (ES-D1).

### 0.2 A assimetria que transformou um bug em perda de dados

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| ES-7 | Leitura e escrita da **fonte** vão ao store **não** isolado (ES-3) | `pwm/profiles_io.py:32-33` `profile_path()` → `REAL_PROFILES_DIR / id` |
| ES-8 | O **arquivo `.aes`** vai ao store **isolado** (ES-2) | `pwm/profiles_io.py:36-42` `archive_path()` → `config.REAL_ARCHIVE_DIR` |
| ES-9 | O `rmtree` que apagou os profiles reais é o do **`lock_profile`** | `pwm/session.py:294` def · `:349` `shutil.rmtree(src)` com `src = profiles_io.profile_path()` (ES-3), disparado por `effective.lock_all`/`retry_pending` — ver §0.6: `archive_profile` (`:275`) e `secure_lock` (`:477`) mexem em `PROFILES_DIR` (ES-1) e **não** são host store |
| ES-10 | Resultado: com `PWM_DATA_DIR` customizado, **apaga-se o original e guarda-se a cópia numa raiz efêmera** | na sandbox os `.aes` foram para `/tmp/opencode/pwm-sb/real-profiles/` e sumiram com o `rm -rf` |

### 0.3 Passo a passo do incidente (2026-09-29)

| # | Passo | Evidência observada |
| :-- | :--- | :--- |
| 1 | Servidor de verificação sobe com `PWM_DATA_DIR=/tmp/opencode/pwm-sb` | só o data dir foi setado — **1 de 6** |
| 2 | DB, log e `.aes` apontam para `/tmp`; os 4 stores de host continuam no HOME | ES-3…ES-6 |
| 3 | Dashboard faz o reconcile F10 (`ui/components/Dashboard.js:26-31`) | idempotente no *seu* DB, mas opera sobre os paths de host |
| 4 | `archive_profile`/`secure_lock` lê os profiles **vivos**, cifra para `/tmp`, `rmtree` do real | ES-7…ES-10 |
| 5 | Mesma raiz para os **78 launchers** (`APPS_DIR` sem override nenhum) | histograma de ctime: 71 renomeados às **18:09:21**, 7 às **18:17:17**; pré-teste drift = **0** (os 12 ocultos legítimos têm ctime 27/09 14:30) |
| 6 | Mesma raiz para o `config.json` do firefoxpwa (90 → 19 sites) e o config vivo (12 → 1 personas) | restaurados de `*.pwm.bak` / `config.complete.json` |
| 7 | `rm -rf /tmp/opencode/pwm-sb` destrói os arquivos `.aes` | **perda definitiva da cópia viva** |
| 8 | Nenhuma pista no log/DB do serviço instalado | `pwm.log` mudo entre **18:00:58** e **18:34:18**; `persona_manager.db` ctime **12:59:23**; nenhum `.aes` novo após 18:00 |

### 0.4 Por que escapou: isolar tudo exige **5 knobs** — e um store nem tem knob

| ID | Camada | Achado | Evidência |
| :-- | :--- | :--- | :--- |
| ES-11 | `tests/conftest.py` | Isola por **monkeypatch de path**, não por env — não vale em subprocesso | `tests/conftest.py:12-65` (`setattr` por módulo + `PWM_FIREFOX_CONFIG` em `:61`) |
| ES-12 | `tests/chaos/test_chaos.py` | Fixture de subprocesso cobria **4 de 6** stores (ES-1, ES-2, ES-3, ES-6) — faltavam `PWM_FIREFOX_CONFIG` (ES-4) e `APPS_DIR` (ES-5); **fechado por T7** com a raiz | `tests/chaos/test_chaos.py:31-48` |
| ES-13 | Testes de hermeticidade | **Não existe** nenhum teste que afirme "nenhum caminho resolve para `$HOME`" | grep `HOME, hermetic, isolation` em `tests/` → zero |
| ES-14 | Constantes bindadas no import | Os paths são **constantes de módulo**, por isso o monkeypatch e a fragilidade | `desktop.APS_DIR`, `profiles_io.REAL_PROFILES_DIR`, `config.LIVE_CONFIG_PATH` |

### 0.5 Por que é contido: dá para guardar num lugar só

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| ES-15 | O binário `firefoxpwa` só é invocado em **modo leitura** | `pwm/firefoxpwa.py:78` → `firefoxpwa profile list`; grep de `subprocess` em `pwm/` → só esse e `profiles_io.py:126` (`lsof`, leitura) |
| ES-16 | Toda mutação de host sai de **10 chamadas** em 7 funções do nosso código (contagem corrigida na execução, §0.6) | `save_catalog` · `backup_catalog` · `restore_catalog` · `toggle_visibility` · `lock_profile` · `unlock_profile` · `resolve_real_pending_discard` · `publish_config` · `restore_snapshot` · `adapter _sync_live_config` — detalhado na tabela E6 |
| ES-17 | O serviço instalado já declara explicitamente seus paths por `Environment=` | `systemd/pwa-manager.service:30-37` (`PWM_LOG_LEVEL`, `PWM_PORT`, `PWM_DATA_DIR`, `PWM_ENV_FILE`, `PWM_HOST_STORES`) |

### 0.6 Erros de especificação deste doc, achados na implementação (2026-09-30)

| # | O que o doc dizia | O que o código mostra | O que foi feito |
| :-- | :--- | :--- | :--- |
| ES-18 | `ES-9`/`E6.3`: `archive_profile` e `secure_lock` apagavam o profile **real** | os dois trabalham sobre `PROFILES_DIR` (`data/profiles/`, ES-1) — que o `PWM_DATA_DIR` **já isola**. O `rmtree` real é o de `lock_profile` (`session.py:349`), chamado por `effective.lock_all` | guarda movida para `lock_profile`/`unlock_profile`; `archive_profile`, `restore_profile` e `secure_lock` ficam **fora** |
| ES-19 | `E6.4`: `profiles.clean_cache` escrevia no profile real | `clean_cache` usa `PROFILES_DIR / profile_id` (ES-1) | ponto removido da guarda |
| ES-20 | `ES-16`: "6 pontos" | são **10 chamadas**: faltavam `catalog.backup_catalog` (`:81`), `catalog.restore_catalog` (`:362`), `sync.restore_snapshot` (`:268`) e o **7º módulo** `adapter/routes/system.py:131` `_sync_live_config` (escreve ES-6 direto) | todos ganharam guarda |
| ES-21 | `E1`: honrar `XDG_DATA_HOME` na raiz default | `profiles_io` honrava; `firefoxpwa.py` e `desktop.py` não (bugs latentes com `XDG_DATA_HOME` setado) | os 3 stores de data-home passam a honrar, **só** na raiz default (`external._data_home`) |
| ES-22 | `ES-5`: ES-5 "não tem override" | verdadeiro antes; a guarda exigiria um knob novo para declarar o menu fora da raiz | criado `PWM_APPS_DIR` (E5/ES-D2) |

---

## 1. Decisões (fechadas com o usuário, 2026-09-29)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| ES-D1 | **Raiz única** | `PWM_EXTERNAL_HOME` ancora os 4 stores de host. Default = `Path.home()` → **comportamento idêntico ao de hoje** quando a variável está ausente |
| ES-D2 | Precedência | override fino > raiz + sufixo > default atual. `PWM_APPS_DIR` é **novo** (ES-5 antes não tinha override) |
| ES-D3 | Fallback Flatpak | `~/.var/app/org.mozilla.firefox/...` (`firefoxpwa.py:29-35`) **só** quando a raiz é a default — com raiz declarada ele sumiria por engano |
| ES-D4 | A guarda decide pelo **path**, não pela env | `assert_writable(p)` libera se `p` está sob `DATA_DIR`, **ou** sob `PWM_EXTERNAL_HOME` **declarado**, **ou** `PWM_HOST_STORES=1` |
| ES-D5 | Escape hatch | `PWM_HOST_STORES=1` lido de **`os.environ` direto**, nunca do `Settings` (`config.py:46` `extra="forbid"` → chave desconhecida derruba o boot, padrão `FG-D3`/`RP-10`) |
| ES-D6 | Erro | exceção tipada `HostStoreBlockedError` com mensagem acionável citando as **duas** correções (raiz ou flag). Propaga — **sem mudança de API** |
| ES-D7 | `pwm deps-check` | imprime os 4 caminhos resolvidos + estado da guarda e dá **exit 1** sem autorização (hard block no `ExecStartPre`, igual ao `FG-D1`) |
| ES-D8 | Instalação | `systemd/pwa-manager.service` e o shim de `scripts/install-service.sh` ganham `Environment=PWM_HOST_STORES=1` |
| ES-D9 | Alternativas rejeitadas | **(a)** derivar os stores de `PWM_DATA_DIR` — quebraria o serviço, que já usa `DATA_DIR` customizado sem declarar stores; **(b)** arquivo de "dono" first-writer-wins — a ordem de subida decidiria quem é dono e poderia bloquear o serviço; **(c)** heurística "DATA_DIR fora do `$HOME`" — implícita, pegaria só o caso ocorrido e deixaria passar sandbox dentro do `$HOME` |

### 1.1 Por que só uma das duas camadas não bastaria

| Camada sozinha | Pega o incidente? |
| :-- | :-- |
| Só a **raiz única** | ❌ eu declarei **1 dos 6 stores** (`PWM_DATA_DIR`); a raiz única viria a ser 1 só, mas quem esquecer de novo continua destruindo o host |
| Só a **guarda** | ✅ pega, mas mantém a armadilha dos 5 knobs (ES-11…ES-14) |
| **As duas** (escolhido) | ✅ salva quem esquece **e** torna o isolamento tudo-ou-nada |

---

## 2. Plano de implementação

Ordem: **E1 → E2 → E3 → E4 → E5 → E6 → E7 → E8 → E9** (E1 é pré-requisito:
tudo o mais depende da resolução de paths existir num lugar só).

### E1 · `pwm/external.py` (novo módulo) ✅

- `EXTERNAL_HOME` + `external_home()` — `PWM_EXTERNAL_HOME` se declarado,
  senão `Path.home()`.
- `real_profiles_dir()`, `firefoxpwa_config_path()`, `apps_dir()`,
  `live_config_path()` + `store_paths()` — derivados da raiz com os sufixos
  atuais (`.local/share/firefoxpwa/…`, `.local/share/applications`,
  `.config/pwa-manager/config.json`), honrando `XDG_DATA_HOME` só quando a
  raiz é a default (`_data_home()`).
- Overrides finos com precedência (ES-D2): `PWM_REAL_PROFILES_DIR`,
  `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR` (novo), `PWM_LIVE_CONFIG`.
- `can_write()` + `assert_writable(path)` (ES-D4) + `HostStoreBlockedError`
  (ES-D6) + `status()` para o `deps-check`.
- **Sem** import de `pwm.config` no topo (evita ciclo: `config` importa este
  módulo); `DATA_DIR` é lido por `_data_dir()` **lazy**.

### E2 · `pwm/config.py:31` — `LIVE_CONFIG_PATH` passa a vir de `external` ✅

- Re-export mantido: `sync.py:8` e `recovery.py:7` fazem
  `from pwm.config import LIVE_CONFIG_PATH` (bind no namespace) — continuam
  funcionando sem mudança.

### E3 · `pwm/profiles_io.py:29` — `REAL_PROFILES_DIR` deriva da raiz ✅

- Mantém `PWM_REAL_PROFILES_DIR` como override fino.
- `_default_real_profiles_dir()` foi **movido** para `external._data_home()`.

### E4 · `pwm/firefoxpwa.py:19-40` — candidatos do `find_config_path()` da raiz ✅

- Aplica ES-D3 (fallback Flatpak, `:31-37`, só na raiz default).
- Mantém `PWM_FIREFOX_CONFIG` (inclusive o "override ausente → `None`").

### E5 · `pwm/desktop.py:12` — `APPS_DIR` da raiz + override novo ✅

- Fecha o único store **sem** variável de override (ES-5/ES-22).

### E6 · Guarda nos **10** pontos de escrita (ES-16, corrigido em ES-20) ✅

| # | Ponto | O que muta | Chamada |
| :-- | :--- | :--- | :--- |
| E6.1 | `pwm/catalog.py:61` `save_catalog` (`:66`) | ES-4 `config.json` (`:69` `write_text`, `:71` `replace`) | após resolver o path |
| E6.2 | `pwm/catalog.py:75` `backup_catalog` (`:81`) | ES-4 `.pwm.bak` no mesmo dir (`:83` `copy2`, `:87` `chmod`) | após resolver `bak` |
| E6.3 | `pwm/catalog.py:354` `restore_catalog` (`:362`) | ES-4 (`:363` `copy2` por cima do atual) | antes do `copy2` |
| E6.4 | `pwm/desktop.py:72` `toggle_visibility` (`:75`) | ES-5 (`:86` rename, `:92` `chmod`, `:108` `update-desktop-database`) | no início |
| E6.5 | `pwm/session.py:294` `lock_profile` (`:311`) | ES-3: `rmtree` em `:349` + `.aes` em ES-2 | no início |
| E6.6 | `pwm/session.py:360` `unlock_profile` (`:370`) | ES-3: tmp `.restore-*` (`:381`) e `tmp.replace(dest)` (`:392`) | no início |
| E6.7 | `pwm/sync.py:347` `resolve_real_pending_discard` (`:355`) | ES-3 (`:365` `rmtree`) | no início |
| E6.8 | `pwm/merge.py:105` `publish_config` (`:119`) | ES-6 só na cópia final (`:125` `copy2`); o snapshot em `DATA_DIR` (`:121`) é **sempre liberado** | antes de gerar |
| E6.9 | `pwm/sync.py:259` `restore_snapshot` (`:268`) | ES-6 (`:275` `copy2`) | no início |
| E6.10 | `adapter/routes/system.py:119` `_sync_live_config` (`:131`) | ES-6 (`:133` `write_text`) | antes do `mkdir` |

> `sync.py:218`, `:288`, `:300`, `:321`, `:323`, `:341` operam sobre
> `PROFILES_DIR` (`data/profiles/`, ES-1) ou sobre `REAL_ARCHIVE_DIR`
> (ES-2) — **não** são stores de host e ficam de fora da guarda.
> `resolve_real_missing_forget` (`:366`) só mexe no DB e delega a escrita a
> `publish_config` (E6.8). `archive_profile`/`restore_profile`/`secure_lock`
> e `profiles.clean_cache` também são ES-1 (ES-18/ES-19).

### E7 · `pwm/cli.py:82` `deps-check` — `ES-D7` ✅

- Imprime os 4 caminhos resolvidos com `✓`/`✗` por store.
- **exit 1** sem autorização, com as 2 correções na mensagem (mesma forma do
  `FG-D1`/`FG-D3`: `PWM_HOST_STORES=1` na unit, ou `PWM_EXTERNAL_HOME`).

### E8 · Instalação — `ES-D8` ✅

- `systemd/pwa-manager.service:37` → `Environment=PWM_HOST_STORES=1`
  (linhas `:30-37`).
- `scripts/install-service.sh` → export na própria execução (`:219`) e no
  shim da CLI (`:358`, junto de `PWM_DATA_DIR`/`PWM_ENV_FILE`).
- `scripts/dev.sh:16` → mesmo export para o dev server (risco §4).

### E9 · Docs ✅

- Este arquivo (§0.6 + §1 já são a fonte das decisões e correções).
- `docs/runtime-production.md` §F2.1 → `Environment=PWM_HOST_STORES=1` +
  shim.
- `docs/troubleshooting.md` → seção "Escrita bloqueada em store externo do
  host (ES-D7)".
- `docs/firefoxpwa-guard-and-fresh-start.md` §8.1 → nota de que a causa
  raiz do incidente de 29/09 foi corrigida por este doc.

---

## 3. Testes (332 → **356**)

| # | Teste | Arquivo | Por que existe |
| :-- | :--- | :--- | :--- |
| T1 | **Hermeticidade em subprocesso** — `PWM_EXTERNAL_HOME=$tmp` → nenhum dos 4 caminhos cai no `$HOME` | `tests/test_external_stores.py` (novo) | **é o teste que teria pegado o incidente**; só subprocesso vale, porque as constantes são bindadas no import (ES-14) |
| T2 | Guarda negativa nos **10** pontos de E6 → `HostStoreBlockedError` **e** filesystem intocado (por ponto, com fixture própria) | idem | prova que o bloqueio não é só sinalização |
| T3 | Guarda positiva: com `PWM_HOST_STORES=1` escreve; com `PWM_EXTERNAL_HOME=$tmp` escrita **sem** a flag escreve | idem | cobre os dois ramos de ES-D4 |
| T4 | **Regressão do incidente** — `DATA_DIR` próprio + store apontando para "host" fake, sem declaração → `lock_profile` não toca o store | idem | reproduz o cenário exato de 29/09 (ES-18) |
| T5 | Precedência: override fino > raiz > default (ES-D2) | idem | |
| T6 | `conftest.py:22-23` → `setenv("PWM_EXTERNAL_HOME", str(tmp_path))` + `delenv("PWM_HOST_STORES")`; monkeypatches existentes mantidos | `tests/conftest.py` | os 332 atuais continuam verdes sem flag |
| T7 | Fixture de caos ganha a raiz + varre todo `PWM_*` herdado → fecha o gap **4/6 → 6/6** | `tests/chaos/test_chaos.py:31-48` | ES-12 |
| T8 | `deps-check` nos 3 estados: sem autorização = exit 1 · com flag = 0 · com raiz = 0 (+ knobs fora de `Settings` + unit/scripts com a flag) | `tests/test_deps_check.py` | ES-D7/ES-D8 |

---

## 4. Riscos e notas

| Risco | Mitigação |
| :-- | :-- |
| Serviço instalado **quebra no boot** se o venv for atualizado sem a unit nova | o hard block é o comportamento desejado (ES-D7) com mensagem clara no journal; regra operacional: **código + re-rodar `scripts/install-service.sh` na mesma hora** |
| A guarda só passa a valer quando o venv instalado for atualizado | até lá **zero mudança de comportamento** — o venv atual é build não-editável antigo e não pega o código novo |
| `PWM_HOST_STORES` no `.env` derruba o boot (`extra="forbid"`, `RP-10`) | ler só de `os.environ`; **nunca** documentar como chave de `.env` — só como `Environment=` da unit (mesma nota do `FG-D3`) |
| Raiz declarada esconde o fallback Flatpak | ES-D3: fallback mantido só na raiz default, documentado no `runtime-production.md` |
| `unlock_profile` precisa escrever `.restore-<id>` **dentro** de ES-3 | a guarda libera com a raiz declarada ou com a flag — o caso sem nenhuma das duas é justamente o que deve bloquear |
| Dev server da raiz (`data/` do repo) também passa a exigir declaração | é proposital: ele tem o mesmo poder de destruição; documentado no troubleshooting |
| `tests/conftest.py` deixa de exercitar a guarda nos 332 atuais | aceito e registrado — é por isso que T2/T3/T4 são obrigatórios |

---

## 5. Fora do escopo (registrado)

- **Derivar os stores de `PWM_DATA_DIR`** — rejeitado em ES-D9(a).
- **Arquivo de dono / first-writer-wins** — rejeitado em ES-D9(b).
- **Heurística "DATA_DIR fora do `$HOME`"** — rejeitado em ES-D9(c).
- **Mudar o modelo de arquivamento** (`archive` → `rmtree`) — a verificação
  de integridade (`F11-D1`) já existe e não falhou; o que falhou foi a
  **durabilidade/localização** do arquivo, resolvida pela guarda.
- **`pwm/recovery.py:12` `MANIFEST_PATH = /tmp/pwm-recovery-manifest.json`**
  — path global compartilhado entre instâncias; artefato somente-leitura de
  baixo risco. Mover para `DATA_DIR` = micro-melhoria não pedida.
- **Isolar o binário `firefoxpwa`** — ele só é chamado em leitura (ES-15) e
  escreve nos próprios paths; não há alvo nosso a isolar.
- **Push/commit** — ação do usuário, como nos doc anteriores.

---

## 6. Ordem de execução e checklist

Ordem: **E1 → E2 → E3 → E4 → E5 → E6 → E7 → E8 → E9 → T1…T8**

- [x] E1 `pwm/external.py` (raiz, 4 paths, `can_write`/`assert_writable`, `status`)
- [x] E2 `config.py` re-export de `LIVE_CONFIG_PATH`
- [x] E3 `profiles_io.py` `REAL_PROFILES_DIR` da raiz
- [x] E4 `firefoxpwa.py` `find_config_path()` da raiz + `ES-D3`
- [x] E5 `desktop.py` `APPS_DIR` da raiz + `PWM_APPS_DIR`
- [x] E6 guarda nos **10** pontos de escrita (tabela §2, corrigida em ES-20)
- [x] E7 `pwm deps-check` imprime paths + exit 1 sem autorização
- [x] E8 unit + shim do installer + `dev.sh` com `PWM_HOST_STORES=1`
- [x] E9 docs (`runtime-production.md`, `troubleshooting.md`, §8.1 do plano FG)
- [x] T1 hermeticidade em subprocesso (`tests/test_external_stores.py`)
- [x] T2 guarda negativa nos 10 pontos
- [x] T3 guarda positiva (flag / raiz)
- [x] T4 regressão do incidente 29/09
- [x] T5 precedência de override
- [x] T6 `conftest.py` com raiz declarada
- [x] T7 fixture de caos 4/6 → 6/6
- [x] T8 `deps-check` nos 3 estados
- [x] Gates: `ruff` · `mypy pwm adapter` · **`pytest 356`** · `bash -n` ·
      `systemd-analyze --user verify` (unit renderizada) · `node --check`
- [ ] **Operação (só ao instalar/atualizar):** re-rodar
      `scripts/install-service.sh` **junto** com a atualização do venv —
      unit e shim ganham a flag; sem isso o `ExecStartPre` falha no journal
      de propósito. **ÚNICO item pendente** (precisa do usuário).
