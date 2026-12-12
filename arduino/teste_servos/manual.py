"""Teste manual dos servos pelo teclado (Windows), com o sketch teste_servos no Mega.

Uso (na pasta Projeto):
    .venv-base\\Scripts\\python.exe arduino\\teste_servos\\manual.py [COM5]

Ao abrir, NENHUM servo se mexe: o programa lê do Mega a posição em que cada
servo está e começa dali.

Teclas:
    0..9        escolhe o servo (canal da PCA)
    <- ->       anda 5 graus        seta p/ cima / baixo: anda 1 grau
    m           vai para 90 (meio)
    g           digita um ângulo
    v           varre 45..135 (qualquer tecla para onde estiver)
    + -         velocidade mais rápida / mais lenta
    p           mostra a posição de todos os servos
    espaço      solta o servo (sem força)     x: solta todos
    q           sai (os servos ficam onde estão)
"""
import msvcrt
import sys
import threading
import time

import serial

porta = sys.argv[1] if len(sys.argv) > 1 else "COM5"
s = serial.Serial(porta, 115200, timeout=0.2)
time.sleep(2.5)  # o Mega reinicia ao abrir a porta (a PCA continua segurando os servos)

canal = 0
angulo = {}         # canal -> ângulo atual (sem chave = solto)
salvo = {}          # canal -> último ângulo salvo na EEPROM (canais soltos)
velocidade = 90     # graus/s
varrendo = False
anotacoes = {}      # canal -> (min, max) vistos, para anotar a calibração


def enviar(texto):
    s.write((texto + "\n").encode())


def tratar_pos(linha):
    """POS <canal> <graus> <us>  ou  POS <canal> solto <salvo|->"""
    partes = linha.split()
    c = int(partes[1])
    if partes[2] == "solto":
        angulo.pop(c, None)
        if partes[3] != "-":
            salvo[c] = int(partes[3])
    else:
        angulo[c] = int(partes[2])


def ler_posicoes():
    """Pede Q ao Mega e espera as 16 linhas POS (antes de ligar o leitor)."""
    s.reset_input_buffer()
    enviar("Q")
    vistas, fim = 0, time.time() + 3
    while vistas < 16 and time.time() < fim:
        linha = s.readline().decode(errors="replace").strip()
        if linha.startswith("POS "):
            tratar_pos(linha)
            vistas += 1
        elif linha.startswith(("ERRO", "AVISO")):
            print("  Mega: " + linha)
    return vistas == 16


def mostrar_posicoes():
    print("\n  Posição atual dos servos:")
    for c in sorted(set(range(5)) | set(angulo)):
        if c in angulo:
            print(f"    servo {c}: {angulo[c]:3d} graus ({500 + angulo[c] * 2000 // 180} us)")
        elif c in salvo:
            print(f"    servo {c}: solto (último ângulo salvo: {salvo[c]} graus)")
        else:
            print(f"    servo {c}: solto (posição desconhecida)")
    print()


def leitor():
    while s.is_open:
        try:
            linha = s.readline().decode(errors="replace").strip()
        except Exception:
            return
        if linha.startswith("POS "):
            tratar_pos(linha)
        elif linha.startswith(("ERRO", "AVISO", "I2C", "(canal")):
            print("\r\n  Mega: " + linha)


def estado():
    a = angulo.get(canal)
    if a is not None:
        pos = f"{a:3d} graus ({500 + a * 2000 // 180} us)"
    elif canal in salvo:
        pos = f"solto (último salvo {salvo[canal]})"
    else:
        pos = "solto"
    faixa = anotacoes.get(canal)
    faixa = f"  já foi de {faixa[0]} a {faixa[1]}" if faixa else ""
    extra = "  [varrendo]" if varrendo else ""
    print(f"\r  servo {canal}: {pos}  vel {velocidade} g/s{faixa}{extra}" + " " * 10, end="", flush=True)


def base():
    """Ângulo de onde o servo parte: o atual, o último salvo ou 90."""
    return angulo.get(canal, salvo.get(canal, 90))


def ir(a):
    a = max(0, min(180, a))
    if canal not in angulo and canal not in salvo:
        print(f"\r\n  (servo {canal} estava solto e sem posição salva: vai direto para {a})")
    angulo[canal] = a
    lo, hi = anotacoes.get(canal, (a, a))
    anotacoes[canal] = (min(lo, a), max(hi, a))
    enviar(f"A {a}")


print(__doc__.split("Teclas:")[1])
if not ler_posicoes():
    print("  ERRO: o Mega não mandou as posições. O sketch teste_servos está gravado?")
mostrar_posicoes()
threading.Thread(target=leitor, daemon=True).start()
enviar(f"R {velocidade}")
enviar(f"C {canal}")
time.sleep(0.3)
estado()

try:
    while True:
        k = msvcrt.getwch()
        if k in ("\x00", "\xe0"):
            k = {"K": "esq", "M": "dir", "H": "cima", "P": "baixo"}.get(msvcrt.getwch(), "")
        if varrendo and k:
            varrendo = False
            enviar("+ 0")  # para a varredura onde estiver
            enviar("Q")    # e atualiza a posição
            time.sleep(0.3)
            estado()
            continue
        if k == "q":
            break
        elif k.isdigit():
            canal = int(k)
            enviar(f"C {canal}")
        elif k in ("esq", "dir", "cima", "baixo"):
            passo = {"esq": -5, "dir": 5, "baixo": -1, "cima": 1}[k]
            ir(base() + passo)
        elif k == "m":
            ir(90)
        elif k == "g":
            try:
                ir(int(input("\r\n  ângulo (0..180): ")))
            except ValueError:
                print("  número inválido")
        elif k == "v":
            if canal not in angulo:
                ir(base())
                time.sleep(0.5)
            enviar("V 45 135")
            varrendo = True
            lo, hi = anotacoes.get(canal, (45, 135))
            anotacoes[canal] = (min(lo, 45), max(hi, 135))
        elif k in ("+", "="):
            velocidade = min(600, velocidade * 2)
            enviar(f"R {velocidade}")
        elif k == "-":
            velocidade = max(10, velocidade // 2)
            enviar(f"R {velocidade}")
        elif k == "p":
            enviar("Q")
            time.sleep(0.3)
            mostrar_posicoes()
        elif k == " ":
            enviar("S")
            enviar("Q")  # atualiza o último ângulo salvo
            angulo.pop(canal, None)
            time.sleep(0.2)
        elif k == "x":
            enviar("X")
            enviar("Q")
            angulo.clear()
            time.sleep(0.2)
        estado()
finally:
    s.close()
    print("\n\nSaiu sem mexer nos servos (continuam onde estão).")
    print("Faixas usadas (anotem para a calibração, M4):")
    for c in sorted(anotacoes):
        print(f"  servo {c}: {anotacoes[c][0]} a {anotacoes[c][1]} graus")
