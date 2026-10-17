"""
Catalogo das consultas da Credify usadas aqui, com o que cada uma entrega,
o que custa em termos de dado pessoal e onde ela nao cobre.

Por que o catalogo e explicito em vez de montado na hora: cada chamada e
paga e cada uma puxa dado pessoal de terceiro. Ter a lista declarada, com
cobertura e ressalva ao lado, e o que permite olhar e saber o que o sistema
pode gastar e o que ele pode saber sobre alguem.

SOBRE `IdConsulta`: e o CODIGO DO PRODUTO, fixo por endpoint — resolvido na
primeira chamada real (17/10/2026). A documentacao de /kycrh o descreve como
"identificador da consulta gerado pelo cliente", e foi assim que esta
integracao comecou; a API recusou com HTTP 400 e

    "O IdConsulta nao e valido para este EndPoint"

Ou seja: os "Exemplo: 482" e "Exemplo: 529" da doc nao eram exemplos de
formato, eram os valores. Consulta sem o codigo conhecido nao e disparada —
melhor recusar do que gastar uma chamada que a API vai rejeitar.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Consulta:
    nome: str
    caminho: str
    entrega: str
    # Codigo do produto na Credify, exigido pela API. None = ainda nao
    # confirmado; a tool recusa em vez de chutar e gastar a chamada.
    id_consulta: str | None = None
    # Vazio = a documentacao nao declara restricao de UF. Nao confundir com
    # "cobre tudo": onde ela nao declara, nao sabemos.
    ufs: tuple[str, ...] = ()
    observacao: str = ""
    campos_entrada: tuple[str, ...] = field(default=("CpfCnpj",))
    # Dado pessoal de terceiro que exige base legal registrada (LGPD).
    sensivel: bool = False

    def cobre(self, uf: str | None) -> bool:
        if not self.ufs:
            return True
        return bool(uf) and uf.upper() in self.ufs


# ---------------------------------------------------------------- habilitacao

CNH_DOCUMENTO = Consulta(
    nome="cnh_documento",
    caminho="cnhdocumento",
    id_consulta="482",
    entrega=(
        "numero da CNH, categoria atual, validade, UF de habilitacao, "
        "primeira habilitacao, RENACH e situacao/restricoes"
    ),
    observacao=(
        "Nao traz pontuacao, mas COBRE SP — confirmado em 17/10/2026 com CPF "
        "real: voltou nome, CNH, categoria, validade e UF=SP. E a base boa "
        "para o controle de vencimento de CNH da frota (spec 02)."
    ),
)

CNH_PONTUACAO = Consulta(
    nome="cnh_pontuacao",
    caminho="cnhpontuacao",
    id_consulta="529",
    entrega=(
        "tudo da CNH mais exames, cursos, bloqueios, historico de pontuacao "
        "e pontos dos ultimos 12 meses"
    ),
    ufs=("PR", "RS", "MG", "GO", "DF"),
    observacao=(
        "NAO COBRE SP — a documentacao lista apenas PR, RS, MG, GO e DF. "
        "Como a frota e de Sao Paulo, nao serve pra maioria dos motoristas: "
        "pontuacao em SP depende do DETRAN-SP (Prodesp) ou de agregador que o cubra."
    ),
)

# ------------------------------------------------------- verificacao de pessoa

KYC_RH = Consulta(
    nome="kyc_rh",
    caminho="kycrh",
    id_consulta="599",
    entrega=(
        "dados cadastrais, enderecos, vinculos, participacao societaria, "
        "relatorio juridico com contagem de processos por area (inclui criminal) "
        "e tribunal/UF de cada um, sancoes, PEP, exposicao na midia e score"
    ),
    sensivel=True,
    observacao=(
        "Feita pra triagem de RH. E PESQUISA PROCESSUAL agregada, NAO certidao "
        "oficial: nao substitui a certidao de antecedentes da Policia Federal "
        "nem a de distribuicao criminal do TJ. A esfera nao vem em campo "
        "proprio — da pra inferir pelo TRIBUNAL (TJxx estadual, TRF federal)."
    ),
)

BACKGROUND_CHECK_PF = Consulta(
    nome="background_check_pf",
    caminho="backgroundcheckpf",
    entrega=(
        "o mesmo relatorio juridico do KYC RH mais credito: score Quod, "
        "CredNet Light, PEFIN, protestos, cheques sem fundo e documentos roubados"
    ),
    campos_entrada=("CpfCnpj", "Uf"),
    sensivel=True,
    observacao=(
        "Mais ampla que a KYC RH. Para contratar motorista, o bloco de credito "
        "nao tem relacao com a funcao e puxa dado que nao sera usado — LGPD, "
        "principio da necessidade (art. 6, III). Preferir a KYC RH."
    ),
)

MANDADOS_PRISAO = Consulta(
    nome="mandados_prisao",
    caminho="mandadosprisao",
    id_consulta="609",
    entrega="mandados de prisao em aberto vinculados ao CPF",
    sensivel=True,
    observacao="Complementa a pesquisa processual com o que esta em aberto.",
)

JUDICIAL_TOTALIZADOR = Consulta(
    nome="judicial_totalizador",
    caminho="cpfcnpjtotalizador",
    entrega="contagem de processos do CPF por area e tribunal, sem o detalhe de cada um",
    sensivel=True,
    observacao=(
        "Triagem barata: responde SE existe processo criminal antes de pagar "
        "o relatorio completo."
    ),
)

CATALOGO: dict[str, Consulta] = {
    c.nome: c
    for c in (
        CNH_DOCUMENTO,
        CNH_PONTUACAO,
        KYC_RH,
        BACKGROUND_CHECK_PF,
        MANDADOS_PRISAO,
        JUDICIAL_TOTALIZADOR,
    )
}
