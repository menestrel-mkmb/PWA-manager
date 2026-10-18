// PasswordRequirements — checklist dos requisitos de senha (feedback do
// dono, 2026-10-18): TODOS os requisitos visíveis o tempo todo, com X
// vermelho enquanto não satisfeito e check verde quando satisfeito.
// Os itens vêm de ui/lib/strength.js::passwordRequirements — mesma fonte
// do medidor e do `ok` que trava os botões.
export default {
    name: "PasswordRequirements",
    props: {
        items: { type: Array, required: true }, // [{label, ok}]
    },
    template: `
      <ul class="list-unstyled small mb-0">
        <li v-for="item in items" :key="item.label"
            :class="item.ok ? 'text-success' : 'text-danger'">
          <i class="bi me-1"
             :class="item.ok ? 'bi-check-circle-fill' : 'bi-x-circle-fill'"></i
          >{{ item.label }}
        </li>
      </ul>
    `,
};
