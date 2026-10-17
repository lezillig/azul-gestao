"""
Os tres testes minimos que docs/04-padrao-de-agentes.md exige de todo
agente, aplicados a base:

  1. regras com casos sinteticos
  2. idempotencia (rodar duas vezes = uma pendencia)
  3. falha de conector nao derruba o agente

Roda com:  .venv/Scripts/python.exe -m tests.test_agente_base

Usa dublê de banco em vez de Postgres: o que esta sendo testado e o ciclo
e a idempotencia, nao o driver.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agents.base import AgenteBase, Excecao  # noqa: E402

falhas: list[str] = []


def checa(nome: str, real: Any, esperado: Any) -> None:
    if real != esperado:
        falhas.append(f"{nome}: esperado {esperado!r}, obtido {real!r}")
        print(f"FALHOU  {nome} -> {real!r} (esperado {esperado!r})")
    else:
        print(f"ok      {nome} -> {real!r}")


class BancoFake:
    """
    Guarda as linhas por tabela e responde as poucas consultas que a base
    faz. Simples de proposito: dublê que vira meio-banco esconde defeito em
    vez de revelar.
    """

    def __init__(self) -> None:
        self.pendencias: list[dict[str, Any]] = []
        self.alertas: list[dict[str, Any]] = []
        self.execucoes: list[dict[str, Any]] = []
        self.commits = 0
        self.rollbacks = 0

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        params = params or {}
        if "FROM auditoria.pendencia" in sql:
            return [
                p for p in self.pendencias
                if p["chave_excecao"] == params.get("chave") and p["status"] == "aguardando_aprovacao"
            ]
        if "FROM auditoria.alerta" in sql:
            return [{"1": 1} for a in self.alertas if a.get("chave_excecao") == params.get("chave")]
        return []

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        params = dict(params or {})
        if "INSERT INTO auditoria.pendencia" in sql:
            # o SQL usa %(chave)s para a coluna chave_excecao; o dublê precisa
            # gravar com o nome da COLUNA, senao testa a si mesmo
            params.update({
                "id": len(self.pendencias) + 1,
                "status": "aguardando_aprovacao",
                "chave_excecao": params.get("chave"),
            })
            self.pendencias.append(params)
            return params["id"]
        if "UPDATE auditoria.pendencia" in sql:
            for p in self.pendencias:
                if p["id"] == params.get("id"):
                    p["severidade"] = params.get("sev")
            return None
        if "INSERT INTO auditoria.alerta" in sql:
            params.setdefault("chave_excecao", params.get("chave"))
            self.alertas.append(params)
            return None
        if "INSERT INTO auditoria.execucao_agente" in sql:
            self.execucoes.append(params)
            return None
        return None

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


CONFIG = {
    "geral": {"email_admin": ["ti@azulmob.com.br"], "janela_alerta_dias": 7},
    "agente_teste": {"destinatarios": ["rh@azulmob.com.br"]},
}


class AgenteTeste(AgenteBase):
    nome = "agente_teste"
    perfil_aprovador = "rh"

    def __init__(self, db: Any, severidade: str = "alta", quebrar: bool = False) -> None:
        super().__init__(db=db, config=CONFIG)
        self.severidade = severidade
        self.quebrar = quebrar

    def coletar(self) -> list[dict[str, Any]]:
        if self.quebrar:
            raise RuntimeError("conector fora do ar")
        return [{"id": 7, "nome": "ALAN"}, {"id": 8, "nome": "BIA"}]

    def regras(self, dados: list[dict[str, Any]]) -> list[Excecao]:
        # Caso sintetico: so quem tem id impar vira excecao.
        return [
            Excecao(
                tipo="exemplo",
                referencia={"tabela": "cadastro.pessoa", "id": d["id"]},
                severidade=self.severidade,  # type: ignore[arg-type]
                evidencias={"nome": d["nome"]},
                acao_proposta={"acao": "revisar"} if d["id"] % 2 else None,
            )
            for d in dados
        ]

    def agir(self, excecoes: list[Excecao]) -> None:
        for e in excecoes:
            if e.acao_proposta is None:
                self.alerta(destinatarios=self.config["destinatarios"], excecao=e)
            else:
                self.pendencia(excecao=e)


# ------------------------------------------------------- 1. regras e ciclo
db = BancoFake()
resumo = AgenteTeste(db).executar()
checa("leu os dois registros", resumo["registros_lidos"], 2)
checa("gerou duas excecoes", resumo["excecoes"], 2)
checa("id impar virou pendencia", resumo["pendencias_criadas"], 1)
checa("id par virou alerta", resumo["alertas_enviados"], 1)
checa("execucao registrada", len(db.execucoes), 1)
checa("sem erro", db.execucoes[0]["erro"], None)
checa("perfil aprovador na pendencia", db.pendencias[0]["perfil"], "rh")
checa(
    "chave de idempotencia inclui agente e referencia",
    db.pendencias[0]["chave_excecao"],
    "agente_teste:exemplo:cadastro.pessoa:7",
)

# ------------------------------------------------- 2. idempotencia (2x = 1)
AgenteTeste(db).executar()
checa("rodar de novo nao duplica pendencia", len(db.pendencias), 1)
checa("rodar de novo nao repete alerta na janela", len(db.alertas), 1)

# severidade escala na excecao que ja existe, sem criar outra
AgenteTeste(db, severidade="critica").executar()
checa("pendencia continua unica", len(db.pendencias), 1)
checa("severidade escalou", db.pendencias[0]["severidade"], "critica")

# e nao desescala quando a situacao melhora: quem decide fechar e humano
AgenteTeste(db, severidade="baixa").executar()
checa("severidade nao regride sozinha", db.pendencias[0]["severidade"], "critica")

# --------------------------------------- 3. falha nao derruba, e avisa admin
db2 = BancoFake()
resumo2 = AgenteTeste(db2, quebrar=True).executar()
checa("falha nao levanta excecao", isinstance(resumo2, dict), True)
checa("execucao registrada mesmo com falha", len(db2.execucoes), 1)
checa("erro guardado", "conector fora do ar" in (db2.execucoes[0]["erro"] or ""), True)
checa("deu rollback", db2.rollbacks >= 1, True)
checa("admin avisado", any(a.get("tipo") == "falha_agente" for a in db2.alertas), True)
checa("nenhuma pendencia criada na falha", len(db2.pendencias), 0)

# erro parcial: segue o ciclo, mas reporta
class AgenteParcial(AgenteTeste):
    def regras(self, dados: list[dict[str, Any]]) -> list[Excecao]:
        self.erro_parcial("conector falhou para a pessoa 8")
        return super().regras(dados[:1])


db3 = BancoFake()
resumo3 = AgenteParcial(db3).executar()
checa("erro parcial nao impede o ciclo", resumo3["pendencias_criadas"], 1)
checa("erro parcial registrado", "pessoa 8" in (db3.execucoes[0]["erro"] or ""), True)
checa("admin avisado do parcial", any(a.get("tipo") == "falha_agente" for a in db3.alertas), True)

# ------------------------------------------------------------ 4. chave/log
e = Excecao(tipo="x", referencia={"tabela": "cadastro.veiculo", "id": 3}, severidade="baixa")
checa("chave da excecao", e.chave, "x:cadastro.veiculo:3")

# jsonb: dict precisa virar texto JSON antes de ir pro driver
from agents.base import Banco  # noqa: E402

serializado = Banco._serializar({"a": {"x": 1}, "b": [1, 2], "c": "texto", "d": 5})
checa("dict vira json", serializado["a"], '{"x": 1}')
# Lista NAO vira json: auditoria.alerta.destinatarios e text[], e o psycopg
# mapeia list para array nativo. Converter aqui quebrava o alerta de falha
# do agente — achado rodando contra o banco de verdade.
checa("lista continua lista", serializado["b"], [1, 2])
checa("texto fica texto", serializado["c"], "texto")
checa("numero fica numero", serializado["d"], 5)

print()
if falhas:
    print(f"{len(falhas)} CASO(S) FALHARAM")
    for f in falhas:
        print(" -", f)
    sys.exit(1)
print("TODOS OS CASOS PASSARAM")
