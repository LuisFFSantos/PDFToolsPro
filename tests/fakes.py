"""Fakes de HTTP para testes de protocolo.

IMPORTANTE: estes fakes provam apenas que o código fala o protocolo que
*esperamos* (URLs, headers, redirects, limites). Eles NÃO provam integração real
com Microsoft Entra ID / Graph — isso exige o teste manual descrito no README.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeResponse:
    status_code: int = 200
    json_body: Any = None
    body: bytes = b""
    headers: dict = field(default_factory=dict)
    chunk_size: int = 7
    closed: bool = False
    bytes_read: int = 0

    def json(self):
        if self.json_body is None:
            raise ValueError("sem json")
        return self.json_body

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), self.chunk_size):
            chunk = self.body[i : i + self.chunk_size]
            self.bytes_read += len(chunk)
            yield chunk

    @property
    def content(self):
        return self.body

    def close(self):
        self.closed = True


@dataclass
class Call:
    method: str
    url: str
    headers: dict
    params: dict | None
    data: Any
    kwargs: dict


class FakeSession:
    """Devolve respostas roteiradas na ordem e registra as chamadas."""

    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls: list[Call] = []

    def queue(self, *responses):
        self.responses.extend(responses)

    def request(self, method, url, headers=None, params=None, data=None, **kwargs):
        self.calls.append(Call(method.upper(), url, dict(headers or {}), params, data, kwargs))
        if not self.responses:
            raise AssertionError(f"Chamada inesperada: {method} {url}")
        nxt = self.responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt

    def post(self, url, data=None, headers=None, **kwargs):
        return self.request("POST", url, headers=headers, data=data, **kwargs)
