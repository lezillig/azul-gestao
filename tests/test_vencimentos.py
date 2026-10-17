"""
Casos do agente de vencimentos (spec 02).

    .venv/Scripts/python.exe -m tests.test_vencimentos

Exercita as regras com dados sinteticos, sem banco: o que esta sob teste e
a decisao (vencido x a vencer x vigente, obrigatorio x nao, degrau do
aviso), nao o SQL.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.vencimentos import AgenteVencimentos  # noqa: E402

falhas: list[str] = []


def checa(nome: str, real: Any, esperado: Any) -> None:
    if real != esperado:
        falhas.append(f"{nome}: esperado {esperado!r}, obtido {real!r}")
        print(f"FALHOU  {nome} -> {real!r} (esperado {esperado!r})")
    else:
        print(f"ok      {nome} -> {real!r}")


CONFIG = {
    "geral": {"email_admin": ["ti@azulmob.com.br"]},
    "vencimentos": {
        "antecedencia_padrao_dias": [60, 30, 7],
        "destinatarios": {
            "pessoa": ["rh@azulmob.com.br"],
            "veiculo": ["frota@azulmob.com.br"],
            "empresa": ["financeiro@azulmob.com.br"],
        },
    },
}


def agente() -> AgenteVencimentos:
    return AgenteVencimentos(db=None, config=CONFIG)


def doc(dias: int, **campos: Any) -> dict[str, Any]:
    """Documento que vence em `dias` (negativo = ja venceu)."""
    base: dict[str, Any] = {
        "origem": "documento",
        "id": campos.pop("id", 1),
        "vencimento": date.today() + timedelta(days=dias),
        "tipo_codigo": "CRLV",
        "tipo_nome": "CRLV / licenciamento",
        "aplica_a": "veiculo",
        "obrigatorio_para": None,       # vazio = exigido de todos
        "antecedencia_dias": 45,
        "veiculo_id": 10,
        "placa": "ABC1D23",
        "categoria_uso": "fretamento",
        "numero": "123",
    }
    base.update(campos)
    return base


a = agente()

# ------------------------------------------------- vencido / a vencer / ok
checa("vigente fora da janela nao gera nada", len(a.regras([doc(90)])), 0)
checa("vencido gera excecao", a.regras([doc(-1)])[0].tipo, "documento_vencido")
checa("vencido obrigatorio e critico", a.regras([doc(-1)])[0].severidade, "critica")
checa(
    "vencido obrigatorio propoe acao (vira pendencia)",
    a.regras([doc(-1)])[0].acao_proposta is not None,
    True,
)

# Nao obrigatorio pro segmento: grave, mas nao critico, e so avisa.
nao_exigido = doc(-1, obrigatorio_para=["escolar"], categoria_uso="fretamento")
checa("vencido nao exigido pro segmento e alta", a.regras([nao_exigido])[0].severidade, "alta")
checa("vencido nao exigido nao vira pendencia", a.regras([nao_exigido])[0].acao_proposta, None)

# Exigido pelo segmento do veiculo: volta a ser critico.
exigido = doc(-1, obrigatorio_para=["escolar"], categoria_uso="escolar")
checa("vencido exigido pro segmento e critico", a.regras([exigido])[0].severidade, "critica")

# ---------------------------------------------------------------- degraus
# O degrau e o mais justo que o prazo ja cruzou — faltando 25 dias o aviso
# e o de 30, nao o de 60. E o degrau entra no TIPO, que entra na chave de
# idempotencia: e assim que cada degrau avisa uma vez so.
checa("45 dias -> degrau 60", a.regras([doc(45)])[0].tipo, "documento_a_vencer_60d")
checa("25 dias -> degrau 30", a.regras([doc(25)])[0].tipo, "documento_a_vencer_30d")
checa("5 dias -> degrau 7", a.regras([doc(5)])[0].tipo, "documento_a_vencer_7d")
checa("vence hoje -> degrau 7", a.regras([doc(0)])[0].tipo, "documento_a_vencer_7d")
checa("chave muda entre degraus",
      a.regras([doc(45)])[0].chave != a.regras([doc(25)])[0].chave, True)

# Antecedencia e por tipo de documento: ASO avisa com 30, nao com 60.
aso = doc(45, antecedencia_dias=30, tipo_codigo="ASO", aplica_a="pessoa")
checa("fora da antecedencia do tipo nao avisa", len(a.regras([aso])), 0)
checa("dentro da antecedencia do tipo avisa", len(a.regras([doc(25, antecedencia_dias=30)])), 1)

# -------------------------------------------------------------- gravidade
checa("7 dias e alta", a.regras([doc(5)])[0].severidade, "alta")
checa("30 dias e media", a.regras([doc(25)])[0].severidade, "media")
checa("60 dias e baixa", a.regras([doc(45)])[0].severidade, "baixa")

# ------------------------------------------------------------ responsavel
pessoa = doc(5, aplica_a="pessoa", pessoa_id=3, pessoa_nome="ALAN", veiculo_id=None, placa=None)
checa("documento de pessoa vai pro RH", a.regras([pessoa])[0].evidencias["responsavel"], "pessoa")
checa("documento de veiculo vai pra frota", a.regras([doc(5)])[0].evidencias["responsavel"], "veiculo")
empresa = doc(5, aplica_a="empresa", veiculo_id=None, placa=None)
checa("certidao da empresa vai pro financeiro", a.regras([empresa])[0].evidencias["responsavel"], "empresa")

# --------------------------------------------------------- sem apolice
sem_apolice = {"origem": "sem_apolice", "veiculo_id": 7, "placa": "XYZ9K88", "categoria_uso": "escolar"}
ex = a.regras([sem_apolice])[0]
checa("veiculo sem apolice e critico", (ex.tipo, ex.severidade), ("veiculo_sem_apolice", "critica"))
checa("sem apolice vira pendencia", ex.acao_proposta is not None, True)

# -------------------------------------------------------------- evidencia
e = a.regras([doc(-3)])[0].evidencias
checa("evidencia diz ha quantos dias venceu", e["situacao"], "vencido ha 3 dia(s)")
checa("evidencia traz a placa", e["placa"], "ABC1D23")
e2 = a.regras([doc(5)])[0].evidencias
checa("evidencia diz quando vence", e2["situacao"], "vence em 5 dia(s)")

print()
if falhas:
    print(f"{len(falhas)} CASO(S) FALHARAM")
    for f in falhas:
        print(" -", f)
    sys.exit(1)
print("TODOS OS CASOS PASSARAM")
