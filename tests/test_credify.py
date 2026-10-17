"""
Casos das partes puras da conexao Credify: o que da pra testar sem gastar
consulta. Roda com:

    .venv/Scripts/python.exe -m tests.test_credify

Sem pytest de proposito — o repositorio ainda nao tem suite nem dependencia
de teste; isto roda com a biblioteca padrao e falha com exit 1.
"""

from __future__ import annotations

import sys
from pathlib import Path

# A pasta mcp/ NAO e pacote Python: o SDK oficial tambem se chama `mcp` e um
# pacote local com esse nome o sombreia. Por isso os conectores sao pacotes
# dentro dela e mcp/ entra no sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mcp"))

from credify.cliente import registros_do_bloco  # noqa: E402
from credify.consultas import CATALOGO  # noqa: E402
from credify.servidor import _itens_de_mandado, _resumo_juridico, _validar_cpf  # noqa: E402

falhas: list[str] = []


def checa(nome: str, real: object, esperado: object) -> None:
    if real != esperado:
        falhas.append(f"{nome}\n    esperado: {esperado!r}\n    obtido:   {real!r}")
        print(f"FALHOU  {nome}")
    else:
        print(f"ok      {nome} -> {real!r}")


def checa_erro(nome: str, fn, excecao=ValueError) -> None:
    try:
        fn()
    except excecao:
        print(f"ok      {nome} (recusou como esperado)")
        return
    falhas.append(f"{nome}: nao levantou {excecao.__name__}")
    print(f"FALHOU  {nome}")


# ------------------------------------------------------------------ CPF
# Validar antes de chamar evita pagar por "nao encontrado" causado por
# digitacao. CPFs abaixo sao sinteticos, com digito verificador correto.
checa("CPF valido com pontuacao", _validar_cpf("529.982.247-25"), "52998224725")
checa("CPF valido so digitos", _validar_cpf("52998224725"), "52998224725")
checa_erro("CPF com digito errado", lambda: _validar_cpf("52998224726"))
checa_erro("CPF com digitos repetidos", lambda: _validar_cpf("11111111111"))
checa_erro("CPF curto", lambda: _validar_cpf("1234567890"))
checa_erro("CPF vazio", lambda: _validar_cpf(""))

# --------------------------------------------------------- REGISTRO_N
# A Credify devolve lista como REGISTRO_1, REGISTRO_2... e a ordem precisa
# ser numerica: ordenacao alfabetica poria REGISTRO_10 antes de REGISTRO_9.
checa(
    "REGISTRO_N vira lista em ordem numerica",
    [r["i"] for r in registros_do_bloco(
        {f"REGISTRO_{n}": {"i": n} for n in (1, 2, 9, 10, 11)}
    )],
    [1, 2, 9, 10, 11],
)
checa("bloco vazio", registros_do_bloco(None), [])
checa("bloco ja em lista", registros_do_bloco([{"a": 1}]), [{"a": 1}])
checa("bloco de registro unico sem numeracao", registros_do_bloco({"CPF": "x"}), [{"CPF": "x"}])

# ------------------------------------------------- esfera dos processos
# A Credify nao manda a esfera; deriva do tribunal. TJ = estadual,
# TRF/JF = federal. O que nao der pra afirmar fica de fora da contagem.
relatorio = {
    "TOTALPROCESSOS": "4",
    "CRIMINAL": "3",
    "TRABALHISTA": "1",
    "PROCESSOS": {
        "REGISTRO_1": {"AREA": "CRIMINAL", "TRIBUNAL": "TJSP", "UF": "SP", "NUMEROCNJ": "1", "POLO": "passivo"},
        "REGISTRO_2": {"AREA": "CRIMINAL", "TRIBUNAL": "TRF3", "UF": "SP", "NUMEROCNJ": "2", "POLO": "passivo"},
        "REGISTRO_3": {"AREA": "Criminal", "TRIBUNAL": "JF-SP", "UF": "SP", "NUMEROCNJ": "3", "POLO": "ativo"},
        "REGISTRO_4": {"AREA": "TRABALHISTA", "TRIBUNAL": "TRT2", "UF": "SP", "NUMEROCNJ": "4"},
    },
}
resumo = _resumo_juridico(relatorio)
checa("so processos criminais entram", len(resumo["processos_criminais"]), 3)
checa("federal contado por TRF e JF", resumo["criminais_federal"], 2)
checa("estadual contado por TJ", resumo["criminais_estadual"], 1)
checa("area minuscula tambem conta", resumo["criminal"], 3)
checa(
    "polo preservado",
    [p["polo"] for p in resumo["processos_criminais"]],
    ["passivo", "passivo", "ativo"],
)
checa("relatorio ausente nao quebra", _resumo_juridico(None)["criminal"], 0)

# ------------------------------------------------------------ mandados
# A doc nao mostra a arvore completa, entao a busca e por chave em qualquer
# profundidade. Os dois formatos abaixo precisam funcionar.
raso = {"MANDADOS": {"MANDADO_ITEM": [{"NUMERO_MANDADO": "A"}]}}
fundo = {"MANDADOS_PRISAO": {"TOTAL_MANDADOS": 2, "MANDADOS": {"MANDADO_ITEM": [{"NUMERO_MANDADO": "A"}, {"NUMERO_MANDADO": "B"}]}}}
checa("mandado em estrutura rasa", len(_itens_de_mandado(raso)), 1)
checa("mandado em estrutura aninhada", len(_itens_de_mandado(fundo)), 2)
checa("sem mandado devolve lista vazia", _itens_de_mandado({"CODIGO": 1}), [])

# ------------------------------------------------------------ catalogo
# A cobertura precisa estar declarada no catalogo, senao a tool nao tem como
# recusar antes de gastar a consulta.
checa("pontuacao nao cobre SP", CATALOGO["cnh_pontuacao"].cobre("SP"), False)
checa("pontuacao cobre PR", CATALOGO["cnh_pontuacao"].cobre("PR"), True)
checa("pontuacao cobre minusculo", CATALOGO["cnh_pontuacao"].cobre("pr"), True)
checa("cnh_documento sem restricao declarada", CATALOGO["cnh_documento"].cobre("SP"), True)
checa("consultas de pessoa marcadas como sensiveis", CATALOGO["kyc_rh"].sensivel, True)

print()
if falhas:
    print(f"{len(falhas)} CASO(S) FALHARAM")
    for f in falhas:
        print(" -", f)
    sys.exit(1)
print("TODOS OS CASOS PASSARAM")
