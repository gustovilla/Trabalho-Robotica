// =====================================================================
//  Teste de servos, um por um, pela PCA9685 (Arduino Mega)
//  Serve para achar os limites e posições de cada servo (pendência M4).
//  Depois do teste, grave de novo o rover_mega.
// =====================================================================
//  Ligação (igual ao rover_mega):
//    Mega 20 (SDA) -> SDA     Mega 21 (SCL) -> SCL
//    Mega 5V -> VCC (lógica)  Mega GND -> GND
//    Fonte 5-6 V dos servos -> borne V+ da PCA, GND da fonte no GND comum
//    (NÃO alimentar os servos pelo 5V do Mega)
//  Servos ligados nos canais 0 a 4 da PCA
// =====================================================================
//  Comandos (115200 baud, uma linha por comando):
//    C <0..15>     escolhe o canal (servo) a testar
//    A <graus>     vai para o ângulo (0..180), devagar
//    U <us>        manda o pulso em microssegundos (500..2500), direto
//    + [n] / - [n] anda n graus (padrão 5)
//    V [min max]   varre de min a max e volta (padrão 45 135). Qualquer comando para
//    R <graus/s>   velocidade dos movimentos (padrão 60)
//    L <us0> <us180>  pulso em 0 e em 180 graus deste canal (padrão 500 2500,
//                  só dentro de 500..2500)
//    S             solta o canal (sem pulso: o servo fica sem força)
//    X             solta todos os canais
//    Q             posição de todos os canais: POS <canal> <graus> <us>
//                  ou POS <canal> solto <última posição salva ou ->
//    I             procura dispositivos no I2C
//    P             mostra o estado do canal escolhido
//    ?             ajuda
//
//  AO LIGAR, NENHUM SERVO SE MEXE. O servo não tem sensor de posição; quem
//  segura cada servo é a PCA9685, que continua mandando o último pulso
//  enquanto estiver alimentada, mesmo quando o Mega reinicia (abrir a serial
//  reinicia o Mega). Por isso o programa NÃO reinicia a PCA: ele lê o pulso que
//  cada canal está mandando e começa dali.
//  Se a PCA acabou de ser ligada, os servos estão soltos e a posição real é
//  desconhecida. O programa guarda na EEPROM o último ângulo de cada canal; o
//  primeiro movimento de um canal solto começa desse ângulo salvo.
// =====================================================================

#include <Wire.h>
#include <EEPROM.h>

// ---------- PCA9685 (registradores, sem a biblioteca: ela reinicia a placa) ----------
const uint8_t PCA = 0x40;
const uint8_t MODE1 = 0x00, PRESCALE = 0xFE, LED0 = 0x06;
const uint8_t M1_SLEEP = 0x10, M1_AI = 0x20, M1_ALLCALL = 0x01;
// 50 Hz com oscilador de 27 MHz, a mesma conta da biblioteca da Adafruit
// usada no rover_mega: round(27e6 / (4096 * 50)) - 1 = 131
const uint8_t PRESCALE_50HZ = 131;
const float US_POR_TICK = (PRESCALE_50HZ + 1) / 27.0;  // ~4,89 us

const uint8_t SEM_ANGULO = 255;  // nada salvo
// EEPROM: assinatura em EE_ASSIN (para não confundir com sobras de outros
// programas) e um byte por canal a partir de EE_ANG
const int EE_ASSIN = 200, EE_ANG = 202;
const uint8_t ASSIN0 = 0x53, ASSIN1 = 0x56;

int us0[16], us180[16];
float atual[16];        // ângulo aplicado (-1 = solto)
float alvo[16];
uint8_t salvo[16];      // último ângulo salvo na EEPROM (SEM_ANGULO = nenhum)
int canal = 0;
float velocidade = 60;  // graus por segundo

bool varrendo = false;
int varMin = 45, varMax = 135;
bool pcaOk = false;

String linha = "";
unsigned long antes = 0;

// ---------- I2C ----------
uint8_t ler8(uint8_t reg) {
  Wire.beginTransmission(PCA);
  Wire.write(reg);
  Wire.endTransmission();
  Wire.requestFrom(PCA, (uint8_t)1);
  return Wire.available() ? Wire.read() : 0;
}

void escrever8(uint8_t reg, uint8_t v) {
  Wire.beginTransmission(PCA);
  Wire.write(reg);
  Wire.write(v);
  Wire.endTransmission();
}

void escreverCanal(int c, uint16_t on, uint16_t off) {
  Wire.beginTransmission(PCA);
  Wire.write(LED0 + 4 * c);
  Wire.write(on & 0xFF); Wire.write(on >> 8);
  Wire.write(off & 0xFF); Wire.write(off >> 8);
  Wire.endTransmission();
}

// Pulso que o canal está mandando agora, em us (-1 = sem pulso)
float lerPulso(int c) {
  Wire.beginTransmission(PCA);
  Wire.write(LED0 + 4 * c);
  Wire.endTransmission();
  Wire.requestFrom(PCA, (uint8_t)4);
  if (Wire.available() < 4) return -1;
  uint8_t onL = Wire.read(), onH = Wire.read(), offL = Wire.read(), offH = Wire.read();
  if ((offH & 0x10) || (onH & 0x10)) return -1;  // sempre desligado / sempre ligado
  int on = onL | ((onH & 0x0F) << 8);
  int off = offL | ((offH & 0x0F) << 8);
  int ticks = (off - on + 4096) % 4096;
  if (ticks == 0) return -1;
  return ticks * US_POR_TICK;
}

// ---------- Servos ----------
// LIMITE DE SEGURANÇA: nenhum pulso sai fora de 500..2500 us (0 a 180 graus).
// Pulso além disso força o servo contra o batente e pode queimá-lo.
const int US_MIN = 500, US_MAX = 2500;

int pulso(int c, float graus) {
  graus = constrain(graus, 0, 180);
  return constrain(us0[c] + (long)(graus * (us180[c] - us0[c]) / 180.0), US_MIN, US_MAX);
}

float grausDoPulso(int c, float us) {
  return constrain((us - us0[c]) * 180.0 / (us180[c] - us0[c]), 0, 180);
}

void mandarPulso(int c, float us) {
  us = constrain(us, US_MIN, US_MAX);
  escreverCanal(c, 0, (uint16_t)(us / US_POR_TICK + 0.5));
}

void aplicar(int c, float graus) {
  atual[c] = graus;
  mandarPulso(c, pulso(c, graus));
}

void salvar(int c) {
  if (atual[c] < 0) return;
  salvo[c] = (uint8_t)round(atual[c]);
  EEPROM.update(EE_ANG + c, salvo[c]);  // só grava se mudou
}

void soltar(int c) {
  escreverCanal(c, 0, 0x1000);  // saída sempre baixa: sem pulso
  atual[c] = -1;
  alvo[c] = -1;
}

// Prepara a PCA sem mexer nos servos que ela já está segurando
void iniciarPCA() {
  Wire.beginTransmission(PCA);
  pcaOk = (Wire.endTransmission() == 0);
  if (!pcaOk) {
    Serial.println("ERRO: PCA9685 nao encontrada em 0x40. Confira SDA 20, SCL 21, VCC e GND.");
    return;
  }
  uint8_t mode1 = ler8(MODE1);
  uint8_t pre = ler8(PRESCALE);
  bool dormindo = mode1 & M1_SLEEP;

  if (!dormindo && pre == PRESCALE_50HZ) {
    // Já estava rodando a 50 Hz: só liga o auto-incremento (não mexe nas saídas)
    if (!(mode1 & M1_AI)) escrever8(MODE1, (mode1 & 0x7F) | M1_AI);
    for (int c = 0; c < 16; c++) {
      float us = lerPulso(c);
      atual[c] = us < 0 ? -1 : grausDoPulso(c, us);
      alvo[c] = atual[c];
    }
    Serial.println("PCA ja estava ligada: os servos continuam onde estavam.");
    return;
  }

  // PCA recém-ligada (ou em outra frequência): configura 50 Hz com tudo solto
  if (!dormindo) Serial.println("AVISO: PCA estava em outra frequencia; servos soltos para reconfigurar.");
  else Serial.println("PCA acabou de ser ligada: servos soltos (posicao real desconhecida).");
  escrever8(MODE1, (mode1 & 0x7F) | M1_SLEEP | M1_AI);
  for (int c = 0; c < 16; c++) soltar(c);
  escrever8(PRESCALE, PRESCALE_50HZ);
  escrever8(MODE1, M1_AI | (mode1 & M1_ALLCALL));  // acorda
  delayMicroseconds(600);
}

void nomeCanal(int c) {
  Serial.print("canal "); Serial.print(c);
}

void mostrar() {
  nomeCanal(canal);
  if (atual[canal] < 0) {
    Serial.print(": solto");
    if (salvo[canal] != SEM_ANGULO) { Serial.print(" (ultimo salvo: "); Serial.print(salvo[canal]); Serial.print(" graus)"); }
  } else {
    Serial.print(": "); Serial.print((int)round(atual[canal]));
    Serial.print(" graus = "); Serial.print(pulso(canal, atual[canal])); Serial.print(" us");
  }
  Serial.print("  [0 graus = "); Serial.print(us0[canal]);
  Serial.print(" us, 180 graus = "); Serial.print(us180[canal]); Serial.print(" us]");
  Serial.print("  vel "); Serial.print((int)velocidade); Serial.println(" graus/s");
}

void posicoes() {
  for (int c = 0; c < 16; c++) {
    Serial.print("POS "); Serial.print(c);
    if (atual[c] < 0) {
      Serial.print(" solto ");
      if (salvo[c] == SEM_ANGULO) Serial.println("-");
      else Serial.println(salvo[c]);
    } else {
      Serial.print(" "); Serial.print((int)round(atual[c]));
      Serial.print(" "); Serial.println(pulso(c, atual[c]));
    }
  }
}

void resumoPosicoes() {
  Serial.println("Posicao atual dos servos:");
  for (int c = 0; c < 16; c++) {
    if (atual[c] < 0 && c > 4) continue;  // canais sem servo: só os 0 a 4
    Serial.print("  "); nomeCanal(c);
    if (atual[c] < 0) {
      Serial.print(": solto");
      if (salvo[c] != SEM_ANGULO) { Serial.print(" (ultimo salvo: "); Serial.print(salvo[c]); Serial.print(" graus)"); }
      Serial.println();
    } else {
      Serial.print(": "); Serial.print((int)round(atual[c]));
      Serial.print(" graus ("); Serial.print(pulso(c, atual[c])); Serial.println(" us)");
    }
  }
}

void irPara(float graus) {
  graus = constrain(graus, 0, 180);
  if (atual[canal] < 0) {
    if (salvo[canal] != SEM_ANGULO) {
      Serial.print("(canal solto: comeca do ultimo angulo salvo, ");
      Serial.print(salvo[canal]); Serial.println(" graus)");
      aplicar(canal, salvo[canal]);
    } else {
      Serial.println("(canal solto e sem angulo salvo: vai direto)");
      aplicar(canal, graus);
    }
  }
  alvo[canal] = graus;
}

void procurarI2C() {
  int n = 0;
  for (byte end = 1; end < 127; end++) {
    Wire.beginTransmission(end);
    if (Wire.endTransmission() == 0) {
      Serial.print("I2C: dispositivo em 0x"); if (end < 16) Serial.print("0");
      Serial.print(end, HEX);
      if (end == 0x40) Serial.print(" (PCA9685)");
      if (end == 0x70) Serial.print(" (PCA9685, endereco 'all call')");
      Serial.println();
      n++;
    }
  }
  if (n == 0) Serial.println("I2C: nada encontrado. Confira SDA 20, SCL 21, VCC e GND da PCA.");
}

void ajuda() {
  Serial.println("Comandos:");
  Serial.println("  C <0..15>       escolhe o canal (servos: 0 a 4)");
  Serial.println("  A <graus>       vai para o angulo, devagar");
  Serial.println("  U <us>          pulso em microssegundos (500..2500)");
  Serial.println("  + [n] / - [n]   anda n graus (padrao 5)");
  Serial.println("  V [min max]     varre e volta (padrao 45 135); qualquer comando para");
  Serial.println("  R <graus/s>     velocidade (padrao 60)");
  Serial.println("  L <us0> <us180> pulso em 0 e 180 graus deste canal");
  Serial.println("  S / X           solta este canal / todos");
  Serial.println("  Q  I  P  ?      posicoes / I2C / estado / ajuda");
}

void executar(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  char op = toupper(cmd.charAt(0));
  String resto = cmd.substring(1);
  resto.trim();
  int esp = resto.indexOf(' ');
  long a1 = resto.toInt();
  long a2 = esp > 0 ? resto.substring(esp + 1).toInt() : 0;
  bool temArg = resto.length() > 0;

  if (varrendo && op != 'P' && op != '?' && op != 'Q') {
    varrendo = false;
    alvo[canal] = atual[canal];
    salvar(canal);
    Serial.println("varredura parada");
  }

  switch (op) {
    case 'C':
      if (!temArg || a1 < 0 || a1 > 15) { Serial.println("ERRO: C <0..15>"); return; }
      canal = a1;
      mostrar();
      break;
    case 'A':
      if (!temArg) { Serial.println("ERRO: A <graus>"); return; }
      irPara(a1);
      break;
    case '+':
    case '-': {
      int passo = temArg ? a1 : 5;
      if (atual[canal] < 0) {
        if (salvo[canal] == SEM_ANGULO) { Serial.println("ERRO: canal solto e sem angulo salvo; use A <graus> primeiro"); return; }
        irPara(salvo[canal] + (op == '+' ? passo : -passo));
      } else {
        irPara(alvo[canal] + (op == '+' ? passo : -passo));
      }
      break;
    }
    case 'U':
      if (a1 < US_MIN || a1 > US_MAX) { Serial.println("ERRO: U <500..2500> (limite 0 a 180 graus)"); return; }
      mandarPulso(canal, a1);
      // guarda o ângulo equivalente, para + e - continuarem daqui
      atual[canal] = grausDoPulso(canal, a1);
      alvo[canal] = atual[canal];
      salvar(canal);
      nomeCanal(canal); Serial.print(": "); Serial.print(a1); Serial.println(" us");
      break;
    case 'V':
      if (atual[canal] < 0) { Serial.println("ERRO: canal solto; use A <graus> primeiro"); return; }
      if (esp > 0) { varMin = constrain(min(a1, a2), 0, 180); varMax = constrain(max(a1, a2), 0, 180); }
      varrendo = true;
      alvo[canal] = varMin;
      Serial.print("varrendo "); Serial.print(varMin); Serial.print(" a "); Serial.println(varMax);
      break;
    case 'R':
      if (a1 < 1 || a1 > 600) { Serial.println("ERRO: R <1..600>"); return; }
      velocidade = a1;
      mostrar();
      break;
    case 'L':
      if (esp < 0 || a1 < US_MIN || a1 > US_MAX || a2 < US_MIN || a2 > US_MAX || a1 == a2) {
        Serial.println("ERRO: L <us0> <us180>, os dois entre 500 e 2500"); return;
      }
      us0[canal] = a1; us180[canal] = a2;
      if (atual[canal] >= 0) aplicar(canal, atual[canal]);
      mostrar();
      break;
    case 'S':
      soltar(canal);
      nomeCanal(canal); Serial.println(": solto");
      break;
    case 'X':
      for (int c = 0; c < 16; c++) soltar(c);
      Serial.println("todos soltos");
      break;
    case 'Q': posicoes(); break;
    case 'I': procurarI2C(); break;
    case 'P': mostrar(); break;
    case '?': ajuda(); break;
    default: Serial.println("comando desconhecido; ? para ajuda");
  }
}

void setup() {
  // Motores parados: sem isto as entradas do L298N ficam soltas e o motor pode girar sozinho
  const int MOTOR[] = {5, 6, 7, 8, 11, 12};  // ENA ENB IN1 IN2 IN3 IN4
  for (int p : MOTOR) { pinMode(p, OUTPUT); digitalWrite(p, LOW); }

  Serial.begin(115200);
  Wire.begin();
  bool eeValida = EEPROM.read(EE_ASSIN) == ASSIN0 && EEPROM.read(EE_ASSIN + 1) == ASSIN1;
  for (int c = 0; c < 16; c++) {
    us0[c] = 500; us180[c] = 2500;
    if (!eeValida) EEPROM.update(EE_ANG + c, SEM_ANGULO);
    salvo[c] = EEPROM.read(EE_ANG + c);
    if (salvo[c] > 180) salvo[c] = SEM_ANGULO;
    atual[c] = -1; alvo[c] = -1;
  }
  if (!eeValida) { EEPROM.update(EE_ASSIN, ASSIN0); EEPROM.update(EE_ASSIN + 1, ASSIN1); }

  Serial.println();
  Serial.println("=== Teste de servos (PCA9685) ===");
  iniciarPCA();
  ajuda();
  resumoPosicoes();
  mostrar();
  antes = millis();
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { executar(linha); linha = ""; }
    else if (linha.length() < 40) linha += ch;
  }

  unsigned long agora = millis();
  if (agora - antes < 20) return;  // 50 Hz, o mesmo período do servo
  float passo = velocidade * (agora - antes) / 1000.0;
  antes = agora;

  for (int c = 0; c < 16; c++) {
    if (atual[c] < 0 || alvo[c] < 0 || atual[c] == alvo[c]) continue;
    float d = alvo[c] - atual[c];
    aplicar(c, abs(d) <= passo ? alvo[c] : atual[c] + (d > 0 ? passo : -passo));
    if (atual[c] == alvo[c]) {
      if (varrendo && c == canal) alvo[c] = (alvo[c] == varMin) ? varMax : varMin;
      else {
        salvar(c);
        if (c == canal) mostrar();
      }
    }
  }
}
