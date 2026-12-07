import asyncio
import logging
import time
import httpx

import config
import database

log = logging.getLogger(__name__)

PALAVRAS_PORN = [
    "porn", "xxx", "xvideos", "xnxx", "pornhub",
    "onlyfans", "nsfw", "chaturbate", "redtube", "youporn",
]

DOMINIOS_SAFESEARCH = [
    "forcesafesearch.google.com",
    "strict.bing.com",
    "safe.duckduckgo.com",
    "safesearch.brave.com",
]

# Estado leve em memória (zera ao reiniciar, sem gravar disco a cada ciclo)
_ultimo_ts: str | None = None
_inicializado: bool = False
_ultimo_alerta_ss: float = 0.0
_COOLDOWN_SS = 120.0  # segundos entre alertas de SafeSearch


def _classificar_evento(dominio: str, reasons_str: str) -> str | None:
    if dominio == "test.nextdns.io":
        return None

    eh_anuncio = any(
        t in reasons_str
        for t in ("ads & trackers", "easylist", "adguard", "oisd", "steven black")
    )
    if not eh_anuncio and (
        "porn" in reasons_str
        or "denylist" in reasons_str
        or any(p in dominio for p in PALAVRAS_PORN)
    ):
        return f"🚨 Gatilho detectado: {dominio}"

    if (
        "safesearch" in reasons_str
        or "safe search" in reasons_str
        or any(s in dominio for s in DOMINIOS_SAFESEARCH)
    ):
        agora_mono = time.monotonic()
        if agora_mono - _ultimo_alerta_ss >= _COOLDOWN_SS:
            return f"⚠️ SafeSearch acionado: {dominio}"

    return None


async def checar_gatilhos_nextdns(tg_bot, chat_id: int):
    global _ultimo_ts, _inicializado, _ultimo_alerta_ss

    if not config.NEXTDNS_PROFILE_ID or not config.NEXTDNS_API_KEY or not chat_id:
        return

    params = {"limit": 40}
    if _ultimo_ts:
        params["from"] = _ultimo_ts

    url = f"https://api.nextdns.io/profiles/{config.NEXTDNS_PROFILE_ID}/logs"
    headers = {"X-Api-Key": config.NEXTDNS_API_KEY}

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers=headers, params=params)
            resp.raise_for_status()
            dados = resp.json().get("data", [])
    except Exception as exc:
        log.warning("Falha ao consultar NextDNS: %s", exc)
        return

    if not dados:
        _inicializado = True
        return

    # Na 1ª rodada após subir o app, apenas ancora o timestamp atual
    if not _inicializado:
        _ultimo_ts = max(ev.get("timestamp", "") for ev in dados if ev.get("timestamp")) or None
        _inicializado = True
        return

    alertas: list[str] = []
    maior_ts = _ultimo_ts or ""

    for ev in reversed(dados):
        ts = ev.get("timestamp", "")
        if not ts or (_ultimo_ts and ts <= _ultimo_ts):
            continue
        if ts > maior_ts:
            maior_ts = ts

        dominio = (ev.get("domain") or "").lower()
        reasons_str = str(ev.get("reasons") or []).lower()
        aviso = _classificar_evento(dominio, reasons_str)
        if aviso:
            if aviso.startswith("⚠️ SafeSearch"):
                _ultimo_alerta_ss = time.monotonic()
            alertas.append(aviso)

    if maior_ts:
        _ultimo_ts = maior_ts

    # Só envia mensagem quando houver gatilho/SafeSearch
    if alertas:
        resumo = "\n".join(dict.fromkeys(alertas))
        texto = (
            f"{resumo}\n\n"
            "Respira fundo por 1 minuto. Quer conversar sobre o que está rolando agora?"
        )
        await tg_bot.send_message(chat_id=chat_id, text=texto)
        log.info("NextDNS checado: %d eventos novos", len(dados))