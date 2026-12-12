// =====================================================================
//  Rover de Marte - Arduino Mega
//  Motores NXT (L298N) + encoders + braço e pá (servos pela PCA9685), pela serial
//  Base: motores_encoders_serial.ino da equipe (motores, encoders e comandos
//  M S T E Z R ? continuam iguais). Novo: braço, garra, pá, ferramenta e V.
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
//    P <graus>       ângulo do servo da pá
//    F <0|1|2>       ferramenta montada: 0 pinça 1, 1 pinça 2, 2 vassoura
//    X               solta todos os servos (sem força; o braço pode cair)
//    Q               pergunta onde o braço está (respostas abaixo)
//    D               diagnóstico da PCA (registradores e pulso de cada servo)
//    V <0|1>         respostas "OK ..." ligadas (1, padrão) ou desligadas (0).
//                    O Raspberry manda V 0: com comandos a 20 Hz o OK de cada um
//                    só ocupa a serial. Erros e avisos aparecem sempre.
//    ?               ajuda
//
//  Respostas:
//    E <cont_esq> <cont_dir> <vel_esq> <vel_dir>   (720 contagens = 1 volta)
//    JUNTAS <base> <ombro> <cotovelo>              (ao ligar e no Q)
//    GARRA <0..100> FERRAMENTA <0|1|2>             (no Q)
//    PA <graus>                                    (no Q)
//
//  AO LIGAR NENHUM SERVO SE MEXE. A PCA continua mandando o último pulso
//  enquanto tem alimentação, então: se ela já estava ligada, os servos ficam
//  onde estavam e o Mega lê dela onde cada um está; se ela acabou de ligar,
//  os servos ficam soltos e o Mega informa o último ângulo guardado na EEPROM.
//  Cada servo só recebe pulso no primeiro comando que o envolve, e daí em
//  diante anda até o alvo com velocidade limitada (VEL_* abaixo).
//
//  SEGURANÇA: sem comando M dentro do tempo T, os motores param.
//  Os servos ficam onde estão (cortar o sinal deixaria o braço cair).
// =====================================================================
//  Ligação da PCA9685 (I2C):
//    Mega 20 (SDA) -> SDA     Mega 21 (SCL) -> SCL
//    Mega 5V -> VCC (lógica)  Mega GND -> GND
//    Fonte 5-6 V dos servos -> borne V+ da PCA, GND da fonte no GND comum
//    (NÃO alimentar os servos pelo 5V do Mega)
//  Canais (10/12/2026): 0 pá, 1 base, 2 cotovelo, 3 garra, 4 ombro
// =====================================================================

#include <Encoder.h>
#include <Wire.h>
#include <EEPROM.h>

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

// ---------- Servos (PCA9685) ----------
// Uma linha por servo: canal da PCA e faixa PERMITIDA em graus de servo.
// Faixas provisórias (base, cotovelo e garra ampliadas em 10/12/2026), em volta de onde cada servo estava em
// 10/12/2026 (pá 30, base 75, cotovelo 25, garra 135, ombro 160): a equipe
// abre uma por uma depois de ver o braço se mexer.
// Pulso: 0 grau = 500 us, 180 graus = 2500 us (nada sai fora disso).
struct Junta {
  uint8_t canal;
  const char *nome;
  int min, max;     // graus permitidos
  float vel;        // graus por segundo
  float atual;      // ângulo aplicado (-1 = solto)
  float alvo;       // para onde está indo (-1 = nenhum)
};
const float VEL_BRACO = 60, VEL_GARRA = 90, VEL_PA = 60;
Junta PA       = {0, "pa",         0,  75, VEL_PA,    -1, -1};  // 0 = para cima (transporte); 75 = encostada no chão (11/12/2026)
Junta BASE     = {1, "base",      15, 121, VEL_BRACO, -1, -1};  // 121 = máximo no sentido anti-horário (seta esquerda): além disso bate na estrutura (11/12/2026)
Junta COTOVELO = {2, "cotovelo",   0,  90, VEL_BRACO, -1, -1};
Junta GARRA    = {3, "garra",     75, 195, VEL_GARRA, -1, -1};
Junta OMBRO    = {4, "ombro",    120, 180, VEL_BRACO, -1, -1};
Junta *JUNTAS[] = {&PA, &BASE, &COTOVELO, &GARRA, &OMBRO};
const int N_JUNTAS = 5;

// Garra em %: 0 = aberta, 100 = fechada (A CALIBRAR: qual ponta da faixa abre)
const int GARRA_ABERTA_DEG = 75;
const int GARRA_FECHADA_DEG = 195;  // além de 180 (pulso > 2500 us) para apertar mais o objeto (11/12/2026)

// ---------- PCA9685 (registradores; sem biblioteca: a begin() dela zera as saídas) ----------
const uint8_t PCA = 0x40;
const uint8_t MODE1 = 0x00, PRESCALE = 0xFE, LED0 = 0x06;
const uint8_t M1_SLEEP = 0x10, M1_AI = 0x20, M1_ALLCALL = 0x01;
const uint8_t PRESCALE_50HZ = 131;                       // oscilador ~27 MHz -> 50 Hz
const float US_POR_TICK = (PRESCALE_50HZ + 1) / 27.0;   // ~4,89 us
const int US_MIN = 500, US_MAX = 2500;                   // 0 e 180 graus
const int GRAUS_MAX = 200;                               // aceita até 200 (~2720 us): a garra passa de 180 para apertar
bool pcaOk = false;

// EEPROM: mesmo lugar do sketch teste_servos (último ângulo de cada canal)
const int EE_ASSIN = 200, EE_ANG = 202;
const uint8_t ASSIN0 = 0x53, ASSIN1 = 0x56, SEM_ANGULO = 255;

// ---------- Estado ----------
unsigned long timeoutMs = 2000;
unsigned long ultimoComando = 0;
bool motoresLigados = false;
bool respostas = true;          // V 1 / V 0
String linha = "";

unsigned long relatorioMs = 0;    // 0 = sem envio automático
unsigned long ultimoRelatorio = 0;
unsigned long ultimoServo = 0;

long antEsq = 0, antDir = 0;
unsigned long antTempo = 0;
float velEsq = 0, velDir = 0;     // contagens por segundo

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

// ---------- PCA9685 ----------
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
void mandarGraus(Junta &j, float graus) {
  graus = constrain(graus, 0, GRAUS_MAX);
  float us = US_MIN + graus * (US_MAX - US_MIN) / 180.0;
  if (pcaOk) escreverCanal(j.canal, 0, (uint16_t)(us / US_POR_TICK + 0.5));
  j.atual = graus;
}

uint8_t salvo(const Junta &j) { return EEPROM.read(EE_ANG + j.canal); }

void salvar(const Junta &j) {
  if (j.atual >= 0) EEPROM.update(EE_ANG + j.canal, (uint8_t)round(j.atual));  // só grava se mudou
}

// Onde o servo está (ou estava, se solto): é o que vai para a ground station
int posicao(const Junta &j) {
  if (j.atual >= 0) return (int)round(j.atual);
  uint8_t s = salvo(j);
  if (s <= GRAUS_MAX) return s;
  return (j.min + j.max) / 2;
}

// Novo alvo, sempre dentro da faixa permitida; devolve o alvo aceito
int pedir(Junta &j, int graus) {
  j.alvo = constrain(graus, j.min, j.max);
  if (j.atual < 0) {
    // Estava solto: a primeira posição é a última conhecida (se estiver na faixa)
    int p = constrain(posicao(j), j.min, j.max);
    mandarGraus(j, p);
  }
  return (int)j.alvo;
}

// Leva cada servo em direção ao alvo, no máximo vel graus/s (chamada a cada ~20 ms)
void andarServos(float dt) {
  for (int i = 0; i < N_JUNTAS; i++) {
    Junta &j = *JUNTAS[i];
    if (j.alvo < 0 || j.atual < 0 || j.atual == j.alvo) continue;
    float passo = j.vel * dt;
    float falta = j.alvo - j.atual;
    if (fabs(falta) <= passo) {
      mandarGraus(j, j.alvo);
      salvar(j);
    } else {
      mandarGraus(j, j.atual + (falta > 0 ? passo : -passo));
    }
  }
}

void soltarTodos() {
  for (int i = 0; i < N_JUNTAS; i++) {
    Junta &j = *JUNTAS[i];
    salvar(j);
    if (pcaOk) escreverCanal(j.canal, 0, 0x1000);  // saída sempre baixa: sem pulso
    j.atual = -1;
    j.alvo = -1;
  }
}

int garraPct() {
  int g = posicao(GARRA);
  return constrain(map(g, GARRA_ABERTA_DEG, GARRA_FECHADA_DEG, 0, 100), 0, 100);
}

void enviarJuntas() {
  Serial.print("JUNTAS ");
  Serial.print(posicao(BASE));     Serial.print(" ");
  Serial.print(posicao(OMBRO));    Serial.print(" ");
  Serial.println(posicao(COTOVELO));
}

// Prepara a PCA sem mexer nos servos que ela já está segurando
void iniciarPCA() {
  Wire.begin();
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
    for (int i = 0; i < N_JUNTAS; i++) {
      Junta &j = *JUNTAS[i];
      float us = lerPulso(j.canal);
      j.atual = us < 0 ? -1 : constrain((us - US_MIN) * 180.0 / (US_MAX - US_MIN), 0, GRAUS_MAX);
      j.alvo = j.atual;  // fica onde está até chegar um comando
    }
    Serial.println("PCA ja estava ligada: servos continuam onde estavam.");
    return;
  }

  // PCA recém-ligada (ou em outra frequência): 50 Hz com tudo solto
  Serial.println("PCA recem-ligada: servos soltos ate o primeiro comando.");
  escrever8(MODE1, (mode1 & 0x7F) | M1_SLEEP | M1_AI);
  for (int i = 0; i < N_JUNTAS; i++) escreverCanal(JUNTAS[i]->canal, 0, 0x1000);
  escrever8(PRESCALE, PRESCALE_50HZ);
  escrever8(MODE1, M1_AI | (mode1 & M1_ALLCALL));  // acorda
  delayMicroseconds(600);
}

// A PCA pode reiniciar sozinha (queda no 5V da lógica): ela volta dormindo, sem pulso nenhum,
// e o Mega continuaria achando que os servos estão sendo comandados. Confere a cada 500 ms e,
// se ela reiniciou, reconfigura 50 Hz e manda de novo o pulso de cada servo que estava ativo.
void vigiarPCA() {
  Wire.beginTransmission(PCA);
  bool presente = (Wire.endTransmission() == 0);
  if (!presente) {
    if (pcaOk) Serial.println("ERRO: PCA9685 sumiu do I2C (fio SDA/SCL/VCC?)");
    pcaOk = false;
    return;
  }
  uint8_t mode1 = ler8(MODE1);
  uint8_t pre = ler8(PRESCALE);
  if (pcaOk && !(mode1 & M1_SLEEP) && pre == PRESCALE_50HZ && (mode1 & M1_AI)) return;  // tudo certo

  Serial.print("AVISO: PCA reiniciou (MODE1 0x"); Serial.print(mode1, HEX);
  Serial.print(", PRESCALE "); Serial.print(pre); Serial.println("); reconfigurando 50 Hz");
  escrever8(MODE1, (mode1 & 0x7F) | M1_SLEEP | M1_AI);
  escrever8(PRESCALE, PRESCALE_50HZ);
  escrever8(MODE1, M1_AI | (mode1 & M1_ALLCALL));  // acorda
  delayMicroseconds(600);
  pcaOk = true;
  for (int i = 0; i < N_JUNTAS; i++) {
    Junta &j = *JUNTAS[i];
    if (j.atual >= 0) mandarGraus(j, j.atual);
    else escreverCanal(j.canal, 0, 0x1000);
  }
}

// D: estado da PCA (registradores) e o pulso de cada canal, para diagnóstico
void diagnostico() {
  Wire.beginTransmission(PCA);
  bool presente = (Wire.endTransmission() == 0);
  Serial.print("PCA 0x40 "); Serial.println(presente ? "responde" : "NAO responde");
  if (!presente) return;
  uint8_t mode1 = ler8(MODE1);
  Serial.print("MODE1 0x"); Serial.print(mode1, HEX);
  Serial.print(mode1 & M1_SLEEP ? " (DORMINDO: sem pulso)" : " (acordada)");
  Serial.print("  PRESCALE "); Serial.print(ler8(PRESCALE));
  Serial.print(" (50 Hz = "); Serial.print(PRESCALE_50HZ); Serial.println(")");
  for (int i = 0; i < N_JUNTAS; i++) {
    Junta &j = *JUNTAS[i];
    float us = lerPulso(j.canal);
    Serial.print("  canal "); Serial.print(j.canal); Serial.print(" "); Serial.print(j.nome);
    Serial.print(": pulso "); if (us < 0) Serial.print("nenhum"); else { Serial.print((int)us); Serial.print(" us"); }
    Serial.print(", Mega acha "); if (j.atual < 0) Serial.println("solto"); else Serial.println((int)round(j.atual));
  }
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
  Serial.println("  J <b> <o> <c>  angulos dos servos (base, ombro, cotovelo)");
  Serial.println("  G <0-100>      garra (0 aberta, 100 fechada)");
  Serial.println("  P <graus>      pa");
  Serial.println("  F <0|1|2>      ferramenta (pinca 1, pinca 2, vassoura)");
  Serial.println("  X              solta todos os servos");
  Serial.println("  Q              onde o braco esta (JUNTAS, GARRA, PA)");
  Serial.println("  D              diagnostico da PCA");
  Serial.println("  V <0|1>        respostas OK desligadas/ligadas");
  Serial.println("  ?              ajuda");
  for (int i = 0; i < N_JUNTAS; i++) {
    Junta &j = *JUNTAS[i];
    Serial.print("  canal "); Serial.print(j.canal); Serial.print(" ");
    Serial.print(j.nome); Serial.print(": faixa "); Serial.print(j.min);
    Serial.print("-"); Serial.print(j.max); Serial.print(", agora ");
    if (j.atual < 0) { Serial.print("solto (ultimo "); Serial.print(posicao(j)); Serial.println(")"); }
    else Serial.println((int)round(j.atual));
  }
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
      b = pedir(BASE, b);
      o = pedir(OMBRO, o);
      k = pedir(COTOVELO, k);
      snprintf(buf, sizeof buf, "OK J %d %d %d", b, o, k);
      ok(buf);
    } else {
      Serial.println("ERRO: use J <base> <ombro> <cotovelo>, ex.: J 75 150 30");
    }

  } else if (c == 'G') {
    int g = 0;
    if (sscanf(cmd.c_str() + 1, "%d", &g) == 1) {
      g = constrain(g, 0, 100);
      pedir(GARRA, map(g, 0, 100, GARRA_ABERTA_DEG, GARRA_FECHADA_DEG));
      snprintf(buf, sizeof buf, "OK G %d", g);
      ok(buf);
    } else {
      Serial.println("ERRO: use G <0-100>, ex.: G 50");
    }

  } else if (c == 'P') {
    int p = 0;
    if (sscanf(cmd.c_str() + 1, "%d", &p) == 1) {
      p = pedir(PA, p);
      snprintf(buf, sizeof buf, "OK P %d", p);
      ok(buf);
    } else {
      Serial.println("ERRO: use P <graus>, ex.: P 30");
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

  } else if (c == 'X') {
    soltarTodos();
    ok("OK X");

  } else if (c == 'D') {
    diagnostico();

  } else if (c == 'Q') {
    enviarJuntas();
    Serial.print("GARRA "); Serial.print(garraPct());
    Serial.print(" FERRAMENTA "); Serial.println(ferramenta);
    Serial.print("PA "); Serial.println(posicao(PA));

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

  // EEPROM sem a assinatura: nenhum ângulo guardado
  if (EEPROM.read(EE_ASSIN) != ASSIN0 || EEPROM.read(EE_ASSIN + 1) != ASSIN1) {
    for (int c = 0; c < 16; c++) EEPROM.update(EE_ANG + c, SEM_ANGULO);
    EEPROM.update(EE_ASSIN, ASSIN0);
    EEPROM.update(EE_ASSIN + 1, ASSIN1);
  }

  iniciarPCA();  // não mexe em nenhum servo
  ultimoServo = millis();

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

  // 2) Servos andando até o alvo (a cada 20 ms)
  unsigned long agora = millis();
  if (agora - ultimoServo >= 20) {
    andarServos((agora - ultimoServo) / 1000.0);
    ultimoServo = agora;
  }

  // 2b) A PCA continua configurada? (ela pode reiniciar numa queda de tensão)
  static unsigned long ultimaVigia = 0;
  if (agora - ultimaVigia >= 500) {
    ultimaVigia = agora;
    vigiarPCA();
  }

  // 3) Velocidade das rodas
  atualizarVelocidade();

  // 4) Envio automático dos encoders
  if (relatorioMs > 0 && millis() - ultimoRelatorio >= relatorioMs) {
    ultimoRelatorio = millis();
    enviarEncoders();
  }

  // 5) Segurança: sem comando novo, para os motores
  if (motoresLigados && timeoutMs > 0 && millis() - ultimoComando > timeoutMs) {
    parar();
    Serial.println("AVISO: sem comando, motores parados (timeout)");
  }
}
