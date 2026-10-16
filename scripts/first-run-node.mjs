#!/usr/bin/env node
// Prova de portabilidade do cliente transportável (docs/loop-test.md §3):
// MESMO núcleo do browser (ui/lib/pwa-manager.js) rodando em Node — só o
// transport muda (ui/lib/transport-node.js com cookie jar).
//
// Fluxo: state → bootstrap → initialize → derive (PBKDF2 webcrypto) →
// unlock confirmed → state → login → unlock automático.
//
// Uso (adapter em sandbox — NUNCA o cofre real):
//   PWM_TEST_BASE=http://127.0.0.1:8765/api \
//   PWM_TEST_PASSWORD='senha-loop-test1' \
//   node scripts/first-run-node.mjs
import { webcrypto } from "node:crypto";
import { createPwmClient } from "../ui/lib/pwa-manager.js";
import { nodeTransport } from "../ui/lib/transport-node.js";

if (!globalThis.crypto?.subtle) globalThis.crypto = webcrypto;

const BASE = process.env.PWM_TEST_BASE || "http://127.0.0.1:8765/api";
const PWD = process.env.PWM_TEST_PASSWORD || "loop-test-senha1";

function fail(step, err) {
    console.error(`FAIL  ${step}: ${err?.message || err}`);
    process.exit(1);
}
function ok(step, extra = "") {
    console.log(`ok    ${step}${extra ? ` — ${extra}` : ""}`);
}

// Mesmo contrato de ui/lib/crypto.js (ali usa window.crypto; aqui o global).
async function deriveKey(password, saltB64, iterations) {
    const enc = new TextEncoder();
    const keyMaterial = await globalThis.crypto.subtle.importKey(
        "raw", enc.encode(password), "PBKDF2", false, ["deriveBits"],
    );
    const salt = Uint8Array.from(atob(saltB64), c => c.charCodeAt(0));
    const bits = await globalThis.crypto.subtle.deriveBits(
        { name: "PBKDF2", salt, iterations, hash: "SHA-256" }, keyMaterial, 256,
    );
    return new Uint8Array(bits);
}
function toBase64(u8) {
    return Buffer.from(u8).toString("base64");
}

async function main() {
    const client = createPwmClient({
        transport: nodeTransport({ baseUrl: BASE }),
    });

    let state;
    try {
        state = await client.get("/setup/state");
    } catch (e) {
        fail("GET /setup/state (adapter em " + BASE + "?)", e);
    }
    ok("state", `hash=${state.admin_hash_present} vault=${state.vault_present} `
        + `sentinel=${state.sentinel_present} aes=${JSON.stringify(state.archives)}`);

    if (!state.admin_hash_present) {
        const boot = await client.post("/setup/bootstrap");
        ok("bootstrap", `mode=${boot.mode}`);
        if (boot.mode !== "onboarding") {
            console.error(`FAIL  onboarding esperado, veio ${boot.mode}`);
            process.exit(1);
        }
        const init = await client.post("/setup/initialize", { admin_password: PWD });
        const cp = init.crypto_params;
        ok("initialize", `salt=${cp.salt_b64.slice(0, 12)}…`);
        const key = await deriveKey(PWD, cp.salt_b64, cp.iterations);
        await client.post("/auth/unlock", {
            aes_key_b64: toBase64(key), confirmed: true,
        });
        ok("unlock (confirmed)");
    } else {
        await client.post("/auth/login", { password: PWD });
        ok("login");
        const params = await client.get("/config/crypto-params");
        const key = await deriveKey(PWD, params.salt_b64, params.iterations);
        await client.post("/auth/unlock", {
            aes_key_b64: toBase64(key), confirmed: true,
        });
        ok("unlock");
    }

    const sw = await client.get("/vault/password-switch/status");
    ok("password-switch/status", `active=${sw.active} `
        + `precond=${sw.preconditions.ok}`);

    console.log("PASS  primeiro-fluxo-node (transport Node + cookie jar)");
}

main().catch(e => fail("fluxo", e));
