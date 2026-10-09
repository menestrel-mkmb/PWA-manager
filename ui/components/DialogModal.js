// Modal interno de alert/confirm/prompt (docs/styled-modals.md §2).
// Montado na RAIZ do app (app.js) para funcionar em qualquer view
// (Recovery, Dashboard...). Mesmo visual do SessionExpiredModal — reusa
// as classes pwm-modal* do index.html. Substitui os diálogos NATIVOS.
import { nextTick, ref, watch } from "vue";
import { useDialogStore } from "../stores/dialog.js";

export default {
    name: "DialogModal",
    setup() {
        const dialog = useDialogStore();
        const inputField = ref(null);
        const acceptBtn = ref(null);

        // Foco no mount (mesmo padrão das telas de auth): sem foco, o Enter
        // não confirma e o Esc não chega no backdrop.
        watch(() => dialog.open, isOpen => {
            if (!isOpen) return;
            nextTick(() => {
                if (dialog.mode === "prompt") inputField.value?.focus();
                else acceptBtn.value?.focus();
            });
        });

        return { dialog, inputField, acceptBtn };
    },
    template: `
      <div v-if="dialog.open" class="pwm-modal-backdrop"
           @click.self="dialog.cancel()" @keydown.esc="dialog.cancel()">
        <div class="pwm-modal" style="width: min(420px, 92vw)" role="alertdialog"
             aria-modal="true">
          <div v-if="dialog.title" class="pwm-modal-header">
            <span><i class="bi me-2" :class="dialog.icon"></i>{{ dialog.title }}</span>
          </div>
          <div class="pwm-modal-body" style="padding: 1.25rem 1rem">
            <p class="mb-0" style="white-space: pre-line">{{ dialog.message }}</p>
            <input v-if="dialog.mode === 'prompt'" type="text"
                   class="form-control mt-3" v-model="dialog.input"
                   ref="inputField" :placeholder="dialog.placeholder"
                   @keydown.enter.prevent="dialog.accept()">
          </div>
          <div class="pwm-modal-footer">
            <button v-if="dialog.mode !== 'alert'" type="button"
                    class="btn btn-outline-secondary"
                    @click="dialog.cancel()">{{ dialog.cancelLabel }}</button>
            <button type="button" class="btn" ref="acceptBtn"
                    :class="dialog.danger ? 'btn-danger' : 'btn-primary'"
                    @click="dialog.accept()">{{ dialog.confirmLabel }}</button>
          </div>
        </div>
      </div>
    `,
};
