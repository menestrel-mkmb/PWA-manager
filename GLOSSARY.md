# PWA Manager

Contexto do gerenciador local de PWAs do Firefox: personas, scripts, add-ons,
perfis e cofre de chaves. Este glossário fixa os termos canônicos usados na
UI, nos manuais e nos logs.

## Language

**PWA Manager**:
Nome próprio do produto.
_Avoid_: PWA manager, gerenciador de PWA

**PWA**:
Aplicativo web instalado e gerenciado pelo runtime `firefoxpwa`.
_Avoid_: site, atalho, app

**Persona**:
Agrupamento nomeado de **PWAs** que pode ser ativado ou desativado como um
conjunto.
_Avoid_: perfil, grupo, coleção

**Profile**:
Perfil de navegador do Firefox PWA associado a um **PWA**. O diretório do
perfil permanece no disco (prefs, histórico e caches); apenas o conjunto
sensível (cookies, logins, armazenamento web e estado de extensões) é
trancado em um pacote `.lock.aes`.
_Avoid_: persona, conta, unidade criptografada

**Perfil compartilhado**:
**Profile** usado por mais de um **PWA** (por exemplo o `Default`).
_Avoid_: perfil misto

**Perfil dedicado**:
**Profile** usado por um único **PWA**, normalmente criado por **Extração**.
_Avoid_: perfil exclusivo, perfil isolado

**Ocultar** (Hide):
Suspender um **PWA** do catálogo do runtime e esconder seu launcher, sem tocar
nos dados do **Profile**; ação reversível.
_Avoid_: trancar, criptografar, desinstalar

**Trancar** (Lock):
Selar os dados sensíveis do **Profile** em `.lock.aes` e removê-los do
diretório; o diretório do perfil continua no disco e pode ser restaurado no
desbloqueio.
_Avoid_: ocultar, desinstalar, apagar o perfil

**Extrair** (Extract):
Mover um **PWA** de um perfil compartilhado para um **Perfil dedicado** novo e
vazio, mantendo o mesmo `app_id` e sem copiar dados do perfil antigo.
_Avoid_: clonar, copiar perfil, migrar dados

**Clonar** (Clone):
Copiar os dados de um **Profile** para outro. O PWA Manager não clona perfis;
a extração cria um perfil vazio.
_Avoid_: extrair

**Script**:
Conjunto declarativo de preferências `user.js` aplicado a **PWAs**/perfis.
_Avoid_: user.js, prefs

**Add-on**:
Extensão do Firefox gerenciada pelo **PWA Manager**. Na UI pt-BR, o label da
seção é “Extensões”; nos manuais e logs, o termo canônico é “add-on”.
_Avoid_: plugin, extensão (fora do label de UI)

**Cofre** (Vault):
Artefato lógico que guarda a chave e os metadados de criptografia.
_Avoid_: key store, cofre de senhas

**Sentinela** (Sentinel):
Artefato que confirma que uma **Senha mestra** abre o **Cofre**.
_Avoid_: canário, checksum

**Senha mestra** (Master password):
Senha que deriva a chave do **Cofre**.
_Avoid_: senha principal, senha do cofre, master password

**Senha de administrador** (Administrator password):
Senha de login da sessão web/CLI.
_Avoid_: senha de admin, senha do usuário

**Catálogo** (Catalog):
Página inicial de uma seção que lista as entidades gerenciadas (**Personas**,
**Scripts** ou **Add-ons**).
_Avoid_: lista, índice

**Estado atual** (Current state):
Visão de convergência entre banco, configuração e filesystem.
_Avoid_: resultante, status

**Pendência** (Pending):
Item de lock ou criptografia que ainda precisa de ação.
_Avoid_: fila, backlog

**Anomalia auto-resolvível**:
Anomalia com uma única resolução determinística e segura, aplicada
automaticamente após o desbloqueio e registrada no relatório de recuperação.
_Avoid_: erro automático, auto-fix

**Anomalia manual**:
Anomalia que exige decisão do usuário e mantém o dashboard bloqueado até ser
resolvida.
_Avoid_: pendência (quando confundir com pendência de lock)

**Cópia de Quarentena** (Quarantine Copy):
Cópia cifrada, datada e autocontida de dados removidos ou substituídos,
criada antes da mudança e restaurável pela página de Backups ou por
ferramenta standalone.
_Avoid_: backup automático, backup local

**Cópia legada**:
Cópia antiga do diretório de backups sem o formato de Cópia de Quarentena;
aparece apenas como inventário somente leitura.
_Avoid_: backup antigo

**Relatório de recuperação**:
Resumo pós-desbloqueio das resoluções automáticas e das anomalias manuais
pendentes, exibido até ser reconhecido.
_Avoid_: log de recuperação

**Backup completo**:
Exportação portátil externa para troca de máquina ou recuperação
catastrófica; não inclui Cópias de Quarentena.
_Avoid_: backup automático

**Configuração** (Settings):
Seção da UI com `Geral` (cifra ao sair e modo de instalação de add-ons),
`Perfis` (perfis do runtime, extração e histórico) e `Trocar senhas` (wizard e
log de atividade).
_Avoid_: Segurança (nome antigo da seção)

**Instalação silenciosa** (Silent install):
Modo de instalação de add-on que registra uma policy temporária no runtime
(`policies.json`); exige consentimento explícito e pode ser revogado.
_Avoid_: instalação forçada
