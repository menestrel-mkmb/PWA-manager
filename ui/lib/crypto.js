// Web Crypto PBKDF2 — parâmetros SEMPRE vindos de /api/config/crypto-params
// (fonte única; nada de hardcode duplo com pwm/crypto.py)

/** Remove quebras de linha (\r\n) das PONTAS do campo de senha — NUNCA
 * espaços (uma senha legítima pode contê-los; F2 do plano
 * change-master-password-cycle-v2). Paridade browser×CLI: a entrada por
 * linha do CLI nunca carrega \r\n no fim — o campo web pode. */
export function trimPasswordEdges(password) {
    return (password || "").replace(/^[\r\n]+|[\r\n]+$/g, "");
}

export const CryptoUtil = {
    /**
     * Deriva chave AES-256 via PBKDF2-SHA256.
     * @param {string} password     master password (escopo funcional, nunca reativo)
     * @param {string} saltBase64   salt da sessão (de /api/config/crypto-params)
     * @param {number} iterations   de crypto-params (padrão 600k)
     * @returns {Promise<Uint8Array>} 32 bytes derivados
     */
    async deriveKey(password, saltBase64, iterations = 600000) {
        const enc = new TextEncoder();
        const keyMaterial = await window.crypto.subtle.importKey(
            "raw",
            enc.encode(password),
            "PBKDF2",
            false,
            ["deriveBits"]
        );

        const salt = Uint8Array.from(atob(saltBase64), c => c.charCodeAt(0));

        const derivedBits = await window.crypto.subtle.deriveBits(
            { name: "PBKDF2", salt, iterations, hash: "SHA-256" },
            keyMaterial,
            256 // 32 bytes * 8
        );

        return new Uint8Array(derivedBits);
    },

    /** Uint8Array -> base64 para transporte HTTP */
    toBase64(uint8Array) {
        let binary = "";
        for (let i = 0; i < uint8Array.length; i++) {
            binary += String.fromCharCode(uint8Array[i]);
        }
        return btoa(binary);
    },
};
