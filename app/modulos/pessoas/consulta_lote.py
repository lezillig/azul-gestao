"""
Consulta externa em lote: escolhe QUEM consultar e O QUE consultar, executa
e devolve um relatorio.

Serviço, nao script: a API (app/) vai chamar as mesmas funcoes quando
existir. O CLI no fim do arquivo e so o acesso enquanto nao ha tela.

    .venv\\Scripts\\python.exe -m app.modulos.pessoas.consulta_lote --help

Por que escopo e tipo sao explicitos e obrigatorios: cada consulta e paga e
puxa dado pessoal. "Consultar todo mundo" tem de ser uma escolha declarada,
nao o padrao de quem esqueceu de filtrar.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "mcp"))

from agents.base import Banco, Conector  # noqa: E402

# ------------------------------------------------------------------ tipos


@dataclass(frozen=True)
class TipoConsulta:
    nome: str          # nome curto, usado no --tipo
    tool: str
    rotulo: str
    # Nome canonico gravado em pessoas.consulta_externa. O CHECK da coluna
    # so aceita estes, e e bom que seja assim: o registro guarda QUAL
    # consulta do fornecedor foi chamada, nao o apelido do dia.
    tipo_banco: str
    # Finalidade e base legal entram em pessoas.consulta_externa. Sao
    # obrigatorias por regra da spec 09 — consulta sem motivo registrado
    # transforma o sistema num arquivo de antecedentes.
    finalidade: str
    base_legal: str
    # Resume o retorno da tool em colunas de relatorio.
    resumir: Callable[[dict[str, Any]], dict[str, Any]]
    # So faz sentido para quem dirige.
    exige_cnh: bool = False


def _resumo_cnh(r: dict[str, Any]) -> dict[str, Any]:
    if not r.get("ok"):
        return {"situacao": r.get("motivo", "erro"), "detalhe": r.get("detalhe", "")}
    validade = r.get("validade") or ""
    return {
        "cnh": r.get("cnh"),
        "categoria": r.get("categoria"),
        "validade": validade,
        "uf": r.get("uf_habilitacao"),
        "vencida": _vencida(validade),
        "restricoes": "; ".join(r.get("situacao") or []) or "nenhuma",
        "situacao": "ok",
    }


def _resumo_mandados(r: dict[str, Any]) -> dict[str, Any]:
    if not r.get("ok"):
        return {"situacao": r.get("motivo", "erro"), "detalhe": r.get("detalhe", "")}
    total = r.get("total", 0)
    return {
        "mandados": total,
        # Nome e nascimento do mandado vao no relatorio pra conferencia de
        # identidade: homonimo e comum em base agregada.
        "conferir": "; ".join(
            f"{m.get('nome')} ({m.get('nascimento')}) {m.get('orgao_judicial')}"
            for m in r.get("mandados", [])
        ),
        "situacao": "ATENCAO" if total else "nada consta",
    }


def _resumo_verificacao(r: dict[str, Any]) -> dict[str, Any]:
    if not r.get("ok"):
        return {"situacao": r.get("motivo", "erro"), "detalhe": r.get("detalhe", "")}
    j = r.get("juridico") or {}
    return {
        "processos": j.get("total", 0),
        "criminais": j.get("criminal", 0),
        "criminais_federal": j.get("criminais_federal", 0),
        "criminais_estadual": j.get("criminais_estadual", 0),
        "sancoes": "sim" if r.get("tem_sancao") else "nao",
        "situacao": "ATENCAO" if (j.get("criminal") or r.get("tem_sancao")) else "nada consta",
    }


def _vencida(validade: str) -> str:
    """A Credify devolve dd/mm/aaaa. Vazio quando nao der pra interpretar."""
    try:
        d = datetime.strptime(validade[:10], "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return ""
    return "SIM" if d < date.today() else "nao"


TIPOS: dict[str, TipoConsulta] = {
    t.nome: t
    for t in (
        TipoConsulta(
            nome="cnh",
            tool="cnh_consultar",
            tipo_banco="cnh_documento",
            rotulo="CNH (numero, categoria, validade, restricoes)",
            finalidade="controle de habilitacao de condutor",
            base_legal="obrigacao legal do empregador (CTB) e seguranca dos transportados",
            resumir=_resumo_cnh,
            exige_cnh=True,
        ),
        TipoConsulta(
            nome="mandados",
            tool="pessoa_mandados_prisao",
            tipo_banco="mandados_prisao",
            rotulo="Mandados de prisao em aberto",
            finalidade="verificacao de aptidao para conducao de passageiros",
            base_legal="obrigacao contratual e seguranca de terceiros transportados",
            resumir=_resumo_mandados,
        ),
        TipoConsulta(
            nome="verificacao",
            tool="pessoa_verificar",
            tipo_banco="kyc_rh",
            rotulo="Processos, sancoes e PEP (pesquisa processual)",
            finalidade="triagem de pessoa em funcao de contato com passageiro",
            base_legal="obrigacao contratual e seguranca de terceiros transportados",
            resumir=_resumo_verificacao,
        ),
    )
}

# ----------------------------------------------------------------- escopo


@dataclass
class Escopo:
    """Quem entra na consulta. Sem nenhum filtro, exige --todos explicito."""

    todos: bool = False
    cargos: list[str] = field(default_factory=list)
    centro_custo: str | None = None
    servico: str | None = None
    empregador: str | None = None
    cpf: str | None = None
    incluir_inativos: bool = False

    def where(self) -> tuple[str, dict[str, Any]]:
        partes = []
        params: dict[str, Any] = {}
        if not self.incluir_inativos:
            partes.append("p.ativo AND p.data_desligamento IS NULL")
        if self.cpf:
            partes.append("p.cpf = %(cpf)s")
            params["cpf"] = re.sub(r"\D", "", self.cpf).rjust(11, "0")
        if self.cargos:
            partes.append("p.cargo = ANY(%(cargos)s)")
            params["cargos"] = self.cargos
        if self.centro_custo:
            partes.append("p.centro_custo_folha ILIKE %(cc)s")
            params["cc"] = f"%{self.centro_custo}%"
        if self.servico:
            partes.append("p.servico_folha ILIKE %(sv)s")
            params["sv"] = f"%{self.servico}%"
        if self.empregador:
            partes.append("p.empregador = %(emp)s")
            params["emp"] = self.empregador
        return (" AND ".join(partes) or "true"), params

    def descricao(self) -> str:
        if self.cpf:
            return f"CPF {self.cpf}"
        partes = []
        if self.cargos:
            partes.append("/".join(self.cargos))
        else:
            partes.append("todos os cargos")
        if self.centro_custo:
            partes.append(f"centro de custo ~ {self.centro_custo}")
        if self.servico:
            partes.append(f"servico ~ {self.servico}")
        if self.empregador:
            partes.append(f"empregador {self.empregador}")
        return ", ".join(partes)


def selecionar(db: Banco, escopo: Escopo) -> list[dict[str, Any]]:
    where, params = escopo.where()
    return db.query(
        f"""
        SELECT p.id, p.cpf, p.nome, p.cargo, p.cargo_folha, p.empregador,
               p.centro_custo_folha, p.servico_folha, p.data_nasc
          FROM cadastro.pessoa p
         WHERE {where}
         ORDER BY p.nome
        """,
        params,
    )


# --------------------------------------------------------------- execucao


def ja_consultado(db: Banco, pessoa_id: int, tipo: str, janela_dias: int) -> bool:
    """
    Reaproveita consulta recente em vez de pagar de novo. Janela de 0
    desliga o reaproveitamento (reconsulta tudo).
    """
    if janela_dias <= 0:
        return False
    achado = db.query(
        """
        SELECT 1 FROM pessoas.consulta_externa
         WHERE pessoa_id = %(id)s AND tipo = %(tipo)s AND status = 'ok'
           AND consultado_em >= %(corte)s
         LIMIT 1
        """,
        {"id": pessoa_id, "tipo": tipo, "corte": datetime.now() - timedelta(days=janela_dias)},
    )
    return bool(achado)


def executar(
    db: Banco,
    pessoas: list[dict[str, Any]],
    tipos: list[TipoConsulta],
    solicitante: str,
    janela_dias: int,
    retencao_dias: int,
    simular: bool,
) -> list[dict[str, Any]]:
    conector = Conector("credify")
    linhas: list[dict[str, Any]] = []

    for pessoa in pessoas:
        for tipo in tipos:
            if tipo.exige_cnh and pessoa["cargo"] != "motorista":
                continue  # CNH de quem nao dirige nao se consulta

            base = {
                "cpf": pessoa["cpf"],
                "nome": pessoa["nome"],
                "cargo": pessoa["cargo_folha"] or pessoa["cargo"],
                "empregador": pessoa["empregador"],
                "centro_custo": pessoa["centro_custo_folha"],
                "consulta": tipo.nome,
            }

            if simular:
                # A simulacao tambem olha a janela: dizer "224 previstas"
                # quando 50 seriam reaproveitadas faz a estimativa de custo
                # mentir, e estimativa de custo errada e pior que nenhuma.
                reaproveita = ja_consultado(db, pessoa["id"], tipo.tipo_banco, janela_dias)
                linhas.append(
                    {**base, "situacao": "seria reaproveitada" if reaproveita else "seria consultada"}
                )
                continue

            if ja_consultado(db, pessoa["id"], tipo.tipo_banco, janela_dias):
                linhas.append({**base, "situacao": f"reaproveitada (< {janela_dias}d)"})
                continue

            try:
                retorno = conector.call(tipo.tool, {"cpf": pessoa["cpf"]})
            except Exception as e:  # conector fora do ar nao derruba o lote
                retorno = {"ok": False, "motivo": "erro", "detalhe": str(e)[:200]}

            resumo = tipo.resumir(retorno)
            linhas.append({**base, **resumo})

            db.execute(
                """
                INSERT INTO pessoas.consulta_externa
                       (pessoa_id, cpf, fornecedor, tipo, finalidade, base_legal,
                        solicitado_por, status, resumo, bruto, expurgar_em)
                VALUES (%(pessoa_id)s, %(cpf)s, 'credify', %(tipo)s, %(finalidade)s,
                        %(base_legal)s, %(solicitante)s, %(status)s, %(resumo)s,
                        %(bruto)s, %(expurgar_em)s)
                """,
                {
                    "pessoa_id": pessoa["id"],
                    "cpf": pessoa["cpf"],
                    "tipo": tipo.tipo_banco,
                    "finalidade": tipo.finalidade,
                    "base_legal": tipo.base_legal,
                    "solicitante": solicitante,
                    "status": "ok" if retorno.get("ok") else "erro",
                    "resumo": resumo,
                    "bruto": retorno if retorno.get("ok") else None,
                    "expurgar_em": date.today() + timedelta(days=retencao_dias),
                },
            )
    if not simular:
        db.commit()
    return linhas


# -------------------------------------------------------------- relatorio


def gravar_csv(linhas: list[dict[str, Any]], destino: Path) -> None:
    if not linhas:
        destino.write_text("sem resultados\n", encoding="utf-8-sig")
        return
    colunas: list[str] = []
    for l in linhas:
        for c in l:
            if c not in colunas:
                colunas.append(c)
    destino.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: sem BOM o Excel abre acento quebrado.
    with destino.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=colunas, delimiter=";")
        w.writeheader()
        w.writerows(linhas)


def resumir_lote(linhas: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "linhas": len(linhas),
        "atencao": sum(1 for l in linhas if str(l.get("situacao", "")).startswith("ATENCAO")),
        "cnh_vencida": sum(1 for l in linhas if l.get("vencida") == "SIM"),
        "erros": sum(1 for l in linhas if l.get("situacao") == "erro"),
        "reaproveitadas": sum(1 for l in linhas if str(l.get("situacao", "")).startswith("reaproveitada")),
    }


# -------------------------------------------------------------------- CLI


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Consulta externa em lote de pessoas.",
        epilog="Exemplos:\n"
        "  --cargo motorista --tipo cnh\n"
        "  --centro-custo 'ESCOLAR - SUL' --tipo cnh --tipo mandados\n"
        "  --cpf 30731792831 --tipo cnh\n"
        "  --todos --tipo mandados --simular",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--todos", action="store_true", help="toda a base ativa (exigido se nao houver outro filtro)")
    ap.add_argument("--cargo", action="append", default=[], help="motorista, monitor, mecanico, adm, gestor")
    ap.add_argument("--centro-custo", help="trecho do centro de custo, ex.: 'ESCOLAR - SUL'")
    ap.add_argument("--servico", help="trecho do servico/cliente")
    ap.add_argument("--empregador", help="164 (Azul) ou 165 (MCZ)")
    ap.add_argument("--cpf", help="um CPF especifico")
    ap.add_argument("--incluir-inativos", action="store_true")
    ap.add_argument("--tipo", action="append", default=[], help=f"tipos: {', '.join(TIPOS)}")
    ap.add_argument("--janela-dias", type=int, default=180, help="nao reconsulta dentro desta janela (0 desliga)")
    ap.add_argument("--retencao-dias", type=int, default=90, help="prazo de expurgo do retorno bruto")
    ap.add_argument("--solicitante", default="cli", help="quem pediu (vai pro registro)")
    ap.add_argument("--saida", default="reports/saida/consultas.csv")
    ap.add_argument("--simular", action="store_true", help="lista quem seria consultado, sem gastar")
    ap.add_argument("--listar-tipos", action="store_true")
    args = ap.parse_args(argv)

    if args.listar_tipos:
        for t in TIPOS.values():
            print(f"  {t.nome:<14} {t.rotulo}")
            print(f"  {'':<14} finalidade: {t.finalidade}")
        return 0

    escopo = Escopo(
        todos=args.todos,
        cargos=args.cargo,
        centro_custo=args.centro_custo,
        servico=args.servico,
        empregador=args.empregador,
        cpf=args.cpf,
        incluir_inativos=args.incluir_inativos,
    )
    tem_filtro = any([args.cargo, args.centro_custo, args.servico, args.empregador, args.cpf])
    if not tem_filtro and not args.todos:
        ap.error("sem filtro nenhum: use --todos para confirmar que e a base inteira.")

    tipos = [TIPOS[t] for t in args.tipo if t in TIPOS]
    desconhecidos = [t for t in args.tipo if t not in TIPOS]
    if desconhecidos:
        ap.error(f"tipo(s) desconhecido(s): {', '.join(desconhecidos)}. Use --listar-tipos.")
    if not tipos:
        ap.error("informe ao menos um --tipo. Use --listar-tipos para ver as opcoes.")

    db = Banco()
    pessoas = selecionar(db, escopo)
    print(f"escopo: {escopo.descricao()}")
    print(f"tipos:  {', '.join(t.nome for t in tipos)}")
    print(f"pessoas selecionadas: {len(pessoas)}")

    previstas = sum(
        1 for p in pessoas for t in tipos if not (t.exige_cnh and p["cargo"] != "motorista")
    )
    print(f"consultas previstas:  {previstas}{'  (SIMULACAO)' if args.simular else '  — serao cobradas'}")
    if not pessoas:
        return 0
    if previstas == 0:
        # Acontece ao pedir CNH de quem nao dirige. Sem dizer o motivo, o
        # resultado vazio parece defeito do filtro.
        nao_motoristas = sum(1 for p in pessoas if p["cargo"] != "motorista")
        print(
            f"\nNada a consultar: {nao_motoristas} das {len(pessoas)} pessoas do escopo nao sao "
            "motoristas, e CNH so se consulta de quem dirige.\n"
            "Para estas, os tipos que se aplicam sao: mandados, verificacao."
        )
        return 0

    linhas = executar(
        db, pessoas, tipos, args.solicitante, args.janela_dias, args.retencao_dias, args.simular
    )
    destino = Path(args.saida)
    gravar_csv(linhas, destino)

    resumo = resumir_lote(linhas)
    if args.simular:
        a_consultar = sum(1 for l in linhas if l.get("situacao") == "seria consultada")
        reaproveitadas = sum(1 for l in linhas if l.get("situacao") == "seria reaproveitada")
        print(f"\nseriam cobradas: {a_consultar}   |   reaproveitadas da janela de {args.janela_dias}d: {reaproveitadas}")
    else:
        print("\nresultado:", ", ".join(f"{k}={v}" for k, v in resumo.items()))
    print(f"relatorio: {destino}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
