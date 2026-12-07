# Pendências do RoboCatch

Situação em **01/12/2026**. Este arquivo se baseia em três fontes:

- o enunciado e as regras do jogo (`PreProjeto_RegrasDoJogo_Projeto Robótica.pdf`);
- o relatório pós-pré-projeto (out/2026);
- o que já existe no repositório.

Marque os itens com `[x]` quando forem concluídos e mantenha este arquivo atualizado nos commits.

## Como ler

| Nível | Significado | Exemplo |
|---|---|---|
| 🔴 **P0, crítico** | Sem ele o robô não faz a prova. Bloqueia outras tarefas. | Firmware gravado, braço montado, aproximação autônoma |
| 🟠 **P1, importante** | Necessário para pontuar bem ou com segurança. | Retorno autônomo (pontos em dobro), bateria real na telemetria |
| 🟢 **P2, melhoria** | Deixa o sistema melhor, mas dá para competir sem ele. | Checksum na serial, README, testes de latência |

Responsáveis, conforme o relatório:

| Área | Responsável |
|---|---|
| Mecânica | João |
| Eletrônica | Luciana |
| Visão | Guilherme |
| Comunicação | Pedro |
| Controle e autonomia | todos (sugestão: Pedro e Guilherme) |

---

## 1. Visão geral: o que existe e o que falta

```mermaid
flowchart LR
    subgraph GS["Ground station (PC)"]
        XBOX["Controle Xbox"]:::feito
        UI["Interface web<br/>vídeo, telemetria, braço, arena"]:::feito
        YOLO["YOLO s no PC<br/>(falsos positivos)"]:::parcial
        DIST["Distância e posição<br/>do objeto no chão"]:::falta
        ZONA["Detecção da<br/>área verde"]:::falta
    end

    subgraph PROF["Servidor do professor"]
        MQTT["MQTT do contrato<br/>status, state, mode, detection"]:::feito
        WHIP["Vídeo WHIP e<br/>câmera da arena WHEP"]:::feito
    end

    subgraph PI["Raspberry Pi 3"]
        CAM["camera_pi.py<br/>Pi Camera v2"]:::feito
        CMD["comandos_pi.py<br/>WebSocket para serial"]:::feito
        FSM["Máquina de estados<br/>e autonomia"]:::falta
        BOOT["Serviços no boot"]:::parcial
    end

    subgraph MEGA["Arduino Mega"]
        FW["rover_mega.ino<br/>(não gravado)"]:::parcial
        PIRODA["PI de velocidade<br/>das rodas"]:::falta
        SENS["ToF, MPU-6050,<br/>INA226"]:::falta
    end

    subgraph HW["Hardware"]
        BRACO["Braço impresso<br/>e ferramentas"]:::falta
        ENERG["Bateria, buck,<br/>fusível, E-stop"]:::falta
        MOT["Motores e<br/>encoders"]:::parcial
    end

    XBOX --> UI
    CAM -- "vídeo UDP ~90 ms" --> UI
    UI --> YOLO --> DIST
    UI -- "WebSocket 20 Hz" --> CMD
    CMD -- "serial" --> FW
    FW --> MOT
    FW --> BRACO
    UI --> MQTT
    UI --> WHIP
    DIST -. "ainda não volta ao Pi" .-> FSM
    FSM -.-> CMD
    SENS -.-> FW
    ENERG -.-> MEGA

    classDef feito fill:#c8e6c9,stroke:#2e7d32,color:#1b5e20
    classDef parcial fill:#fff3c4,stroke:#f9a825,color:#6d4c00
    classDef falta fill:#ffcdd2,stroke:#c62828,color:#7f0000
```

Legenda das cores: **verde** = funcionando, **amarelo** = existe mas incompleto ou sem teste, **vermelho** = ainda não existe.

### Já está pronto

- [x] Vídeo da Pi Camera v2 no PC, com cerca de 90 ms de atraso (UDP 5000, decodificação com PyAV).
- [x] Fotos em resolução cheia, com o atalho F.
- [x] Calibração intrínseca da câmera (`visao/calibracao_camera.json`).
- [x] YOLO `weights_yolo_s.pt` rodando no PC, com as detecções desenhadas na interface. Também foi convertido para NCNN, que no Pi 3 é lento demais.
- [x] Interface web com:
  - vários vídeos;
  - telemetria simulada;
  - desenho do braço;
  - arena simulada;
  - fotos.
- [x] Conexão com o servidor do professor:
  - MQTT do contrato com Last Will;
  - vídeo por WHIP, com cerca de 145 ms de atraso;
  - câmera da arena por WHEP;
  - envio de detecções.
- [x] Controle de Xbox:
  - modo carrinho e modo garra;
  - cinemática direta suave;
  - base nas setas;
  - Menu alterna entre Manual e Autônomo;
  - parada por B, por desconexão e por tempo (dead-man de 0,5 s).
- [x] `comandos_pi.py` recebe os comandos no Pi e tem o watchdog que manda `S`.
- [x] Firmware `rover_mega.ino`, já compilado. Tem motores, encoders e servos na PCA9685, com os comandos J, G, F, Q e V.

---

## 2. O relatório ficou diferente do robô real

O relatório final e a apresentação precisam ser atualizados. Hoje o relatório descreve um robô diferente do que está sendo montado.

| Item | Relatório | O que está sendo feito | Ação |
|---|---|---|---|
| Computador de bordo | Raspberry Pi 5 com YOLO26 Nano | **Raspberry Pi 3**. O YOLO roda no PC, porque no Pi 3 dava cerca de 0,6 FPS. | Atualizar seções 1.4, 5.1 e 6 |
| Câmera | Webcam Trust 16428 (USB) | **Pi Camera v2** (IMX219, CSI), com foco fixo | Atualizar a seção 5.2 |
| Base do braço | NEMA 17 com DRV8825 e home | **Servo MG996R** na PCA9685 | Atualizar as seções 3, 4 e 7.5. Rever o torque da base. |
| Driver de tração | Cytron MDD3A | **L298N**, conforme o código da equipe | Confirmar com a Luciana |
| Bateria | LiPo 3S com BMS externo | LiPo 3S **sem BMS**. Proteção por fusível, chave geral, E-stop e monitoramento de tensão. | Atualizar as seções 4.7 e 8.7 |
| Comandos PC → Pi | MQTT | **WebSocket** com o estado completo a 20 Hz. O MQTT fica só com a telemetria do contrato. | Atualizar a seção 6 |
| Serial Pi ↔ Mega | Quadro com CRC, sequência e heartbeat | Linhas de texto (`M`, `J`, `G`…). O `M` a 20 Hz faz o papel de heartbeat. | Decidir se precisa de checksum (item C5) |
| Gamepad | Analógico direito horizontal gira a base | A base gira nas **setas** | Atualizar a tabela da seção 6.1 |

---

## 3. Pendências por área

### 3.1 Mecânica (João)

| # | Nível | Tarefa | Pronto quando | Depende de |
|---|---|---|---|---|
| M1 | 🔴 P0 | Imprimir e montar o braço: elos de 17 + 16 cm, base giratória e suportes dos MG996R | O braço está montado no chassi e se move à mão sem folga | — |
| M2 | 🔴 P0 | Fazer as ferramentas com encaixe rápido: pinça 1, pinça 2 e vassoura. Fazer também a caçamba frontal dos icosaedros. | A troca à mão leva menos de 15 s, com o robô parado | M1 |
| M3 | 🔴 P0 | Fazer o suporte da Pi Camera v2 na frente, com inclinação ajustável e a pinça visível | O operador enxerga a pinça e o chão à frente | — |
| M4 | 🔴 P0 | Medir os ângulos reais de cada servo: limites, posição recolhida, garra aberta e fechada | As tabelas `ServoCfg` do firmware e `config/controle.json` estão preenchidas | M1, E2 |
| M5 | 🟠 P1 | Verificar o torque do ombro e do cotovelo com as massas reais dos elos e da ferramenta (seção 3.4) | O braço segura 100 g na pior posição sem tremer | M1 |
| M6 | 🟠 P1 | Pôr os apoios passivos (rodízio) e testar a estabilidade com o braço esticado | O robô não tomba nem empina | M1 |

### 3.2 Eletrônica (Luciana)

| # | Nível | Tarefa | Pronto quando | Depende de |
|---|---|---|---|---|
| E1 | 🔴 P0 | **Gravar `rover_mega` no Mega** (instruções na seção 5) | `?` e `Q` respondem no Serial Monitor | — |
| E2 | 🔴 P0 | Ligar a PCA9685 ao Mega: SDA 20, SCL 21, VCC 5 V. Ligar o V+ a uma fonte de 6 V separada para os servos. Ligar o GND de tudo junto. | `J 90 90 90` move os servos, e o Mega não reinicia quando os servos se movem | E1 |
| E3 | 🔴 P0 | Montar a alimentação na bateria LiPo 3S: fusível e chave geral; buck de 5 V e 3 A para o Pi 3; buck de 6 V e pelo menos 5 A para os MG996R; ramal para os motores | O Pi não reinicia com os motores e o braço em movimento | — |
| E4 | 🔴 P0 | Instalar um **E-stop físico** que não dependa de Wi-Fi nem de software | Apertar o botão corta os motores e os servos | E3 |
| E5 | 🟠 P1 | Ligar o INA226 para medir a tensão e a corrente da bateria. **Atenção:** o endereço I2C padrão do INA226 é 0x40, o mesmo da PCA9685. Mude o endereço pelos pinos A0 e A1. | Tensão real no tópico `battery` do professor e alarme de tensão baixa (não há BMS) | E2 |
| E6 | 🟠 P1 | Ligar o ToF VL53L1X (endereço 0x29) na frente e o MPU-6050 (0x68) no barramento I2C do Mega | O firmware responde com a distância e o giro em uma linha da serial | E2 |
| E7 | 🟠 P1 | Medir o consumo em um ciclo de 4 minutos | Planilha com a autonomia real. A meta é pelo menos 15 min. | E3, E5 |

### 3.3 Visão (Guilherme)

| # | Nível | Tarefa | Pronto quando | Depende de |
|---|---|---|---|---|
| V1 | 🔴 P0 | Retreinar o YOLO com fotos da **Pi Camera v2 na arena**, incluindo imagens de fundo sem objetos | Quase nenhum falso positivo no chão e nas paredes laranja. Definir um limiar de confiança por classe. | M3 |
| V2 | 🔴 P0 | Estimar a **posição do objeto no chão** (distância e ângulo em relação ao robô). Usar a base da caixa, a calibração intrínseca e a altura e inclinação da câmera, que é a calibração extrínseca. | Erro menor que 3 cm a 50 cm de distância | V1, M3 |
| V3 | 🟠 P1 | Detectar a **área de resgate verde** (fita) por cor (HSV) | Direção e distância da zona a partir de qualquer ponto da arena | M3 |
| V4 | 🟠 P1 | Perguntar ao professor se há AprilTags e se a câmera da arena pode ser usada para localizar o robô | Resposta registrada na seção 6 | — |
| V5 | 🟢 P2 | Identificar a ferramenta certa para cada classe (pinça 1, pinça 2 ou vassoura) e mostrar a sugestão na interface | A interface sugere a ferramenta quando o objeto é detectado | V1 |

### 3.4 Comunicação (Pedro)

| # | Nível | Tarefa | Pronto quando | Depende de |
|---|---|---|---|---|
| C1 | 🔴 P0 | Teste de ponta a ponta Xbox → PC → Pi → Mega, com as rodas no ar | Motores e servos obedecem; ao soltar o controle ou desligar o Wi-Fi, o robô para em menos de 0,5 s | E1, E2 |
| C2 | 🔴 P0 | Fazer `camera_pi.py` e `comandos_pi.py` subirem no boot (systemd ou `robo.sh`). Remover os serviços duplicados (rover, rover-video, rover-agente). Corrigir o IP antigo 192.168.3.2 no `robo.sh`. | Liga o Pi e em 30 s já há vídeo e comandos, sem SSH | — |
| C3 | 🔴 P0 | **Devolver ao Pi o resultado da visão** (classe, confiança, distância, ângulo) pelo mesmo WebSocket. Foi o que a equipe decidiu: a visão roda no PC e o resultado volta "mastigado" ao Pi. | O Pi recebe as detecções a 10 Hz ou mais e com o horário de cada uma | V2 |
| C4 | 🟠 P1 | Trocar a telemetria simulada pela real: `state` e `mode` vindos da máquina de estados do Pi, `battery` do INA226, encoders e juntas do Mega | O painel do professor mostra dados reais | A1, E5 |
| C5 | 🟢 P2 | Pôr checksum na serial, como o relatório sugere, ou justificar no relatório por que não é necessário | Decisão registrada | C1 |
| C6 | 🟢 P2 | Medir a latência do comando de ida e volta Pi → PC → Pi. Liberar o firewall do Windows só para o IP do Pi. | Número no relatório | — |
| C7 | 🟢 P2 | Escrever o README do repositório: como subir a interface, o Pi e o firmware | Outra pessoa da equipe consegue subir tudo sozinha | C2 |
| C8 | 🟢 P2 | Tirar do git o `ip raspberry.txt`, que contém a senha do Pi | Arquivo no `.gitignore`. Trocar a senha do Pi se o repositório for público. | — |

### 3.5 Controle e autonomia (todos)

Esta é a parte que as regras exigem e que ainda não começou. Ela concentra o maior risco do projeto.

| # | Nível | Tarefa | Pronto quando | Depende de |
|---|---|---|---|---|
| A1 | 🔴 P0 | Programar a **máquina de estados no Pi** com os estados do contrato do professor. O modo Manual ou Autônomo vem do Menu do controle. O Pi garante que o operador e a autonomia nunca comandam os motores ao mesmo tempo. | Os estados aparecem no MQTT e as transições são registradas | C3 |
| A2 | 🔴 P0 | **Controle PI de velocidade das rodas** no Mega, a partir dos encoders (720 contagens por volta). Hoje o `M` é PWM em malha aberta. | O robô anda 1 m reto com erro menor que 5 cm | E1 |
| A3 | 🔴 P0 | **Aproximação autônoma**: centralizar o objeto na imagem (controle P) e avançar devagar até a distância de coleta, **sem encostar**, porque objeto empurrado não pontua | Dez aproximações seguidas sem tocar no objeto | V2, A2 |
| A4 | 🟠 P1 | Odometria: encoders e MPU-6050, com o raio da roda e a bitola calibrados | Erro menor que 10 cm após uma volta de 2 m | A2, E6 |
| A5 | 🟠 P1 | **Retorno autônomo à área verde** segurando o objeto, o que dobra os pontos | Entra na zona sozinho em 7 de 10 tentativas | V3, A4 |
| A6 | 🟠 P1 | Padrão de busca em zigue-zague, com faixas definidas pelo campo de visão real e desvio das paredes | Cobre a arena 2 × 2 m em menos de 60 s | A4 |
| A7 | 🟢 P2 | Escolher o próximo alvo pelos pontos em relação à distância. O icosaedro vale 16 (4 cada) e a barra com furo vale 8. | Ordem de coleta definida automaticamente | V2 |

Proposta de máquina de estados, com os nomes do contrato. **O significado exato de cada estado precisa ser confirmado com o professor.**

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> BUSCA: Menu = Autônomo e auto-teste ok
    BUSCA --> BUSCA_ARTEFATO: objeto detectado de forma estável
    BUSCA_ARTEFATO --> ARTEFATO_ENCONTRADO: alinhado e na distância de coleta, parado
    BUSCA_ARTEFATO --> BUSCA: alvo perdido
    ARTEFATO_ENCONTRADO --> COLETA: operador assume (Manual)
    COLETA --> IDLE: troca de ferramenta (robô totalmente parado)
    IDLE --> COLETA: ferramenta trocada
    COLETA --> NAVEGACAO: objeto preso, braço recolhido, Menu = Autônomo
    NAVEGACAO --> BUSCA: entrou na área verde (pontos em dobro)
    NAVEGACAO --> COLETA: perdeu a zona, operador pilota (pontos simples)
    BUSCA --> IDLE: B, E-stop ou perda de comunicação
    BUSCA_ARTEFATO --> IDLE: B, E-stop ou perda de comunicação
    NAVEGACAO --> IDLE: B, E-stop ou perda de comunicação
```

### 3.6 Documentação e entrega

| # | Nível | Tarefa | Depende de |
|---|---|---|---|
| D1 | 🔴 P0 | Atualizar o relatório final com o robô real (tabela da seção 2) | — |
| D2 | 🟠 P1 | Registrar no relatório as medições já feitas: latência do vídeo (90 ms local e 145 ms pelo servidor do professor), calibração da câmera e o FPS do YOLO no PC | — |
| D3 | 🟠 P1 | Gravar vídeos dos testes (C1, A3, A5) para a apresentação | os testes |

---

## 4. O que fazer a seguir

O caminho crítico passa pelo hardware e pela autonomia. A comunicação e a interface já estão à frente do resto.

```mermaid
flowchart TD
    E1["E1 gravar firmware"] --> C1["C1 teste ponta a ponta<br/>rodas no ar"]
    E2["E2 PCA9685 e servos"] --> C1
    E3["E3 alimentação e E-stop"] --> C1
    C1 --> A2["A2 PI das rodas"]
    M1["M1 braço montado"] --> M4["M4 calibrar servos"]
    E2 --> M4
    M3["M3 suporte da câmera"] --> V1["V1 retreinar YOLO"]
    V1 --> V2["V2 distância no chão"]
    V2 --> C3["C3 visão volta ao Pi"]
    C3 --> A1["A1 máquina de estados"]
    A2 --> A3["A3 aproximação autônoma"]
    V2 --> A3
    A1 --> A3
    A3 --> PROVA(["Ensaio de prova<br/>4 min na arena"])
    M4 --> PROVA
    A3 --> A5["A5 retorno à área verde"]
    V3["V3 detectar área verde"] --> A5
    A5 --> PROVA

    classDef critico fill:#ffcdd2,stroke:#c62828,color:#7f0000
    class E1,E2,E3,C1,M1,M3,M4,V1,V2,C3,A1,A2,A3 critico
```

### Sugestão para as próximas duas semanas

1. **Esta semana, na bancada, sem arena:**
   - Luciana: E1, E2 e E3.
   - Pedro: C1 com as rodas no ar e C2 (serviços no boot).
   - João: M1 e M3.
   - Guilherme: coletar fotos da Pi Camera v2 na arena para o V1, assim que o suporte da câmera ficar pronto.
2. **Meta da semana:** o robô liga sozinho, transmite vídeo e é pilotado pelo controle, com o braço respondendo. Isso já cobre a parte **manual** da prova.
3. **Semana seguinte:**
   - Guilherme: V2.
   - Pedro: C3.
   - Pedro e Guilherme: A2 e A1.
   - João: M4 com o braço montado.
4. **Primeira demonstração de autonomia (A3):** o robô encontra um objeto, para na frente dele sem encostar e passa para Manual. É o **requisito mínimo das regras**. Ele vem antes do retorno autônomo.
5. **Só depois:** o retorno à área verde (A5, V3), a odometria (A4) e a busca em zigue-zague (A6). Esses itens dão os pontos em dobro, mas não são obrigatórios.
6. **Ensaio geral:** três tentativas cronometradas de 4 minutos, com troca de ferramenta, para medir o tempo médio de coleta.

---

## 5. Gravar o firmware (E1)

Na pasta `Projeto`, com o Mega no USB. Troque `COM5` se a porta for outra:

```powershell
ferramentas\arduino-cli\arduino-cli.exe upload -p COM5 --fqbn arduino:avr:mega arduino\rover_mega
```

Também dá para gravar pela IDE do Arduino. Instale as bibliotecas **Encoder** e **Adafruit PWM Servo Driver Library** e escolha a placa **Arduino Mega 2560**. Para testar, abra o Serial Monitor a 115200 baud com "Newline" e mande `?`, `Q` e `J 90 90 90`.

---

## 6. Perguntas para o professor

- [ ] Qual é o significado exato de cada estado do contrato (`BUSCA`, `NAVEGACAO`, `BUSCA_ARTEFATO`, `ARTEFATO_ENCONTRADO`, `COLETA`)? Qual estado usar durante a troca de ferramenta?
- [ ] Haverá AprilTags nos objetos ou na área de resgate? Que família e que tamanho?
- [ ] A câmera da arena pode ser usada **pelo software** para localizar o robô, ou só pelo operador?
- [ ] Depois de uma intervenção manual, o robô ainda ganha os pontos em dobro se entrar sozinho na área verde?
- [ ] Qual é a data da prova e qual rede Wi-Fi será usada? Hoje tudo funciona na LabIoT; a rede Wi-Fi PUC não alcança o Pi.
- [ ] As classes enviadas em `detection` podem ser as nossas, ou precisam ser as do contrato (`hiperboloide`, `argola_pequena`…)?
