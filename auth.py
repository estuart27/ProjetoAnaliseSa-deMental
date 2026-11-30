"""Autenticação: senhas com hash (scrypt) + cookie de sessão assinado (HMAC). Só biblioteca padrão."""
import base64
import hashlib
import hmac
import json
import secrets
import time

import config

COOKIE = "sessao"
DURACAO = 30 * 24 * 3600          # 30 dias logado
MAX_FALHAS, JANELA = 5, 600       # 5 erros em 10 min -> bloqueia aquele IP por um tempo

_falhas: dict[str, list[float]] = {}


# ---------- senhas ----------
def hash_senha(senha: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(senha.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${h.hex()}"


def conferir_senha(senha: str, guardado: str) -> bool:
    try:
        _, salt, h = guardado.split("$")
        novo = hashlib.scrypt(senha.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(novo, bytes.fromhex(h))
    except (ValueError, TypeError):
        return False


_FALSO = hash_senha("x")  # usado quando o usuário não existe (mesmo tempo de resposta)


def conferir_ou_falso(senha: str, guardado: str | None) -> bool:
    ok = conferir_senha(senha, guardado or _FALSO)
    return ok and guardado is not None


# ---------- sessão ----------
def _assinar(dados: bytes) -> str:
    return hmac.new(config.SESSION_SECRET.encode(), dados, hashlib.sha256).hexdigest()


def criar_token(user_id: int) -> str:
    corpo = base64.urlsafe_b64encode(json.dumps({"u": user_id, "e": int(time.time()) + DURACAO}).encode())
    return corpo.decode() + "." + _assinar(corpo)


def ler_token(token: str | None):
    """Devolve o id do usuário se o cookie for válido e não expirou; senão None."""
    if not token or "." not in token:
        return None
    corpo, _, sig = token.partition(".")
    if not hmac.compare_digest(sig, _assinar(corpo.encode())):
        return None
    try:
        d = json.loads(base64.urlsafe_b64decode(corpo.encode()))
        return d["u"] if d["e"] > time.time() else None
    except (ValueError, KeyError, TypeError):
        return None


# ---------- limite de tentativas ----------
def bloqueado(ip: str) -> bool:
    agora = time.time()
    _falhas[ip] = [t for t in _falhas.get(ip, []) if agora - t < JANELA]
    return len(_falhas[ip]) >= MAX_FALHAS


def registrar_falha(ip: str):
    _falhas.setdefault(ip, []).append(time.time())


def limpar_falhas(ip: str):
    _falhas.pop(ip, None)
