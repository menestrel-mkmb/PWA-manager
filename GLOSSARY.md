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
Perfil de navegador do Firefox PWA associado a um **PWA**; unidade que pode
ser criptografada ou descriptografada.
_Avoid_: persona, conta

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
