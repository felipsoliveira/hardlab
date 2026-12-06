# Arquitetura

O HardLab guarda hipóteses, versões, evidências, pré-registros e observações em SQLite. O painel local lê esse estado; a fila é separada da visualização. Falhas de execução, vereditos do juiz e interpretações científicas pertencem a camadas distintas.

| Camada | Módulos principais | Responsabilidade |
|---|---|---|
| Catálogo e fila | `db`, `fila`, `conhecimento`, `conectores` | Registrar fontes e hipóteses, agendar buscas e preservar proveniência. |
| Experimentos | `experimentos`, `evidencia`, `refinamento`, `laco` | Selar insumos, guardar recibos e registrar decisões rastreáveis. |
| Qualificação | `qualificar`, `auditoria`, `preflight` | Checar referências, controles, sensibilidade e limites da avaliação. |
| Evidência comportamental | `atif_sources`, `trace_interface`, `scientific_trace` | Relacionar inferências a ações e artefatos observáveis. |
| Métodos científicos | `research_kernels` e módulos de domínio | Exercitar modelos, identificabilidade e generalização com controles computacionais. |

## Regras de avaliação

1. Diferencie entrada pública, artefato entregue e material reservado do juiz. Não presuma sigilo a partir do nome de um diretório: monte somente as entradas autorizadas.
2. Congele o contrato antes da avaliação. Se o verificador for corrigido, mantenha o placar anterior e publique a reavaliação como um contraste distinto.
3. Prefira propriedades matemáticas ou físicas da saída a exigir igualdade a um artefato de referência. Uma referência que passa demonstra viabilidade, não dificuldade empírica.
4. Registre falhas de infraestrutura separadamente. Ausência de evidência não confirma falha científica.

A edição pública não contém o corpus interno nem configurações de produção. O executor de subprocessos de pesquisa não substitui isolamento de rede, arquivos e credenciais.
