// =====================================================================
//  Rover de Marte - Arduino Mega
//  Motores NXT (L298N) + encoders + braço (servos pela PCA9685), pela serial
//  Base: motores_encoders_serial.ino da equipe (motores, encoders e comandos
//  M S T E Z R ? continuam iguais). Novo: braço, garra, ferramenta e V.
// =====================================================================
//  Comandos (115200 baud, uma linha por comando, final "\n"):
//
//    M <esq> <dir>   potência de cada motor, de -255 a 255 (positivo = frente)
//    S               para os dois motores
//    T <ms>          tempo de segurança dos motores (0 = desliga). Padrão: 2000 ms
//    E               lê os encoders uma vez
//    Z               zera os encoders
//    R <ms>          envia os encoders a cada <ms> (R 0 desliga)
//    J <base> <ombro> <cotovelo>   ângulos dos servos do braço, 0 a 180 graus
//    G <0..100>      garra: 0 = aberta, 100 = fechada
//    F <0|1|2>       ferramenta montada: 0 pinça 1, 1 pinça 2, 2 vassoura
//    Q               pergunta onde o braço está -> JUNTAS <base> <ombro> <cotovelo>
//    V <0|1>         respostas "OK ..." ligadas (1, padrão) ou desligadas (0).
//                    O Raspberry manda V 0: com comandos a 20 Hz o OK de cada um
//                    só ocupa a serial. Erros e avisos aparecem sempre.
//    ?               ajuda
//
//  Respostas:
//    E <cont_esq> <cont_dir> <vel_esq> <vel_dir>   (720 contagens = 1 volta)
//    JUNTAS <base> <ombro> <cotovelo>              ângulos aplicados nos servos
//    GARRA <0..100> FERRAMENTA <0|1|2>             (junto com o Q)
//
//  O Arduino é quem sabe onde o braço está: ao ligar, leva os servos para
//  a posição INICIAL abaixo; a ground station pergunta (Q) e começa dali.
//
//  SEGURANÇA: sem comando M dentro do tempo T, os motores param.
//  Os servos ficam onde estão (cortar o sinal deixaria o braço cair).
// =====================================================================
//  Ligação da PCA9685 (I2C):
//    Mega 20 (SDA) -> SDA     Mega 21 (SCL) -> SCL
//    Mega 5V -> VCC (lógica)  Mega GND -> GND
//    Fonte 5-6 V dos servos -> borne V+ da PCA, GND da fonte no GND comum
//    (NÃO alimentar os servos pelo 5V do Mega)
//  Canais: 0 base, 1 ombro, 2 cotovelo, 3 garra
// =====================================================================

#include <Encoder.h>
#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

// ---------- Pinos (motores e encoders: iguais ao firmware da equipe) ----------
// Motor esquerdo = canal A do L298N (OUT1/OUT2)
const int ENA = 5, IN1 = 7, IN2 = 8;
// Motor direito = canal B do L298N (OUT3/OUT4)
const int ENB = 6, IN3 = 11, IN4 = 12;

// Encoders (pinos com interrupção)
Encoder encEsq(18, 19);   // motor esquerdo
Encoder encDir(2, 3);     // motor direito

// ---------- Ajustes de sentido ----------
const bool INVERTER_ESQ = true;
const bool INVERTER_DIR = true;
const bool INV_ENC_ESQ = false;
const bool INV_ENC_DIR = false;

const long CONT_POR_VOLTA = 720;  // medido em 04/11

// ---------- Braço (PCA9685) ----------
Adafruit_PWMServoDriver pca = Adafruit_PWMServoDriver(0x40);

// Um servo por linha: canal da PCA, pulso (us) em 0 e em 180 graus, limites
// seguros (graus) e posição ao ligar. TUDO A CALIBRAR com o braço montado.
struct ServoCfg { uint8_t canal; int us0; int us180; int min; int max; int inicial; };
ServoCfg BASE     = {0, 500, 2500, 0, 180, 90};   // MG996R
ServoCfg OMBRO    = {1, 500, 2500, 0, 180, 90};   // MG996R
ServoCfg COTOVELO = {2, 500, 2500, 0, 180, 90};   // MG996R
ServoCfg GARRA    = {3, 500, 2400, 0, 180, 10};   // SG90 da pinça montada

// Garra em %: 0 = aberta, 100 = fechada (A CALIBRAR para cada pinça)
const int GARRA_ABERTA_DEG = 10;
const int GARRA_FECHADA_DEG = 120;

// ---------- Estado ----------
unsigned long timeoutMs = 2000;
unsigned long ultimoComando = 0;
bool motoresLigados = false;
bool respostas = true;          // V 1 / V 0
String linha = "";

unsigned long relatorioMs = 0;    // 0 = sem envio automático
unsigned long ultimoRelatorio = 0;

long antEsq = 0, antDir = 0;
unsigned long antTempo = 0;
float velEsq = 0, velDir = 0;     // contagens por segundo

int angBase, angOmbro, angCotovelo;   // ângulos aplicados nos servos
int garraPct = 0;
int ferramenta = 0;

// ---------- Motores ----------
void setMotor(int en, int inA, int inB, int pot) {
  pot = constrain(pot, -255, 255);
  if (pot > 0) {
    digitalWrite(inA, HIGH); digitalWrite(inB, LOW);
  } else if (pot < 0) {
    digitalWrite(inA, LOW);  digitalWrite(inB, HIGH);
  } else {
    digitalWrite(inA, LOW);  digitalWrite(inB, LOW);
  }
  analogWrite(en, abs(pot));
}

void parar() {
  setMotor(ENA, IN1, IN2, 0);
  setMotor(ENB, IN3, IN4, 0);
  motoresLigados = false;
}

// ---------- Servos ----------
int moverServo(const ServoCfg &s, int graus) {
  graus = constrain(graus, s.min, s.max);
  pca.writeMicroseconds(s.canal, map(graus, 0, 180, s.us0, s.us180));
  return graus;
}

void aplicarGarra() {
  moverServo(GARRA, map(garraPct, 0, 100, GARRA_ABERTA_DEG, GARRA_FECHADA_DEG));
}

void enviarJuntas() {
  Serial.print("JUNTAS ");
  Serial.print(angBase);     Serial.print(" ");
  Serial.print(angOmbro);    Serial.print(" ");
  Serial.println(angCotovelo);
}

// ---------- Encoders ----------
long lerEsq() { long v = encEsq.read(); return INV_ENC_ESQ ? -v : v; }
long lerDir() { long v = encDir.read(); return INV_ENC_DIR ? -v : v; }

void atualizarVelocidade() {
  unsigned long agora = millis();
  unsigned long dt = agora - antTempo;
  if (dt >= 50) {
    long e = lerEsq(), d = lerDir();
    velEsq = (e - antEsq) * 1000.0 / dt;
    velDir = (d - antDir) * 1000.0 / dt;
    antEsq = e; antDir = d; antTempo = agora;
  }
}

void enviarEncoders() {
  Serial.print("E ");
  Serial.print(lerEsq());
  Serial.print(" ");
  Serial.print(lerDir());
  Serial.print(" ");
  Serial.print((long)velEsq);
  Serial.print(" ");
  Serial.println((long)velDir);
}

void zerarEncoders() {
  encEsq.write(0);
  encDir.write(0);
  antEsq = 0; antDir = 0; antTempo = millis();
  velEsq = 0; velDir = 0;
}

// ---------- Comandos ----------
void ok(const char *texto) {
  if (respostas) Serial.println(texto);
}

void ajuda() {
  Serial.println("Comandos:");
  Serial.println("  M <esq> <dir>  potencia -255 a 255 (ex.: M 150 150)");
  Serial.println("  S              para os motores");
  Serial.println("  T <ms>         tempo de seguranca dos motores (0 = desliga)");
  Serial.println("  E / Z / R <ms> encoders: le / zera / envia a cada <ms>");
  Serial.println("  J <b> <o> <c>  angulos dos servos 0-180 (base, ombro, cotovelo)");
  Serial.println("  G <0-100>      garra (0 aberta, 100 fechada)");
  Serial.println("  F <0|1|2>      ferramenta (pinca 1, pinca 2, vassoura)");
  Serial.println("  Q              onde o braco esta (JUNTAS ...)");
  Serial.println("  V <0|1>        respostas OK desligadas/ligadas");
  Serial.println("  ?              ajuda");
}

void processar(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  char c = toupper(cmd.charAt(0));
  char buf[48];

  if (c == 'M') {
    int esq = 0, dir = 0;
    if (sscanf(cmd.c_str() + 1, "%d %d", &esq, &dir) == 2) {
      esq = constrain(esq, -255, 255);
      dir = constrain(dir, -255, 255);
      setMotor(ENA, IN1, IN2, INVERTER_ESQ ? -esq : esq);
      setMotor(ENB, IN3, IN4, INVERTER_DIR ? -dir : dir);
      motoresLigados = (esq != 0 || dir != 0);
      ultimoComando = millis();
      snprintf(buf, sizeof buf, "OK M %d %d", esq, dir);
      ok(buf);
    } else {
      Serial.println("ERRO: use M <esq> <dir>, ex.: M 150 -150");
    }

  } else if (c == 'S') {
    parar();
    ok("OK S");

  } else if (c == 'T') {
    long t = 0;
    if (sscanf(cmd.c_str() + 1, "%ld", &t) == 1 && t >= 0) {
      timeoutMs = t;
      snprintf(buf, sizeof buf, "OK T %ld", (long)timeoutMs);
      ok(buf);
    } else {
      Serial.println("ERRO: use T <ms>, ex.: T 2000");
    }

  } else if (c == 'E') {
    enviarEncoders();

  } else if (c == 'Z') {
    zerarEncoders();
    ok("OK Z");

  } else if (c == 'R') {
    long t = 0;
    if (sscanf(cmd.c_str() + 1, "%ld", &t) == 1 && t >= 0) {
      relatorioMs = t;
      snprintf(buf, sizeof buf, "OK R %ld", (long)relatorioMs);
      ok(buf);
    } else {
      Serial.println("ERRO: use R <ms>, ex.: R 200");
    }

  } else if (c == 'J') {
    int b = 0, o = 0, k = 0;
    if (sscanf(cmd.c_str() + 1, "%d %d %d", &b, &o, &k) == 3) {
      angBase = moverServo(BASE, b);
      angOmbro = moverServo(OMBRO, o);
      angCotovelo = moverServo(COTOVELO, k);
      snprintf(buf, sizeof buf, "OK J %d %d %d", angBase, angOmbro, angCotovelo);
      ok(buf);
    } else {
      Serial.println("ERRO: use J <base> <ombro> <cotovelo>, ex.: J 90 60 120");
    }

  } else if (c == 'G') {
    int g = 0;
    if (sscanf(cmd.c_str() + 1, "%d", &g) == 1) {
      garraPct = constrain(g, 0, 100);
      aplicarGarra();
      snprintf(buf, sizeof buf, "OK G %d", garraPct);
      ok(buf);
    } else {
      Serial.println("ERRO: use G <0-100>, ex.: G 50");
    }

  } else if (c == 'F') {
    int f = 0;
    if (sscanf(cmd.c_str() + 1, "%d", &f) == 1 && f >= 0 && f <= 2) {
      ferramenta = f;
      snprintf(buf, sizeof buf, "OK F %d", ferramenta);
      ok(buf);
    } else {
      Serial.println("ERRO: use F <0|1|2> (pinca 1, pinca 2, vassoura)");
    }

  } else if (c == 'Q') {
    enviarJuntas();
    Serial.print("GARRA "); Serial.print(garraPct);
    Serial.print(" FERRAMENTA "); Serial.println(ferramenta);

  } else if (c == 'V') {
    int v = 1;
    if (sscanf(cmd.c_str() + 1, "%d", &v) == 1) respostas = (v != 0);
    Serial.println(respostas ? "OK V 1" : "OK V 0");

  } else if (c == '?') {
    ajuda();

  } else {
    Serial.println("ERRO: comando desconhecido (digite ? para ajuda)");
  }
}

// ---------- Programa principal ----------
void setup() {
  pinMode(ENA, OUTPUT); pinMode(IN1, OUTPUT); pinMode(IN2, OUTPUT);
  pinMode(ENB, OUTPUT); pinMode(IN3, OUTPUT); pinMode(IN4, OUTPUT);
  parar();
  zerarEncoders();

  Serial.begin(115200);

  pca.begin();
  pca.setOscillatorFrequency(27000000);
  pca.setPWMFreq(50);  // servos: 50 Hz
  delay(10);
  angBase = moverServo(BASE, BASE.inicial);
  angOmbro = moverServo(OMBRO, OMBRO.inicial);
  angCotovelo = moverServo(COTOVELO, COTOVELO.inicial);
  aplicarGarra();

  Serial.println("Mega pronto (motores + braco). Digite ? para ajuda.");
  enviarJuntas();
}

void loop() {
  // 1) Lê comandos da serial
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') {
      processar(linha);
      linha = "";
    } else if (linha.length() < 40) {
      linha += ch;
    }
  }

  // 2) Velocidade das rodas
  atualizarVelocidade();

  // 3) Envio automático dos encoders
  if (relatorioMs > 0 && millis() - ultimoRelatorio >= relatorioMs) {
    ultimoRelatorio = millis();
    enviarEncoders();
  }

  // 4) Segurança: sem comando novo, para os motores
  if (motoresLigados && timeoutMs > 0 && millis() - ultimoComando > timeoutMs) {
    parar();
    Serial.println("AVISO: sem comando, motores parados (timeout)");
  }
}
