"""
Agente de vencimentos — documentos de veiculo, pessoa e empresa.

Spec: specs/02-compliance-vencimentos.md

"Nenhum veiculo roda e nenhum motorista e escalado com documento
obrigatorio vencido — e ninguem descobre isso na blitz ou no pregao."

Tres coisas que este agente faz e que valem a leitura:

  - avisa em DEGRAUS (60, 30, 7 dias) e cada degrau avisa uma vez. Avisar
    todo dia desde os 60 e a forma mais rapida de ensinar o destinatario a
    ignorar o remetente;
  - separa VENCIDO de A VENCER: vencido de documento obrigatorio pro
    segmento vira pendencia (alguem decide), a vencer vira alerta
    (informativo);
  - veiculo ativo sem apolice vigente e critico mesmo sem nenhum documento
    vencido — a ausencia nao aparece numa lista do que existe.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from agents.base import AgenteBase, Excecao

# Tudo que vence daqui em diante e so ruido pro alerta de hoje; o teto
# evita varrer documento de 2030 todo dia de manha.
HORIZONTE_DIAS = 120


class AgenteVencimentos(AgenteBase):
    nome = "vencimentos"
    periodicidade = "30 6 * * *"      # diario, 06:30
    perfil_aprovador = "operacao"

    # ------------------------------------------------------------ coletar
    def coletar(self) -> list[dict[str, Any]]:
        documentos = self.db.query(
            """
            SELECT d.id, d.vencimento, d.status, d.numero,
                   t.codigo       AS tipo_codigo,
                   t.nome         AS tipo_nome,
                   t.aplica_a,
                   t.obrigatorio_para,
                   t.antecedencia_dias,
                   v.id AS veiculo_id, v.placa, v.categoria_uso, v.status AS veiculo_status,
                   p.id AS pessoa_id, p.nome AS pessoa_nome, p.cargo, p.ativo AS pessoa_ativa
              FROM compliance.documento d
              JOIN compliance.tipo_documento t ON t.id = d.tipo_documento_id
              LEFT JOIN cadastro.veiculo v ON v.id = d.veiculo_id
              LEFT JOIN cadastro.pessoa  p ON p.id = d.pessoa_id
             WHERE d.status <> 'cancelado'
               AND d.vencimento IS NOT NULL
               -- documento de quem saiu nao e problema de compliance
               AND (d.veiculo_id IS NULL OR v.status <> 'vendido')
               AND (d.pessoa_id  IS NULL OR (p.ativo AND p.data_desligamento IS NULL))
               AND d.vencimento <= current_date + %(horizonte)s
             ORDER BY d.vencimento
            """,
            {"horizonte": HORIZONTE_DIAS},
        )

        # Veiculo ativo sem apolice vigente. Vem separado porque e AUSENCIA:
        # nenhuma consulta na tabela de documentos encontraria.
        sem_apolice = self.db.query(
            """
            SELECT v.id AS veiculo_id, v.placa, v.categoria_uso
              FROM cadastro.veiculo v
             WHERE v.status = 'ativo'
               AND NOT EXISTS (
                     SELECT 1
                       FROM compliance.apolice_veiculo av
                       JOIN compliance.apolice a ON a.id = av.apolice_id
                      WHERE av.veiculo_id = v.id
                        AND a.ativo
                        AND current_date BETWEEN a.vigencia_ini AND a.vigencia_fim)
             ORDER BY v.placa
            """
        )

        return [{"origem": "documento", **d} for d in documentos] + [
            {"origem": "sem_apolice", **v} for v in sem_apolice
        ]

    # ------------------------------------------------------------- regras
    def regras(self, dados: list[dict[str, Any]]) -> list[Excecao]:
        hoje = date.today()
        degraus = sorted(self.config.get("antecedencia_padrao_dias", [60, 30, 7]), reverse=True)
        excecoes: list[Excecao] = []

        for item in dados:
            if item["origem"] == "sem_apolice":
                excecoes.append(
                    Excecao(
                        tipo="veiculo_sem_apolice",
                        referencia={"tabela": "cadastro.veiculo", "id": item["veiculo_id"]},
                        severidade="critica",
                        evidencias={
                            "placa": item["placa"],
                            "categoria_uso": item["categoria_uso"],
                            "situacao": "veiculo ativo sem apolice de RC vigente hoje",
                        },
                        acao_proposta={"acao": "contratar_ou_vincular_apolice", "placa": item["placa"]},
                    )
                )
                continue

            dias = (item["vencimento"] - hoje).days
            antecedencia = item["antecedencia_dias"] or 30
            obrigatorio = self._e_obrigatorio(item)

            if dias < 0:
                # Vencido. Critico so quando o documento e exigido pelo
                # segmento daquele veiculo/pessoa — CRLV vencido de veiculo
                # em manutencao nao tem a mesma urgencia de um em rota.
                excecoes.append(
                    Excecao(
                        tipo="documento_vencido",
                        referencia={"tabela": "compliance.documento", "id": item["id"]},
                        severidade="critica" if obrigatorio else "alta",
                        evidencias=self._evidencias(item, dias),
                        # Vencido obrigatorio exige decisao humana: tirar de
                        # rota e ato operacional (ADR-005). O resto so avisa.
                        acao_proposta=(
                            {"acao": "bloquear_ate_regularizar", "alvo": self._alvo(item)}
                            if obrigatorio
                            else None
                        ),
                    )
                )
                continue

            if dias > antecedencia:
                continue  # ainda vigente, fora da janela de aviso

            degrau = self._degrau(dias, degraus)
            if degrau is None:
                continue
            excecoes.append(
                Excecao(
                    tipo=f"documento_a_vencer_{degrau}d",
                    referencia={"tabela": "compliance.documento", "id": item["id"]},
                    severidade="alta" if degrau <= 7 else "media" if degrau <= 30 else "baixa",
                    evidencias=self._evidencias(item, dias),
                    acao_proposta=None,  # informativo
                )
            )

        return excecoes

    # --------------------------------------------------------------- agir
    def agir(self, excecoes: list[Excecao]) -> None:
        destinatarios = self.config.get("destinatarios", {})
        for e in excecoes:
            if e.acao_proposta is not None:
                self.pendencia(excecao=e)
                continue
            alvo = e.evidencias.get("responsavel", "veiculo")
            self.alerta(destinatarios=destinatarios.get(alvo, []) or [], excecao=e)

    # ------------------------------------------------------------ interno
    @staticmethod
    def _e_obrigatorio(item: dict[str, Any]) -> bool:
        """
        Obrigatorio quando o tipo exige para o segmento daquele veiculo.
        Lista vazia = exigido de todos (CNH, CRLV, ASO), que e o caso mais
        comum do catalogo.
        """
        exigido_para = item.get("obrigatorio_para") or []
        if not exigido_para:
            return True
        return (item.get("categoria_uso") or "") in exigido_para

    @staticmethod
    def _degrau(dias: int, degraus: list[int]) -> int | None:
        """
        O degrau mais justo que o prazo ja cruzou: faltando 25 dias, o
        degrau e 30, nao 60. E e ele que entra no tipo da excecao — assim a
        chave de idempotencia muda a cada degrau e o aviso sai uma vez por
        degrau, nao todo dia.
        """
        for d in sorted(degraus):
            if dias <= d:
                return d
        return None

    @staticmethod
    def _alvo(item: dict[str, Any]) -> dict[str, Any]:
        if item.get("veiculo_id"):
            return {"tipo": "veiculo", "id": item["veiculo_id"], "placa": item.get("placa")}
        if item.get("pessoa_id"):
            return {"tipo": "pessoa", "id": item["pessoa_id"], "nome": item.get("pessoa_nome")}
        return {"tipo": "empresa"}

    @staticmethod
    def _evidencias(item: dict[str, Any], dias: int) -> dict[str, Any]:
        # `responsavel` decide pra quem o alerta vai (spec 02: RH para
        # pessoas, frota para veiculos, financeiro para empresa).
        responsavel = {"pessoa": "pessoa", "veiculo": "veiculo", "empresa": "empresa"}.get(
            item.get("aplica_a") or "", "veiculo"
        )
        return {
            "documento": item.get("tipo_nome") or item.get("tipo_codigo"),
            "numero": item.get("numero"),
            "vencimento": str(item["vencimento"]),
            "dias": dias,
            "situacao": "vencido ha %d dia(s)" % abs(dias) if dias < 0 else "vence em %d dia(s)" % dias,
            "placa": item.get("placa"),
            "pessoa": item.get("pessoa_nome"),
            "cargo": item.get("cargo"),
            "categoria_uso": item.get("categoria_uso"),
            "responsavel": responsavel,
        }


if __name__ == "__main__":
    AgenteVencimentos().executar()
