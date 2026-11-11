"""Compara o atraso do MJPEG servido pelo http.server (usado na interface) e pelo aiohttp.

A recepção é a mesma da interface (PyAV, decodificador em uma thread); só muda quem entrega o MJPEG
ao navegador. Rodar com a interface parada (as duas usam a porta UDP 5000) e o camera_pi.py com
--carimbo; medir com latencia/medir_atraso_video.py --url http://127.0.0.1:8081/video/0.mjpg

    python latencia/teste_aiohttp.py --modo stdlib
    python latencia/teste_aiohttp.py --modo aiohttp
"""
import argparse
import asyncio
import threading
import time

import av
import cv2 as cv

ap = argparse.ArgumentParser()
ap.add_argument("--modo", choices=["stdlib", "aiohttp"], required=True)
ap.add_argument("--fonte", default="udp://0.0.0.0:5000?overrun_nonfatal=1&fifo_size=5000000")
ap.add_argument("--porta", type=int, default=8081)
args = ap.parse_args()

cond = threading.Condition()
estado = {"jpeg": None, "n": 0}
avisar_async = []  # funções chamadas a cada quadro novo (o aiohttp acorda o loop por aqui)


def receber():
    opcoes = {"fflags": "nobuffer", "flags": "low_delay", "probesize": "32768", "analyzeduration": "0"}
    while True:
        try:
            with av.open(args.fonte, options=opcoes, timeout=5) as c:
                s = c.streams.video[0]
                s.thread_type, s.thread_count = "SLICE", 1
                s.codec_context.flags |= av.codec.context.Flags.low_delay
                for p in c.demux(s):
                    try:
                        quadros = p.decode()
                    except av.error.InvalidDataError:
                        continue
                    for q in quadros:
                        ok, buf = cv.imencode(".jpg", q.to_ndarray(format="bgr24"), [cv.IMWRITE_JPEG_QUALITY, 75])
                        with cond:
                            estado["jpeg"], estado["n"] = buf.tobytes(), estado["n"] + 1
                            cond.notify_all()
                        for f in avisar_async:
                            f()
        except (av.error.FFmpegError, OSError):
            time.sleep(1)


threading.Thread(target=receber, daemon=True).start()


def parte(jpeg):
    return (b"--quadro\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode()
            + b"\r\n\r\n" + jpeg + b"\r\n")


if args.modo == "stdlib":
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=quadro")
            self.end_headers()
            visto = -1
            try:
                while True:
                    with cond:
                        cond.wait_for(lambda: estado["n"] != visto, timeout=2)
                        jpeg, visto = estado["jpeg"], estado["n"]
                    if jpeg:
                        self.wfile.write(parte(jpeg))
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", args.porta), H)
    srv.daemon_threads = True
    print(f"stdlib em http://127.0.0.1:{args.porta}/video/0.mjpg", flush=True)
    srv.serve_forever()
else:
    from aiohttp import web

    async def video(request):
        resp = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=quadro"})
        await resp.prepare(request)
        novo = asyncio.Event()
        loop = asyncio.get_running_loop()
        aviso = lambda: loop.call_soon_threadsafe(novo.set)
        avisar_async.append(aviso)
        visto = -1
        try:
            while True:
                await novo.wait()
                novo.clear()
                jpeg, n = estado["jpeg"], estado["n"]
                if jpeg and n != visto:
                    visto = n
                    await resp.write(parte(jpeg))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            avisar_async.remove(aviso)
        return resp

    app = web.Application()
    app.router.add_get("/video/0.mjpg", video)
    print(f"aiohttp em http://127.0.0.1:{args.porta}/video/0.mjpg", flush=True)
    web.run_app(app, host="127.0.0.1", port=args.porta, print=None)
