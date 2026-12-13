# Pesos do YOLO

`pesos_picamera_yolo26_s.pt` é o modelo usado no robô: YOLO26 Small treinado no Roboflow
(projeto "Artefatos PiCamera") com 323 fotos da própria Pi Camera v2 do robô, entrada 640×640,
seis classes (ver `config/artefatos_contrato.json`).

| Modelo | mAP@50 (teste) | Tamanho |
|---|---|---|
| YOLO26 Nano | 87,1% | 5 MB |
| **YOLO26 Small (este)** | **96,4%** | 20 MB |
| YOLO26 Medium | 96,6% | 44 MB |

O Small ficou porque tem quase o mesmo mAP do Medium com menos da metade do tamanho e roda a
4–7 inferências/s no PC. Uso: `python interface/servidor.py ... --yolo pesos/pesos_picamera_yolo26_s.pt`.
