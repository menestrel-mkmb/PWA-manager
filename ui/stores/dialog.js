// Diálogos internos no estilo da aplicação (docs/styled-modals.md §1):
// substituem alert/confirm/prompt NATIVOS — o navegador nunca mais exibe
// "Impedir que este site exiba caixas de diálogos adicionais" e nenhuma
// falha morre em silêncio. API com Promise (semântica idêntica ao nativo).
import { defineStore } from "pinia";
import { ref } from "vue";
import { t } from "../lib/i18n.js";

const MODE_ICON = {
    alert: "bi-exclamation-circle",
    confirm: "bi-question-circle",
    prompt: "bi-pencil-square",
};

export const useDialogStore = defineStore("dialog", () => {
    const open = ref(false);
    const mode = ref("alert"); // alert | confirm | prompt
    const title = ref("");
    const icon = ref("");
    const message = ref("");
    const input = ref("");
    const placeholder = ref("");
    const danger = ref(false);
    const confirmLabel = ref(t("common.ok"));
    const cancelLabel = ref(t("common.cancel"));
    let _resolve = null;

    function _show(nextMode, msg, opts = {}) {
        // Reentrância (raro): o pendente anterior cancela em vez de hangar
        if (open.value) _finish(false);
        mode.value = nextMode;
        message.value = msg;
        title.value = opts.title ?? "";
        icon.value = opts.icon ?? MODE_ICON[nextMode];
        input.value = opts.value ?? "";
        placeholder.value = opts.placeholder ?? "";
        danger.value = Boolean(opts.danger);
        confirmLabel.value = opts.label
            ?? t(nextMode === "confirm" ? "common.confirm" : "common.ok");
        cancelLabel.value = opts.cancelLabel ?? t("common.cancel");
        open.value = true;
        return new Promise(resolve => { _resolve = resolve; });
    }

    function alert(message, opts) {
        return _show("alert", message, opts);
    }

    function confirm(message, opts) {
        return _show("confirm", message, opts);
    }

    function prompt(message, opts) {
        return _show("prompt", message, opts);
    }

    function _finish(value) {
        open.value = false;
        const r = _resolve;
        _resolve = null;
        if (r) r(value);
    }

    function accept() {
        if (mode.value === "prompt") _finish(input.value || null);
        else if (mode.value === "confirm") _finish(true);
        else _finish(undefined); // alert: só o OK resolve
    }

    function cancel() {
        if (mode.value === "alert") return; // alert só fecha no OK
        _finish(mode.value === "prompt" ? null : false);
    }

    return {
        open, mode, title, icon, message, input, placeholder, danger,
        confirmLabel, cancelLabel,
        alert, confirm, prompt, accept, cancel,
    };
});
