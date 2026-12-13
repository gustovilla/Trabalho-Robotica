#!/bin/bash
# Inicialização do robô no Raspberry Pi (chamado pelo rover.service no boot).
#   - vídeo da Pi Camera v2 para a ground station (UDP 5000) e fotos em resolução cheia (HTTP 8090)
#   - ponte de comandos: WebSocket :8765 (interface) -> serial USB do Arduino Mega
#   - agente MQTT do robô no servidor da competição (status online/offline)
# O interface/iniciar_arena.py reescreve as linhas GS= e SERVIDOR= sozinho, pela rede.
GS=192.168.50.142          # IP do PC da ground station (destino do vídeo)
SERVIDOR=192.168.50.3      # IP do servidor da competição (broker MQTT)
ID=rover01                 # ID da equipe no contrato
SENHA=$(cat /home/puc/senha_mqtt.txt)   # senha da equipe no broker (arquivo fora do git)

# cor da câmera: na arena escura o balanço de branco automático deixa a imagem roxa
#   --ganhos-cor R,B (fixo) | --awb indoor | --saturacao 0 (tons de cinza)
CAM_COR="--ganhos-cor 1.0,1.0"
python3 -u /home/puc/camera/camera_pi.py --gs $GS --rotacao 180 --kbps 400 --fps 20 $CAM_COR &
VID=$!

# ponte de comandos: independente deste script (abrir a serial reinicia o Mega, então só uma cópia)
if ! ss -ltn | grep -q ":8765 "; then
    cd /home/puc/comandos && setsid -f .venv/bin/python -u comandos_pi.py >> comandos.log 2>&1 < /dev/null
    cd - > /dev/null
fi
trap 'kill $VID 2>/dev/null' EXIT

# agente MQTT do kit da disciplina (rover-pi): publica rover/<ID>/status e mantém a conexão
/home/puc/rover-pi/venv/bin/python -u /home/puc/rover-pi/rover-pi/robo_agente.py --host $SERVIDOR --id $ID --password "$SENHA"
