# Análise diferencial Oracle–Solver

Compare a referência e o agente pelo contrato que ambos precisam satisfazer, não pela semelhança entre seus algoritmos. Um método diferente que preserva os invariantes físicos é uma solução válida.

1. **Calibre o ambiente.** Reexecute o Oracle sobre as mesmas entradas, com juiz separado. Use um controle que deve passar e outro que deve falhar; repetições na mesma instância medem repetibilidade, não cobertura.
2. **Identifique o que está disponível.** Registre versão da tarefa, versão do juiz, configuração do agente, resultado e IDs de passos. Um placar por tentativa não substitui uma trajetória. Preserve [ATIF](https://github.com/harbor-framework/harbor/blob/main/rfcs/0001-trajectory-format.md) ou o log nativo; deixe campos ausentes explícitos.
3. **Anote uma decisão observável.** Registre qual escolha está em questão: hipótese física, método numérico, implementação, validação ou recuperação. Use o passo e o artefato, não uma explicação inferida só do resultado final.
4. **Mude um fator por vez.** Por exemplo, normalize somente a estrutura de um arquivo, sem corrigir valores, e rode o mesmo juiz. Se o veredito mudar, o contraste demonstra uma causa de formato para aquele artefato — não um erro científico nem um passe cego. Se mudar o juiz, rotule como reavaliação de critérios. Se fornecer ajuda ao agente, rotule como braço assistido.
5. **Retenha hipóteses não testadas.** Uma pista plausível não é evidência causal. Uma aprovação em um caso não mede taxa de sucesso em tarefas inéditas.

Referências públicas: [Terminal-Bench-Science — rubrica](https://github.com/harbor-framework/terminal-bench-science/blob/main/rubrics/trial-analysis.toml), [AgenTracer](https://arxiv.org/abs/2509.03312), [TrajEval](https://arxiv.org/abs/2603.24631) e [Oracle-State Intervention](https://aclanthology.org/2026.realm-1.6/).
