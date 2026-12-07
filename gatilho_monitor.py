import logging
import random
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

TECNICAS_E_APOIO = [
    (
        "🌊 Técnica — Surfar a onda (Urge Surfing): um gatilho funciona como uma onda. Ele sobe rápido, parece enorme no agora, mas se você não alimenta, ele perde força e passa sozinho em poucos minutos. Você não precisa ceder para o impulso ir embora.",
        "Levante-se, mude de ambiente ou beba um copo d'água e vá fazer alguma atividade que você gosta por 10 minutos.",
    ),
    (
        "🧠 Técnica — Pensamento não é ordem: ter um pensamento ou vontade na cabeça não significa que você tenha que obedecer nem que você falhou. É só um sinal automático do cérebro buscando alívio rápido.",
        "Escolha algo que você curte fazer (música, jogo, leitura, alongamento ou cuidar de algo seu) e dê esse espaço de respiro.",
    ),
    (
        "⏳ Técnica — Regra dos 10 minutos: dê a si mesmo 10 minutos antes de tomar qualquer decisão. Respire devagar (puxe o ar por 4s, solte por 6s) e observe a intensidade caindo.",
        "Depois desses 10 minutos, troque o foco para uma atividade que você gosta — ou escreva aqui o que disparou esse gatilho.",
    ),
    (
        "🎯 Técnica — Foco no que você quer construir: ceder agora entrega só um alívio curtíssimo e costuma cobrar um preço pesado depois na sua paz e na sua confiança.",
        "Quebre o ciclo agora: faça uma atividade que você gosta e deixe o seu dia terminar com a consciência leve.",
    ),
    (
        "🌿 Técnica — Ancoragem no presente (5-4-3-2-1): repare em 3 coisas que você vê ao redor, 2 sons que você escuta e o apoio dos seus pés no chão. Isso tira a mente do piloto automático do gatilho.",
        "Redirecione sua energia para uma atividade que você gosta e te ajude a relaxar de verdade.",
    ),
]

# Estado leve em memória
_vistos: set[str] = set()
_inicializado: bool = False
_ultimo_alerta_ss: float = 0.0
_COOLDOWN_SS = 120.0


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


def _montar_contexto_do_dia() -> str:
    partes: list[str] = []

    try:
        st = database.streak("pornografia")
        dias_firmes = int(st.get("atual") or 0)
        if dias_firmes > 0:
            rotulo_dias = "dia" if dias_firmes == 1 else "dias"
            partes.append(
                f"🔥 Você está há {dias_firmes} {rotulo_dias} sem registro de pornografia. "
                "Não jogue esse caminho fora agora — não faça isso."
            )
    except Exception as exc:
        log.debug("Erro ao consultar streak: %s", exc)

    fatores_altos: list[str] = []
    try:
        dia = database.get_dia(database.hoje()) or {}
        mapeamento_escala_5 = [
            ("estresse_tarde", "estresse", 4),
            ("ansiedade", "ansiedade", 4),
            ("sobrecarga", "sobrecarga", 4),
            ("solidao", "solidão", 4),
            ("tristeza_desanimo", "tristeza/desânimo", 4),
            ("irritabilidade", "irritabilidade", 4),
            ("procrastinacao", "procrastinação", 4),
            ("raiva", "raiva", 4),
            ("medo", "medo/insegurança", 4),
        ]
        for campo, nome, limite in mapeamento_escala_5:
            val = dia.get(campo)
            if isinstance(val, (int, float)) and val >= limite:
                fatores_altos.append(f"{nome} ({int(val)}/5)")

        culpa_val = dia.get("culpa")
        if isinstance(culpa_val, (int, float)) and culpa_val >= 7:
            fatores_altos.append(f"culpa ({int(culpa_val)}/10)")
    except Exception as exc:
        log.debug("Erro ao consultar dia: %s", exc)

    if fatores_altos:
        resumo_fatores = ", ".join(fatores_altos)
        partes.append(
            f"📌 Hoje o seu registro aponta nível elevado em: {resumo_fatores}. "
            "Muitas vezes esse impulso não é necessidade real — é só a sua cabeça tentando aliviar "
            "cansaço, tensão ou algum peso do dia. Lembre-se: é algo da mente passando, não uma ordem."
        )
    else:
        partes.append(
            "📌 Isso é só um gatilho — um sinal da cabeça/mente no momento, não uma necessidade real."
        )

    return "\n\n".join(partes)


def _montar_mensagem_alerta(alertas: list[str]) -> str:
    resumo = "\n".join(dict.fromkeys(alertas))
    contexto = _montar_contexto_do_dia()
    tecnica, acao = random.choice(TECNICAS_E_APOIO)

    return (
        f"{resumo}\n\n"
        f"{contexto}\n\n"
        f"{tecnica}\n\n"
        f"✨ O que fazer agora: {acao}\n\n"
        "Respira fundo por 1 minuto. Quer conversar sobre o que está rolando agora?"
    )


async def checar_gatilhos_nextdns(tg_bot, chat_id: int):
    global _inicializado, _ultimo_alerta_ss

    if not config.NEXTDNS_PROFILE_ID or not config.NEXTDNS_API_KEY or not chat_id:
        log.warning("NextDNS não configurado (verifique NEXTDNS_PROFILE_ID, NEXTDNS_API_KEY e OWNER_CHAT_ID)")
        return

    url = f"https://api.nextdns.io/profiles/{config.NEXTDNS_PROFILE_ID}/logs"
    headers = {"X-Api-Key": config.NEXTDNS_API_KEY}

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers=headers, params={"limit": 50})
            resp.raise_for_status()
            dados = resp.json().get("data", [])
    except Exception as exc:
        log.warning("Falha ao consultar NextDNS: %s", exc)
        return

    novos = 0
    alertas: list[str] = []

    for ev in reversed(dados):
        ts = ev.get("timestamp", "")
        dominio = (ev.get("domain") or "").lower()
        status = (ev.get("status") or "").lower()
        reasons_str = str(ev.get("reasons") or []).lower()

        chave = f"{ts}|{dominio}|{status}"
        if chave in _vistos:
            continue

        _vistos.add(chave)
        novos += 1

        if not _inicializado:
            continue

        aviso = _classificar_evento(dominio, reasons_str)
        if aviso:
            if aviso.startswith("⚠️ SafeSearch"):
                _ultimo_alerta_ss = time.monotonic()
            alertas.append(aviso)

    # Limita o tamanho do set em memória para não crescer indefinidamente
    if len(_vistos) > 1000:
        _vistos.clear()
        for ev in dados:
            _vistos.add(f"{ev.get('timestamp', '')}|{(ev.get('domain') or '').lower()}|{(ev.get('status') or '').lower()}")

    if not _inicializado:
        _inicializado = True
        log.info("Monitor NextDNS inicializado (%d eventos ancorados)", len(dados))
        return

    log.info("Ciclo NextDNS: %d novos | alertas=%d", novos, len(alertas))

    if alertas:
        texto = _montar_mensagem_alerta(alertas)
        await tg_bot.send_message(chat_id=chat_id, text=texto)
        log.info("Alerta enviado no Telegram: %s", alertas)