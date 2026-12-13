# RoboCatch

Rover com braço manipulador para a prova final de **ENG4461 – Projeto de Robótica** (PUC-Rio, 2026.2, Prof. João Ricardo).

Na prova, o robô roda numa arena de 2 m × 2 m. Primeiro ele procura sozinho os artefatos, cada um marcado por uma AprilTag. Ele se aproxima e para perto do artefato, sem encostar. Aí o operador assume e faz a coleta com o braço, vendo só pelas câmeras. Com o artefato preso, o robô volta à área de descarga.

Durante a prova, a estação de controle manda ao servidor da competição tudo o que o robô faz: o modo, o estado, os artefatos detectados e o vídeo.

Este README explica como **replicar** o robô e **executar** o sistema:

- [1. Visão geral](#1-visão-geral)
- [2. Estrutura do repositório](#2-estrutura-do-repositório)
- [3. Elétrica](#3-elétrica)
- [4. Mecânica](#4-mecânica)
- [5. Código](#5-código)
  - [5.1 Arduino Mega](#51-arduino-mega-firmware)
  - [5.2 Raspberry Pi](#52-raspberry-pi)
  - [5.3 Estação de controle (PC)](#53-estação-de-controle-pc)
  - [5.4 Operação: controle de Xbox e interface](#54-operação-controle-de-xbox-e-interface)
  - [5.5 Câmera e visão computacional](#55-câmera-e-visão-computacional)
  - [5.6 Controle e autonomia](#56-controle-e-autonomia)
  - [5.7 Telemetria para o servidor da competição](#57-telemetria-para-o-servidor-da-competição)
  - [5.8 Testes](#58-testes)
- [6. Equipe](#6-equipe)

---

## 1. Visão geral

O processamento pesado roda no **PC da estação de controle**: o YOLO, as AprilTags, o controle autônomo e a interface do operador.

O **Raspberry Pi 3B**, no robô, só faz três coisas: transmite o vídeo da câmera, repassa os comandos ao Arduino e mantém o agente MQTT.

O **Arduino Mega** aciona os motores e os servos.

```mermaid
flowchart LR
    subgraph PC["Estação de controle (PC)"]
        XBOX["Controle de Xbox"] --> UI["Interface web<br/>(navegador)"]
        UI <--> SRV["interface/servidor.py<br/>vídeo · YOLO · AprilTags<br/>controle autônomo"]
    end
    subgraph PI["Raspberry Pi 3B (no robô)"]
        CAM["camera_pi.py<br/>Pi Camera v2"]
        CMD["comandos_pi.py"]
        AG["agente MQTT"]
    end
    subgraph MEGA["Arduino Mega 2560"]
        FW["rover_mega.ino"]
    end
    PROF[("Servidor da<br/>competição")]

    CAM -- "vídeo H.264, UDP 5000" --> SRV
    SRV -- "comandos JSON 20 Hz<br/>WebSocket 8765" --> CMD
    CMD -- "USB serial 115200" --> FW
    FW --> L298N["L298N → 2 motores NXT"]
    FW -- "I²C" --> PCA["PCA9685 → 5 servos"]
    SRV -- "MQTT: modo, estado, detecções<br/>WHIP: vídeo com caixas" --> PROF
    AG -- "MQTT: status" --> PROF
    PROF -- "WHEP: câmera da arena" --> SRV
```

## 2. Estrutura do repositório

| Pasta | Conteúdo |
|---|---|
| `arduino/rover_mega/` | Firmware do Arduino Mega: motores, encoders, servos e protocolo serial |
| `pi/` | Programas do Raspberry Pi: câmera (`camera_pi.py`), ponte de comandos (`comandos_pi.py`), agente MQTT (`agente_mqtt.py`), gravação do Mega (`gravar_mega.py`), inicialização (`robo.sh`, `rover.service`) |
| `interface/` | Estação de controle: servidor (`servidor.py`), página web (`web/`), scripts da arena (`iniciar_arena.py`, `arena_sempre.py`, `ir_para_arena.ps1`) e teste de bancada sem o Pi (`ponte_serial.py`) |
| `visao/` | Detector de AprilTags, calibração da câmera e o resultado dela (`calibracao_camera.json`) |
| `autonomia/` | Controle autônomo: PID, busca, máquina de estados, escolha de alvo e simulador da arena |
| `comunicacao/` | Cliente MQTT do contrato da competição e envio de vídeo por WebRTC (WHIP) |
| `config/` | Parâmetros: limites das juntas, velocidades, ganhos dos PIDs, classes do YOLO |
| `pesos/` | Modelo YOLO26 treinado com as fotos da câmera do robô |
| `fotos/` | Fotos da Pi Camera v2: tabuleiro de calibração e artefatos (base do dataset do YOLO) |
| `mecanica/stl/` | Modelos STL de todas as peças impressas |
| `tests/` | Testes automatizados (`pytest`) |

---

## 3. Elétrica

### 3.1 Componentes

| Componente | Modelo | Função |
|---|---|---|
| Bateria | LiPo 3S (11,1 V nominal, 12,6 V carregada) | Alimenta tudo |
| Distribuição | Placa de distribuição (PCB) com XT60 para a bateria e saídas XT30, chave liga/desliga e fusível de 10 A | Divide a bateria entre os ramais |
| Regulador do Raspberry Pi | [Mini-560 step-down 5 V](https://www.robocore.net/regulador-de-tensao/conversor-dc-dc-step-down-mini-560-5v) | 5 V fixos, saída soldada num conector **micro-USB** que entra no Pi |
| Regulador dos servos | [XL6019 buck-boost (step-up/down) ajustável](https://www.casadarobotica.com/fontes-e-conversores/conversores-dc-dc/conversor-dc-dc-buck-boost-step-up-e-down-xl6019), regulado em **5 V** | Alimenta os servos pelo borne V+ da PCA9685 |
| Computador de bordo | Raspberry Pi 3 Model B | Vídeo, ponte de comandos, agente MQTT |
| Câmera | Raspberry Pi Camera v2 (Sony IMX219), cabo CSI | Câmera frontal |
| Microcontrolador | Arduino Mega 2560 | Motores, encoders e servos |
| Ponte H | Módulo L298N (ponte H dupla) | Aciona os dois motores |
| Motores de tração | 2 × LEGO Mindstorms NXT (com encoder) | Tração diferencial |
| Placa de servos | PCA9685 (16 canais, 12 bits, I²C) | Gera o PWM dos servos |
| Servos grandes | 4 × MG996R | Base, ombro, cotovelo e caçamba |
| Servo pequeno | 1 × MG90S | Garra |

### 3.2 Alimentação

```mermaid
flowchart LR
    BAT["Bateria LiPo 3S"] -- XT60 --> PCB
    subgraph PCB["PCB de distribuição"]
        direction LR
        CH["Chave"] --> FUS["Fusível 10 A"] --> OUT["Saídas XT30"]
    end
    OUT -- XT30 --> MINI["Mini-560<br/>5 V"]
    OUT -- XT30 --> XL["XL6019<br/>5 V"]
    OUT -- XT30 --> HB["Ponte H L298N<br/>(tensão da bateria)"]
    MINI -- "micro-USB soldado" --> RPI["Raspberry Pi 3B"]
    RPI -- "USB (alimenta e comunica)" --> MEGA["Arduino Mega"]
    XL -- "borne V+" --> PCA["PCA9685 → servos"]
    MEGA -- "5 V (só a lógica)" --> PCA
    HB --> NXT["Motores NXT"]
```

O caminho da energia é este:

1. A bateria entra na PCB pelo XT60.
2. Dentro da PCB, a corrente passa pela **chave** e depois pelo **fusível de 10 A** antes de chegar às saídas XT30.
3. Se a bateria fornecer corrente demais, o fusível queima e corta todo o resto da eletrônica.
4. Cada saída XT30 alimenta um ramal:
   - a **ponte H**, ligada direto na tensão da bateria;
   - o **Mini-560**, que gera 5 V para o Raspberry Pi pelo micro-USB soldado;
   - o **XL6019**, regulado em **5 V**, que alimenta os servos. Ajuste o trimpot e meça a saída com multímetro **antes** de ligar a PCA9685.

Os servos **não** são alimentados pelo 5 V do Arduino. Do Arduino, a PCA9685 só recebe a lógica (VCC); a potência dos servos vem do XL6019, pelo borne V+. Todos os GNDs são comuns.

O Arduino é alimentado e se comunica pelo mesmo cabo USB que vai ao Raspberry Pi.

### 3.3 Ligações de sinal (pinagem)

```mermaid
flowchart LR
    subgraph MEGA["Arduino Mega 2560"]
        P5["D5 (PWM)"]; P7["D7"]; P8["D8"]
        P6["D6 (PWM)"]; P11["D11"]; P12["D12"]
        P18["D18 / D19"]; P2["D2 / D3"]
        P20["D20 SDA"]; P21["D21 SCL"]
        V5["5V / GND"]
    end
    subgraph HB["L298N"]
        ENA; IN1; IN2; ENB; IN3; IN4
    end
    P5 --> ENA
    P7 --> IN1
    P8 --> IN2
    P6 --> ENB
    P11 --> IN3
    P12 --> IN4
    ENA & IN1 & IN2 -.-> ME["OUT1/OUT2 → NXT esquerdo"]
    ENB & IN3 & IN4 -.-> MD["OUT3/OUT4 → NXT direito"]
    ME -. "encoder A/B" .-> P18
    MD -. "encoder A/B" .-> P2
    P20 --> PCA["PCA9685<br/>SDA / SCL / VCC / GND"]
    P21 --> PCA
    V5 --> PCA
```

**L298N → Arduino Mega**

| L298N | Mega | Função |
|---|---|---|
| ENA | D5 (PWM) | Velocidade do motor esquerdo |
| IN1 / IN2 | D7 / D8 | Sentido do motor esquerdo |
| OUT1 / OUT2 | — | Motor NXT esquerdo |
| ENB | D6 (PWM) | Velocidade do motor direito |
| IN3 / IN4 | D11 / D12 | Sentido do motor direito |
| OUT3 / OUT4 | — | Motor NXT direito |
| GND | GND | Terra comum |

Se um motor girar ao contrário, inverta o sentido no firmware (`INVERTER_ESQ` / `INVERTER_DIR`), sem refazer a fiação.

**Encoders dos motores NXT → Arduino Mega**

O cabo do NXT tem seis fios: dois de potência do motor, GND, alimentação do encoder e os sinais A e B do encoder. Os sinais A e B vão em pinos de interrupção do Mega:

| Motor | Encoder A / B |
|---|---|
| Esquerdo | D18 / D19 |
| Direito | D2 / D3 |

O encoder dá **720 contagens por volta** da roda, valor medido pela equipe.

**PCA9685 → Arduino Mega (I²C)**

| PCA9685 | Mega |
|---|---|
| SDA | D20 (SDA) |
| SCL | D21 (SCL) |
| VCC | 5V |
| GND | GND |
| V+ (borne) | Saída do XL6019 (5 V) |

**Canais da PCA9685**

| Canal | Servo | Junta | Faixa permitida (graus do servo) |
|---|---|---|---|
| 0 | MG996R | Caçamba | 0 (levantada, transporte) a 75 (encostada no chão) |
| 1 | MG996R | Base do braço | 15 a 121 (121 = limite anti-horário; além disso bate na estrutura) |
| 2 | MG996R | Cotovelo | 0 a 90 |
| 3 | MG90S | Garra | 75 (aberta) a 195 (fechada com força) |
| 4 | MG996R | Ombro | 120 a 180 |

Essas faixas estão no firmware (`arduino/rover_mega/rover_mega.ino`) e em `config/controle.json`. Se você montar o braço de outro jeito, meça e ajuste as duas.

**Raspberry Pi ↔ Arduino:** cabo USB comum, da porta USB do Pi à porta USB do Mega.

**Pi Camera v2 ↔ Raspberry Pi:** cabo flat no conector CSI.

### 3.4 Dicas de montagem

- **Solde** as ligações em vez de usar jumpers. Na maioria dos fios, a equipe estanhou a ponta e soldou direto nos terminais. Jumpers soltam com a vibração.
- Use **fios mais grossos** da PCB aos conversores e à ponte H, soldados nos conectores XT30.
- Prenda toda a eletrônica com **cola quente**: placas, conversores e conectores. Isso evita mau contato no meio da prova.
- A bateria fica presa com **fita dupla face**, e a PCB, com cola quente.

---

## 4. Mecânica

Todas as peças impressas estão em **`mecanica/stl/`**. A base do robô, o chassi com as rodas motrizes, foi **fornecida pelo professor**. Sobre ela, a equipe montou o resto.

| Arquivo | Peça | Dimensões (mm) | Quantidade |
|---|---|---|---|
| `Base.stl` | Plataforma de base do corpo | 188 × 160 × 36 | 1 |
| `Andar.stl` | Andar do corpo (eletrônica e bateria) | 115 × 160 × 30 | conforme os andares |
| `Perna.stl` | Barra vertical entre andares | 10 × 10 × 30 | 8 |
| `Conector de Andares.stl` | Conector das pernas | 15 × 5 × 3 | ~24 |
| `Haste 1.stl` | Primeiro elo do braço (ombro → cotovelo) | 210 × 12 × 51 | 1 |
| `Haste 2.stl` | Antebraço (cotovelo → garra) | 182 × 12 × 49 | 1 |
| `Conector Pinça.stl` | Encaixe da garra na ponta do antebraço | 43 × 17 × 40 | 1 |
| `Servo gripper parts.stl` | Garra com o servo MG90S | 100 × 25 × 50 | 1 |
| `Caçamba.stl` | Caçamba frontal | 44 × 46 × 105 | 1 |
| `Suporte Servo Caçamba.stl` | Suporte do servo da caçamba | 16 × 12 × 50 | 1 |
| `Suporte Camera.stl` | Suporte da Pi Camera v2 | 16 × 43 × 19 | 1 |

Os arquivos estão em metros; ao abrir no fatiador, converta para milímetros (escala ×1000), se ele não fizer isso sozinho.

### 4.1 Corpo: três andares

A parte de trás do robô é um "prédio" de **três andares impressos**. Eles são ligados por barras verticais, as **pernas**, encaixadas com **conectores** também impressos.

No total são **3 andares, 8 pernas e cerca de 24 conectores**. Alguns andares tiveram partes cortadas depois da impressão para a eletrônica caber melhor; quem for replicar pode fazer o mesmo.

| Andar | O que fica nele |
|---|---|
| Inferior | Raspberry Pi 3B, Mini-560 (regulador do Pi), ponte H L298N |
| Do meio | Arduino Mega, PCA9685, XL6019 (regulador dos servos) |
| Superior | Bateria LiPo (fita dupla face) e PCB de distribuição (cola quente) |

### 4.2 Locomoção

- **2 motores LEGO NXT**, um de cada lado, com **pneus LEGO**. A tração é diferencial: o robô vira mudando a velocidade de um lado em relação ao outro.
- Uma **roda boba esférica** (rodízio de esfera) serve de terceiro apoio, como num triciclo.

### 4.3 Braço

O braço tem três juntas, todas com servo **MG996R**:

- **Base**: o servo da base gira o braço todo em torno do eixo vertical (Z). Ele fica numa **plataforma impressa**. Entre a plataforma e a parte que gira foram colocadas **bolas de airsoft** como rolamento; elas tiram o peso do eixo do servo.
- **Ombro**: levanta o primeiro elo do braço.
- **Cotovelo**: articula o segundo elo, o antebraço.

### 4.4 Garra

- **Fixação**: na ponta do antebraço há uma **porca colada**. A **peça de encaixe da garra** (STL "Conector Pinça") é presa nela por um parafuso.
- **Ajuste do parafuso**: apertado, a garra fica rígida. **Frouxo**, que foi como a equipe usou, a garra fica sempre **na vertical, a 90° do chão**, pela própria gravidade, em qualquer posição do braço.
- **Acionamento**: um servo **MG90S** abre e fecha os dedos.
- **Atrito**: as pontas dos dedos têm **lixa** colada.
- **Icosaedros (dadinhos)**: a garra segura uma **plaquinha de madeira**, usada como pá para empurrar os dadinhos para dentro da caçamba.

### 4.5 Caçamba

A caçamba fica na frente do robô e é articulada por um servo **MG996R**:

- fica **levantada** durante o transporte, para não arrastar no chão nem tapar a câmera;
- **desce até o chão** na coleta.

Há uma peça impressa para segurar esse servo, mas no fim ele foi fixado com **cola quente**.

### 4.6 Câmera

A Pi Camera v2 fica na frente, num **suporte impresso** próprio, centralizada. Ela é inclinada para mostrar ao mesmo tempo o chão à frente, onde ficam as tags e os artefatos, e a região de trabalho da garra.

A câmera foi montada **de cabeça para baixo**. Por isso, o software gira a imagem em 180° (ver [5.5](#55-câmera-e-visão-computacional)).

---

## 5. Código

### 5.1 Arduino Mega (firmware)

**Arquivo:** `arduino/rover_mega/rover_mega.ino`

**Bibliotecas:** *Encoder* (Paul Stoffregen) e *Wire*, que já vem com a IDE. A PCA9685 é acessada direto pelos registradores, então não precisa de biblioteca própria.

**Gravar o firmware pela IDE do Arduino:** escolha a placa *Arduino Mega 2560* e clique em Upload.

**Gravar com o arduino-cli:**

```bash
arduino-cli compile --fqbn arduino:avr:mega arduino/rover_mega
arduino-cli upload  --fqbn arduino:avr:mega -p COM5 arduino/rover_mega
```

**Gravar pelo Raspberry Pi**, com o Mega já dentro do robô:

1. Compile no PC com `--output-dir build`.
2. Copie `build/rover_mega.ino.hex` para o Pi.
3. Pare a ponte de comandos, que usa a mesma serial.
4. Rode no Pi:

```bash
python3 gravar_mega.py rover_mega.ino.hex
```

O `pi/gravar_mega.py` usa só o pyserial, sem avrdude. Depois de gravar, ele lê a memória de volta e confere com o arquivo.

**Protocolo serial**

A serial roda a 115200 baud, com uma linha de texto por comando. Dá para testar tudo pelo Serial Monitor.

| Comando | Efeito |
|---|---|
| `M <esq> <dir>` | PWM de cada motor, de −255 a 255 (positivo = frente) |
| `S` | Para os motores |
| `T <ms>` | Tempo de segurança: sem `M` nesse tempo, os motores param (padrão 2000 ms) |
| `J <base> <ombro> <cotovelo>` | Ângulos-alvo do braço |
| `G <0..100>` | Garra (0 = aberta, 100 = fechada) |
| `P <graus>` | Caçamba |
| `Q` | Pergunta as posições; responde `JUNTAS`, `GARRA` e `PA` |
| `E` / `Z` / `R <ms>` | Lê, zera ou envia periodicamente os encoders |
| `X` | Solta todos os servos |
| `V <0\|1>` | Liga ou desliga as respostas `OK` |
| `?` | Ajuda |

**Comportamento dos servos**

- **Ao ligar, nenhum servo se mexe.** O Mega lê da PCA9685, ou do último valor salvo na EEPROM, onde cada servo está. Cada servo só se move a partir do primeiro comando que o envolve.
- **Movimento suave.** Cada junta anda até o alvo com velocidade máxima limitada, então não há trancos.
- **Comunicação perdida.** Os motores param, mas os servos ficam na posição; cortar o sinal deixaria o braço cair.

### 5.2 Raspberry Pi

**Sistema:** Raspberry Pi OS. O `picamera2` já vem instalado nele.

**1. Copie os arquivos.** Os caminhos abaixo são os que o `robo.sh` espera.

| Arquivo do repositório | Destino no Pi |
|---|---|
| `pi/camera_pi.py` | `/home/puc/camera/camera_pi.py` |
| `pi/comandos_pi.py` | `/home/puc/comandos/comandos_pi.py` |
| `pi/agente_mqtt.py` | `/home/puc/comandos/agente_mqtt.py` |
| `comunicacao/competicao_mqtt.py` | `/home/puc/comandos/competicao_mqtt.py` |
| `pi/gravar_mega.py` | `/home/puc/comandos/gravar_mega.py` |
| `pi/robo.sh` | `/home/puc/rover-pi/robo.sh` |
| `pi/rover.service` | `/etc/systemd/system/rover.service` |

**2. Crie o ambiente da ponte de comandos e do agente MQTT:**

```bash
cd ~/comandos
python3 -m venv .venv
.venv/bin/pip install pyserial websockets paho-mqtt
```

**3. Senha do MQTT.** Grave a senha da equipe no broker da competição em `/home/puc/senha_mqtt.txt`. O agente lê a senha desse arquivo. **Não versione esse arquivo.**

**4. Ative a inicialização automática:**

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now rover
```

A partir daí, ao ligar, o Pi sobe sozinho três programas:

- **câmera** (`camera_pi.py`): vídeo H.264 de 640×480 a 20 quadros/s e 400 kbit/s, por UDP para o PC na porta 5000. Também serve fotos em resolução cheia (3280×2464) por HTTP, na porta 8090;
- **ponte de comandos** (`comandos_pi.py`): recebe o WebSocket do PC na porta 8765 e escreve na serial do Mega. Se ficar 1 s sem comando, manda `S`;
- **agente MQTT** (`agente_mqtt.py`): publica `rover/rover01/status = online` no servidor da competição e deixa `offline` como *Last Will*. Se o Pi desligar ou cair da rede, o próprio broker avisa que o robô saiu.

**5. Configure o Wi-Fi da arena.** O Pi 3 só enxerga redes de 2,4 GHz. Cadastre a rede, dê prioridade a ela e desligue a economia de energia do Wi-Fi, que fazia o vídeo travar:

```bash
sudo nmcli con mod ARENA-5G connection.autoconnect yes connection.autoconnect-priority 10 802-11-wireless.powersave 2
```

### 5.3 Estação de controle (PC)

**Instalação** (Windows, Python 3.11):

```powershell
python -m venv .venv-base
.venv-base\Scripts\python.exe -m pip install -r requirements.txt
```

**Arquivos antes de rodar:**

- crie `senha_mqtt.txt` na raiz do repositório, com a senha da equipe no broker da competição. O arquivo está no `.gitignore`;
- o PC precisa ter **acesso SSH por chave** ao Pi (usuário `puc`), para o script da arena ajustar o robô sozinho.

**Na arena, um comando sobe tudo:**

```powershell
powershell -ExecutionPolicy Bypass -File interface\ir_para_arena.ps1
```

Esse comando roda o vigia `interface/arena_sempre.py`, que fica em laço até Ctrl+C:

1. Põe o PC na rede **ARENA-5G** e o devolve a ela se o Windows trocar de rede sozinho.
2. Roda o `interface/iniciar_arena.py`, que:
   - acha na rede o IP do Raspberry Pi (pelo nome `roboticat3`, via SSH) e o do servidor da competição;
   - no Pi, aponta o vídeo para este PC e o MQTT para o servidor, ajustando o `robo.sh`;
   - sobe a interface com o YOLO, as AprilTags, a telemetria oficial e o vídeo para o juiz.
3. Religa a interface se ela cair ou se o IP do PC mudar.
4. Guarda tudo o que acontece em `interface/arena_sempre.log`.

A interface abre em **http://localhost:8080**.

**Sem a arena** (por exemplo, no laboratório), suba o servidor à mão:

```powershell
.venv-base\Scripts\python.exe interface\servidor.py `
  --video "Raspberry Pi (frontal)=udp://0.0.0.0:5000" `
  --yolo pesos\pesos_picamera_yolo26_s.pt `
  --pi-ws ws://<IP_DO_PI>:8765
```

**Opções úteis do `servidor.py`**

| Opção | Efeito |
|---|---|
| `--competicao <IP>` | Liga a telemetria oficial (MQTT) |
| `--publicar-video 0` | Manda o vídeo com as caixas do YOLO por WHIP |
| `--envio-auto` | Manda as detecções sozinho |
| `--autonomia sim` | Máquina de estados numa arena simulada |
| `--serial COM5` | Teste de bancada com o Mega direto na USB do PC, sem o Pi (só as rodas) |

### 5.4 Operação: controle de Xbox e interface

Ligue o controle de Xbox ao PC por USB ou Bluetooth. O navegador lê o controle pela API de Gamepad.

| Botão | Ação |
|---|---|
| **Menu** | Alterna entre Manual e Autônomo |
| **B** | Para o robô (parada de emergência por software) |
| **View** | Alterna o modo manual entre carrinho e garra |

**Modo carrinho**

| Comando | Ação |
|---|---|
| RT | Frente |
| LT | Ré |
| Analógico esquerdo ←→ | Gira |

**Modo garra**

| Comando | Ação |
|---|---|
| Setas ←→ | Base do braço |
| Analógico esquerdo ↑↓ | Ombro |
| Analógico direito ↑↓ | Cotovelo |
| RT / LT | Fecha / abre a garra |
| RB / LB | Desce / sobe a caçamba |
| A | Recolhe o braço |

**Como o braço responde**

- O ombro e o cotovelo usam uma **âncora relativa**: o analógico move a junta a partir de onde ela parou, com velocidade limitada. Ao soltar o analógico, a junta fica onde está.
- Ao entrar no modo Manual, o braço vai devagar a uma **posição de coleta** gravada em `config/controle.json` → `posicao_manual`.

**Na tela da interface:**

- o vídeo do robô, com as caixas do YOLO e as AprilTags (id, distância e ângulo);
- a câmera da arena;
- o desenho do braço com os ângulos reais;
- o estado da ligação com o Pi, com o Arduino e com o servidor;
- as detecções já enviadas;
- os botões **Seguir AprilTag** e **Artefato coletado → base**;
- o atalho **F**, que tira uma foto em resolução cheia.

**Limites de velocidade.** Em `config/controle.json` → `velocidade_max`, o manual vai até 50% do PWM. O autônomo vai até 30% na reta e 45% no giro.

### 5.5 Câmera e visão computacional

**Câmera.** A Raspberry Pi Camera v2 (IMX219) é ligada no conector CSI do Pi.

- Ela foi montada de cabeça para baixo, então `camera_pi.py --rotacao 180` gira a imagem no próprio sensor. No PC, `config/autonomia.json` → `camera.rotacao_deg = 180` corrige o centro óptico.
- **Cor na arena escura.** Sob a luz da arena, o balanço de branco automático deixava a imagem **roxa**. Use ganhos de cor fixos (no `robo.sh`, `CAM_COR`):

| Opção | Efeito |
|---|---|
| `--ganhos-cor 1.0,1.0` | Desliga o balanço automático e fixa os ganhos de vermelho e azul. **Foi o que resolveu** |
| `--awb indoor` | Outro modo de balanço automático |
| `--saturacao 0` | Imagem em tons de cinza |

**Calibração** (`visao/calibrar_camera.py`)

- Método de Zhang, com um tabuleiro de 5×8 cantos internos fotografado pela própria câmera (`fotos/calibracao/`).
- Erro RMS de 1,87 px; campo de visão de 65,7° × 51,6°.
- O resultado está em `visao/calibracao_camera.json` e é usado na pose das AprilTags.
- Para recalibrar, tire novas fotos com a tecla F da interface e rode:

```powershell
.venv-base\Scripts\python.exe visao\calibrar_camera.py
```

**AprilTags** (`visao/apriltags.py`)

- Família **tag25h9**, lado de **4 cm** (`config/autonomia.json` → `tags`).
- Cada artefato tem a sua tag. A área de descarga é a **tag 0**.
- O detector (`pupil-apriltags`) roda no PC e dá, para cada tag, a distância e o ângulo em relação ao robô.

**YOLO** (`pesos/pesos_picamera_yolo26_s.pt`)

- **Treino:** YOLO26 Small (Ultralytics), treinado no Roboflow com **323 fotos da própria Pi Camera v2**, entrada 640×640. As fotos foram tiradas com a tecla F, e a base delas está em `fotos/artefatos/`.
- **Classes**, em `config/artefatos_contrato.json`:
  - `anel_com_base`;
  - `corpo_estreitado`;
  - `anel_haste_base`;
  - `pino_haste_base`;
  - `placa_oval_furada`;
  - `icosaedro_d20`.
- **Resultado:** mAP@50 de 96,4% no conjunto de teste e 4 a 7 inferências/s no PC.
- **Por que no PC:** no Raspberry Pi 3, o YOLO rodou a cerca de 0,6 quadro/s, lento demais.
- **Para retreinar:** exporte o dataset do Roboflow no formato YOLO e rode `yolo detect train model=yolo26s.pt data=data.yaml imgsz=640`. Depois copie o `best.pt` para `pesos/`.

### 5.6 Controle e autonomia

O operador alterna entre os modos pelo botão Menu. **Operador e autonomia nunca comandam as rodas ao mesmo tempo.**

**Seguir AprilTag** (botão da interface, modo Autônomo)

É o comportamento usado na prova. O código está em `interface/servidor.py` → `SeguidorTags` e em `autonomia/comportamentos.py`.

```mermaid
stateDiagram-v2
    [*] --> Busca: Autônomo + Seguir AprilTag
    Busca --> Aproximacao: tag à vista
    Aproximacao --> Busca: tag perdida
    Aproximacao --> Chegou: distância ≤ 15 cm
    Chegou --> Manual: operador aperta Menu
    Manual --> Retorno: botão "Artefato coletado → base"
    Retorno --> Descarga: tag 0 a 25 cm
    Descarga --> Manual: operador solta o artefato
```

1. **Busca** (sem tag à vista):
   - o robô dá uma volta em 16 passos curtos (gira 0,2 s, para 0,5 s), para a câmera ver sem borrão;
   - se não achar nada, anda 2,5 s em curva suave, desviando de artefatos que o YOLO vê bem à frente, para não empurrá-los;
   - depois faz giros parciais, alternando o lado.
2. **Aproximação**: dois controladores PID agem juntos.
   - Um controla o **ângulo** da tag e gira o robô (kp 0,7, kd 0,08). Com a tag a menos de ±4° do centro, o robô não gira; isso evita zigue-zague com o atraso do vídeo.
   - O outro controla a **distância** e faz o robô andar (kp 0,5, ki 0,05, kd 0,05). O robô só avança quando está alinhado.
   - O PID só é recalculado a cada imagem nova. Uma rampa suaviza arranques e freadas.
3. **Chegada**: o robô para a **15 cm** da tag e avisa o operador para passar para o Manual.
4. **Retorno**: depois da coleta, o botão **Artefato coletado → base** faz o robô procurar e ir até a **tag 0**, mais devagar.

Todos os ganhos e tempos estão em `config/autonomia.json` → `seguir_tag`.

**Máquina de estados completa** (`autonomia/fsm.py`, opcional, `--autonomia sim|real`)

Implementa os seis estados do contrato, com escolha do próximo alvo por pontos e distância e confirmação da classe pelo YOLO. Foi validada no simulador da arena: 7 objetos em 4 minutos simulados. Não foi usada na prova, porque depende de odometria confiável.

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> BUSCA: Autônomo
    BUSCA --> NAVEGACAO: alvo escolhido e tag à vista
    NAVEGACAO --> BUSCA_ARTEFATO: tag a menos de 50 cm
    NAVEGACAO --> BUSCA: tag perdida por mais de 3 s
    BUSCA_ARTEFATO --> ARTEFATO_ENCONTRADO: parado a 18 cm, alinhado
    ARTEFATO_ENCONTRADO --> COLETA: classe confirmada pelo YOLO → Manual
    COLETA --> BUSCA: objeto preso, alvo vira a descarga
```

**Segurança.** São três *watchdogs* independentes; cada um para o robô sozinho:

| Onde | Condição | Ação |
|---|---|---|
| Navegador | 0,5 s sem ler o controle, ou controle desconectado | Comando "parado" |
| Raspberry Pi | 1 s sem comando, ou PC desconectado | Manda `S` ao Mega |
| Arduino | Sem `M` dentro do tempo `T` | Para os motores |

O botão **B** para o robô a qualquer momento.

### 5.7 Telemetria para o servidor da competição

A interface publica no broker do servidor da competição, nos tópicos `rover/rover01/`, como pede o contrato:

| Tópico | Quem publica | Conteúdo |
|---|---|---|
| `status` | Agente no Pi | `online` / `offline` (Last Will) |
| `mode` | Interface | `MANUAL` ou `AUTONOMO`, a cada troca |
| `state` | Interface | `BUSCA`, `NAVEGACAO`, `ARTEFATO_ENCONTRADO`, `COLETA` ou `IDLE` |
| `detection` | Interface | `{"artifact", "conf"}`, uma vez por artefato |

**Quando uma detecção é enviada.** Só depois de 5 inferências seguidas da mesma classe com confiança de pelo menos 0,6. Isso evita mandar falsos positivos ao juiz.

**Vídeo.** O vídeo do robô vai ao servidor por WHIP, com as caixas do YOLO desenhadas. A câmera da arena chega à interface por WHEP.

### 5.8 Testes

```powershell
.venv-base\Scripts\python.exe -m pytest -q
```

Os 57 testes cobrem os PIDs, a busca, a conversão para as rodas, a máquina de estados, a escolha de alvo e a pose das AprilTags. Nenhum deles precisa do robô.

---

## 6. Equipe

| Integrante | Área |
|---|---|
| Guilherme Melo Gratz | Visão computacional |
| João Gabriel Gralha Quirino de Souza | Mecânica e modelagem 3D |
| Luciana Lorena Freitas | Eletrônica e alimentação |
| Pedro Augusto Villarinho | Comunicação, software e integração |

Parte do software foi desenvolvida com auxílio de IA (Claude), com o conhecimento do professor.
