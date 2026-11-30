import datetime as dt
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from telegram import Update

import auth
import bot
import config
import database
from scheduler import criar_scheduler, sincronizar_lembretes

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not config.TELEGRAM_BOT_TOKEN:
        raise RuntimeError("Defina TELEGRAM_BOT_TOKEN no .env")
    database.init_db()
    if not database.contar_usuarios():
        if config.DASHBOARD_KEY:
            database.criar_usuario(config.DASHBOARD_USER, "", auth.hash_senha(config.DASHBOARD_KEY), "paciente")
            log.info("Usuário '%s' criado a partir do .env. Troque a senha com: python usuarios.py senha %s",
                     config.DASHBOARD_USER, config.DASHBOARD_USER)
        else:
            log.warning("Nenhum usuário no painel. Defina DASHBOARD_USER/DASHBOARD_KEY no .env ou rode: python usuarios.py criar <usuario>")

    ptb = bot.build_application()
    app.state.ptb = ptb
    await ptb.initialize()
    await ptb.start()

    if config.BOT_MODE == "webhook":
        await ptb.bot.set_webhook(url=f"{config.WEBHOOK_URL}/telegram/webhook",
                                  secret_token=config.WEBHOOK_SECRET or None)
        log.info("Bot em modo WEBHOOK")
    else:
        await ptb.bot.delete_webhook()
        await ptb.updater.start_polling(drop_pending_updates=True)
        log.info("Bot em modo POLLING")

    sched = criar_scheduler(ptb) if config.OWNER_CHAT_ID else None
    app.state.sched = sched
    if sched:
        sched.start()
        log.info("Agendador iniciado: %s + %d lembretes", config.HORARIOS, len(database.listar_lembretes(True)))
    else:
        log.warning("OWNER_CHAT_ID não definido: mande /start ao bot, copie o id para o .env e reinicie.")

    yield

    if sched:
        sched.shutdown(wait=False)
    if config.BOT_MODE != "webhook":
        await ptb.updater.stop()
    await ptb.stop()
    await ptb.shutdown()


app = FastAPI(title="Tracking Pessoal", lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=config.BASE_DIR / "static"), name="static")

DiaSemana = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class LembreteIn(BaseModel):
    titulo: str = Field(min_length=1, max_length=80)
    mensagem: str = Field(default="", max_length=1000)
    categoria: Literal["versiculo", "meditacao", "exercicio", "hobby", "estudo", "terapia", "geral"] = "geral"
    tipo: Literal["diario", "semanal"]
    dias: list[DiaSemana] = []
    horario: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class EventoIn(BaseModel):
    data: dt.date
    titulo: str = Field(min_length=1, max_length=120)
    descricao: str = Field(default="", max_length=1000)
    categoria: Literal["conquista", "dificil", "saude", "relacionamento", "trabalho", "geral"] = "geral"


def _usuario(request: Request):
    uid = auth.ler_token(request.cookies.get(auth.COOKIE))
    return database.get_usuario(uid) if uid else None


def exigir_login(request: Request) -> dict:
    u = _usuario(request)
    if not u:
        raise HTTPException(401, "Faça login")
    return u


class LoginIn(BaseModel):
    usuario: str = Field(min_length=1, max_length=60)
    senha: str = Field(min_length=1, max_length=200)


def _sync(request: Request):
    """Reagenda os lembretes depois de qualquer mudança feita pelo painel."""
    sched = request.app.state.sched
    if sched:
        sincronizar_lembretes(sched, request.app.state.ptb.bot)


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(config.BASE_DIR / "static" / "favicon.ico")


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    if config.WEBHOOK_SECRET and not secrets.compare_digest(
            request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), config.WEBHOOK_SECRET):
        raise HTTPException(403)
    ptb = request.app.state.ptb
    update = Update.de_json(await request.json(), ptb.bot)
    await ptb.update_queue.put(update)
    return {"ok": True}


NO_STORE = {"Cache-Control": "no-store"}


@app.get("/")
async def raiz(request: Request):
    return RedirectResponse("/dashboard" if _usuario(request) else "/login", 303)


@app.get("/login")
async def pagina_login(request: Request):
    if _usuario(request):
        return RedirectResponse("/dashboard", 303)
    return FileResponse(config.BASE_DIR / "templates" / "login.html", headers=NO_STORE)


@app.post("/api/login")
async def api_login(dados: LoginIn, request: Request):
    ip = request.client.host if request.client else "?"
    if auth.bloqueado(ip):
        raise HTTPException(429, "Muitas tentativas. Aguarde alguns minutos e tente de novo.")
    u = database.get_usuario_por_nome(dados.usuario)
    if not auth.conferir_ou_falso(dados.senha, u["senha_hash"] if u else None):
        auth.registrar_falha(ip)
        raise HTTPException(401, "Usuário ou senha incorretos")
    auth.limpar_falhas(ip)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, auth.criar_token(u["id"]), max_age=auth.DURACAO, httponly=True,
                    samesite="lax", secure=config.COOKIE_SECURE, path="/")
    return resp


@app.post("/api/logout")
async def api_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/eu")
async def api_eu(u: dict = Depends(exigir_login)):
    return {"usuario": u["usuario"], "nome": u["nome"], "papel": u["papel"]}


@app.get("/dashboard")
async def dashboard(request: Request):
    # ?demo mostra o painel com dados de exemplo (a página em si não tem dado nenhum)
    if not _usuario(request) and "demo" not in request.query_params:
        return RedirectResponse("/login", 303)
    return FileResponse(config.BASE_DIR / "templates" / "dashboard.html", headers=NO_STORE)


@app.get("/api/dados")
async def api_dados(dias: int = 14, _: dict = Depends(exigir_login)):
    return database.get_serie(max(1, min(dias, 90)))


@app.get("/api/streak")
async def api_streak(_: dict = Depends(exigir_login)):
    return database.streak("pornografia")


@app.get("/api/habitos")
async def api_habitos(dias: int = 30, _: dict = Depends(exigir_login)):
    return database.habitos_resumo(max(1, min(dias, 90)))


# ---------- lembretes ----------
@app.get("/api/lembretes")
async def api_lembretes(_: dict = Depends(exigir_login)):
    return database.listar_lembretes()


@app.post("/api/lembretes")
async def api_criar_lembrete(l: LembreteIn, request: Request, _: dict = Depends(exigir_login)):
    if l.tipo == "semanal" and not l.dias:
        raise HTTPException(422, "Escolha ao menos um dia da semana")
    lid = database.add_lembrete(l.titulo, l.mensagem, l.categoria, l.tipo, l.dias, l.horario)
    _sync(request)
    return {"id": lid}


@app.post("/api/lembretes/{lid}/toggle")
async def api_toggle_lembrete(lid: int, request: Request, _: dict = Depends(exigir_login)):
    database.toggle_lembrete(lid)
    _sync(request)
    return {"ok": True}


@app.delete("/api/lembretes/{lid}")
async def api_del_lembrete(lid: int, request: Request, _: dict = Depends(exigir_login)):
    database.del_lembrete(lid)
    _sync(request)
    return {"ok": True}


# ---------- linha do tempo ----------
@app.get("/api/eventos")
async def api_eventos(dias: int = 90, _: dict = Depends(exigir_login)):
    return database.listar_eventos(max(1, min(dias, 365)))


@app.post("/api/eventos")
async def api_criar_evento(e: EventoIn, _: dict = Depends(exigir_login)):
    return {"id": database.add_evento(e.data.isoformat(), e.titulo, e.descricao, e.categoria)}


@app.delete("/api/eventos/{eid}")
async def api_del_evento(eid: int, _: dict = Depends(exigir_login)):
    database.del_evento(eid)
    return {"ok": True}