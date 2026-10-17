"""
Agente de verificacao de pessoas — mandado de prisao em aberto para quem
dirige ou acompanha passageiro.

Spec: specs/09-verificacao-pessoas.md

Escopo deliberadamente estreito: so mandado de prisao, so para quem esta
ativo em funcao de contato com passageiro. Processo judicial de empregado
NAO e monitorado — vigilancia continuada de quem ja trabalha na empresa tem
utilidade duvidosa e risco alto. Mandado em aberto e outra coisa: e fato
objetivo, com documento, e impede dirigir.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from agents.base import AgenteBase, Excecao

# Funcoes com contato direto com passageiro. Fora desta lista a consulta nao
# se justifica (regra 2 da spec) e o agente nem coleta a pessoa.
FUNCOES_NO_ESCOPO = ("motorista", "monitor")


class AgenteVerificacaoPessoas(AgenteBase):
    nome = "verificacao_pessoas"
    periodicidade = "0 5 1 * *"          # mensal, dia 1 as 05:00
    perfil_aprovador = "rh"

    # ------------------------------------------------------------- coletar
    def coletar(self) -> list[dict[str, Any]]:
        """
        Ativos em funcao de contato com passageiro cuja ultima verificacao
        passou da janela. Quem foi verificado dentro da janela fica de fora:
        cada consulta e paga e puxa dado pessoal — repetir sem motivo e caro
        nos dois sentidos.
        """
        janela_dias = int(self.config["janela_reconsulta_dias"])
        corte = date.today() - timedelta(days=janela_dias)
        cargos = tuple(self.config.get("funcoes", FUNCOES_NO_ESCOPO))

        return self.db.query(
            """
            SELECT p.id, p.cpf, p.nome, p.data_nasc, p.cargo,
                   max(c.consultado_em) AS ultima_consulta
              FROM cadastro.pessoa p
              LEFT JOIN pessoas.consulta_externa c
                     ON c.pessoa_id = p.id AND c.tipo = 'mandados_prisao'
             WHERE p.ativo
               AND p.data_desligamento IS NULL
               AND p.cargo = ANY(%(cargos)s)
             GROUP BY p.id
            HAVING max(c.consultado_em) IS NULL
                OR max(c.consultado_em)::date < %(corte)s
             ORDER BY ultima_consulta NULLS FIRST
             LIMIT %(teto)s
            """,
            {"cargos": list(cargos), "corte": corte, "teto": int(self.config["max_por_execucao"])},
        )

    # -------------------------------------------------------------- regras
    def regras(self, dados: list[dict[str, Any]]) -> list[Excecao]:
        """
        Consulta o MCP e transforma mandado em aberto em excecao critica.

        Sem LLM (ADR-004): "tem mandado" e booleano. O julgamento que importa
        — se aquele mandado e mesmo daquela pessoa — e humano, e por isso a
        evidencia carrega nome, nascimento e nome da mae para conferencia.
        """
        excecoes: list[Excecao] = []

        for pessoa in dados:
            resultado = self.mcp("credify").call(
                "pessoa_mandados_prisao", {"cpf": pessoa["cpf"]}
            )

            self._registrar_consulta(pessoa, resultado)

            if not resultado.get("ok"):
                # Falha de consulta nao vira excecao da pessoa: e problema de
                # integracao, e vai pro log da execucao (regra do padrao de
                # agentes, item 3 dos testes minimos).
                self.erro_parcial(
                    f"consulta de mandado falhou para pessoa {pessoa['id']}: "
                    f"{resultado.get('detalhe', 'sem detalhe')}"
                )
                continue

            for mandado in resultado.get("mandados", []):
                excecoes.append(
                    Excecao(
                        tipo="mandado_prisao_em_aberto",
                        referencia={"tabela": "cadastro.pessoa", "id": pessoa["id"]},
                        severidade="critica",
                        evidencias={
                            # Conferencia de identidade antes de qualquer
                            # decisao: homonimo e comum e o CPF sozinho ja
                            # trouxe pessoa errada em base agregada.
                            "pessoa_no_cadastro": {
                                "nome": pessoa["nome"],
                                "cpf": pessoa["cpf"],
                                "nascimento": str(pessoa.get("data_nasc") or ""),
                                "cargo": pessoa["cargo"],
                            },
                            "pessoa_no_mandado": {
                                "nome": mandado.get("nome"),
                                "cpf": mandado.get("cpf"),
                                "nascimento": mandado.get("nascimento"),
                                "nome_mae": mandado.get("nome_mae"),
                            },
                            "mandado": mandado,
                            "conferir": (
                                "Confirmar nome, nascimento e nome da mae antes de agir. "
                                "O PDF oficial esta em mandado.pdf."
                            ),
                        },
                        acao_proposta={
                            "acao": "suspender_escala_ate_apuracao",
                            "motivo": "mandado de prisao em aberto localizado em consulta periodica",
                        },
                    )
                )

        return excecoes

    # ---------------------------------------------------------------- agir
    def agir(self, excecoes: list[Excecao]) -> None:
        """
        Sempre pendencia, nunca acao automatica (ADR-005): tirar alguem da
        escala e ato trabalhista. E sem alerta quando nao ha nada — silencio
        e a resposta normal deste agente, e e-mail de "nada encontrado"
        mensal so ensina a ignorar o remetente.
        """
        for e in excecoes:
            self.pendencia(excecao=e)

    # ------------------------------------------------------------ interno
    def _registrar_consulta(self, pessoa: dict[str, Any], resultado: dict[str, Any]) -> None:
        """
        Grava a consulta com finalidade, base legal e prazo de expurgo. Toda
        consulta entra aqui, inclusive a que nao achou nada — o registro
        existe pra provar o que foi perguntado, nao so o que foi achado.
        """
        retencao = int(self.config["retencao_bruto_dias"])
        self.db.execute(
            """
            INSERT INTO pessoas.consulta_externa
                   (pessoa_id, cpf, fornecedor, tipo, finalidade, base_legal,
                    solicitado_por, status, resumo, bruto, expurgar_em)
            VALUES (%(pessoa_id)s, %(cpf)s, 'credify', 'mandados_prisao',
                    %(finalidade)s, %(base_legal)s, %(solicitado_por)s,
                    %(status)s, %(resumo)s, %(bruto)s, %(expurgar_em)s)
            """,
            {
                "pessoa_id": pessoa["id"],
                "cpf": pessoa["cpf"],
                "finalidade": self.config["finalidade"],
                "base_legal": self.config["base_legal"],
                "solicitado_por": f"agente:{self.nome}",
                "status": "ok" if resultado.get("ok") else "erro",
                "resumo": {"total": resultado.get("total", 0)},
                "bruto": resultado if resultado.get("ok") else None,
                "expurgar_em": date.today() + timedelta(days=retencao),
            },
        )


if __name__ == "__main__":
    AgenteVerificacaoPessoas().executar()
