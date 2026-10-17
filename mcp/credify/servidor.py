"""
Servidor MCP da Credify — habilitacao (CNH) e verificacao de pessoa.

ADR-003: a API, os agentes e o Claude em conversa usam estas tools; ninguem
chama a Credify direto. Trocar de fornecedor muda este diretorio, nao os
modulos.

Tudo aqui e LEITURA. A Credify nao recebe escrita nossa, e nenhuma tool
decide nada: devolvem dado normalizado para o codigo das regras julgar
(ADR-004).

CUIDADO ao usar as tools de pessoa: elas puxam processo judicial, sancao e
PEP de um CPF. Sao dado pessoal de terceiro, exigem base legal registrada e
nao devem ser chamadas por curiosidade — ver o README desta pasta.
"""

from __future__ import annotations

import re
from typing import Any

from mcp.server.mcpserver import MCPServer

from .cliente import CredifyError, CredifyNaoEncontrado, cliente, registros_do_bloco
from .consultas import CATALOGO, Consulta

servidor = MCPServer(
    "credify",
    instructions=(
        "Habilitacao (CNH) e verificacao de pessoa na Credify. So leitura. "
        "As tools de pessoa puxam dado pessoal de terceiro: so chamar com "
        "base legal registrada — ver specs/09-verificacao-pessoas.md."
    ),
)


def _so_digitos(valor: str) -> str:
    return re.sub(r"\D", "", valor or "")


def _validar_cpf(cpf: str) -> str:
    """
    Valida os digitos verificadores antes de gastar a consulta. CPF digitado
    errado e o jeito mais barato de pagar por uma resposta "nao encontrado".
    """
    d = _so_digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        raise ValueError(f"CPF invalido: {len(d)} digitos.")
    for tamanho in (9, 10):
        soma = sum(int(d[i]) * (tamanho + 1 - i) for i in range(tamanho))
        resto = (soma * 10) % 11
        digito = 0 if resto == 10 else resto
        if digito != int(d[tamanho]):
            raise ValueError("CPF invalido: digito verificador nao confere.")
    return d


def _executar(consulta: Consulta, cpf: str, extras: dict[str, Any] | None = None) -> dict[str, Any]:
    cpf_limpo = _validar_cpf(cpf)
    if not consulta.id_consulta:
        # Codigo do produto desconhecido: a API responderia 400 "O IdConsulta
        # nao e valido para este EndPoint". Recusar aqui poupa a chamada e diz
        # o que falta, em vez de devolver um erro do fornecedor.
        raise ValueError(
            f"consulta '{consulta.nome}' sem IdConsulta confirmado — "
            "pedir o codigo do produto a Credify antes de habilitar."
        )
    parametros: dict[str, Any] = {
        "IdConsulta": consulta.id_consulta,
        "CpfCnpj": cpf_limpo,
        "TipoPessoa": "F",
    }
    parametros.update(extras or {})
    return cliente().consultar(consulta.caminho, parametros)


def _resultado(ok: bool, **campos: Any) -> dict[str, Any]:
    return {"ok": ok, **campos}


# ----------------------------------------------------------------- habilitacao


@servidor.tool()
def cnh_consultar(cpf: str) -> dict[str, Any]:
    """
    Situacao da CNH pelo CPF: numero, categoria, validade, UF e restricoes.

    NAO devolve pontuacao — para pontos, ver cnh_pontuacao, que so cobre
    PR, RS, MG, GO e DF.
    """
    consulta = CATALOGO["cnh_documento"]
    try:
        bruto = _executar(consulta, cpf)
    except CredifyNaoEncontrado:
        return _resultado(False, motivo="sem_cnh", detalhe="A base nao tem CNH para este CPF.")
    except (CredifyError, ValueError) as e:
        return _resultado(False, motivo="erro", detalhe=str(e))

    registros = registros_do_bloco(bruto["resposta"].get("CNHCHAVETRIPLA"))
    if not registros:
        return _resultado(False, motivo="sem_cnh", detalhe="Resposta sem registro de CNH.")

    r = registros[0]
    uf = r.get("UFHABILITACAOATUAL")
    return _resultado(
        True,
        cpf=r.get("CPF"),
        nome=r.get("NOME"),
        cnh=r.get("CNH"),
        renach=r.get("NUMEROFORMULARIORENACH"),
        categoria=r.get("CATEGORIAATUAL"),
        validade=r.get("DATAVALIDADECNH"),
        ultima_emissao=r.get("DATAULTIMAEMISSAO"),
        primeira_habilitacao=r.get("DATAPRIMEIRAHABILITACAO"),
        uf_habilitacao=uf.get("UF") if isinstance(uf, dict) else uf,
        # Lista de restricoes/situacoes; vazia quando a CNH esta limpa.
        situacao=r.get("SITUACAO") or [],
        fonte="credify:cnhdocumento",
    )


@servidor.tool()
def cnh_pontuacao(cpf: str, uf_habilitacao: str | None = None) -> dict[str, Any]:
    """
    Pontuacao, bloqueios, exames e cursos da CNH.

    So funciona em PR, RS, MG, GO e DF. Informe `uf_habilitacao` para a tool
    recusar antes de gastar a consulta quando a UF nao for coberta — em SP
    nao ha cobertura.
    """
    consulta = CATALOGO["cnh_pontuacao"]
    if uf_habilitacao and not consulta.cobre(uf_habilitacao):
        return _resultado(
            False,
            motivo="uf_nao_coberta",
            detalhe=(
                f"A Credify nao cobre pontuacao em {uf_habilitacao.upper()} "
                f"(apenas {', '.join(consulta.ufs)}). Consulta nao executada."
            ),
        )
    try:
        bruto = _executar(consulta, cpf)
    except CredifyNaoEncontrado:
        return _resultado(False, motivo="sem_cnh", detalhe="A base nao tem CNH para este CPF.")
    except (CredifyError, ValueError) as e:
        return _resultado(False, motivo="erro", detalhe=str(e))

    registros = registros_do_bloco(bruto["resposta"].get("CNHPONTUACAO"))
    if not registros:
        return _resultado(False, motivo="sem_dado", detalhe="Resposta sem registro de pontuacao.")

    r = registros[0]
    pontos_12m = registros_do_bloco(r.get("PONTUACAO_12_MESES"))
    return _resultado(
        True,
        cpf=r.get("CPF"),
        nome=r.get("NOME"),
        cnh=r.get("CNH"),
        categoria=r.get("CATEGORIAATUAL"),
        validade=r.get("DATAVALIDADECNH"),
        situacao=r.get("SITUACAO"),
        uf_habilitacao=r.get("UFHABILITACAOATUAL"),
        pontos_12_meses=sum(int(p.get("PONTUACAO") or 0) for p in pontos_12m),
        infracoes_12_meses=pontos_12m,
        bloqueios=registros_do_bloco(r.get("BLOQUEIOS")),
        exames=registros_do_bloco(r.get("EXAMES")),
        cursos=registros_do_bloco(r.get("CURSOS")),
        fonte="credify:cnhpontuacao",
    )


# ------------------------------------------------------- verificacao de pessoa


def _resumo_juridico(relatorio: Any) -> dict[str, Any]:
    """
    Reduz o relatorio juridico ao que decide uma triagem: quantos processos
    criminais e em que esfera. A esfera nao vem pronta — deriva do tribunal
    (TRF/JF = federal; TJ = estadual), que e a unica pista que a Credify da.
    """
    if not isinstance(relatorio, dict):
        return {"total": 0, "criminal": 0, "processos": []}

    processos = registros_do_bloco(relatorio.get("PROCESSOS") or relatorio.get("PROCESSO"))
    criminais = []
    for p in processos:
        area = str(p.get("AREA") or "").upper()
        if "CRIM" not in area:
            continue
        tribunal = str(p.get("TRIBUNAL") or "").upper()
        esfera = "federal" if ("TRF" in tribunal or tribunal.startswith("JF")) else "estadual"
        criminais.append(
            {
                "numero": p.get("NUMEROCNJ") or p.get("NUMERO"),
                "tribunal": p.get("TRIBUNAL"),
                "uf": p.get("UF"),
                "esfera": esfera,
                "classe": p.get("CLASSE"),
                "status": p.get("STATUS"),
                "distribuicao": p.get("DATADISTRIBUICAO") or p.get("DATA"),
                "polo": p.get("POLO"),
            }
        )

    return {
        "total": _inteiro(relatorio.get("TOTALPROCESSOS"), len(processos)),
        "criminal": _inteiro(relatorio.get("CRIMINAL"), len(criminais)),
        "trabalhista": _inteiro(relatorio.get("TRABALHISTA"), 0),
        "criminais_federal": sum(1 for c in criminais if c["esfera"] == "federal"),
        "criminais_estadual": sum(1 for c in criminais if c["esfera"] == "estadual"),
        "processos_criminais": criminais,
    }


def _inteiro(valor: Any, padrao: int) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return padrao


@servidor.tool()
def pessoa_verificar(cpf: str) -> dict[str, Any]:
    """
    Verificacao de pessoa para triagem de RH: processos judiciais (com
    contagem criminal por esfera), sancoes, PEP e exposicao na midia.

    E PESQUISA PROCESSUAL, nao certidao: nao substitui a certidao de
    antecedentes criminais da Policia Federal nem a de distribuicao criminal
    do Tribunal de Justica. Use para priorizar a analise, nao como prova.

    Dado pessoal de terceiro: so chamar com base legal registrada para o
    candidato em questao.
    """
    consulta = CATALOGO["kyc_rh"]
    try:
        bruto = _executar(consulta, cpf)
    except CredifyNaoEncontrado:
        return _resultado(False, motivo="sem_dado", detalhe="A base nao tem registro para este CPF.")
    except (CredifyError, ValueError) as e:
        return _resultado(False, motivo="erro", detalhe=str(e))

    resposta = bruto["resposta"]
    cadastrais = resposta.get("DADOSCADASTRAIS") or {}
    sancoes = registros_do_bloco(resposta.get("SANCOES"))

    return _resultado(
        True,
        cpf=cadastrais.get("CPF") or cadastrais.get("CPFCNPJ"),
        nome=cadastrais.get("NOME"),
        nascimento=cadastrais.get("DATANASCIMENTO"),
        nome_mae=cadastrais.get("NOMEMAE"),
        juridico=_resumo_juridico(resposta.get("RELATORIOJURIDICO")),
        sancoes=sancoes,
        tem_sancao=bool(sancoes),
        fonte="credify:kycrh",
        aviso="Pesquisa processual agregada — nao e certidao de antecedentes criminais.",
    )


def _itens_de_mandado(resposta: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Acha a lista de mandados sem depender do aninhamento exato.

    A documentacao cita `MANDADOS_PRISAO.TOTAL_MANDADOS` e
    `MANDADOS.MANDADO_ITEM` sem mostrar a arvore completa, entao procurar
    pela chave e mais seguro do que fixar um caminho que pode estar um nivel
    acima ou abaixo. Ajustar para o caminho direto assim que a primeira
    resposta real aparecer.
    """
    pilha: list[Any] = [resposta]
    while pilha:
        atual = pilha.pop()
        if isinstance(atual, dict):
            for chave, valor in atual.items():
                if chave.upper() in {"MANDADO_ITEM", "MANDADOITEM"}:
                    return registros_do_bloco(valor)
                if isinstance(valor, (dict, list)):
                    pilha.append(valor)
        elif isinstance(atual, list):
            pilha.extend(x for x in atual if isinstance(x, (dict, list)))
    return []


@servidor.tool()
def pessoa_mandados_prisao(cpf: str) -> dict[str, Any]:
    """
    Mandados de prisao ativos e pendentes vinculados ao CPF, com orgao
    judicial, numero do processo, regime, situacao e link do PDF oficial.

    Ausencia de mandado volta como sucesso com lista vazia — "nao tem" e
    resposta, nao erro.

    Dado pessoal de terceiro: mesma regra de base legal da pessoa_verificar.
    """
    consulta = CATALOGO["mandados_prisao"]
    try:
        bruto = _executar(consulta, cpf)
    except CredifyNaoEncontrado:
        return _resultado(True, total=0, mandados=[], fonte="credify:mandadosprisao")
    except (CredifyError, ValueError) as e:
        return _resultado(False, motivo="erro", detalhe=str(e))

    itens = _itens_de_mandado(bruto["resposta"])
    mandados = [
        {
            "nome": m.get("NOME"),
            "cpf": m.get("CPF"),
            "nascimento": m.get("DATA_NASCIMENTO"),
            "nome_mae": m.get("NOME_MAE"),
            "numero_mandado": m.get("NUMERO_MANDADO"),
            "numero_processo": m.get("NUMERO_PROCESSO"),
            "especie_prisao": m.get("ESPECIE_PRISAO"),
            "regime": m.get("REGIME"),
            "pena_restante": m.get("PENA_RESTANTE"),
            "orgao_judicial": m.get("ORGAO_JUDICIAL"),
            "expedicao": m.get("EXPEDICAO_DATAHORA"),
            "validade": m.get("DATA_VALIDADE"),
            "recaptura": m.get("RECAPTURA"),
            "situacao": m.get("SITUACAO"),
            "pdf": m.get("LINK_PDF"),
        }
        for m in itens
    ]
    return _resultado(
        True,
        total=len(mandados),
        mandados=mandados,
        fonte="credify:mandadosprisao",
        aviso=(
            "Mandado em aberto e informacao grave e de alta consequencia: confirmar "
            "a identidade (nome, nascimento e nome da mae, nao so o CPF) e conferir "
            "o PDF oficial antes de qualquer decisao."
        ),
    )


@servidor.tool()
def catalogo_consultas() -> list[dict[str, Any]]:
    """
    O que a conexao com a Credify sabe consultar, com cobertura e ressalvas.
    Util antes de pedir uma consulta: evita gastar com uma que nao cobre a UF
    ou que nao entrega o campo esperado.
    """
    return [
        {
            "nome": c.nome,
            "entrega": c.entrega,
            "ufs_cobertas": list(c.ufs) or "nao declarado pela Credify",
            "dado_pessoal_sensivel": c.sensivel,
            "observacao": c.observacao,
        }
        for c in CATALOGO.values()
    ]


if __name__ == "__main__":
    servidor.run()
