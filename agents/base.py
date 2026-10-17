"""
Base de todo agente. Implementa o ciclo de docs/04-padrao-de-agentes.md:

    COLETAR -> NORMALIZAR -> REGRAS -> JULGAR -> AGIR -> REGISTRAR

O que esta aqui e o que nao deve ser reescrito em cada agente: conexao com
o banco, acesso aos conectores, idempotencia, medicao e registro em
auditoria. O agente concreto implementa `coletar`, `regras` e `agir`.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Literal

import yaml

RAIZ = Path(__file__).resolve().parents[1]
CONFIG_PADRAO = RAIZ / "agents" / "config.yaml"

Severidade = Literal["baixa", "media", "alta", "critica"]
ORDEM_SEVERIDADE: tuple[Severidade, ...] = ("baixa", "media", "alta", "critica")


@dataclass
class Excecao:
    tipo: str
    referencia: dict[str, Any]          # {"tabela": "cadastro.pessoa", "id": 12}
    severidade: Severidade
    evidencias: dict[str, Any] = field(default_factory=dict)
    acao_proposta: dict[str, Any] | None = None

    @property
    def chave(self) -> str:
        """
        Identidade da excecao para idempotencia: agente:tipo:tabela:id. A
        mesma situacao, no dia seguinte, tem a mesma chave — e e isso que
        impede a segunda execucao de criar a segunda pendencia.
        """
        return f"{self.tipo}:{self.referencia.get('tabela')}:{self.referencia.get('id')}"


# --------------------------------------------------------------------- banco


class Banco:
    """
    Acesso ao Postgres. Fino de proposito: agente escreve pouco e le
    consultas que ja vem prontas do proprio agente.

    Injetavel — os testes passam um dublê e exercitam o ciclo inteiro sem
    banco de verdade.
    """

    def __init__(self, dsn: str | None = None) -> None:
        self._dsn = dsn or os.getenv("DATABASE_URL", "")
        self._conn: Any = None

    def _conexao(self) -> Any:
        if self._conn is None:
            if not self._dsn:
                raise RuntimeError("DATABASE_URL nao configurada no .env.")
            import psycopg  # import tardio: so quem fala com o banco precisa

            self._conn = psycopg.connect(self._dsn, autocommit=False)
        return self._conn

    def query(self, sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with self._conexao().cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params or {})
            return list(cur.fetchall())

    def execute(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        """
        Executa e devolve a primeira coluna da primeira linha quando houver
        RETURNING — e assim que o agente pega o id da pendencia recem-criada.
        """
        with self._conexao().cursor() as cur:
            cur.execute(sql, self._serializar(params or {}))
            if cur.description:
                linha = cur.fetchone()
                return linha[0] if linha else None
            return None

    @staticmethod
    def _serializar(params: dict[str, Any]) -> dict[str, Any]:
        """
        dict vira JSON — coluna jsonb nao aceita dict do Python.

        LISTA NAO. O psycopg mapeia list para array nativo, e e disso que
        `auditoria.alerta.destinatarios text[]` precisa. Converter lista em
        JSON aqui quebrava justamente o alerta de falha do agente, e o
        except silencioso de _avisar_admin escondia o erro: o agente
        reportava erro parcial e ninguem era avisado. Achado rodando contra
        o banco de verdade — o dublê aceitava qualquer coisa.
        """
        return {
            k: (json.dumps(v, ensure_ascii=False, default=str) if isinstance(v, dict) else v)
            for k, v in params.items()
        }

    def commit(self) -> None:
        if self._conn is not None:
            self._conn.commit()

    def rollback(self) -> None:
        if self._conn is not None:
            self._conn.rollback()


# ---------------------------------------------------------------- conectores


class Conector:
    """
    Um servidor MCP de `mcp/<nome>/`, chamado em processo.

    Por que em processo e nao por stdio: o agente roda no mesmo host e o
    ganho de isolar um subprocesso por chamada nao paga a complexidade. O
    que o ADR-003 exige esta preservado — a chamada passa pelo conector,
    que concentra autenticacao, paginacao e normalizacao, e o MESMO modulo
    serve via stdio quando o Claude conversa com ele.
    """

    def __init__(self, nome: str) -> None:
        self.nome = nome
        self._modulo: Any = None

    def _carregar(self) -> Any:
        if self._modulo is None:
            import importlib
            import sys

            # mcp/ nao e pacote: o SDK oficial tem o mesmo nome e seria
            # sombreado. Ver mcp/credify/README.md.
            caminho = str(RAIZ / "mcp")
            if caminho not in sys.path:
                sys.path.insert(0, caminho)
            self._modulo = importlib.import_module(f"{self.nome}.servidor")
        return self._modulo

    def call(self, tool: str, argumentos: dict[str, Any] | None = None) -> Any:
        funcao: Callable[..., Any] | None = getattr(self._carregar(), tool, None)
        if funcao is None or not callable(funcao):
            raise AttributeError(f"conector '{self.nome}' nao expoe a tool '{tool}'.")
        return funcao(**(argumentos or {}))


# -------------------------------------------------------------------- agente


class AgenteBase:
    nome: str = "sem_nome"
    periodicidade: str = "0 7 * * *"
    perfil_aprovador: str = "gestor"

    def __init__(self, db: Any = None, config: dict[str, Any] | None = None) -> None:
        self.db = db if db is not None else Banco()
        self._config_completa = config if config is not None else self._ler_config()
        self.config: dict[str, Any] = self._config_completa.get(self.nome, {})
        self.geral: dict[str, Any] = self._config_completa.get("geral", {})
        self._conectores: dict[str, Conector] = {}
        self._erros_parciais: list[str] = []
        self._pendencias_criadas = 0
        self._alertas_enviados = 0

    @staticmethod
    def _ler_config() -> dict[str, Any]:
        if not CONFIG_PADRAO.exists():
            return {}
        return yaml.safe_load(CONFIG_PADRAO.read_text(encoding="utf-8")) or {}

    def mcp(self, nome: str) -> Conector:
        if nome not in self._conectores:
            self._conectores[nome] = Conector(nome)
        return self._conectores[nome]

    # ------------------------------------------------------------ ciclo

    def coletar(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def regras(self, dados: list[dict[str, Any]]) -> list[Excecao]:
        raise NotImplementedError

    def julgar(self, excecoes: list[Excecao]) -> list[Excecao]:
        """Passa direto. Sobrescrever so quando o LLM entrar (ADR-004)."""
        return excecoes

    def agir(self, excecoes: list[Excecao]) -> None:
        raise NotImplementedError

    # ---------------------------------------------------------- acoes

    def erro_parcial(self, mensagem: str) -> None:
        """
        Falha que nao derruba a execucao — tipicamente um conector fora do ar
        para UM registro. Vai para execucao_agente.erro e para o admin no
        fim; o agente segue com os outros registros.
        """
        self._erros_parciais.append(mensagem)

    def pendencia(self, excecao: Excecao) -> int | None:
        """
        Cria pendencia para aprovacao humana (ADR-005).

        Idempotente: o indice unico parcial de auditoria.pendencia barra a
        segunda pendencia aberta com a mesma chave, e aqui isso e tratado
        como "ja existe", nao como erro. Reprocessar um dia nao duplica.
        """
        chave = f"{self.nome}:{excecao.chave}"
        existente = self.db.query(
            """
            SELECT id, severidade FROM auditoria.pendencia
             WHERE chave_excecao = %(chave)s AND status = 'aguardando_aprovacao'
            """,
            {"chave": chave},
        )
        if existente:
            # Mesma excecao de novo nao vira pendencia nova; so escala a
            # severidade se piorou (regra de idempotencia do padrao).
            atual = existente[0]
            if self._mais_grave(excecao.severidade, atual.get("severidade")):
                self.db.execute(
                    "UPDATE auditoria.pendencia SET severidade = %(sev)s WHERE id = %(id)s",
                    {"sev": excecao.severidade, "id": atual["id"]},
                )
            return atual["id"]

        pendencia_id = self.db.execute(
            """
            INSERT INTO auditoria.pendencia
                   (agente, tipo, titulo, descricao, severidade, evidencias,
                    acao_proposta, perfil_aprovador, chave_excecao)
            VALUES (%(agente)s, %(tipo)s, %(titulo)s, %(descricao)s, %(severidade)s,
                    %(evidencias)s, %(acao_proposta)s, %(perfil)s, %(chave)s)
         RETURNING id
            """,
            {
                "agente": self.nome,
                "tipo": excecao.tipo,
                "titulo": self.titulo_pendencia(excecao),
                "descricao": self.descricao_pendencia(excecao),
                "severidade": excecao.severidade,
                "evidencias": excecao.evidencias,
                "acao_proposta": excecao.acao_proposta,
                "perfil": self.perfil_aprovador,
                "chave": chave,
            },
        )
        self._pendencias_criadas += 1
        return pendencia_id

    def alerta(self, destinatarios: Iterable[str], excecao: Excecao, assunto: str | None = None) -> None:
        """
        Alerta informativo (automatico). Respeita a janela: a mesma excecao
        nao gera e-mail repetido antes de `janela_alerta_dias`, senao o
        destinatario aprende a filtrar o remetente — e ai o alerta que
        importa tambem se perde.
        """
        chave = f"{self.nome}:{excecao.chave}"
        janela = int(self.geral.get("janela_alerta_dias", 7))
        corte = datetime.now(timezone.utc) - timedelta(days=janela)

        ja_avisado = self.db.query(
            """
            SELECT 1 FROM auditoria.alerta
             WHERE chave_excecao = %(chave)s AND enviado_em >= %(corte)s
             LIMIT 1
            """,
            {"chave": chave, "corte": corte},
        )
        if ja_avisado:
            return

        self.db.execute(
            """
            INSERT INTO auditoria.alerta (tipo, destinatarios, assunto, corpo, referencia, chave_excecao)
            VALUES (%(tipo)s, %(dest)s, %(assunto)s, %(corpo)s, %(ref)s, %(chave)s)
            """,
            {
                "tipo": excecao.tipo,
                "dest": list(destinatarios),
                "assunto": assunto or self.titulo_pendencia(excecao),
                "corpo": self.descricao_pendencia(excecao),
                "ref": excecao.referencia,
                "chave": chave,
            },
        )
        self._alertas_enviados += 1

    def log(self, tabela: str, registro_id: Any, operacao: str, antes: Any = None, depois: Any = None) -> None:
        """Trilha de auditoria (regra de ouro 3)."""
        self.db.execute(
            """
            INSERT INTO auditoria.log (agente, tabela, registro_id, operacao, antes, depois)
            VALUES (%(agente)s, %(tabela)s, %(id)s, %(op)s, %(antes)s, %(depois)s)
            """,
            {
                "agente": self.nome,
                "tabela": tabela,
                "id": registro_id,
                "op": operacao,
                "antes": antes,
                "depois": depois,
            },
        )

    # ------------------------------------------------------------ textos

    def titulo_pendencia(self, excecao: Excecao) -> str:
        return f"{excecao.tipo} ({excecao.referencia.get('tabela')} #{excecao.referencia.get('id')})"

    def descricao_pendencia(self, excecao: Excecao) -> str:
        return json.dumps(excecao.evidencias, ensure_ascii=False, indent=2, default=str)

    # --------------------------------------------------------- orquestra

    @staticmethod
    def _mais_grave(nova: str, atual: str | None) -> bool:
        if atual not in ORDEM_SEVERIDADE:
            return True
        return ORDEM_SEVERIDADE.index(nova) > ORDEM_SEVERIDADE.index(atual)

    def executar(self) -> dict[str, Any]:
        """
        Roda o ciclo, mede e registra. Nunca deixa excecao escapar: falha de
        agente vira linha em execucao_agente com o erro, nao processo morto
        em silencio no cron.
        """
        inicio = datetime.now(timezone.utc)
        lidos = 0
        excecoes: list[Excecao] = []
        erro_fatal: str | None = None

        try:
            dados = self.coletar()
            lidos = len(dados)
            excecoes = self.julgar(self.regras(dados))
            self.agir(excecoes)
            self.db.commit()
        except Exception:
            self.db.rollback()
            erro_fatal = traceback.format_exc(limit=8)
        finally:
            resultado = self._registrar_execucao(inicio, lidos, len(excecoes), erro_fatal)

        if erro_fatal or self._erros_parciais:
            self._avisar_admin(erro_fatal)

        return resultado

    def _registrar_execucao(
        self, inicio: datetime, lidos: int, excecoes: int, erro_fatal: str | None
    ) -> dict[str, Any]:
        erros = list(self._erros_parciais)
        if erro_fatal:
            erros.append(erro_fatal)
        resumo = {
            "agente": self.nome,
            "inicio": inicio,
            "fim": datetime.now(timezone.utc),
            "registros_lidos": lidos,
            "excecoes": excecoes,
            "pendencias_criadas": self._pendencias_criadas,
            "alertas_enviados": self._alertas_enviados,
            "erro": "\n---\n".join(erros) if erros else None,
        }
        try:
            self.db.execute(
                """
                INSERT INTO auditoria.execucao_agente
                       (agente, inicio, fim, registros_lidos, excecoes,
                        pendencias_criadas, alertas_enviados, erro)
                VALUES (%(agente)s, %(inicio)s, %(fim)s, %(registros_lidos)s, %(excecoes)s,
                        %(pendencias_criadas)s, %(alertas_enviados)s, %(erro)s)
                """,
                resumo,
            )
            self.db.commit()
        except Exception:
            # Se nem o registro da execucao grava, nao ha o que fazer alem de
            # nao mascarar: o resumo volta para quem chamou.
            self.db.rollback()
        return resumo

    def _avisar_admin(self, erro_fatal: str | None) -> None:
        destinatarios = self.geral.get("email_admin") or []
        if not destinatarios:
            return
        corpo = "\n".join(self._erros_parciais + ([erro_fatal] if erro_fatal else []))
        try:
            self.db.execute(
                """
                INSERT INTO auditoria.alerta (tipo, destinatarios, assunto, corpo)
                VALUES (%(tipo)s, %(dest)s, %(assunto)s, %(corpo)s)
                """,
                {
                    # Parametrizado como todo o resto: valor fixo cravado no
                    # SQL nao aparece para quem inspeciona a chamada.
                    "tipo": "falha_agente",
                    "dest": list(destinatarios),
                    "assunto": f"Agente {self.nome}: {'falhou' if erro_fatal else 'erros parciais'}",
                    "corpo": corpo,
                },
            )
            self.db.commit()
        except Exception:
            # Nao relanca: o aviso ao admin nao pode derrubar o agente. Mas
            # tambem nao some em silencio — falhar justamente ao avisar que
            # algo falhou e o pior lugar pra engolir erro.
            self.db.rollback()
            print(
                f"[{self.nome}] FALHA AO AVISAR O ADMIN:\n{traceback.format_exc(limit=4)}",
                file=sys.stderr,
            )
