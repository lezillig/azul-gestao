# Spec 09 — Verificação de pessoas (candidatos e motoristas ativos)

## Objetivo
Ninguém assume o volante de um veículo com passageiros sem que a empresa saiba
o que é possível saber — e nenhuma pessoa é reprovada por um dado que o sistema
não sabe interpretar.

As duas metades importam. A primeira é o controle; a segunda é o que impede o
controle de virar injustiça e passivo.

## Escopo

| Uso | Quando | Alvo |
|---|---|---|
| Triagem de candidato | uma vez, na contratação | `pessoas.candidato` |
| Monitoramento de motorista | periódico, enquanto ativo | `cadastro.pessoa` |

## Fonte: o que dá e o que não dá

A conexão é a Credify (`mcp/credify/`). O que ela entrega é **pesquisa
processual agregada**, não certidão:

| Consulta | Entrega | Limite |
|---|---|---|
| `pessoa_verificar` (KYC RH) | processos por área com tribunal e UF, sanções, PEP | não é certidão; esfera derivada do tribunal |
| `pessoa_mandados_prisao` | mandados em aberto, com PDF oficial | fontes não nomeadas pelo fornecedor |

**Não substitui** a Certidão de Antecedentes Criminais da Polícia Federal nem o
Atestado de Antecedentes da Polícia Civil. Quando o documento formal for
exigido (contrato, edital, cliente), ele continua sendo pedido ao candidato ou
emitido em fornecedor que o faça — a Credify não tem esses endpoints na
documentação pública (verificado em 16/10/2026).

## Regras

1. **Toda consulta registra por que existiu.** `finalidade`, `base_legal` e
   `solicitado_por` são obrigatórios em `pessoas.consulta_externa`. Consulta sem
   isso não é executada — a restrição é do código, não da boa vontade de quem usa.
2. **Proporcionalidade à função.** A consulta de antecedentes é admitida para
   funções com contato direto com passageiros — motorista e monitor. Para cargo
   administrativo, a mesma consulta não se justifica e o sistema não oferece o botão.
3. **Processo não é condenação.** Nenhuma regra automática reprova alguém por
   existir processo criminal. O polo é guardado justamente porque réu e vítima
   aparecem no mesmo lugar. O resultado alimenta uma análise humana, nunca um
   `status = reprovado`.
4. **Mandado de prisão em aberto é exceção crítica** e gera pendência imediata
   para `rh` — é fato objetivo, com PDF oficial, e tem consequência direta sobre
   escalar alguém.
5. **Identidade antes de conclusão.** Homônimo é comum. Antes de qualquer
   decisão, conferir nome, nascimento e nome da mãe, não só o CPF.
6. **Retenção.** O retorno bruto (`bruto`) é expurgado em `expurgar_em`
   (padrão 90 dias). Permanecem o resumo, a decisão e o motivo. Candidato que
   não avançou tem o bruto expurgado junto com a decisão.
7. **Reconsulta tem janela.** Mesma pessoa, mesmo tipo, dentro da janela
   configurada: reaproveita o resultado em vez de pagar de novo.

## Agente `verificacao_pessoas`

- **Periodicidade**: mensal, dia 1 às 05:00.
- **Coletar**: motoristas e monitores ativos (`cadastro.pessoa`), e a data da
  última `consulta_externa` de cada um.
- **Regras**: quem está sem consulta dentro da janela entra na fila; consulta
  `pessoa_mandados_prisao`; mandado em aberto → exceção **crítica**.
- **Julgar**: não usa LLM. "Tem mandado" é booleano, e o ADR-004 manda regra
  ser código.
- **Agir**: mandado em aberto → pendência para `rh` com o PDF anexado. Sem
  mandado → só registra a consulta, sem alerta (silêncio é a resposta normal).
- **Idempotência**: mesma pessoa e mesmo mandado não geram pendência repetida.

O agente **não** repassa processos judiciais de empregado ativo. Monitorar
processo de quem já trabalha na empresa é vigilância continuada, de utilidade
duvidosa e risco alto; mandado em aberto é outra coisa — impede dirigir.

## Relatórios
- Candidatos em triagem, com situação da verificação e tempo parado.
- Consultas do mês por finalidade e custo (controle de gasto e de uso).
- Consultas com `bruto` vencido e não expurgado (falha de retenção).

## Critérios de pronto
- [ ] Consulta sem `finalidade`/`base_legal` é recusada, com teste.
- [ ] Candidato com processo criminal **não** muda de status sozinho.
- [ ] Mandado em aberto gera pendência para `rh`; rodar 2x não duplica.
- [ ] Rotina de expurgo zera `bruto` após o prazo e preenche `expurgado_em`.
- [ ] Reconsulta dentro da janela reaproveita e não gera custo novo.
- [ ] Relatório de custo bate com a fatura do fornecedor no primeiro mês.
