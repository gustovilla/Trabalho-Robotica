"""Publicação de vídeo H.264 já codificado num servidor WHIP (MediaMTX da competição, contrato §4.3).

    trilha = TrilhaPacotes()              # MediaStreamTrack que entrega av.Packet H.264
    trilha.colocar(pacote)                # de qualquer thread, assim que o pacote fica pronto
    asyncio.run(publicar_whip(lambda: trilha, url, "rover01", senha))

Os pacotes saem na hora (sem o ritmo de "arquivo" do MediaPlayer do aiortc, que acumulava segundos de
atraso). Se a conexão cair ou a trilha terminar, a sessão é refeita sozinha.
"""
import asyncio
import fractions

import aiohttp
import av
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from aiortc.rtcrtpsender import RTCRtpSender


class TrilhaPacotes(MediaStreamTrack):
    kind = "video"

    def __init__(self):
        super().__init__()
        self.fila = asyncio.Queue()
        self.loop = asyncio.get_running_loop()

    def colocar(self, pacote):
        """Thread-safe. None encerra a trilha (a sessão WHIP é refeita)."""
        self.loop.call_soon_threadsafe(self.fila.put_nowait, pacote)

    async def recv(self):
        p = await self.fila.get()
        if p is None:
            self.stop()
            raise MediaStreamError
        return p


async def publicar_whip(criar_trilha, url, equipe, senha, ao_mudar=print):
    """Mantém uma sessão WHIP publicando a trilha que criar_trilha() devolve (chamada a cada reconexão)."""
    cabecalho = {"Authorization": f"Bearer {equipe}:{senha}", "Content-Type": "application/sdp"}
    while True:
        pc = local = trilha = None
        try:
            trilha = criar_trilha()
            pc = RTCPeerConnection()
            t = pc.addTransceiver(trilha, direction="sendonly")
            t.setCodecPreferences([c for c in RTCRtpSender.getCapabilities("video").codecs
                                   if c.mimeType == "video/H264"])
            await pc.setLocalDescription(await pc.createOffer())
            async with aiohttp.ClientSession() as s:
                async with s.post(url, data=pc.localDescription.sdp, headers=cabecalho) as r:
                    if r.status != 201:
                        raise RuntimeError(f"WHIP {r.status}: {(await r.text())[:200]}")
                    resposta, local = await r.text(), r.headers.get("Location")
            await pc.setRemoteDescription(RTCSessionDescription(sdp=resposta, type="answer"))
            ao_mudar(f"WHIP: publicando em {url}")
            while pc.connectionState not in ("failed", "closed") and trilha.readyState == "live":
                await asyncio.sleep(0.5)
            ao_mudar(f"WHIP: sessão encerrada (WebRTC {pc.connectionState}, vídeo {trilha.readyState}); reconectando")
        except Exception as e:
            ao_mudar(f"WHIP falhou ({e}); nova tentativa em 3 s")
        finally:
            if trilha is not None:
                trilha.stop()
            if pc is not None:
                await pc.close()
            if local:
                try:
                    base = "/".join(url.split("/", 3)[:3])
                    async with aiohttp.ClientSession() as s:
                        await s.delete(base + local if local.startswith("/") else local,
                                       headers={"Authorization": cabecalho["Authorization"]})
                except Exception:
                    pass
        await asyncio.sleep(3)


class CodificadorContrato:
    """libx264 no padrão do contrato §4.1: baseline, sem B-frames, 1 fatia por quadro, keyframe a cada
    1 s com SPS/PPS repetidos, até ~1,2 Mbps (fica folga para o limite de 1500 kbps)."""

    def __init__(self, largura=640, altura=480, fps=30, kbps=1000):
        c = av.CodecContext.create("libx264", "w")
        c.width, c.height, c.pix_fmt = largura, altura, "yuv420p"
        c.time_base = fractions.Fraction(1, 90000)
        c.framerate = fractions.Fraction(fps, 1)
        c.bit_rate = kbps * 1000
        c.profile = "Baseline"
        c.options = {
            "preset": "veryfast",
            "tune": "zerolatency",
            # zerolatency liga sliced-threads (várias fatias por quadro): o contrato pede 1 fatia.
            # threads=1: com várias threads de quadro o x264 segura ~1 quadro por thread (~14 quadros, ~460 ms)
            "x264-params": (f"keyint={fps}:min-keyint={fps}:scenecut=0:bframes=0:sliced-threads=0:slices=1:threads=1:"
                            f"repeat-headers=1:vbv-maxrate={int(kbps * 1.2)}:vbv-bufsize={kbps // 2}"),
        }
        self.c = c
        self.tamanho = (largura, altura)

    def codificar(self, bgr, pts_90k):
        """Imagem BGR (numpy) -> lista de av.Packet com pts em 1/90000 s."""
        q = av.VideoFrame.from_ndarray(bgr, format="bgr24")
        if (q.width, q.height) != self.tamanho:
            q = q.reformat(width=self.tamanho[0], height=self.tamanho[1])
        q = q.reformat(format="yuv420p")
        q.pts = pts_90k
        q.time_base = self.c.time_base
        pacotes = self.c.encode(q)
        for p in pacotes:
            p.time_base = self.c.time_base
        return pacotes
