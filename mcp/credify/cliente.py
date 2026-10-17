"""
Cliente HTTP da Credify. Encapsula autenticacao, token, retry e normalizacao
— ADR-003: nenhum modulo chama a Credify direto, todos passam por aqui.

Formato da API (documentacao oficial, 10/2026):
  POST /auth                  {"ClientID", "ClientSecret"} -> JWT valido 24h
  POST /<consulta>            {"Consulta": {"IdConsulta", "CpfCnpj", ...}}
  resposta                    {"CONSULTA": {...}, "RESPOSTA": {"CODIGO": 1|2|3, ...}}

CODIGO: 1 = achou, 2 = nao achou (nao e erro), 3 = erro na consulta.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

import requests

BASE_URL = os.getenv("CREDIFY_BASE_URL", "https://api.credify.com.br")
TIMEOUT_S = int(os.getenv("CREDIFY_TIMEOUT_S", "60"))

# O token vale 24h; renova com folga pra nunca usar um que expira no meio da
# chamada. Margem de 30min cobre fila de agente e relogio fora de sincronia.
MARGEM_RENOVACAO_S = 30 * 60


class CredifyError(RuntimeError):
    """Falha de transporte, credencial ou da propria consulta."""

    def __init__(self, mensagem: str, codigo: int | None = None) -> None:
        super().__init__(mensagem)
        self.codigo = codigo


class CredifyNaoEncontrado(CredifyError):
    """CODIGO 2: a base nao tem o documento. Nao e erro — e resposta."""


class ClienteCredify:
    def __init__(self, client_id: str | None = None, client_secret: str | None = None) -> None:
        self._client_id = client_id or os.getenv("CREDIFY_CLIENT_ID", "")
        self._client_secret = client_secret or os.getenv("CREDIFY_CLIENT_SECRET", "")
        self._token: str | None = None
        self._token_expira_em: float = 0.0
        # Agentes podem rodar em thread; sem o lock, duas chamadas simultaneas
        # pedem dois tokens e uma invalida a outra.
        self._lock = threading.Lock()

    @property
    def configurado(self) -> bool:
        return bool(self._client_id and self._client_secret)

    def _exigir_credenciais(self) -> None:
        if not self.configurado:
            raise CredifyError(
                "Credify sem credenciais: defina CREDIFY_CLIENT_ID e CREDIFY_CLIENT_SECRET no .env."
            )

    def _autenticar(self) -> str:
        self._exigir_credenciais()
        resp = requests.post(
            f"{BASE_URL}/auth",
            json={"ClientID": self._client_id, "ClientSecret": self._client_secret},
            timeout=TIMEOUT_S,
        )
        corpo: dict[str, Any] = {}
        try:
            corpo = resp.json()
        except ValueError:
            pass

        # A doc grafa "Success" no 200 e "Sucess" no 401 — aceitar os dois em
        # vez de confiar na grafia, senao um erro de credencial passa como ok.
        sucesso = corpo.get("Success", corpo.get("Sucess"))
        token = corpo.get("Dados")

        if resp.status_code != 200 or sucesso is not True or not isinstance(token, str):
            # Nunca ecoar ClientSecret, nem o corpo inteiro: a mensagem de erro
            # vai parar em log e em e-mail de agente.
            raise CredifyError(
                f"Credify recusou a autenticacao (HTTP {resp.status_code}): "
                f"{corpo.get('Message', 'sem mensagem')}"
            )

        self._token = token
        self._token_expira_em = time.time() + 24 * 3600 - MARGEM_RENOVACAO_S
        return token

    def _token_valido(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_expira_em:
                return self._token
            return self._autenticar()

    def consultar(self, caminho: str, parametros: dict[str, Any], _tentativa: int = 0) -> dict[str, Any]:
        """
        Executa uma consulta e devolve o bloco RESPOSTA ja normalizado.

        Levanta CredifyNaoEncontrado no CODIGO 2 (documento sem registro) pra
        que quem chama distinga "nao tem" de "deu erro" — tratar os dois como
        falha e o jeito classico de transformar ausencia de dado em incidente.
        """
        token = self._token_valido()
        resp = requests.post(
            f"{BASE_URL}/{caminho.lstrip('/')}",
            json={"Consulta": parametros},
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            timeout=TIMEOUT_S,
        )

        # Token revogado ou expirado antes da hora: renova uma vez e repete.
        if resp.status_code == 401 and _tentativa == 0:
            with self._lock:
                self._token = None
            return self.consultar(caminho, parametros, _tentativa=1)

        if resp.status_code != 200:
            raise CredifyError(
                f"Credify respondeu HTTP {resp.status_code} em /{caminho}: {resp.text[:200]}"
            )

        corpo = resp.json()
        resposta = corpo.get("RESPOSTA") or {}
        codigo = resposta.get("CODIGO")

        if codigo == 2:
            raise CredifyNaoEncontrado(
                f"Credify nao encontrou registro em /{caminho} para a chave informada.", codigo=2
            )
        if codigo == 3:
            raise CredifyError(f"Credify reportou erro na consulta /{caminho}.", codigo=3)

        return {"consulta": corpo.get("CONSULTA") or {}, "resposta": resposta}


def registros_do_bloco(bloco: Any) -> list[dict[str, Any]]:
    """
    A Credify devolve lista como REGISTRO_1, REGISTRO_2... em vez de array.
    Converte pra lista de verdade, preservando a ordem numerica (REGISTRO_10
    depois de REGISTRO_9, nao antes — ordenacao alfabetica erraria isso).
    """
    if isinstance(bloco, list):
        return [r for r in bloco if isinstance(r, dict)]
    if not isinstance(bloco, dict):
        return []

    def ordem(chave: str) -> int:
        sufixo = chave.rsplit("_", 1)[-1]
        return int(sufixo) if sufixo.isdigit() else 0

    chaves = [k for k in bloco if k.upper().startswith("REGISTRO")]
    if not chaves:
        # Bloco com um registro so, sem numeracao.
        return [bloco]
    return [bloco[k] for k in sorted(chaves, key=ordem) if isinstance(bloco[k], dict)]


_cliente_padrao: ClienteCredify | None = None


def cliente() -> ClienteCredify:
    """Instancia unica — preserva o token entre chamadas do mesmo processo."""
    global _cliente_padrao
    if _cliente_padrao is None:
        _cliente_padrao = ClienteCredify()
    return _cliente_padrao
