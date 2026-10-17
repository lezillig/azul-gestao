"""
Scheduler dos agentes.

Registro EXPLICITO, nao descoberta automatica: a lista abaixo e a resposta
para "o que roda sozinho neste sistema e quando". Varredura de diretorio
responde isso por acidente — um arquivo novo passa a rodar em producao sem
ninguem ter decidido.

Uso:
    python -m agents.scheduler --listar              # o que existe e quando roda
    python -m agents.scheduler --rodar <nome>        # executa um agora
    python -m agents.scheduler --proximas 5          # proximas execucoes previstas
    python -m agents.scheduler                       # fica rodando (daemon)

O cron de cada agente vem do proprio agente (`periodicidade`), no fuso de
`geral.fuso` do config.yaml — o servidor roda em UTC e um agente de folha
disparando 3h antes muda a competencia do que ele le.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from typing import Iterable, Type
from zoneinfo import ZoneInfo

from agents.base import AgenteBase
from agents.vencimentos import AgenteVencimentos
from agents.verificacao_pessoas import AgenteVerificacaoPessoas

# Todo agente novo entra aqui. Sem isso, ele nao roda.
AGENTES: tuple[Type[AgenteBase], ...] = (AgenteVencimentos, AgenteVerificacaoPessoas)


def _fuso() -> ZoneInfo:
    config = AgenteBase._ler_config()
    return ZoneInfo(config.get("geral", {}).get("fuso", "America/Sao_Paulo"))


def por_nome(nome: str) -> Type[AgenteBase]:
    for classe in AGENTES:
        if classe.nome == nome:
            return classe
    disponiveis = ", ".join(c.nome for c in AGENTES)
    raise SystemExit(f"Agente '{nome}' nao registrado. Disponiveis: {disponiveis}")


def validar_registro(agentes: Iterable[Type[AgenteBase]] = AGENTES) -> list[str]:
    """
    Problemas que so aparecem em producao se ninguem olhar antes: nome
    repetido (um sobrescreve o job do outro) e cron invalido (o agente
    simplesmente nunca roda, sem erro).
    """
    from apscheduler.triggers.cron import CronTrigger

    problemas: list[str] = []
    vistos: set[str] = set()
    for classe in agentes:
        if classe.nome in vistos:
            problemas.append(f"nome repetido: {classe.nome}")
        vistos.add(classe.nome)
        try:
            CronTrigger.from_crontab(classe.periodicidade)
        except Exception as e:
            problemas.append(f"{classe.nome}: cron invalido '{classe.periodicidade}' ({e})")
    return problemas


def listar() -> None:
    problemas = validar_registro()
    print(f"{'agente':<24} {'cron':<14} {'aprovador':<12}")
    print("-" * 52)
    for classe in AGENTES:
        print(f"{classe.nome:<24} {classe.periodicidade:<14} {classe.perfil_aprovador:<12}")
    if problemas:
        print("\nPROBLEMAS NO REGISTRO:")
        for p in problemas:
            print(" -", p)
        raise SystemExit(1)


def proximas(quantidade: int) -> None:
    from apscheduler.triggers.cron import CronTrigger

    tz = _fuso()
    agora = datetime.now(tz)
    for classe in AGENTES:
        gatilho = CronTrigger.from_crontab(classe.periodicidade, timezone=tz)
        print(f"\n{classe.nome} ({classe.periodicidade}, {tz.key})")
        momento = agora
        for _ in range(quantidade):
            proximo = gatilho.get_next_fire_time(None, momento)
            if proximo is None:
                break
            print("  ", proximo.strftime("%d/%m/%Y %H:%M"))
            # Avanca 1s alem do disparo: perguntar de novo a partir do mesmo
            # instante devolve o mesmo horario, e a lista sai repetida.
            momento = proximo + timedelta(seconds=1)


def rodar(nome: str) -> None:
    classe = por_nome(nome)
    resumo = classe().executar()
    erro = resumo.get("erro")
    print(
        f"{nome}: {resumo['registros_lidos']} lido(s), {resumo['excecoes']} excecao(oes), "
        f"{resumo['pendencias_criadas']} pendencia(s), {resumo['alertas_enviados']} alerta(s)"
    )
    if erro:
        print("com erro:\n", erro)
        raise SystemExit(1)


def daemon() -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler
    from apscheduler.triggers.cron import CronTrigger

    problemas = validar_registro()
    if problemas:
        for p in problemas:
            print("ERRO no registro:", p, file=sys.stderr)
        raise SystemExit(1)

    tz = _fuso()
    agendador = BlockingScheduler(timezone=tz)
    for classe in AGENTES:
        agendador.add_job(
            # Instancia na hora da execucao, nao no registro: assim uma
            # mudanca no config.yaml vale na proxima rodada sem reiniciar.
            lambda c=classe: c().executar(),
            CronTrigger.from_crontab(classe.periodicidade, timezone=tz),
            id=classe.nome,
            name=classe.nome,
            # Execucao perdida (maquina desligada) roda em ate 1h; depois
            # disso nao adianta — o agente seguinte ja cobre o periodo.
            misfire_grace_time=3600,
            # Rodada anterior ainda em curso nao ganha companhia: dois
            # agentes iguais ao mesmo tempo duplicariam consulta paga.
            max_instances=1,
            coalesce=True,
        )
        print(f"agendado: {classe.nome} ({classe.periodicidade} {tz.key})")

    print("scheduler no ar. Ctrl+C para parar.")
    try:
        agendador.start()
    except (KeyboardInterrupt, SystemExit):
        print("\nparando.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Scheduler dos agentes da plataforma.")
    ap.add_argument("--listar", action="store_true", help="lista os agentes registrados")
    ap.add_argument("--rodar", metavar="NOME", help="executa um agente agora")
    ap.add_argument("--proximas", type=int, metavar="N", help="mostra as proximas N execucoes de cada agente")
    args = ap.parse_args()

    if args.listar:
        listar()
    elif args.rodar:
        rodar(args.rodar)
    elif args.proximas:
        proximas(args.proximas)
    else:
        daemon()


if __name__ == "__main__":
    main()
