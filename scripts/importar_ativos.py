"""
Importa a planilha de ativos da folha para cadastro.pessoa.

    .venv\\Scripts\\python.exe scripts\\importar_ativos.py <planilha.xlsx> [outra.xlsx ...]
    .venv\\Scripts\\python.exe scripts\\importar_ativos.py --simular <planilha.xlsx>

A folha e a fonte da verdade sobre QUEM trabalha aqui (regra de ouro 1:
cpf e a chave natural). Rodar de novo com a planilha do mes seguinte
atualiza quem mudou e marca quem saiu — nao duplica e nao apaga.

Antes de importar, passa pela mesma validacao de CPF do
scripts/auditar_cpf_planilha.py: linha com CPF invalido nao entra, porque
CPF errado vira consulta paga perdida e CNH atribuida a outra pessoa.
"""

from __future__ import annotations

import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents.base import Banco  # noqa: E402

COL = {
    "empresa": 0,
    "matricula": 1,
    "nome": 2,
    "admissao": 4,
    "cargo_folha": 10,
    "centro_custo": 15,
    "servico": 17,
    "departamento": 19,
    "sindicato": 21,
    "cpf": 22,
    "nascimento": 28,
    "telefone": 39,
    "celular": 40,
    "email": 41,
    "cnh": 54,
    "cnh_categoria": 55,
    "cnh_vencimento": 57,
    "situacao": 79,
    "demissao": 80,
}

# A folha descreve o cargo em texto livre ("MOTORISTA DE MICRO ONIBUS").
# cadastro.pessoa.cargo e fechado, porque regra de negocio olha o cargo. A
# descricao original continua guardada em cargo_folha: "MOTORISTA DE VAN
# ESCOLAR" e "MOTORISTA DE ONIBUS" viram os dois `motorista`, mas a
# diferenca importa pra saber quem pode dirigir o que.
def normalizar_cargo(descricao: str) -> str:
    d = re.sub(r"[^A-Z ]", " ", (descricao or "").upper())
    ajudante = "AJUDANTE" in d or "AUXILIAR" in d
    if ("MOTORISTA" in d or "CONDUTOR" in d) and not ajudante:
        return "motorista"
    if "MONITOR" in d:
        return "monitor"
    if any(p in d for p in ("MECANIC", "ELETRICISTA", "BORRACH", "FUNILEIR", "PINTOR", "LAVADOR")):
        return "mecanico"
    if any(p in d for p in ("SOCIO", "DIRETOR", "GERENTE", "COORDENADOR", "SUPERVISOR")):
        return "gestor"
    return "adm"


def digitos(valor: object) -> str:
    d = re.sub(r"\D", "", str(valor or ""))
    return d.rjust(11, "0") if 0 < len(d) <= 11 else d


def cpf_valido(d: str) -> bool:
    if len(d) != 11 or d == d[0] * 11:
        return False
    for tam in (9, 10):
        soma = sum(int(d[i]) * (tam + 1 - i) for i in range(tam))
        resto = (soma * 10) % 11
        if (0 if resto == 10 else resto) != int(d[tam]):
            return False
    return True


def data_br(valor: object) -> date | None:
    """A folha mistura datetime do Excel com texto dd/mm/aaaa."""
    if valor in (None, ""):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()[:10]
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    return None


def texto(valor: object) -> str | None:
    t = str(valor or "").strip()
    return t or None


def ler(caminho: Path) -> list[dict[str, Any]]:
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    pessoas: list[dict[str, Any]] = []
    for n, linha in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        nome = texto(linha[COL["nome"]])
        if not nome:
            continue
        cargo_folha = texto(linha[COL["cargo_folha"]]) or ""
        pessoas.append(
            {
                "linha": n,
                "arquivo": caminho.name,
                "cpf": digitos(linha[COL["cpf"]]),
                "nome": nome,
                "data_nasc": data_br(linha[COL["nascimento"]]),
                "cargo": normalizar_cargo(cargo_folha),
                "cargo_folha": cargo_folha or None,
                "data_admissao": data_br(linha[COL["admissao"]]),
                "data_desligamento": data_br(linha[COL["demissao"]]),
                "matricula_ponto": texto(linha[COL["matricula"]]),
                "telefone": texto(linha[COL["celular"]]) or texto(linha[COL["telefone"]]),
                "email": texto(linha[COL["email"]]),
                "empregador": texto(linha[COL["empresa"]]),
                "centro_custo_folha": texto(linha[COL["centro_custo"]]),
                "servico_folha": texto(linha[COL["servico"]]),
                "departamento_folha": texto(linha[COL["departamento"]]),
                "sindicato_folha": texto(linha[COL["sindicato"]]),
                "departamento": texto(linha[COL["departamento"]]),
            }
        )
    return pessoas


def main(argumentos: list[str]) -> int:
    simular = "--simular" in argumentos
    caminhos = [a for a in argumentos if not a.startswith("--")]
    if not caminhos:
        print(__doc__)
        return 1

    pessoas: list[dict[str, Any]] = []
    for c in caminhos:
        p = Path(c)
        if not p.exists():
            print(f"nao encontrei: {p}")
            return 1
        lidas = ler(p)
        pessoas.extend(lidas)
        print(f"{p.name}: {len(lidas)} linha(s)")

    recusadas = [p for p in pessoas if not cpf_valido(p["cpf"])]
    validas = [p for p in pessoas if cpf_valido(p["cpf"])]

    # Mesmo CPF em duas linhas: fica a ultima, mas o caso e reportado — na
    # duvida entre duas versoes da mesma pessoa, quem decide e gente.
    por_cpf: dict[str, dict[str, Any]] = {}
    repetidos: list[str] = []
    for p in validas:
        if p["cpf"] in por_cpf:
            repetidos.append(f"{p['cpf']} {p['nome']} (linhas {por_cpf[p['cpf']]['linha']} e {p['linha']})")
        por_cpf[p["cpf"]] = p

    print(f"\n{len(validas)} valida(s), {len(recusadas)} recusada(s), {len(por_cpf)} CPF(s) distinto(s)")
    for r in recusadas:
        print(f"  RECUSADA linha {r['linha']:>4} {r['nome'][:40]:<40} CPF '{r['cpf']}'")
    for r in repetidos:
        print(f"  REPETIDO {r}")

    cargos: dict[str, int] = {}
    for p in por_cpf.values():
        cargos[p["cargo"]] = cargos.get(p["cargo"], 0) + 1
    print("\ncargos:", ", ".join(f"{k}={v}" for k, v in sorted(cargos.items(), key=lambda x: -x[1])))

    if simular:
        print("\n--simular: nada foi gravado.")
        return 0

    db = Banco()
    criadas = atualizadas = 0
    for p in por_cpf.values():
        existente = db.query("SELECT id FROM cadastro.pessoa WHERE cpf = %(cpf)s", {"cpf": p["cpf"]})
        dados = {k: p[k] for k in (
            "cpf", "nome", "data_nasc", "cargo", "cargo_folha", "data_admissao",
            "data_desligamento", "matricula_ponto", "telefone", "email", "empregador",
            "centro_custo_folha", "servico_folha", "sindicato_folha", "departamento_folha",
        )}
        if existente:
            db.execute(
                """
                UPDATE cadastro.pessoa SET
                       nome = %(nome)s, data_nasc = %(data_nasc)s, cargo = %(cargo)s,
                       cargo_folha = %(cargo_folha)s, data_admissao = %(data_admissao)s,
                       data_desligamento = %(data_desligamento)s,
                       matricula_ponto = %(matricula_ponto)s, empregador = %(empregador)s,
                       telefone = %(telefone)s, email = %(email)s,
                       centro_custo_folha = %(centro_custo_folha)s, servico_folha = %(servico_folha)s,
                       sindicato_folha = %(sindicato_folha)s, departamento_folha = %(departamento_folha)s,
                       ativo = (%(data_desligamento)s::date IS NULL)
                 WHERE cpf = %(cpf)s
                """,
                dados,
            )
            atualizadas += 1
        else:
            db.execute(
                """
                INSERT INTO cadastro.pessoa
                       (cpf, nome, data_nasc, cargo, cargo_folha, data_admissao,
                        data_desligamento, matricula_ponto, empregador, telefone, email, ativo,
                        centro_custo_folha, servico_folha, sindicato_folha, departamento_folha)
                VALUES (%(cpf)s, %(nome)s, %(data_nasc)s, %(cargo)s, %(cargo_folha)s,
                        %(data_admissao)s, %(data_desligamento)s, %(matricula_ponto)s,
                        %(empregador)s, %(telefone)s, %(email)s, (%(data_desligamento)s::date IS NULL),
                        %(centro_custo_folha)s, %(servico_folha)s, %(sindicato_folha)s, %(departamento_folha)s)
                """,
                dados,
            )
            criadas += 1

    # Quem esta ativo no banco e sumiu da planilha: provavelmente saiu. NAO
    # desativa sozinho — a planilha pode ter vindo parcial, e desativar em
    # massa por engano tira gente da escala. Reporta pra decisao humana.
    na_planilha = list(por_cpf)
    sumiram = db.query(
        """
        SELECT cpf, nome, cargo FROM cadastro.pessoa
         WHERE ativo AND NOT (cpf = ANY(%(cpfs)s)) ORDER BY nome
        """,
        {"cpfs": na_planilha},
    )
    db.commit()

    print(f"\ncriadas {criadas} | atualizadas {atualizadas}")
    if sumiram:
        print(f"\n{len(sumiram)} ativo(s) no banco e FORA da planilha — conferir se sairam:")
        for s in sumiram:
            print(f"  {s['cpf']}  {s['nome'][:42]:<42} {s['cargo']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
