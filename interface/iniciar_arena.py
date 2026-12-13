"""Liga a ground station na rede da arena (ARENA-5G, sem internet) e sobe a interface.

Rode DEPOIS de trocar o Wi-Fi deste PC para a ARENA-5G (o Pi já entra nela sozinho):
    .venv-base\\Scripts\\python.exe interface\\iniciar_arena.py

O que ele faz, sem precisar de internet:
  1. descobre o IP deste PC na rede, o do Raspberry (SSH, hostname roboticat3) e o do servidor do
     professor (painel "Controle de Missão" na porta 8080 + MQTT 1883);
  2. no Pi, aponta o robo.sh para este PC (vídeo, GS=) e para o servidor (MQTT, SERVIDOR=) e reinicia
     o agente (o rover.service sobe o robo.sh de novo em ~3 s; a ponte do controle não é mexida);
  3. guarda os IPs em config/rede_arena.json e sobe a interface com eles (vídeo do Pi, câmera da
     arena, controle de Xbox, detecções e vídeo para o servidor) e abre o navegador.

Opções: --pi IP e --servidor IP pulam a procura; --so-procurar só mostra o que achou.
Feche antes qualquer outra interface aberta (porta 8080).
"""
import argparse
import concurrent.futures
import ipaddress
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=accept-new"]

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--pi", help="IP do Raspberry (senão procura)")
ap.add_argument("--servidor", help="IP do servidor do professor (senão procura)")
ap.add_argument("--pi-nome", default="roboticat3", help="hostname do Raspberry")
ap.add_argument("--usuario", default="puc")
ap.add_argument("--so-procurar", action="store_true", help="só descobre e mostra os IPs; não muda nada")
ap.add_argument("--esperar-rede", default="", metavar="PREFIXO",
                help='espera este PC ter um IP começando assim (ex.: "192.168.50.") antes de começar')
ap.add_argument("--sem-navegador", action="store_true", help="não abrir o navegador (o vigia usa ao religar)")
args = ap.parse_args()


def meu_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # não manda nada; só escolhe a interface da rota padrão
        return s.getsockname()[0]
    finally:
        s.close()


def aberta(ip, porta, t=0.8):
    try:
        with socket.create_connection((ip, porta), timeout=t):
            return True
    except OSError:
        return False


def varrer(rede, porta):
    hosts = [str(h) for h in rede.hosts()]
    with concurrent.futures.ThreadPoolExecutor(128) as ex:
        return [h for h, ok in zip(hosts, ex.map(lambda h: aberta(h, porta), hosts)) if ok]


def ssh(ip, comando, tempo=20):
    return subprocess.run(SSH + [f"{args.usuario}@{ip}", comando], capture_output=True, text=True,
                          timeout=tempo, stdin=subprocess.DEVNULL)


def eh_o_pi(ip):
    try:
        return ssh(ip, "hostname", 10).stdout.strip() == args.pi_nome
    except Exception:
        return False


def eh_o_servidor(ip):
    try:
        html = urllib.request.urlopen(f"http://{ip}:8080/", timeout=3).read().decode("utf-8", "replace")
        return "Controle de Miss" in html and aberta(ip, 1883)
    except Exception:
        return False


def main():
    if args.esperar_rede:
        print(f"esperando este PC entrar na rede {args.esperar_rede}x (troque o Wi-Fi para a ARENA-5G)...", flush=True)
        while True:
            try:
                if meu_ip().startswith(args.esperar_rede):
                    break
            except OSError:
                pass  # sem rede no meio da troca
            time.sleep(2)
        print("rede da arena encontrada; esperando 5 s ela estabilizar...", flush=True)
        time.sleep(5)
    pc = meu_ip()
    rede = ipaddress.ip_network(f"{pc}/24", strict=False)
    print(f"este PC: {pc} (rede {rede})")

    pi, srv = args.pi, args.servidor
    if not pi or not srv:
        print("procurando o Raspberry e o servidor na rede (alguns segundos)...")
    if not pi:  # o Pi pode estar ligando: tenta por até ~2 min
        for tentativa in range(12):
            candidatos = varrer(rede, 22)
            pi = next((h for h in candidatos if h != pc and eh_o_pi(h)), None)
            if pi:
                break
            print(f"  Raspberry ainda não apareceu (tentativa {tentativa + 1}/12); esperando ele ligar...", flush=True)
            time.sleep(8)
    if not srv:
        candidatos = varrer(rede, 8080)
        srv = next((h for h in candidatos if h != pc and eh_o_servidor(h)), None)
    print(f"Raspberry ({args.pi_nome}): {pi or 'NÃO ACHADO'}")
    print(f"servidor do professor:  {srv or 'NÃO ACHADO'}")
    if args.so_procurar:
        return
    if not pi:
        sys.exit("Sem o Raspberry não dá para seguir. Ele está ligado e na ARENA-5G? (ou passe --pi IP)")
    if not srv:
        print("AVISO: servidor do professor não achado; sigo sem MQTT/vídeo para ele (ou passe --servidor IP)")

    # 2) robo.sh do Pi: vídeo para este PC, MQTT para o servidor. sed -i troca o arquivo (inode novo),
    #    então o robo.sh que está rodando não se embaralha.
    troca = f'-e "s|^GS=[^ ]*|GS={pc}|"' + (f' -e "s|^SERVIDOR=[^ ]*|SERVIDOR={srv}|"' if srv else "")
    r = ssh(pi, f'cd ~/rover-pi && antes=$(grep -E "^(GS|SERVIDOR)=" robo.sh | cut -d" " -f1) && '
                f'cp -n robo.sh robo.sh.antes_arena && sed -i {troca} robo.sh && bash -n robo.sh && '
                f'depois=$(grep -E "^(GS|SERVIDOR)=" robo.sh | cut -d" " -f1) && echo $depois && '
                f'if [ "$antes" != "$depois" ]; then pkill -f "[a]gente_mqtt.py|[r]obo_agente.py"; echo REINICIADO; fi')
    if r.returncode != 0:
        sys.exit(f"não consegui ajustar o robo.sh no Pi:\n{r.stdout}{r.stderr}")
    print("Pi:", r.stdout.strip().replace("\n", " | "))
    if "REINICIADO" in r.stdout:
        print("esperando o robô subir de novo (vídeo e MQTT)...")
        time.sleep(10)
    r = ssh(pi, 'journalctl -u rover.service --since "-60s" --no-pager 2>/dev/null | grep -E "conectado a|inacess|vídeo 640" | tail -3; '
                'pgrep -f "[c]omandos_pi" >/dev/null && echo "ponte do controle: rodando" || echo "ponte do controle: PARADA"')
    print(r.stdout.strip())

    (RAIZ / "config" / "rede_arena.json").write_text(json.dumps(
        {"pc": pc, "pi": pi, "servidor": srv, "quando": time.strftime("%Y-%m-%d %H:%M")}, indent=2), encoding="utf-8")

    # 3) interface
    if aberta("127.0.0.1", 8080, 0.3):
        sys.exit("A porta 8080 já está em uso: feche a outra interface e rode de novo.")
    cmd = [sys.executable, "-u", "interface/servidor.py",
           "--video", "Raspberry Pi (frontal)=udp://0.0.0.0:5000",
           "--foto-remota", f"0=http://{pi}:8090/foto",
           "--yolo", "pesos/pesos_picamera_yolo26_s.pt",
           "--pi-ws", f"ws://{pi}:8765",
           "--mqtt", "127.0.0.1"]
    if srv:
        cmd[5:5] = ["--video", f"Arena (servidor)=whep://{srv}:8889/arena/whep"]
        # telemetria oficial: modo/estado, detecções sozinhas (firmes por 5 inferências) e vídeo com as caixas
        cmd += ["--competicao", srv, "--publicar-video", "0", "--envio-auto"]
    print("\nsubindo a interface:", " ".join(cmd[2:]))
    if not args.sem_navegador:
        threading.Timer(12, lambda: webbrowser.open("http://localhost:8080")).start()
    sys.exit(subprocess.call(cmd, cwd=RAIZ))


if __name__ == "__main__":
    main()
