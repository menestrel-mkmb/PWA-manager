// PasswordPairFields — par senha + confirmação com medidor e checklist.
// Fonte única do formulário de criação dos dois fluxos (setup e troca) para
// não divergirem de novo (plano change-master-password-cycle-v3 §4.1/2.5).
import { computed } from "vue";
import { t } from "../lib/i18n.js";
import { passwordRequirements, scorePassword } from "../lib/strength.js";
import PasswordRequirements from "./PasswordRequirements.js";

export default {
    name: "PasswordPairFields",
    components: { PasswordRequirements },
    props: {
        modelValue: { type: String, default: "" },
        second: { type: String, default: "" },
        label: { type: String, required: true },
        confirmLabel: { type: String, default: "" },
        disabled: { type: Boolean, default: false },
    },
    emits: ["update:modelValue", "update:second"],
    computed: {
        meter() { return scorePassword(this.modelValue); },
        items() { return passwordRequirements(this.modelValue, this.second); },
        confirmLabelText() {
            return this.confirmLabel || t("common.confirmPassword");
        },
        barClass() {
            return {
                "bg-danger": this.meter.score <= 1,
                "bg-warning": this.meter.score === 2
                    || (!this.meter.ok && this.meter.score > 2),
                "bg-success": this.meter.ok && this.meter.score >= 3,
            };
        },
    },
    template: `
      <div>
        <label class="form-label">{{ label }}</label>
        <input type="password" class="form-control" :value="modelValue"
               autocomplete="new-password" :disabled="disabled" required
               @input="$emit('update:modelValue', $event.target.value)">
        <div class="progress mt-1" style="height:6px;">
          <div class="progress-bar" :class="barClass"
               :style="{ width: meter.percent + '%' }"></div>
        </div>
        <label class="form-label mt-2">{{ confirmLabelText }}</label>
        <input type="password" class="form-control" :value="second"
               autocomplete="new-password" :disabled="disabled" required
               @input="$emit('update:second', $event.target.value)">
        <PasswordRequirements :items="items" class="d-block mt-1" />
      </div>
    `,
};
