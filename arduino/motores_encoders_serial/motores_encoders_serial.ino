// =====================================================================
//  Rover de Marte - Arduino Mega
//  Motores NXT (L298N) + encoders, controlados pela serial
// =====================================================================
//  Comandos (Serial Monitor, 115200 baud, final de linha "Newline"):
//
//    M <esq> <dir>   potência de cada motor, de -255 a 255
//                    positivo = frente, negativo = ré, 0 = parado
//    S               para os dois motores
//    T <ms>          tempo de segurança (0 = desliga). Padrão: 2000 ms
//    E               lê os encoders uma vez
//    Z               zera os encoders
//    R <ms>          envia os encoders automaticamente a cada <ms>
//                    (ex.: R 200). R 0 desliga.
//    ?               ajuda
//
//  Resposta dos encoders:
//    E <cont_esq> <cont_dir> <vel_esq> <vel_dir>
//    contagens acumuladas e velocidade em contagens por segundo
//    (720 contagens = 1 volta da roda)
//
//  SEGURANÇA: sem comando M dentro do tempo T, os motores param.
// =====================================================================

#include <Encoder.h>

// ---------- Pinos ----------
// Motor esquerdo = canal A do L298N (OUT1/OUT2)
const int ENA = 5, IN1 = 7, IN2 = 8;
// Motor direito = canal B do L298N (OUT3/OUT4)
const int ENB = 6, IN3 = 11, IN4 = 12;

// Encoders (pinos com interrupção)
Encoder encEsq(18, 19);   // motor esquerdo
Encoder encDir(2, 3);     // motor direito

// ---------- Ajustes de sentido ----------
// Motores: se "M 150 150" girar um motor para trás, troque o dele.
const bool INVERTER_ESQ = true;
const bool INVERTER_DIR = true;
// Encoders: com "M 150 150" as contagens devem SUBIR.
// Se alguma descer, troque o valor dela.
const bool INV_ENC_ESQ = false;
const bool INV_ENC_DIR = false;

const long CONT_POR_VOLTA = 720;  // medido em 04/11

// ---------- Estado ----------
unsigned long timeoutMs = 2000;
unsigned long ultimoComando = 0;
bool motoresLigados = false;
String linha = "";

unsigned long relatorioMs = 0;    // 0 = sem envio automático
unsigned long ultimoRelatorio = 0;

// para calcular velocidade
long antEsq = 0, antDir = 0;
unsigned long antTempo = 0;
float velEsq = 0, velDir = 0;     // contagens por segundo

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

// ---------- Encoders ----------
long lerEsq() { long v = encEsq.read(); return INV_ENC_ESQ ? -v : v; }
long lerDir() { long v = encDir.read(); return INV_ENC_DIR ? -v : v; }

// Atualiza a velocidade a cada 50 ms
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
void ajuda() {
  Serial.println("Comandos:");
  Serial.println("  M <esq> <dir>  potencia -255 a 255 (ex.: M 150 150)");
  Serial.println("  S              para os motores");
  Serial.println("  T <ms>         tempo de seguranca (0 = desliga)");
  Serial.println("  E              le os encoders");
  Serial.println("  Z              zera os encoders");
  Serial.println("  R <ms>         envia encoders a cada <ms> (R 0 desliga)");
  Serial.println("  ?              ajuda");
  Serial.println("Resposta E: cont_esq cont_dir vel_esq vel_dir (720 = 1 volta)");
}

void processar(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  char c = toupper(cmd.charAt(0));

  if (c == 'M') {
    int esq = 0, dir = 0;
    if (sscanf(cmd.c_str() + 1, "%d %d", &esq, &dir) == 2) {
      esq = constrain(esq, -255, 255);
      dir = constrain(dir, -255, 255);
      setMotor(ENA, IN1, IN2, INVERTER_ESQ ? -esq : esq);
      setMotor(ENB, IN3, IN4, INVERTER_DIR ? -dir : dir);
      motoresLigados = (esq != 0 || dir != 0);
      ultimoComando = millis();
      Serial.print("OK M "); Serial.print(esq);
      Serial.print(" ");     Serial.println(dir);
    } else {
      Serial.println("ERRO: use M <esq> <dir>, ex.: M 150 -150");
    }

  } else if (c == 'S') {
    parar();
    Serial.println("OK S");

  } else if (c == 'T') {
    long t = 0;
    if (sscanf(cmd.c_str() + 1, "%ld", &t) == 1 && t >= 0) {
      timeoutMs = t;
      Serial.print("OK T "); Serial.println(timeoutMs);
    } else {
      Serial.println("ERRO: use T <ms>, ex.: T 2000");
    }

  } else if (c == 'E') {
    enviarEncoders();

  } else if (c == 'Z') {
    zerarEncoders();
    Serial.println("OK Z");

  } else if (c == 'R') {
    long t = 0;
    if (sscanf(cmd.c_str() + 1, "%ld", &t) == 1 && t >= 0) {
      relatorioMs = t;
      Serial.print("OK R "); Serial.println(relatorioMs);
    } else {
      Serial.println("ERRO: use R <ms>, ex.: R 200");
    }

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
  Serial.println("Mega pronto. Digite ? para ajuda.");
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

  // 4) Segurança: sem comando novo, para tudo
  if (motoresLigados && timeoutMs > 0 && millis() - ultimoComando > timeoutMs) {
    parar();
    Serial.println("AVISO: sem comando, motores parados (timeout)");
  }
}
