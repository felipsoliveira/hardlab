# HardLab

Ferramentas em Python para desenvolver e auditar avaliações científicas de agentes. O HardLab separa três perguntas: o problema é cientificamente válido? Existe uma solução computacionalmente viável? Onde o agente realmente falha?

Esta é uma **edição pública do código**, não um banco de tarefas. Inclui o núcleo de pesquisa e avaliação, implementações científicas e testes com fixtures sintéticas. Ficam de fora enunciados internos, gabaritos, dados e resultados reservados, logs de agentes, adaptadores privados e o histórico de desenvolvimento.

## Rodar localmente

Com Python 3.11+ e sem credenciais:

```bash
python -m hardlab init
python -m hardlab status
python -m hardlab integridade
python -m hardlab web --porta 8765
```

O SQLite fica em `data/hardlab.db` por padrão; use `python -m hardlab --db /caminho/arquivo.db status` para selecionar outro. O painel serve em `http://127.0.0.1:8765`; não o exponha a uma rede pública.

Para rodar os testes públicos:

```bash
python -m pip install -r requirements-test.txt
python -m pytest -q
```

Os comandos acima não precisam de chave de API nem executam um agente remoto. Alguns módulos científicos têm dependências opcionais, conforme seus imports. Alguns comandos de importação, triagem histórica e conectores requerem um `avaliador.py` externo não incluído; `HARDLAB_AVALIADOR` aponta para um diretório de código **confiável**. Nenhum adaptador privado é necessário para o uso básico.

## Como funciona

- [Arquitetura](docs/arquitetura.md): banco, fila, proveniência e qualificação.
- [Análise Oracle–Solver](docs/oracle-solver.md): comparar decisões observadas, distinguir falha física de formato e verificar contrafactuais sem alterar vereditos históricos.

Executores de programas avaliam **somente código confiável** sem um sandbox independente. Timeouts e limites de recursos não são uma barreira de segurança. Não use credenciais reais nem dados internos em sandboxes de avaliação.
