// Modal de sessão expirada (docs/firefoxpwa-guard-and-fresh-start.md §4).
// Um 401 em qualquer chamada (exceto /auth/login) abre isto; o OK leva o
// usuário de volta pro LoginView. Montado na RAIZ do app para sobreviver à
// troca de view — ver ui/app.js.
import { useAuthStore } from "../stores/auth.js";
import { t } from "../lib/i18n.js";

export default {
    name: "SessionExpiredModal",
    setup() {
        const auth = useAuthStore();
        return { auth, t };
    },
    template: `
      <div v-if="auth.sessionExpired" class="pwm-modal-backdrop">
        <div class="pwm-modal" style="width: min(420px, 92vw)" role="alertdialog"
             aria-modal="true" aria-labelledby="pwm-session-expired-title">
          <div class="pwm-modal-header">
            <span id="pwm-session-expired-title">
              <i class="bi bi-clock-history me-2"></i>{{ t("sessionExpired.title") }}
            </span>
          </div>
          <div class="pwm-modal-body text-center" style="padding: 1.5rem 1rem">
            <p class="mb-1 fw-semibold">{{ t("sessionExpired.message") }}</p>
            <p class="mb-0 text-secondary">{{ t("sessionExpired.pleaseLogin") }}</p>
          </div>
          <div class="pwm-modal-footer" style="justify-content: center">
            <button type="button" class="btn btn-primary px-4"
                    autofocus @click="auth.ackSessionExpired()">{{ t("common.ok") }}</button>
          </div>
        </div>
      </div>
    `,
};
