"""
Auditoria de CPF nas planilhas de ativos (folha), ANTES de importar.

CPF e a chave natural de pessoa (regra de ouro 1). CPF errado, faltando ou
repetido nao atrapalha so o cadastro: faz consulta paga voltar "nao
encontrado", atribui CNH a pessoa errada e quebra todo cruzamento com
ponto e folha. Barato de achar agora, caro de descobrir depois.

    .venv\\Scripts\\python.exe scripts\\auditar_cpf_planilha.py <planilha.xlsx> [outra.xlsx ...]
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

import openpyxl

COL_NOME = 2
COL_CPF = 22
COL_CARGO = 10
COL_SITUACAO = 79
COL_DEMISSAO = 80
COL_EMPRESA = 0


def digitos(valor: object) -> str:
    """
    Planilha guarda CPF como numero e come o zero a esquerda — por isso o
    padStart. Sem ele, todo CPF iniciado em zero seria reprovado a toa.
    """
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


def ler(caminho: Path) -> list[dict]:
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    linhas: list[dict] = []
    for n, linha in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        nome = str(linha[COL_NOME] or "").strip()
        if not nome:
            continue
        linhas.append(
            {
                "arquivo": caminho.name,
                "linha": n,
                "empresa": str(linha[COL_EMPRESA] or "").strip(),
                "nome": nome,
                "cpf_bruto": linha[COL_CPF],
                "cpf": digitos(linha[COL_CPF]),
                "cargo": str(linha[COL_CARGO] or "").strip(),
                "situacao": str(linha[COL_SITUACAO] or "").strip(),
                "demissao": str(linha[COL_DEMISSAO] or "").strip(),
            }
        )
    return linhas


def main(caminhos: list[str]) -> int:
    pessoas: list[dict] = []
    for c in caminhos:
        p = Path(c)
        if not p.exists():
            print(f"nao encontrei: {p}")
            return 1
        lidas = ler(p)
        pessoas.extend(lidas)
        print(f"{p.name}: {len(lidas)} pessoa(s)")

    sem_cpf = [p for p in pessoas if not p["cpf"]]
    invalidos = [p for p in pessoas if p["cpf"] and not cpf_valido(p["cpf"])]

    por_cpf: dict[str, list[dict]] = defaultdict(list)
    for p in pessoas:
        if p["cpf"]:
            por_cpf[p["cpf"]].append(p)
    duplicados = {c: v for c, v in por_cpf.items() if len(v) > 1}

    # Mesma pessoa com CPF diferente: o inverso do duplicado, e tao ruim
    # quanto — vira duas pessoas no cadastro.
    por_nome: dict[str, set[str]] = defaultdict(set)
    for p in pessoas:
        if p["cpf"]:
            por_nome[p["nome"].upper()].add(p["cpf"])
    nome_varios_cpf = {n: c for n, c in por_nome.items() if len(c) > 1}

    print(f"\n{'=' * 64}\nRESUMO\n{'=' * 64}")
    print(f"  pessoas                        {len(pessoas)}")
    print(f"  CPFs distintos                 {len(por_cpf)}")
    print(f"  sem CPF                        {len(sem_cpf)}")
    print(f"  CPF invalido (digito nao bate) {len(invalidos)}")
    print(f"  CPF repetido                   {len(duplicados)}")
    print(f"  mesmo nome com CPFs diferentes {len(nome_varios_cpf)}")

    if sem_cpf:
        print(f"\n--- SEM CPF ({len(sem_cpf)}) — ficam fora de qualquer consulta ---")
        for p in sem_cpf:
            print(f"  [{p['empresa']}] linha {p['linha']:>4}  {p['nome'][:42]:<42} {p['cargo'][:26]}")

    if invalidos:
        print(f"\n--- CPF INVALIDO ({len(invalidos)}) — digito verificador nao confere ---")
        for p in invalidos:
            print(f"  [{p['empresa']}] linha {p['linha']:>4}  {p['nome'][:38]:<38} CPF {p['cpf']}")

    if duplicados:
        print(f"\n--- CPF REPETIDO ({len(duplicados)}) — duas pessoas, um CPF ---")
        for cpf, grupo in duplicados.items():
            nomes = {g["nome"].upper() for g in grupo}
            marca = "PESSOAS DIFERENTES" if len(nomes) > 1 else "linha repetida"
            print(f"  CPF {cpf} ({marca}):")
            for g in grupo:
                print(f"      [{g['empresa']}] linha {g['linha']:>4}  {g['nome'][:40]:<40} {g['cargo'][:24]}")

    if nome_varios_cpf:
        print(f"\n--- MESMO NOME, CPFs DIFERENTES ({len(nome_varios_cpf)}) ---")
        for nome, cpfs in nome_varios_cpf.items():
            print(f"  {nome[:44]:<44} {', '.join(sorted(cpfs))}")

    problemas = len(sem_cpf) + len(invalidos) + len(duplicados) + len(nome_varios_cpf)
    print(f"\n{'=' * 64}")
    if problemas == 0:
        print("Nenhum problema de CPF. A planilha pode ser importada como chave natural.")
    else:
        print(f"{problemas} problema(s) a corrigir NA FOLHA antes de importar.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(1)
    raise SystemExit(main(sys.argv[1:]))
