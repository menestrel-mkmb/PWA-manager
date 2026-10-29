# UI vendor

Cópias locais dos assets que antes vinham de CDN. A UI precisa abrir sem rede
e a página que recebe a senha mestra não deve executar código de terceiros.
Atualize uma versão por vez, troque a URL e o `sha256` abaixo, e rode
`./scripts/validate_phase4.sh` (ou `pytest tests/test_ui_static.py`).

| Arquivo | Versão | Origem | sha256 |
| :--- | :--- | :--- | :--- |
| `vue.esm-browser.prod.js` | 3.4.38 | `https://unpkg.com/vue@3.4.38/dist/vue.esm-browser.prod.js` | `c6cae9e178887adc3006f7ed7c9adf0a582eddeb918e8b8e7a50f0e15c025a1c` |
| `pinia.esm-browser.js` | 2.2.2 | `https://unpkg.com/pinia@2.2.2/dist/pinia.esm-browser.js` | `d2adba377d7db26ff16475dd76b28f4d3a1baa23a70ae09a1ecababaa82c168d` |
| `vue-demi.index.mjs` | 0.14.10 | `https://unpkg.com/vue-demi@0.14.10/lib/index.mjs` | `56d7ae0357883150b7ee577ee74246a4a29fd464c012f7c3bad524f639e2c802` |
| `@vue/devtools-api/` | 6.6.4 | `https://registry.npmjs.org/@vue/devtools-api/-/devtools-api-6.6.4.tgz` (`package/lib/esm/`) | tar `635ae91a183f141ae8d3dc82756859632a988946a947626721151fcdf8cfbcc7` |
| `bootstrap.min.css` | 5.3.3 | `https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css` | `3c8f27e6009ccfd710a905e6dcf12d0ee3c6f2ac7da05b0572d3e0d12e736fc8` |
| `bootstrap-icons/` | 1.11.3 | `https://cdn.jsdelivr.net/npm/bootstrap-icons@1.11.3/font/` | CSS `f643d6fe7e679f9de3e16311600c5ef5cd6b098f7a3a8828fcc29255d2b33e62` · woff `bb1de989b83970f6f4e54de1cd974c5cba55b73582da5e1b225a6d0edf029483` · woff2 `476adf42b40325098fcfa8b36ab3e769186bb4f6ce6a249753e2e1a9c22bf99e` |

`@vue/devtools-api` é uma árvore (`index.js`, `env.js`, `const.js`,
`proxy.js`, `plugin.js`, `time.js`, `api/*.js`) — não é arquivo único. Os
`.d.ts` não são servidos e foram removidos.

Licenças: Vue, Pinia, vue-demi, @vue/devtools-api, Bootstrap e Bootstrap Icons
são MIT. Os textos completos estão nos respectivos pacotes de origem; este
diretório mantém apenas o código necessário em runtime.
