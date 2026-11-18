"""Mede o atraso do vídeo da câmera do robô até a interface (câmera -> Pi -> Wi-Fi -> servidor -> MJPEG).

Precisa do pi/camera_pi.py rodando com --carimbo (hora do Pi gravada como blocos no topo da imagem)
e da interface (interface/servidor.py) recebendo esse vídeo. Lê o MJPEG que o navegador recebe,
decodifica a hora de cada quadro e compara com o relógio do Pi (sincronizado por SSH no começo).
Não conta a exibição no navegador (alguns ms).

Uso:
    python latencia/medir_atraso_video.py --pi puc@192.168.1.159 --segundos 15
"""
import argparse
import subprocess
import threading
import time
from urllib.request import urlopen

import cv2 as cv
import numpy as np

BLOCO, BITS = 16, 32

ap = argparse.ArgumentParser()
ap.add_argument("--pi", default="puc@192.168.1.159", help="usuário@ip do Raspberry Pi (SSH por chave)")
ap.add_argument("--url", default="http://127.0.0.1:8080/video/0.mjpg",
                help="vídeo MJPEG da interface, ou whep://IP:8889/rover/rover01/whep para medir pelo servidor")
ap.add_argument("--segundos", type=float, default=15)
args = ap.parse_args()


def agora_ms():
    return time.time() * 1000


def offset_relogio(amostras=30):
    """Diferença relógio do Pi - relógio do PC (ms), pela consulta de menor ida e volta numa sessão SSH aberta."""
    p = subprocess.Popen(["ssh", "-o", "BatchMode=yes", args.pi, "while read l; do date +%s%N; done"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    melhor = None
    for _ in range(amostras):
        t0 = agora_ms()
        p.stdin.write("\n")
        p.stdin.flush()
        pi_ms = int(p.stdout.readline()) / 1e6
        t1 = agora_ms()
        if melhor is None or t1 - t0 < melhor[0]:
            melhor = (t1 - t0, pi_ms - (t0 + t1) / 2)
        time.sleep(0.02)
    p.stdin.close()
    p.terminate()
    return melhor[1], melhor[0]


def ler_carimbo(g):
    if g is None or g.shape[1] < (BITS + 2) * BLOCO:
        return None
    m = [g[4:12, i * BLOCO + 4:(i + 1) * BLOCO - 4].mean() for i in range(BITS + 2)]
    if m[0] < 170 or m[1] > 85:
        return None
    v = 0
    for x in m[2:]:
        v = (v << 1) | int(x > 128)
    return v


def quadros_mjpeg(url):
    """Gera (hora de chegada em ms, bytes do JPEG) lendo o multipart direto, sem buffer do OpenCV."""
    r = urlopen(url, timeout=10)
    while True:
        linha = r.readline()
        if not linha:
            return
        if linha.lower().startswith(b"content-length:"):
            n = int(linha.split(b":")[1])
            r.readline()  # linha em branco
            dados = r.read(n)
            yield agora_ms(), cv.imdecode(np.frombuffer(dados, np.uint8), cv.IMREAD_GRAYSCALE)


def quadros_whep(url):
    """Gera (hora de chegada em ms, imagem cinza) assistindo o vídeo no servidor por WHEP, como o painel faz."""
    import asyncio
    import queue
    import threading

    import aiohttp
    from aiortc import RTCPeerConnection, RTCSessionDescription

    fila = queue.Queue()

    async def assistir():
        pc = RTCPeerConnection()
        pc.addTransceiver("video", direction="recvonly")

        @pc.on("track")
        def ao_receber(trilha):
            async def ler():
                while True:
                    q = await trilha.recv()
                    fila.put((agora_ms(), q.to_ndarray(format="gray")))
            asyncio.ensure_future(ler())

        await pc.setLocalDescription(await pc.createOffer())
        async with aiohttp.ClientSession() as s:
            async with s.post(url, data=pc.localDescription.sdp, headers={"Content-Type": "application/sdp"}) as r:
                if r.status != 201:
                    raise SystemExit(f"WHEP {r.status}: {await r.text()}")
                resposta = await r.text()
        await pc.setRemoteDescription(RTCSessionDescription(resposta, "answer"))
        await asyncio.sleep(3600)

    threading.Thread(target=lambda: asyncio.run(assistir()), daemon=True).start()
    while True:
        try:
            yield fila.get(timeout=15)
        except queue.Empty:
            raise SystemExit("nenhum quadro do servidor em 15 s (o vídeo está sendo publicado?)")


offset, rtt = offset_relogio()
print(f"relógio Pi - PC = {offset:+.0f} ms (sincronizado com ida e volta de {rtt:.1f} ms; incerteza ~±{rtt / 2:.0f} ms)")

fonte = quadros_whep("http://" + args.url[len("whep://"):]) if args.url.startswith("whep://") else quadros_mjpeg(args.url)
atrasos, sem_carimbo, inicio = [], 0, time.monotonic()
for t_chegada, imagem in fonte:
    ms32 = ler_carimbo(imagem)
    if ms32 is None:
        sem_carimbo += 1
    else:
        pi_agora = t_chegada + offset
        base = int(pi_agora) & ~0xFFFFFFFF
        t_captura = base | ms32
        if t_captura > pi_agora + 2 ** 31:
            t_captura -= 2 ** 32
        atrasos.append(pi_agora - t_captura)
    if time.monotonic() - inicio >= args.segundos:
        break

if not atrasos:
    raise SystemExit(f"nenhum quadro com carimbo ({sem_carimbo} sem): o camera_pi.py está com --carimbo?")
a = np.array(atrasos)
print(f"{len(a)} quadros em {args.segundos:.0f} s ({len(a) / args.segundos:.1f} fps), {sem_carimbo} sem carimbo")
print(f"atraso câmera -> interface: média {a.mean():.0f} ms | p50 {np.percentile(a, 50):.0f} | "
      f"p95 {np.percentile(a, 95):.0f} | mín {a.min():.0f} | máx {a.max():.0f}")
