"""
Diagnostico da conexao Credify: diz se a credencial funciona, sem imprimir
credencial nenhuma.

    .venv/Scripts/python.exe -m credify.diagnostico              # so autentica
    .venv/Scripts/python.exe -m credify.diagnostico --cpf <CPF>  # + consulta CNH

Rodar a partir da raiz do projeto, com mcp/ no sys.path (ver README).

O --cpf gasta uma consulta paga. Sem ele, o diagnostico so autentica, que
e de graca — e e o suficiente pra saber se a senha esta certa.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def carregar_env() -> None:
    """Le o .env da raiz. O projeto ainda nao tem loader proprio."""
    env = RAIZ / ".env"
    if not env.exists():
        return
    for linha in env.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Testa a credencial da Credify.")
    ap.add_argument("--cpf", help="CPF para uma consulta de CNH de verdade (GASTA UMA CONSULTA)")
    args = ap.parse_args()

    carregar_env()
    sys.path.insert(0, str(RAIZ / "mcp"))
    from credify.cliente import CredifyError, cliente  # noqa: E402

    c = cliente()

    # Nunca imprime o valor — so se existe e o tamanho, que ja basta pra
    # achar o erro mais comum (variavel vazia ou com aspas sobrando).
    cid = os.getenv("CREDIFY_CLIENT_ID", "")
    seg = os.getenv("CREDIFY_CLIENT_SECRET", "")
    print(f"CREDIFY_CLIENT_ID      {'definido (' + cid + ')' if cid else 'FALTANDO'}")
    print(f"CREDIFY_CLIENT_SECRET  {'definido (' + str(len(seg)) + ' caracteres)' if seg else 'FALTANDO'}")

    if not c.configurado:
        print("\nFalta credencial no .env. Veja mcp/credify/README.md.")
        return 1

    print("\nautenticando...")
    try:
        c._token_valido()  # noqa: SLF001 — diagnostico olha mesmo por dentro
    except CredifyError as e:
        print(f"FALHOU: {e}")
        print("\nSe a mensagem fala em logon/senha invalidos, a senha do .env nao e a")
        print("mesma criada em app.credify.com.br. O ClientID e o numero do logon.")
        return 1
    print("OK — token obtido, credencial valida por 24h.")

    if not args.cpf:
        print("\nPara testar uma consulta real (paga): --cpf <CPF>")
        return 0

    print(f"\nconsultando CNH de {args.cpf[:3]}... (consulta paga)")
    from credify.servidor import cnh_consultar  # noqa: E402

    r = cnh_consultar(args.cpf)
    if not r.get("ok"):
        print(f"sem resultado: {r.get('motivo')} — {r.get('detalhe')}")
        return 0

    print(f"  nome       {r.get('nome')}")
    print(f"  CNH        {r.get('cnh')}  categoria {r.get('categoria')}")
    print(f"  validade   {r.get('validade')}")
    print(f"  UF         {r.get('uf_habilitacao')}")
    print(f"  situacao   {r.get('situacao')}")
    print("\nSe a UF acima for SP e vieram dados, /cnhdocumento cobre SP —")
    print("uma das duas pendencias do README fica respondida.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
