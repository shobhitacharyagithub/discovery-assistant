"""Deepgram live transcription, relayed through this server so the key never reaches the browser.

The extension streams 16 kHz, 16-bit, 2-channel interleaved PCM: channel 0 = your microphone ("You"),
channel 1 = the Meet tab's audio (the other people, "Them"). Deepgram transcribes each channel on its own
(multichannel=true) and we forward the words back to the extension.
"""
import asyncio
import json
from urllib.parse import urlencode

import websockets

import config

DEEPGRAM_URL = "wss://api.deepgram.com/v1/listen"
SPEAKERS = {0: "You", 1: "Them"}


def deepgram_url() -> str:
    params = {
        "model": config.get("DEEPGRAM_MODEL", "nova-3"),
        "language": config.get("DEEPGRAM_LANGUAGE", "en-US"),
        "encoding": "linear16",
        "sample_rate": 16000,
        "channels": 2,
        "multichannel": "true",
        "interim_results": "true",
        "smart_format": "true",
        "punctuate": "true",
        "endpointing": 300,
    }
    return f"{DEEPGRAM_URL}?{urlencode(params)}"


def parse_result(msg: dict):
    """Deepgram 'Results' message -> {speaker, text, final, start} or None."""
    if msg.get("type") != "Results":
        return None
    alts = (msg.get("channel") or {}).get("alternatives") or []
    text = (alts[0].get("transcript") if alts else "") or ""
    if not text.strip():
        return None
    idx = (msg.get("channel_index") or [0])[0]
    return {"speaker": SPEAKERS.get(idx, f"Channel {idx}"), "text": text.strip(),
            "final": bool(msg.get("is_final")), "start": msg.get("start", 0.0), "channel": idx}


async def relay(client_ws, on_final, send_to_client):
    """Pump audio from the extension to Deepgram and transcripts back until either side closes.

    client_ws: FastAPI WebSocket. on_final(segment) stores a final line. send_to_client(dict) sends JSON.
    """
    key = config.get("DEEPGRAM_API_KEY")
    if not key:
        await send_to_client({"type": "error", "message": "DEEPGRAM_API_KEY is not set in server/.env"})
        return
    async with websockets.connect(deepgram_url(), additional_headers={"Authorization": f"Token {key}"},
                                  max_size=None) as dg:
        await send_to_client({"type": "ready"})
        last_audio = asyncio.get_event_loop().time()

        async def upstream():
            nonlocal last_audio
            while True:
                msg = await client_ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes"):
                    await dg.send(msg["bytes"])
                    last_audio = asyncio.get_event_loop().time()
                elif msg.get("text"):
                    data = json.loads(msg["text"])
                    if data.get("type") == "stop":
                        break
            await dg.send(json.dumps({"type": "CloseStream"}))

        async def keepalive():
            while True:
                await asyncio.sleep(4)
                if asyncio.get_event_loop().time() - last_audio > 4:   # paused: keep the stream open
                    await dg.send(json.dumps({"type": "KeepAlive"}))

        async def downstream():
            async for raw in dg:
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                seg = parse_result(msg)
                if seg is None:
                    continue
                if seg["final"]:
                    on_final(seg)
                await send_to_client({"type": "transcript", **seg})

        up = asyncio.create_task(upstream())
        down = asyncio.create_task(downstream())
        ka = asyncio.create_task(keepalive())
        try:
            done, _ = await asyncio.wait({up, down}, return_when=asyncio.FIRST_COMPLETED)
            if up in done and not down.done():
                await asyncio.wait({down}, timeout=5)   # let the last words arrive after CloseStream
            for t in done:
                if not t.cancelled() and t.exception() and not isinstance(t.exception(), websockets.ConnectionClosed):
                    await send_to_client({"type": "error", "message": f"Transcription stopped: {t.exception()}"})
        except websockets.ConnectionClosed:
            pass
        finally:
            for t in (up, down, ka):
                t.cancel()
