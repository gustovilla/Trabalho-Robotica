# Pesos do YOLO — Pi Camera v2

Modelos treinados no Roboflow (projeto "Artefatos PiCamera") com as 323 fotos da **Pi Camera v2**.
As 6 classes estão em `config/artefatos_contrato.json`. Entrada de 640×640.

| Arquivo | Modelo | mAP@50 (teste) | Tamanho |
|---|---|---|---|
| `pesos_picamera_yolo26_n.pt` | YOLO26 Nano | 87,1% | 5 MB |
| `pesos_picamera_yolo26_s.pt` | YOLO26 Small | 96,4% | 20 MB |
| `pesos_picamera_yolo26_m.pt` | YOLO26 Medium | 96,6% | 44 MB |

O `weights_yolo_s.pt` na raiz do repositório é o modelo **antigo**, da câmera anterior.

O quarto modelo, RF-DETR NAS (mAP@50 85,0%), não tem pesos para baixar. A licença dele é a
PML-1.0 do Roboflow, e ele só roda pela API do Roboflow ou pelo Roboflow Inference.

Uso na interface:

```bash
python interface/servidor.py ... --yolo pesos/pesos_picamera_yolo26_s.pt
```
