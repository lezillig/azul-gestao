# Conexão Credify (MCP)

Primeira integração da camada `mcp/`. Expõe consultas de **habilitação (CNH)**
e de **verificação de pessoa** para a API, os agentes e o Claude em conversa —
ADR-003: ninguém chama a Credify direto.

Só leitura. Nenhuma tool decide nada: devolvem dado normalizado para as regras
julgarem (ADR-004).

## Configuração

```bash
# .env (nunca commitado — regra de ouro 6)
CREDIFY_CLIENT_ID=46690
CREDIFY_CLIENT_SECRET=<a senha criada em app.credify.com.br>
CREDIFY_BASE_URL=https://api.credify.com.br   # opcional
CREDIFY_TIMEOUT_S=60                           # opcional
```

O `ClientSecret` é a senha que se cria pelo link enviado no e-mail de
cadastro. O token JWT vale 24 h e o cliente renova sozinho, com 30 min de
folga.

Comandos no **PowerShell**, a partir da raiz do projeto. Não use a forma
`VAR=valor comando`, que é do bash e falha aqui com *"não é reconhecido como
nome de cmdlet"*.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r mcp\credify\requirements.txt

# a credencial está certa?  (só autentica, não gasta consulta)
.venv\Scripts\python.exe mcp\credify\diagnostico.py

# consulta de verdade — GASTA uma consulta paga
.venv\Scripts\python.exe mcp\credify\diagnostico.py --cpf 00000000000

# servidor MCP
.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'mcp'); from credify.servidor import servidor; servidor.run()"

# testes das partes puras (não gastam consulta)
.venv\Scripts\python.exe -m tests.test_credify
```

Os scripts põem `mcp/` no caminho de busca sozinhos — não é preciso definir
`PYTHONPATH`.

### Armadilha de nome: `mcp/` não é pacote Python

O SDK oficial também se chama `mcp`. Se esta pasta virar pacote — bastaria um
`__init__.py` dentro dela —, ela sombreia o SDK e **todo servidor quebra** com
`No module named 'mcp.server'`. Aconteceu ao montar este conector.

Por isso `mcp/` é só um diretório; cada conector é um pacote dentro dela
(`credify/`), e quem importa põe `mcp/` no `sys.path`. Vale para todo conector
novo.

O SDK aqui é o **2.x**, em que `FastMCP` virou `MCPServer`
(`from mcp.server.mcpserver import MCPServer`).

## Tools

| Tool | Entrega | Cobertura |
|---|---|---|
| `cnh_consultar` | número, categoria, validade, UF, primeira habilitação, situação/restrições | **cobre SP** (confirmado 17/10/2026) |
| `cnh_pontuacao` | pontos 12 meses, bloqueios, exames, cursos | **só PR, RS, MG, GO e DF** |
| `pessoa_verificar` | processos (com contagem criminal por esfera), sanções, PEP, mídia | nacional, via tribunais |
| `pessoa_mandados_prisao` | mandados em aberto, com órgão, processo, regime e PDF | não declarada |
| `catalogo_consultas` | o que dá para consultar, com ressalvas | — |

## Duas limitações que mudam o projeto

### 1. Pontuação de CNH não cobre São Paulo

A documentação da Credify lista **PR, RS, MG, GO e DF** para `cnhpontuacao`.
A frota é de São Paulo, então essa consulta não serve para a maioria dos
motoristas. `cnh_pontuacao` recusa antes de gastar a chamada quando recebe
uma UF fora da lista.

Para **validade e situação** da CNH, `cnh_consultar` (`/cnhdocumento`) não
declara restrição de UF — mas também não declara cobertura. Confirmar com um
CPF real de SP antes de montar o agente de vencimentos em cima dela.

Para **pontuação em SP**, as alternativas são o DETRAN-SP via Prodesp
(oficial, exige convênio sob a Portaria Normativa DETRAN-SP nº 40/2025) ou um
agregador que cubra SP.

### 2. Pesquisa processual não é certidão de antecedentes

`pessoa_verificar` e `pessoa_mandados_prisao` consultam **bases processuais e
judiciais agregadas**. Isso é diferente de:

- **Certidão de Antecedentes Criminais da Polícia Federal** — documento
  oficial, nacional;
- **Atestado de Antecedentes da Polícia Civil** — documento oficial, estadual
  (em SP, pela SSP-SP).

A documentação pública da Credify **não traz endpoint para nenhum dos dois**
(verificado no índice oficial em 16/10/2026). Se a Credify ofereceu esses
produtos comercialmente, peça a documentação: pode ser produto habilitado na
conta que não aparece no índice público, e aí entra aqui como mais duas tools.

Enquanto isso: a pesquisa processual serve para **priorizar a análise**, não
como prova. Para documento formal, continua valendo pedir a certidão ao
candidato ou contratar um fornecedor que a emita.

## Antes de consultar uma pessoa

As tools de pessoa puxam processo judicial, sanção e PEP de um CPF. Três
cuidados que são do processo, não do código:

1. **Base legal (LGPD).** Consulta de antecedentes de candidato precisa de
   finalidade registrada e proporcional à vaga. Guardar o consentimento e o
   motivo junto do resultado, não só o resultado.
2. **Proporcionalidade à função.** A jurisprudência trabalhista admite
   antecedentes criminais para atividades específicas — entre elas motorista
   de transporte de passageiros, que é o caso aqui. Para funções
   administrativas, a mesma consulta é indefensável.
3. **Necessidade (art. 6º, III).** `background_check_pf` traz score de
   crédito, PEFIN e protestos, que não têm relação com dirigir. Por isso a
   tool exposta é a `pessoa_verificar` (KYC RH), mais enxuta.

Processo judicial **não é condenação**: figurar como parte não diz em que
polo, nem o desfecho. Qualquer regra que transforme "tem processo criminal"
em "reprovado" vai reprovar vítima e testemunha junto.

## Pendências desta conexão

- [x] ~~Confirmar se `/cnhdocumento` cobre SP~~ — cobre, testado com CPF real
- [x] ~~Confirmar o significado de `IdConsulta`~~ — e o codigo do produto, fixo
      por endpoint (482, 529, 599, 609); a doc de /kycrh engana ao chama-lo de
      "identificador gerado pelo cliente"
- [ ] Obter a documentação de Antecedentes Criminais (Polícia Civil e Federal),
      se existir na conta
- [ ] Definir onde o resultado é gravado (tabelas em `compliance`/`pessoas`) e
      por quanto tempo fica retido
