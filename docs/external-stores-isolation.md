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
> Status: **planejado — NÃO implementado.** Este doc é o passo anterior à
> implementação; nenhum arquivo de código foi alterado por causa dele.

---

## 0. Estado atual e evidências (só-leitura, máquina real 2026-09-29)

### 0.1 O app tem dois mundos de caminho — só um deles é isolável por `PWM_DATA_DIR`

| ID | Store | Caminho | Isola com `PWM_DATA_DIR`? | Override próprio |
| :-- | :--- | :--- | :--- | :--- |
| ES-1 | Dados do app | `data/` → DB, vault, `.aes`, backups, logs | ✅ `pwm/config.py:11` | `PWM_DB_PATH` (`:14`), `PWM_PROFILES_DIR` (`:12`), `PWM_BACKUP_DIR` (`:13`), `PWM_VAULT_PATH` (`:18`) |
| ES-2 | Arquivos `.aes` dos profiles reais | `data/real-profiles/` | ✅ `pwm/config.py:21-23` (deriva de `DATA_DIR`) | `PWM_REAL_ARCHIVE_DIR` |
| ES-3 | **Profiles reais (host)** | `~/.local/share/firefoxpwa/profiles` | ❌ `pwm/profiles_io.py:33-35` | `PWM_REAL_PROFILES_DIR` |
| ES-4 | **Catálogo do firefoxpwa (host)** | `~/.local/share/firefoxpwa/config.json` | ❌ `pwm/firefoxpwa.py:23-36` | `PWM_FIREFOX_CONFIG` |
| ES-5 | **Launchers (host)** | `~/.local/share/applications` | ❌ `pwm/desktop.py:10` — literal, `Path.home()` | **nenhum** |
| ES-6 | **Config vivo (host)** | `~/.config/pwa-manager/config.json` | ❌ `pwm/config.py:27-32` | `PWM_LIVE_CONFIG` |

> 4 de 6 stores ficam **fora** de `DATA_DIR`; um deles (ES-5) nem tem
> variável de override.

### 0.2 A assimetria que transformou um bug em perda de dados

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| ES-7 | Leitura e escrita da **fonte** vão ao store **não** isolado (ES-3) | `pwm/profiles_io.py:38-39` `profile_path()` → `REAL_PROFILES_DIR / id` |
| ES-8 | O **arquivo `.aes`** vai ao store **isolado** (ES-2) | `pwm/profiles_io.py:42-48` `archive_path()` → `config.REAL_ARCHIVE_DIR` |
| ES-9 | Depois do cifrar, a fonte é apagada | `pwm/session.py:275` (`archive_profile`), `:348` (`lock_profile`), `:475` (`secure_lock`) — `shutil.rmtree(profile_dir)` |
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
| ES-11 | `tests/conftest.py` | Isola por **monkeypatch de path**, não por env — não vale em subprocesso | `tests/conftest.py:25-55` (12 `setattr` + `PWM_FIREFOX_CONFIG` em `:55`) |
| ES-12 | `tests/chaos/test_chaos.py` | Fixture de subprocesso cobre **4 de 6** stores (ES-1, ES-2, ES-3, ES-6) — falta `PWM_FIREFOX_CONFIG` (ES-4) e `APPS_DIR` (ES-5) | `tests/chaos/test_chaos.py:31-39` |
| ES-13 | Testes de hermeticidade | **Não existe** nenhum teste que afirme "nenhum caminho resolve para `$HOME`" | grep `HOME, hermetic, isolation` em `tests/` → zero |
| ES-14 | Constantes bindadas no import | Os paths são **constantes de módulo**, por isso o monkeypatch e a fragilidade | `desktop.APS_DIR`, `profiles_io.REAL_PROFILES_DIR`, `config.LIVE_CONFIG_PATH` |

### 0.5 Por que é contido: dá para guardar num lugar só

| ID | Achado | Evidência |
| :-- | :--- | :--- |
| ES-15 | O binário `firefoxpwa` só é invocado em **modo leitura** | `pwm/firefoxpwa.py:74` → `firefoxpwa profile list`; grep de `subprocess` em `pwm/` → só esse e `profiles_io.py:132` (`lsof`, leitura) |
| ES-16 | Toda mutação de host sai de **6 pontos** no nosso código | `catalog.save_catalog` · `desktop.toggle_visibility` · `session.*` · `profiles.clean_cache` · `merge.publish_config` · `sync.restore_snapshot` / `resolve_real_pending_discard` (detalhado no §2) |
| ES-17 | O serviço instalado já declara explicitamente seus paths por `Environment=` | `systemd/pwa-manager.service:30-33` (`PWM_LOG_LEVEL`, `PWM_PORT`, `PWM_DATA_DIR`, `PWM_ENV_FILE`) |

---

## 1. Decisões (fechadas com o usuário, 2026-09-29)

| # | Decisão | Escolha |
| :-- | :--- | :--- |
| ES-D1 | **Raiz única** | `PWM_EXTERNAL_HOME` ancora os 4 stores de host. Default = `Path.home()` → **comportamento idêntico ao de hoje** quando a variável está ausente |
| ES-D2 | Precedência | override fino > raiz + sufixo > default atual. `PWM_APPS_DIR` é **novo** (ES-5 hoje não tem override) |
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

### E1 · `pwm/external.py` (novo módulo)

- `EXTERNAL_HOME` + `external_home()` — `PWM_EXTERNAL_HOME` se declarado,
  senão `Path.home()`.
- `REAL_PROFILES_DIR`, `FIREFOXPWA_CONFIG`, `APPS_DIR`, `LIVE_CONFIG_PATH` —
  derivados da raiz com os sufixos atuais (`.local/share/firefoxpwa/…`,
  `.local/share/applications`, `.config/pwa-manager/config.json`), honrando
  `XDG_DATA_HOME` só quando a raiz é a default.
- Overrides finos com precedência (ES-D2): `PWM_REAL_PROFILES_DIR`,
  `PWM_FIREFOX_CONFIG`, `PWM_APPS_DIR` (novo), `PWM_LIVE_CONFIG`.
- `assert_writable(path)` (ES-D4) + `HostStoreBlockedError` (ES-D6) +
  `status()` para o `deps-check`.
- **Sem** import de `pwm.config` (evita ciclo: `config` vai importar dele).

### E2 · `pwm/config.py:27-32` — `LIVE_CONFIG_PATH` passa a vir de `external`

- Re-export mantido: `sync.py:8` e `recovery.py:7` fazem
  `from pwm.config import LIVE_CONFIG_PATH` (bind no namespace) — continuam
  funcionando sem mudança.

### E3 · `pwm/profiles_io.py:33-35` — `REAL_PROFILES_DIR` deriva da raiz

- Mantém `PWM_REAL_PROFILES_DIR` como override fino.
- `_default_real_profiles_dir()` (`:26-29`) vira o ramo "raiz default".

### E4 · `pwm/firefoxpwa.py:18-36` — candidatos do `find_config_path()` da raiz

- Aplica ES-D3 (fallback Flatpak só na raiz default).
- Mantém `PWM_FIREFOX_CONFIG`.

### E5 · `pwm/desktop.py:10` — `APPS_DIR` da raiz + override novo

- Fecha o único store **sem** variável de override (ES-5).

### E6 · Guarda nos 6 pontos de escrita (ES-16)

| # | Ponto | O que muta | Chamada |
| :-- | :--- | :--- | :--- |
| E6.1 | `pwm/catalog.py:60` `save_catalog` | ES-4 `config.json` (`:67` `write_text`, `:69` `replace`) | no início |
| E6.2 | `pwm/desktop.py:70` `toggle_visibility` | ES-5 (`:83` rename, `:89` `chmod`, `:105` `update-desktop-database`) | no início |
| E6.3 | `pwm/session.py` — `archive_profile`, `lock_profile`, `unlock_profile`, `secure_lock`, `restore_profile` | ES-3: `rmtree` em `:275`, `:348`, `:475`; tmp em `:157`, `:169`, `:381`, `:393`; `tmp.replace(dest)` em `:166`, `:390` | **no início de cada função** (5 chamadas cobrem os 9 destinos) |
| E6.4 | `pwm/profiles.py:115` `clean_cache` | ES-3: `cache2`/`startupCache`/`shader-cache` dentro do profile real (`:12`, `:121`) | no início |
| E6.5 | `pwm/merge.py:104` `publish_config` | ES-6 só na cópia final (`:122` `shutil.copy2(out, live)`); o snapshot em `DATA_DIR` (`:117`) é **sempre liberado** | antes do `copy2` |
| E6.6 | `pwm/sync.py:259` `restore_snapshot` (`:273` `copy2`) e `:345` `resolve_real_pending_discard` (`:362` `rmtree`) | ES-6 e ES-3 | no início de cada uma |

> `sync.py:218`, `:288`, `:300`, `:321`, `:341` operam sobre `PROFILES_DIR`
> (`data/profiles/`, ES-1) ou sobre `REAL_ARCHIVE_DIR` (ES-2) — **não** são
> stores de host e ficam de fora da guarda. `resolve_real_missing_forget`
> (`:366`) só mexe no DB e delega a escrita a `publish_config` (E6.5).

### E7 · `pwm/cli.py:82` `deps-check` — `ES-D7`

- Imprime os 4 caminhos resolvidos + `stores externos: liberados/bloqueados`.
- **exit 1** sem autorização, com as 2 correções na mensagem (mesma forma do
  `FG-D1`/`FG-D3`: `PWM_HOST_STORES=1` na unit, ou `PWM_EXTERNAL_HOME`).

### E8 · Instalação — `ES-D8`

- `systemd/pwa-manager.service:30-33` → `Environment=PWM_HOST_STORES=1`.
- `scripts/install-service.sh` → idem no render da unit e no shim da CLI
  (`:351-353`, junto de `PWM_DATA_DIR`/`PWM_ENV_FILE`).

### E9 · Docs

- Este arquivo (§1 já é a fonte das decisões).
- `docs/runtime-production.md` → `Environment=` da unit.
- `docs/troubleshooting.md` → a mensagem de `HostStoreBlockedError`.
- `docs/firefoxpwa-guard-and-fresh-start.md` §8 → nota de que a causa raiz
  do incidente de 29/09 foi corrigida por este doc.

---

## 3. Testes (332 → ~341)

| # | Teste | Arquivo | Por que existe |
| :-- | :--- | :--- | :--- |
| T1 | **Hermeticidade em subprocesso** — `PWM_EXTERNAL_HOME=$tmp` → nenhum dos 4 caminhos cai no `$HOME` | `tests/test_external_stores.py` (novo) | **é o teste que teria pegado o incidente**; só subprocesso vale, porque as constantes são bindadas no import (ES-14) |
| T2 | Guarda negativa nos 6 pontos de E6 → `HostStoreBlockedError` **e** filesystem intocado | idem | prova que o bloqueio não é só sinalização |
| T3 | Guarda positiva: com `PWM_HOST_STORES=1` escreve; com `PWM_EXTERNAL_HOME=$tmp` escrita **sem** a flag escreve | idem | cobre os dois ramos de ES-D4 |
| T4 | **Regressão do incidente** — `DATA_DIR` em `/tmp` + store apontando para "host" fake, sem declaração → `archive_profile` não toca o store | idem | reproduz o cenário exato de 29/09 |
| T5 | Precedência: override fino > raiz > default (ES-D2) | idem | |
| T6 | `conftest.py` → `setenv("PWM_EXTERNAL_HOME", str(tmp_path))` + `delenv("PWM_HOST_STORES")`; monkeypatches existentes mantidos | `tests/conftest.py` | os 332 atuais continuam verdes sem flag |
| T7 | Fixture de caos ganha a raiz → fecha o gap **4/6 → 6/6** | `tests/chaos/test_chaos.py:31-39` | ES-12 |
| T8 | `deps-check` nos 3 estados: sem autorização = exit 1 · com flag = 0 · com raiz = 0 | `tests/test_deps_check.py` | ES-D7 |

---

## 4. Riscos e notas

| Risco | Mitigação |
| :-- | :-- |
| Serviço instalado **quebra no boot** se o venv for atualizado sem a unit nova | o hard block é o comportamento desejado (ES-D7) com mensagem clara no journal; regra operacional: **código + re-rodar `scripts/install-service.sh` na mesma hora** |
| A guarda só passa a valer quando o venv instalado for atualizado | até lá **zero mudança de comportamento** — o venv atual é build não-editável antigo e não pega o código novo |
| `PWM_HOST_STORES` no `.env` derruba o boot (`extra="forbid"`, `RP-10`) | ler só de `os.environ`; **nunca** documentar como chave de `.env` — só como `Environment=` da unit (mesma nota do `FG-D3`) |
| Raiz declarada esconde o fallback Flatpak | ES-D3: fallback mantido só na raiz default, documentado no `runtime-production.md` |
| `restore_profile` precisa escrever `.restore-<id>` **dentro** de ES-3 | a guarda libera com a raiz declarada ou com a flag — o caso sem nenhuma das duas é justamente o que deve bloquear |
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

- [ ] E1 `pwm/external.py` (raiz, 4 paths, `assert_writable`, `status`)
- [ ] E2 `config.py` re-export de `LIVE_CONFIG_PATH`
- [ ] E3 `profiles_io.py` `REAL_PROFILES_DIR` da raiz
- [ ] E4 `firefoxpwa.py` `find_config_path()` da raiz + `ES-D3`
- [ ] E5 `desktop.py` `APPS_DIR` da raiz + `PWM_APPS_DIR`
- [ ] E6 guarda nos 6 pontos de escrita (tabela §2)
- [ ] E7 `pwm deps-check` imprime paths + exit 1 sem autorização
- [ ] E8 unit + shim com `Environment=PWM_HOST_STORES=1`
- [ ] E9 docs (`runtime-production.md`, `troubleshooting.md`, §8 do plano FG)
- [ ] T1 hermeticidade em subprocesso
- [ ] T2 guarda negativa nos 6 pontos
- [ ] T3 guarda positiva (flag / raiz)
- [ ] T4 regressão do incidente 29/09
- [ ] T5 precedência de override
- [ ] T6 `conftest.py` com raiz declarada
- [ ] T7 fixture de caos 4/6 → 6/6
- [ ] T8 `deps-check` nos 3 estados
- [ ] Gates: `ruff` · `mypy pwm adapter` · `pytest` · `bash -n` ·
      `systemd-analyze --user verify` · `node --check`
- [ ] **Operação (só ao instalar/atualizar):** re-rodar
      `scripts/install-service.sh` **junto** com a atualização do venv —
      unit e shim ganham a flag; sem isso o `ExecStartPre` falha no journal
      de propósito
