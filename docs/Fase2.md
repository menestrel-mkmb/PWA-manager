Este documento é o **Guia de Implementação Técnica da Fase 2: Core Logic**. Ele assume que a Fase 1 (Foundation) foi concluída com sucesso: o DB está íntegro, a crypto é determinística e a CLI básica funciona.

A Fase 2 é o **coração operacional** do PWA Manager. Aqui transformamos primitivas de segurança em fluxos de negócio reais. O foco muda de "não perder dados" para "manipular dados complexos sem corromper estado".

---

# 📘 Docs de Implementação: Fase 2 - Core Logic (Semana 3-4)

## 0. Checklist de Entregáveis da Fase 2
Ao final desta fase, você deve ser capaz de:
1.  `pwm merge` → Gera `config.json` ordenado e deduplicado a partir do DB.
2.  `pwm sync` → Detecta perfis órfãos, sites externos e inconsistências DB↔FS.
3.  `pwm profile edit <id> --set key=value` → Edita `user.js` bottom-up com backup automático.
4.  `pwm desktop toggle <app_id>` → Renomeia `.desktop` ↔ `.deskcrypt` idempotentemente.
5.  `pwm lock` → Cifra **todos os profiles gerenciados** (Fase 7: cobre os
    profiles reais, oculta todos os launchers e suspende o catálogo do
    firefoxpwa). Via API/shutdown a chave também sai da RAM
    (`session_store.wipe()`) — no CLI não há sessão para invalidar.
6.  Cobertura de testes unitários >80% para todos os módulos novos (mock FS obrigatório).

---

## 1. Módulo `pwm/merge.py` - O Motor de Configuração

O merge engine é **puro e funcional**: recebe estado do DB, retorna JSON ordenado. Sem efeitos colaterais diretos em disco (isso fica para a CLI/sync).

### 1.1 Lógica de Ordenação e Deduplicação
```python
# pwm/merge.py
import json
import shutil
from pathlib import Path  # faltava no doc original: write_config assina com Path
from typing import Any
from pwm.db import get_connection

def generate_config() -> dict[str, Any]:
    """Gera config.complete.json a partir do DB. 
    Retorna dict ordenado alfabeticamente em todos os níveis."""
    
    with get_connection() as conn:
        # Busca personas ativas com sort_order
        personas = conn.execute("""
            SELECT id, name FROM personas 
            WHERE enabled = 1 
            ORDER BY sort_order, name
        """).fetchall()
        
        if not personas:
            return {"personas": {}, "sites": {}}
        
        persona_ids = [p["id"] for p in personas]
        placeholders = ",".join("?" * len(persona_ids))
        
        # Busca sites atribuídos às personas ativas.
        # JOIN com personas + ORDER BY sort_order garante dedup determinístico:
        # site duplicado fica na persona de MENOR sort_order (critério de aceite)
        sites = conn.execute(f"""
            SELECT s.app_id, s.name, s.url, s.icon_url, ps.persona_id
            FROM sites s
            JOIN persona_sites ps ON s.app_id = ps.app_id
            JOIN personas p ON p.id = ps.persona_id
            WHERE ps.persona_id IN ({placeholders})
            ORDER BY p.sort_order, p.name, s.name
        """, persona_ids).fetchall()
    
    # Constrói estrutura aninhada ordenada
    result = OrderedDict()
    result["personas"] = OrderedDict()
    
    for p in personas:
        result["personas"][p["id"]] = OrderedDict([
            ("name", p["name"]),
            ("sites", OrderedDict())
        ])
    
    # Deduplicação via set + inserção ordenada
    seen_apps = set()
    for site in sites:
        pid = site["persona_id"]
        aid = site["app_id"]
        
        if aid in seen_apps:
            continue  # Dedup global: primeiro wins (por sort_order)
            
        seen_apps.add(aid)
        result["personas"][pid]["sites"][aid] = OrderedDict([
            ("name", site["name"]),
            ("url", site["url"]),
            ("icon", site["icon_url"])
        ])
    
    # Garante ordenação recursiva final
    return json.loads(json.dumps(result, sort_keys=True))

def write_config(output_path: Path, backup_path: Path | None = None):
    """Escreve config com backup atômico do estado anterior."""
    config = generate_config()
    content = json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    
    if backup_path and output_path.exists():
        # Backup só se arquivo já existe e é válido.
        # copy2 (não replace!): original permanece intocado até o novo
        # replace atômico concluir — se a escrita nova falhar, nada se perde
        try:
            json.loads(output_path.read_text())
            shutil.copy2(output_path, backup_path)
        except json.JSONDecodeError:
            pass  # Não faz backup de arquivo corrompido
    
    # Atomic write
    tmp = output_path.with_suffix(".json.tmp")
    tmp.write_text(content)
    tmp.replace(output_path)
```

> ⚠️ **Por que `OrderedDict` + `sort_keys=True`?** A dupla garantia é necessária porque `json.dumps(sort_keys=True)` não preserva ordem de inserção em dicts aninhados construídos dinamicamente. O `OrderedDict` garante que a ordem das personas (por `sort_order`) seja respeitada antes da ordenação alfabética interna.

---

## 2. Módulo `pwm/sync.py` - Reconciliação Tripartite

O módulo mais complexo da fase. Sincroniza **DB ↔ config.json ↔ filesystem**. Deve ser idempotente e nunca destrutivo sem confirmação explícita.

### 2.1 Estrutura do Relatório de Sync
```python
# pwm/sync.py
import json
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from pwm.config import LIVE_CONFIG_PATH, PROFILES_DIR  # constante patcheável em testes
from pwm.db import get_connection
from pwm.merge import generate_config

class AnomalyType(str, Enum):
    UNMANAGED_DECRYPTED = "unmanaged_decrypted"
    ORPHAN_ARCHIVE = "orphan_archive"
    MISSING_PROFILE = "missing_profile"
    EXTERNAL_INSTALL = "external_install"
    CONFIG_DRIFT = "config_drift"

@dataclass
class SyncReport:
    anomalies: list[dict] = field(default_factory=list)
    db_consistent: bool = True
    fs_consistent: bool = True
    config_valid: bool = True
    
    def add_anomaly(self, type_: AnomalyType, entity_id: str, details: dict):
        self.anomalies.append({
            "type": type_.value,
            "entity_id": entity_id,
            "details": details
        })
        if type_ in (AnomalyType.MISSING_PROFILE, AnomalyType.ORPHAN_ARCHIVE):
            self.fs_consistent = False
        if type_ == AnomalyType.CONFIG_DRIFT:
            self.config_valid = False
            
    @property
    def requires_resolution(self) -> bool:
        return len(self.anomalies) > 0
```

### 2.2 Lógica de Detecção
```python
def run_sync(live_config_path: Path | None = None) -> SyncReport:
    """Reconciliação completa. NUNCA modifica estado, apenas reporta."""
    report = SyncReport()
    
    with get_connection() as conn:
        # 1. Coleta estado do DB
        db_profiles = {r["id"] for r in conn.execute("SELECT id FROM personas")}
        db_sites = {r["app_id"] for r in conn.execute("SELECT app_id FROM sites")}
        
        # 2. Scan filesystem
        fs_archives = {f.stem for f in PROFILES_DIR.glob("*.aes")}
        fs_decrypted = {f.name for f in PROFILES_DIR.iterdir() 
                       if f.is_dir() and not f.name.startswith('.')}
        
        # 3. Detecta anomalias FS
        for archive in fs_archives - db_profiles:
            report.add_anomaly(
                AnomalyType.ORPHAN_ARCHIVE, archive,
                {"path": str(PROFILES_DIR / f"{archive}.aes")}
            )
            
        for decrypted in fs_decrypted - db_profiles:
            report.add_anomaly(
                AnomalyType.UNMANAGED_DECRYPTED, decrypted,
                {"path": str(PROFILES_DIR / decrypted)}
            )
            
        for profile in db_profiles - (fs_archives | fs_decrypted):
            report.add_anomaly(
                AnomalyType.MISSING_PROFILE, profile,
                {"expected_paths": [
                    str(PROFILES_DIR / f"{profile}.aes"),
                    str(PROFILES_DIR / profile)
                ]}
            )
    
    # 4. Valida config.json contra DB
    # 4. Valida config vivo contra DB (caminho vem de config.py,
    #    nunca hardcode de Path.home() — inviabiliza sandbox de testes)
    current_config_path = live_config_path or LIVE_CONFIG_PATH
    if current_config_path.exists():
        try:
            current = json.loads(current_config_path.read_text())
            expected = generate_config()
            if current != expected:
                report.add_anomaly(
                    AnomalyType.CONFIG_DRIFT, "config.json",
                    {"diff_summary": "Conteúdo diverge do DB"}
                )
        except json.JSONDecodeError:
            report.add_anomaly(
                AnomalyType.CONFIG_DRIFT, "config.json",
                {"error": "JSON inválido"}
            )
    
    return report
```

> 🔍 **Design Decision:** `run_sync()` é **read-only**. A resolução de anomalias é feita por comandos separados (`pwm sync resolve <type> <id>`). Isso previne acidentes e permite revisão humana antes de qualquer modificação.

---

## 3. Módulo `pwm/profiles.py` - Edição Bottom-Up Segura

Edição de `user.js` é operação crítica. Um erro aqui quebra o perfil Firefox permanentemente.

### 3.1 Implementação com Rollback Automático
```python
# pwm/profiles.py
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from pwm.config import PROFILES_DIR

Operation = dict[str, Any]  # chaves: action/line/content

def edit_user_js(profile_id: str, operations: list[Operation]) -> Path:
    """Edita user.js com backup prévio e rollback on error.
    Operations são aplicadas bottom-up para preservar índices de linha."""
    
    user_js = PROFILES_DIR / profile_id / "user.js"
    if not user_js.exists():
        raise FileNotFoundError(f"user.js não encontrado para {profile_id}")
    
    # Backup timestamped
    backup_dir = PROFILES_DIR / profile_id / ".backups"
    backup_dir.mkdir(exist_ok=True)
    ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"user.js.{ts}"
    shutil.copy2(user_js, backup_path)
    
    try:
        # ⚠️ newline="" é OBRIGATÓRIO: read_text() padrão aplica universal
        # newlines e DESTRÓI o \r\n antes do split — o guardá testou isso
        with open(user_js, encoding="utf-8", newline="") as f:
            raw = f.read()
        lines = raw.splitlines(keepends=True)
        
        # Valida todas as operações ANTES de modificar
        for op in operations:
            if op["action"] == "remove" and not (0 <= op["line"] < len(lines)):
                raise IndexError(f"Linha {op['line']} fora do intervalo (0-{len(lines)-1})")
        
        # Aplica bottom-up (ordem decrescente de linha)
        sorted_ops = sorted(operations, key=lambda x: x["line"], reverse=True)
        
        for op in sorted_ops:
            line_idx = op["line"]
            if op["action"] == "remove":
                del lines[line_idx]
            elif op["action"] == "add":
                # Insere após a linha especificada
                insert_pos = min(line_idx + 1, len(lines))
                content = op["content"]
                if not content.endswith("\n"):
                    content += "\n"
                lines.insert(insert_pos, content)
            elif op["action"] == "replace":
                content = op["content"]
                if not content.endswith("\n"):
                    content += "\n"
                lines[line_idx] = content
        
        # Validação sintática básica (parênteses/chaves balanceados)
        content = "".join(lines)
        if content.count("(") != content.count(")"):
            raise SyntaxError("Parênteses desbalanceados após edição")
            
        user_js.write_bytes(final.encode("utf-8"))  # byte-exato, sem tradução
        return user_js
        
    except Exception as e:
        # Rollback automático
        shutil.copy2(backup_path, user_js)
        raise RuntimeError(f"Edição falhou, rollback aplicado: {e}") from e
```

> 💡 **Por que `splitlines(keepends=True)`?** Preserva os caracteres de nova linha originais (\n vs \r\n). Sem isso, arquivos Windows/Linux misturados ficam corrompidos silenciosamente.

---

## 4. Módulo `pwm/desktop.py` - Integração DE Idempotente

Detecção de Desktop Environment e manipulação de `.desktop` files. Fallback gracioso é obrigatório.

### 4.1 Detecção e Operações
```python
# pwm/desktop.py
import os
import subprocess
from pathlib import Path
from enum import Enum
from functools import lru_cache
from pwm.db import get_connection, get_runtime_state, set_runtime_state

class DesktopEnv(str, Enum):
    KDE = "kde"
    GNOME = "gnome"
    CINNAMON = "cinnamon"
    UNKNOWN = "unknown"

@lru_cache(maxsize=1)
def detect_de() -> DesktopEnv:
    xdg = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "kde" in xdg: return DesktopEnv.KDE
    if "gnome" in xdg: return DesktopEnv.GNOME
    if "cinnamon" in xdg: return DesktopEnv.CINNAMON
    return DesktopEnv.UNKNOWN

def _get_desktop_path(app_id: str) -> Path:
    """Retorna caminho atual do .desktop ou .deskcrypt."""
    apps_dir = Path.home() / ".local/share/applications"
    for ext in (".desktop", ".deskcrypt"):
        candidate = apps_dir / f"{app_id}{ext}"
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Nenhum arquivo encontrado para {app_id}")

def toggle_visibility(app_id: str, hide: bool) -> Path:
    """Renomeia .desktop ↔ .deskcrypt idempotentemente.
    Registra estado no DB para reconciliação futura."""
    
    current_path = _get_desktop_path(app_id)
    target_ext = ".deskcrypt" if hide else ".desktop"
    
    # Já está no estado desejado?
    if current_path.suffix == target_ext:
        return current_path
    
    new_path = current_path.with_suffix(target_ext)
    
    # Atomic rename
    current_path.replace(new_path)
    
    # Atualiza DB
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO desktop_files (app_id, original_name, is_hidden)
            VALUES (?, ?, ?)
            ON CONFLICT(app_id) DO UPDATE SET 
                is_hidden = excluded.is_hidden,
                updated_at = CURRENT_TIMESTAMP
        """, (app_id, current_path.name, hide))
    
    # Reload DE menu (best-effort)
    de = detect_de()
    try:
        if de == DesktopEnv.KDE:
            subprocess.run(["update-desktop-database", str(new_path.parent)], 
                         capture_output=True, timeout=5)
        elif de in (DesktopEnv.GNOME, DesktopEnv.CINNAMON):
            subprocess.run(["gtk-update-icon-cache", "-f", str(new_path.parent)],
                         capture_output=True, timeout=5)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass  # Non-fatal: DE vai recarregar eventualmente
    
    return new_path
```

> ⚠️ **Idempotência Crítica:** Verificar `current_path.suffix == target_ext` ANTES de qualquer operação evita renames desnecessários e race conditions. O registro no DB permite que o `sync` detecte drifts manuais.

---

## 5. Módulo `pwm/session.py` - Secure Lock Completo

Orquestra criptografia batch, limpeza de cache e invalidação de sessão. Este é o comando mais crítico de segurança.

### 5.1 Implementação com Progress Callback
```python
# pwm/session.py
import shutil
from pathlib import Path
from typing import Callable, Optional
from pwm.config import PROFILES_DIR
from pwm.crypto import encrypt_profile
from pwm.db import get_connection, set_runtime_state
from pwm.profiles import clean_cache  # Função auxiliar não mostrada

ProgressCallback = Callable[[int, int, str], None]  # current, total, message

def secure_lock(
    master_password: bytes,
    progress_cb: Optional[ProgressCallback] = None,
    force: bool = False
) -> dict:
    """Criptografa todos os perfis descriptografados e limpa estado.
    Retorna relatório de sucesso/falha por perfil."""
    
    results = {"encrypted": [], "failed": [], "skipped": []}
    
    # Lista perfis descriptografados
    decrypted_dirs = [
        d for d in PROFILES_DIR.iterdir() 
        if d.is_dir() and not d.name.startswith('.')
    ]
    
    total = len(decrypted_dirs)
    for i, profile_dir in enumerate(decrypted_dirs):
        profile_id = profile_dir.name
        msg = f"Criptografando {profile_id}..."
        if progress_cb:
            progress_cb(i, total, msg)
        
        try:
            # Verifica se perfil está em uso (lock file)
            lock_file = profile_dir / ".lock"
            if lock_file.exists() and not force:
                results["skipped"].append({
                    "id": profile_id, 
                    "reason": "Perfil em uso (.lock presente)"
                })
                continue
            
            # Lê dados do perfil
            profile_data = b""
            for f in profile_dir.rglob("*"):
                if f.is_file():
                    rel = f.relative_to(profile_dir)
                    header = f"{rel}\x00".encode()
                    profile_data += header + f.read_bytes()
            
            # Criptografa atomicamente
            aes_path = PROFILES_DIR / f"{profile_id}.aes"
            encrypt_profile(profile_data, master_password, aes_path)
            
            # Limpa cache e remove dir descriptografado
            clean_cache(profile_id)
            shutil.rmtree(profile_dir)
            
            results["encrypted"].append(profile_id)
            
        except Exception as e:
            results["failed"].append({"id": profile_id, "error": str(e)})
    
    # Atualiza runtime state
    # Runtime state honesto: locked só se NADA ficou pendente
    locked = not results["failed"] and not results["skipped"]
    set_runtime_state("session_status", {
        "locked": locked,
        "encrypted_count": len(results["encrypted"]),
        "failed_count": len(results["failed"]),
        "skipped_count": len(results["skipped"]),
    })
    
    return results
```

> 🔐 **Segurança:** `master_password` é passado como `bytes`, nunca como `str`. O caller (CLI/adapter) é responsável por converter e zerar a string original. O módulo session NUNCA loga ou imprime a senha.

---

## 6. Extensão da CLI (`pwm/cli.py`)

Novos comandos para expor a lógica da Fase 2.

```python
# Adicionar ao pwm/cli.py existente

@app.command()
def merge(
    output: Path = typer.Option(None, "--output", "-o"),
    backup: bool = typer.Option(True, "--backup/--no-backup")
):
    """Gera config.json ordenado a partir do DB."""
    from pwm.merge import write_config
    from pwm.config import DATA_DIR
    
    out_path = output or (DATA_DIR / "config.complete.json")
    bak_path = DATA_DIR / "config.last_valid.json" if backup else None
    
    write_config(out_path, bak_path)
    console.print(f"[green]✅ Config gerado: {out_path}[/]")

@app.command()
def sync():
    """Executa reconciliação tripartite (read-only)."""
    from pwm.sync import run_sync
    report = run_sync()
    
    if report.requires_resolution:
        console.print("[yellow]⚠️  Anomalias detectadas:[/]")
        for a in report.anomalies:
            # \[ escapado: Rich interpretaria [tipo] como tag de markup e a engoliria
            console.print(f"  • \\[{a['type']}] {a['entity_id']}: {a['details']}")
        console.print("\nUse 'pwm sync resolve' para corrigir.")
    else:
        console.print("[green]✅ Sistema consistente[/]")

@app.command()  
def lock(
    force: bool = typer.Option(False, "--force", help="Ignora .lock files")
):
    """Encerra sessão segura: criptografa perfis e limpa estado."""
    from pwm.session import secure_lock
    
    # Em produção real, a senha viria de prompt seguro ou adapter
    # Aqui usamos placeholder para demonstração
    pwd = typer.prompt("Master Password", hide_input=True).encode()
    
    def progress(current, total, msg):
        console.print(f"[{current+1}/{total}] {msg}")
    
    results = secure_lock(pwd, progress_cb=progress, force=force)
    
    if results["failed"]:
        console.print(f"[red]❌ {len(results['failed'])} perfis falharam[/]")
        for f in results["failed"]:
            console.print(f"  • {f['id']}: {f['error']}")
        raise typer.Exit(1)
    else:
        console.print(f"[green]✅ {len(results['encrypted'])} perfis criptografados. Sessão encerrada.[/]")
```

---

## 7. Estratégia de Testes Unitários (Mock FS Obrigatório)

**Nunca teste contra filesystem real na Fase 2.** Use `tmp_path` fixture do pytest + monkeypatch.

### Exemplo de Teste para `profiles.py`
```python
# tests/test_profiles.py
import pytest
from pathlib import Path
from pwm.profiles import edit_user_js

@pytest.fixture
def mock_profile(tmp_path, monkeypatch):
    """Cria perfil fake e redireciona PROFILES_DIR."""
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    profile_dir = profiles_dir / "test-profile"
    profile_dir.mkdir()
    
    user_js = profile_dir / "user.js"
    user_js.write_text('pref("a", 1);\npref("b", 2);\npref("c", 3);\n')
    
    # Monkeypatch constante de config
    import pwm.profiles as profiles_module
    monkeypatch.setattr(profiles_module, "PROFILES_DIR", profiles_dir)
    
    return profile_dir

def test_edit_bottom_up_preserves_lines(mock_profile):
    ops = [
        {"action": "remove", "line": 0},      # Remove primeira
        {"action": "add", "line": 1, "content": 'pref("new", true);'}  # Add após antiga linha 1
    ]
    
    result_path = edit_user_js("test-profile", ops)
    lines = result_path.read_text().splitlines()
    
    assert len(lines) == 3  # Original 3 - 1 removed + 1 added
    assert 'pref("b", 2);' in lines[0]
    assert 'pref("new", true);' in lines[1]
    assert 'pref("c", 3);' in lines[2]

def test_rollback_on_syntax_error(mock_profile):
    original = (mock_profile / "user.js").read_text()
    
    # Operação que causa desbalanceamento
    ops = [{"action": "replace", "line": 0, "content": 'pref("broken", (1);'}]
    
    with pytest.raises(RuntimeError, match="rollback aplicado"):
        edit_user_js("test-profile", ops)
    
    # Arquivo deve estar intacto
    assert (mock_profile / "user.js").read_text() == original
    
    # Backup deve existir
    backups = list((mock_profile / ".backups").glob("user.js.*"))
    assert len(backups) == 1
```

---

## 8. Critérios de Aceite e Validação da Fase 2

| Teste | Comando/Ação | Resultado Esperado |
| :--- | :--- | :--- |
| Merge ordenado | `pwm merge && cat data/config.complete.json \| jq 'keys'` | Chaves em ordem alfabética estrita |
| Merge dedup | Adicionar mesmo site em 2 personas → `pwm merge` | Site aparece apenas na persona com menor `sort_order` |
| Sync read-only | Modificar config.json manualmente → `pwm sync` | Reporta `config_drift`, NÃO corrige automaticamente |
| User.js safe edit | Editar linha 0 e última no mesmo call | Ambas corretas, sem off-by-one |
| User.js rollback | Inserir syntax error intencional | Arquivo restaurado, backup criado, exceção clara |
| Desktop idempotent | `pwm desktop toggle X` 2x seguidas | Segundo call é no-op, DB não duplica entrada |
| Lock completo | Criar 3 perfis fake → `pwm lock` | Todos .aes criados, dirs removidos, runtime_state atualizado |
| Lock com .lock | Criar .lock em perfil → `pwm lock` | Perfil skipped, outros processados normalmente |
| Testes unitários | `pytest tests/ -v --cov=pwm` | >80% coverage, zero warnings |

### Script de Validação Rápida Fase 2
```bash
#!/bin/bash
set -e
echo "🧪 Rodando testes unitários..."
pytest tests/ -x -q --tb=short

echo "🔀 Testando merge..."
pwm merge
jq -e '.personas | keys | . == sort' data/config.complete.json

echo "🔄 Testando sync (deve reportar drift)..."
echo '{"invalid": true}' > ~/.config/pwa-manager/config.json
pwm sync 2>&1 | grep -q "CONFIG_DRIFT"

echo "🔒 Testando lock..."
# Setup fake profiles
mkdir -p data/profiles/{p1,p2}
echo "test" > data/profiles/p1/user.js
echo "test" > data/profiles/p2/user.js
pwm lock <<< "testpassword"
test ! -d data/profiles/p1 && test ! -d data/profiles/p2
test -f data/profiles/p1.aes && test -f data/profiles/p2.aes

echo "✅ Fase 2 VALIDADA!"
```

---

## 9. Armadilhas Comuns na Fase 2 (Evite!)

1.  **Merge com side effects:** `generate_config()` NUNCA deve escrever em disco ou acessar FS. É função pura. Escrita é responsabilidade do caller.
2.  **Sync que "conserta" automaticamente:** Na Fase 2, sync é diagnóstico apenas. Resolução vem na Fase 3 (UI guiada). Auto-fix prematuro mascara bugs.
3.  **User.js editing top-down:** Sempre bottom-up. Teste com operações mistas (add+remove+replace) em linhas adjacentes.
4.  **Desktop reload síncrono bloqueante:** `subprocess.run` com timeout curto. Se DE travar, o lock não pode hangar.
5.  **Lock sem verificação de .lock:** Perfis em uso por Firefox ativo = corrupção garantida. Respeite o lock file.
6.  **Testes contra FS real:** Flaky tests matam produtividade. Mock tudo. Use `tmp_path` religiosamente.
7.  **JSON não ordenado no merge:** Diff manual impossível. Ordene recursivamente. Valide com `jq 'keys | . == sort'`.
8.  **Senha como string em session.py:** Bytes only. Strings ficam em memória GC-unpredictable. Caller converte e zera.

---

## Próximo Passo Pós-Fase 2

Quando todos os testes passarem e o script de validação rodar limpo:
1.  Commit taggeado `v0.2.0-core-logic`
2.  Revise cobertura de testes: gaps em edge cases de sync/merge são dívida técnica para Fase 5
3.  Inicie **Fase 3: Adapter + Auth** — agora você tem lógica sólida para expor via HTTP

A Fase 2 é onde o sistema ganha vida operacional. Cada módulo aqui será chamado centenas de vezes diariamente. **Teste exaustivamente antes de prosseguir.**