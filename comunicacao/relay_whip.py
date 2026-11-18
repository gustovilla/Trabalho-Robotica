"""Ground station: retransmite o vídeo do robô para o servidor da competição (contrato §4.3, WebRTC/WHIP).

    robô --UDP 5000 (H.264 em MPEG-TS)--> este relay --+--> udp://127.0.0.1:5001  (interface / operador)
                                                      +--> WHIP http://<servidor>:8889/rover/<id>/whip

O vídeo vai ao servidor sem recodificar (o padrão §4.1 já é o que o camera_pi.py gera). Se o servidor
cair ou recusar, tenta de novo sozinho; a cópia local para a interface nunca para.
A senha vem de MQTT_SENHA ou senha_mqtt.txt (a mesma da equipe; fora do git).

Uso:
    python comunicacao/relay_whip.py --servidor 192.168.1.154
    (a interface lê o vídeo do robô em udp://127.0.0.1:5001)
"""
import argparse
import asyncio
import os
import socket
import threading
from pathlib import Path

import aiohttp
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer
from aiortc.rtcrtpsender import RTCRtpSender

RAIZ = Path(__file__).resolve().parent.parent

ap = argparse.ArgumentParser()
ap.add_argument("--servidor", required=True, help="IP do servidor da competição")
ap.add_argument("--id", default="rover01", help="ID da equipe")
ap.add_argument("--entrada", type=int, default=5000, help="porta UDP onde o robô manda o vídeo")
ap.add_argument("--copias", default="5001", help="portas locais (vírgula) que recebem uma cópia do vídeo")
args = ap.parse_args()

senha = os.environ.get("MQTT_SENHA")
if not senha and (RAIZ / "senha_mqtt.txt").exists():
    senha = (RAIZ / "senha_mqtt.txt").read_text(encoding="utf-8").strip()
if not senha:
    raise SystemExit("sem senha: defina MQTT_SENHA ou crie senha_mqtt.txt na raiz do projeto")

PORTA_WHIP = 5099  # porta interna: só este processo lê daqui para o WebRTC
copias = [int(p) for p in args.copias.split(",") if p] + [PORTA_WHIP]
estat = {"pacotes": 0, "bytes": 0}


def distribuir():
    """Recebe o UDP do robô e repassa cada pacote, sem mexer, para as portas locais."""
    entrada = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    entrada.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    entrada.bind(("0.0.0.0", args.entrada))
    saida = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    while True:
        dados, _ = entrada.recvfrom(65536)
        estat["pacotes"] += 1
        estat["bytes"] += len(dados)
        for p in copias:
            try:
                saida.sendto(dados, ("127.0.0.1", p))
            except OSError:
                pass  # ninguém escutando nessa porta agora


async def publicar():
    url = f"http://{args.servidor}:8889/rover/{args.id}/whip"
    cabecalho = {"Authorization": f"Bearer {args.id}:{senha}", "Content-Type": "application/sdp"}
    while True:
        pc = None
        local = None
        try:
            # decode=False: os pacotes H.264 passam direto, sem recodificar
            player = MediaPlayer(f"udp://127.0.0.1:{PORTA_WHIP}", format="mpegts", decode=False,
                                 options={"fflags": "nobuffer", "probesize": "32768", "analyzeduration": "0",
                                          "overrun_nonfatal": "1", "fifo_size": "5000000"})
            pc = RTCPeerConnection()
            transceptor = pc.addTransceiver(player.video, direction="sendonly")
            transceptor.setCodecPreferences([c for c in RTCRtpSender.getCapabilities("video").codecs
                                             if c.mimeType == "video/H264"])
            await pc.setLocalDescription(await pc.createOffer())
            async with aiohttp.ClientSession() as s:
                async with s.post(url, data=pc.localDescription.sdp, headers=cabecalho) as r:
                    if r.status != 201:
                        raise RuntimeError(f"WHIP {r.status}: {(await r.text())[:200]}")
                    resposta = await r.text()
                    local = r.headers.get("Location")
            await pc.setRemoteDescription(RTCSessionDescription(sdp=resposta, type="answer"))
            print(f"publicando em {url}", flush=True)
            while pc.connectionState not in ("failed", "closed"):
                await asyncio.sleep(1)
            print(f"conexão WebRTC: {pc.connectionState}; reconectando", flush=True)
        except Exception as e:
            print(f"WHIP falhou ({e}); nova tentativa em 3 s", flush=True)
        finally:
            if pc is not None:
                await pc.close()
            if local:
                try:
                    async with aiohttp.ClientSession() as s:
                        await s.delete(f"http://{args.servidor}:8889{local}" if local.startswith("/") else local,
                                       headers={"Authorization": cabecalho["Authorization"]})
                except Exception:
                    pass
        await asyncio.sleep(3)


async def relatorio():
    ant = dict(estat)
    while True:
        await asyncio.sleep(10)
        kbps = (estat["bytes"] - ant["bytes"]) * 8 / 10 / 1000
        print(f"robô -> relay: {kbps:.0f} kbps ({estat['pacotes'] - ant['pacotes']} pacotes em 10 s)", flush=True)
        ant = dict(estat)


async def principal():
    await asyncio.gather(publicar(), relatorio())


threading.Thread(target=distribuir, daemon=True).start()
print(f"relay: robô em UDP {args.entrada} -> cópias locais {args.copias} + WHIP {args.servidor}", flush=True)
try:
    asyncio.run(principal())
except KeyboardInterrupt:
    pass
