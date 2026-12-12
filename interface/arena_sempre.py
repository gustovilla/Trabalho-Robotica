"""Vigia da arena: deixa a ground station ligada na ARENA-5G "para sempre".

    .venv-base\\Scripts\\python.exe interface\\arena_sempre.py

O que ele faz, em laço, até Ctrl+C:
  - se o Wi-Fi deste PC sair da ARENA-5G (o Windows pula sozinho para uma rede com internet, como um
    hotspot de celular), reconecta na ARENA-5G;
  - sobe o iniciar_arena.py (acha o Pi e o servidor do professor, aponta vídeo e MQTT do Pi, sobe a
    interface com a telemetria oficial) e, se ele cair ou o IP do PC mudar, sobe de novo;
  - guarda tudo o que a interface escreve em interface/arena_sempre.log.
O navegador só abre na primeira vez; depois, a aba que já está aberta volta sozinha.
"""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
REDE = "ARENA-5G"
PREFIXO = "192.168.50."
LOG = RAIZ / "interface" / "arena_sempre.log"


def ssid_atual():
    try:
        saida = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                               timeout=10, encoding="cp850", errors="replace").stdout
    except Exception:
        return None
    for linha in saida.splitlines():
        partes = linha.split(":", 1)
        if len(partes) == 2 and partes[0].strip() == "SSID":
            return partes[1].strip()
    return None


def meu_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def garantir_rede():
    if ssid_atual() != REDE:
        print(f"[vigia {time.strftime('%H:%M:%S')}] Wi-Fi fora da {REDE} ({ssid_atual()}); reconectando...", flush=True)
        subprocess.run(["netsh", "wlan", "connect", f"name={REDE}"], capture_output=True, timeout=15)


def matar(proc):
    if proc and proc.poll() is None:  # derruba o iniciar_arena e a interface que ele subiu (árvore inteira)
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        proc.wait(10)


def main():
    proc, ip_da_vez, primeira = None, None, True
    log = open(LOG, "a", encoding="utf-8")
    print(f"vigia da arena: mantendo o PC na {REDE} e a interface ligada (Ctrl+C para sair; log em {LOG})", flush=True)
    try:
        while True:
            garantir_rede()
            ip = meu_ip()
            if proc is not None and proc.poll() is None and ip.startswith(PREFIXO) and ip != ip_da_vez:
                print(f"[vigia] IP do PC mudou ({ip_da_vez} -> {ip}): religando para o Pi mandar o vídeo ao novo IP", flush=True)
                matar(proc)
            if proc is None or proc.poll() is not None:
                if proc is not None:
                    print(f"[vigia {time.strftime('%H:%M:%S')}] a interface parou (código {proc.returncode}); "
                          "subindo de novo em 5 s...", flush=True)
                    time.sleep(5)
                    garantir_rede()
                cmd = [sys.executable, "-u", str(RAIZ / "interface" / "iniciar_arena.py"), "--esperar-rede", PREFIXO]
                if not primeira:
                    cmd.append("--sem-navegador")
                proc = subprocess.Popen(cmd, cwd=RAIZ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", bufsize=1,
                                        env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                ip_da_vez, primeira = None, False
                import threading

                def copiar(p=proc):
                    for linha in p.stdout:
                        sys.stdout.write(linha)
                        log.write(f"{time.strftime('%H:%M:%S')} {linha}")
                        log.flush()

                threading.Thread(target=copiar, daemon=True).start()
            if ip_da_vez is None and ip.startswith(PREFIXO):
                ip_da_vez = ip
            time.sleep(5)
    except KeyboardInterrupt:
        print("\nvigia: saindo e fechando a interface...", flush=True)
    finally:
        matar(proc)


if __name__ == "__main__":
    main()
