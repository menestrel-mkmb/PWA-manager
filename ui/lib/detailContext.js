// Contexto de detalhe para a app bar compacta (responsive-ui D6).
// Dashboard fornece um ref; a view de detalhe publica título/descrição/ações
// e limpa no unmount (token evita que a troca de view apague o contexto novo).
import { inject, onUnmounted, watch } from "vue";

export const DETAIL_CONTEXT_KEY = "pwmDetailContext";

export function useDetailContext(getValue) {
    const slot = inject(DETAIL_CONTEXT_KEY, null);
    if (!slot) return;
    const token = Symbol("pwm-detail");
    watch(getValue, value => {
        if (value) slot.value = { ...value, token };
        else if (slot.value?.token === token) slot.value = null;
    }, { immediate: true });
    onUnmounted(() => {
        if (slot.value?.token === token) slot.value = null;
    });
}
