// Medidor de força de senha — sem dependências (web-first-run Fase C.3).
// Scoring: comprimento + classes de caracteres − padrões comuns/repetições.
// A exigência mínima (senha única admin+master) é ≥ 10 chars e 2+ classes,
// com a razão legível em `reason`.

const COMMON = [
    "password", "senha", "123456", "12345678", "qwerty", "admin", "letmein",
    "welcome", "abc123", "iloveyou", "monkey", "dragon", "master", "login",
    "pwa", "manager", "firefox", "unlock", "secret", "football", "baseball",
];

const SEQUENCES = "abcdefghijklmnopqrstuvwxyz0123456789";

function hasRepeat(pwd) {
    return /(.)\1{2,}/.test(pwd);
}
function hasSequence(pwd) {
    const lower = pwd.toLowerCase();
    for (let i = 0; i + 3 <= lower.length; i++) {
        const w = lower.slice(i, i + 4);
        const rev = [...w].reverse().join("");
        if (SEQUENCES.includes(w) || SEQUENCES.includes(rev)) return true;
    }
    return false;
}
function containsCommon(pwd) {
    const lower = pwd.toLowerCase();
    return COMMON.some(c => lower.includes(c));
}

/**
 * @param {string} password
 * @returns {{score: number, percent: number, label: string,
 *            ok: boolean, reason: string}}
 */
export function scorePassword(password) {
    const pwd = password || "";
    const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/]
        .filter(re => re.test(pwd)).length;

    let score = 0;
    if (pwd.length >= 8) score += 1;
    if (pwd.length >= 12) score += 1;
    if (pwd.length >= 16) score += 1;
    if (classes >= 2) score += 1;
    if (classes >= 3) score += 1;

    if (containsCommon(pwd)) score -= 2;
    if (hasRepeat(pwd)) score -= 1;
    if (hasSequence(pwd)) score -= 1;
    score = Math.max(0, Math.min(4, score));

    const labels = ["muito fraca", "fraca", "média", "boa", "forte"];
    const percent = (score / 4) * 100;

    // Exigência mínima para admin+master (plano §C.3): comprimento + mistura.
    let ok = true;
    let reason = "";
    if (pwd.length < 10) {
        ok = false;
        reason = "Use pelo menos 10 caracteres.";
    } else if (classes < 2) {
        ok = false;
        reason = "Misture tipos de caractere (letras, números, símbolos).";
    } else if (containsCommon(pwd)) {
        ok = false;
        reason = "Evite senhas comuns ou partes óbvias (ex.: senha, 123456).";
    }

    return { score, percent, label: labels[score], ok, reason };
}

/**
 * Checklist dos requisitos de senha — TODOS visíveis o tempo todo, com
 * X vermelho enquanto não satisfeito e check verde quando satisfeito
 * (feedback do dono, 2026-10-18). `confirm` != null acrescenta o item
 * "As senhas coincidem" (com campo vazio = vermelho).
 * @param {string} password
 * @param {string|null} confirm
 * @returns {{label: string, ok: boolean}[]}
 */
export function passwordRequirements(password, confirm = null) {
    const pwd = password || "";
    const classes = [/[a-z]/, /[A-Z]/, /[0-9]/, /[^A-Za-z0-9]/]
        .filter(re => re.test(pwd)).length;
    const items = [
        { label: "Pelo menos 10 caracteres", ok: pwd.length >= 10 },
        {
            label: "Misture tipos (letras, números, símbolos)",
            ok: pwd !== "" && classes >= 2,
        },
        {
            label: "Sem partes óbvias (ex.: senha, 123456)",
            ok: pwd !== "" && !containsCommon(pwd),
        },
    ];
    if (confirm !== null) {
        items.push({ label: "As senhas coincidem", ok: pwd !== "" && pwd === confirm });
    }
    return items;
}
