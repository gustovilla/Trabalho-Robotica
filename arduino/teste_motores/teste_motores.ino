// =====================================================================
//  Teste dos motores NXT (L298N) e dos encoders (Arduino Mega)
//  Mesma pinagem e mesmos ajustes de sentido do motores_encoders_serial
//  e do rover_mega: o que funcionar aqui funciona lá.
//  Não mexe na PCA9685: os servos continuam onde estão.
//  FAÇA O TESTE COM AS RODAS NO AR.
// =====================================================================
//  Ligação:
//    L298N canal A (motor esquerdo): ENA 5, IN1 7, IN2 8
//    L298N canal B (motor direito):  ENB 6, IN3 11, IN4 12
//    Encoder esquerdo: 18, 19     Encoder direito: 2, 3     + 5V e GND
// =====================================================================
//  Comandos (115200 baud, uma linha por comando):
//    M <esq> <dir> [ms]  os dois motores, -255..255. Com [ms], gira esse
//                        tempo e mostra o resultado; sem [ms], gira até
//                        S ou até o tempo de segurança T
//    A <pot> [ms]        só o motor esquerdo (canal A), padrão 1000 ms
//    B <pot> [ms]        só o motor direito (canal B), padrão 1000 ms
//    I                   identificar: gira A e depois B por 1 s e diz qual
//                        encoder mexeu e para que lado
//    C <A|B>             curva: sobe a potência de 0 a 255 e mostra a
//                        velocidade em cada degrau (acha a potência mínima)
//    S                   para tudo (qualquer comando também interrompe I e C)
//    T <ms>              tempo de segurança do M sem [ms] (0 = desliga). Padrão 2000
//    E / Z               lê / zera os encoders
//    R <ms>              mostra os encoders a cada <ms> (R 0 desliga).
//                        Com R 200 e as rodas giradas À MÃO, dá para testar
//                        os encoders sem ligar os motores
//    ?                   ajuda
// =====================================================================

#include <Encoder.h>

// ---------- Pinos (iguais ao firmware da equipe) ----------
const int ENA = 5, IN1 = 7, IN2 = 8;     // motor esquerdo = canal A
const int ENB = 6, IN3 = 11, IN4 = 12;   // motor direito  = canal B
Encoder encEsq(18, 19);
Encoder encDir(2, 3);

// ---------- Ajustes de sentido (iguais ao firmware da equipe) ----------
const bool INVERTER_ESQ = true;
const bool INVERTER_DIR = true;
const bool INV_ENC_ESQ = false;
const bool INV_ENC_DIR = false;

const long CONT_POR_VOLTA = 720;

// ---------- Estado ----------
int potEsq = 0, potDir = 0;
unsigned long timeoutMs = 2000;
unsigned long ultimoComando = 0;
unsigned long fimMs = 0;          // fim de um giro com tempo (0 = sem)
unsigned long inicioMs = 0;
long iniEsq = 0, iniDir = 0;      // encoders no começo do giro

unsigned long relatorioMs = 0, ultimoRelatorio = 0;
long antEsq = 0, antDir = 0;
unsigned long antTempo = 0;
float velEsq = 0, velDir = 0;     // contagens por segundo
String linha = "";

// ---------- Motores ----------
void setMotor(int en, int inA, int inB, int pot) {
  pot = constrain(pot, -255, 255);
  if (pot > 0)      { digitalWrite(inA, HIGH); digitalWrite(inB, LOW); }
  else if (pot < 0) { digitalWrite(inA, LOW);  digitalWrite(inB, HIGH); }
  else              { digitalWrite(inA, LOW);  digitalWrite(inB, LOW); }
  analogWrite(en, abs(pot));
}

void motores(int esq, int dir) {
  potEsq = constrain(esq, -255, 255);
  potDir = constrain(dir, -255, 255);
  setMotor(ENA, IN1, IN2, INVERTER_ESQ ? -potEsq : potEsq);
  setMotor(ENB, IN3, IN4, INVERTER_DIR ? -potDir : potDir);
}

void parar() {
  motores(0, 0);
  fimMs = 0;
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
  Serial.print("E "); Serial.print(lerEsq());
  Serial.print(" ");  Serial.print(lerDir());
  Serial.print(" ");  Serial.print((long)velEsq);
  Serial.print(" ");  Serial.println((long)velDir);
}

void zerarEncoders() {
  encEsq.write(0); encDir.write(0);
  antEsq = 0; antDir = 0; antTempo = millis();
  velEsq = 0; velDir = 0;
}

// "+712 (0.99 volta, 42 rpm)"
void mostrarGiro(long cont, unsigned long ms) {
  if (cont >= 0) Serial.print("+");
  Serial.print(cont);
  Serial.print(" ("); Serial.print(cont / (float)CONT_POR_VOLTA, 2); Serial.print(" volta");
  if (ms > 0) {
    Serial.print(", ");
    Serial.print(cont * 60000.0 / CONT_POR_VOLTA / ms, 0);
    Serial.print(" rpm");
  }
  Serial.print(")");
}

void iniciarGiro(int esq, int dir, unsigned long ms) {
  iniEsq = lerEsq(); iniDir = lerDir();
  inicioMs = millis();
  fimMs = ms > 0 ? inicioMs + ms : 0;
  ultimoComando = inicioMs;
  motores(esq, dir);
}

void relatorioGiro() {
  unsigned long ms = millis() - inicioMs;
  Serial.print("fim: esq "); Serial.print(potEsq);
  Serial.print(" dir "); Serial.print(potDir);
  Serial.print(" por "); Serial.print(ms); Serial.println(" ms");
  Serial.print("  encoder esq (18,19): "); mostrarGiro(lerEsq() - iniEsq, ms); Serial.println();
  Serial.print("  encoder dir (2,3):   "); mostrarGiro(lerDir() - iniDir, ms); Serial.println();
}

// Espera ms; devolve false se chegou algum comando (interrompe I e C)
bool esperar(unsigned long ms) {
  unsigned long t0 = millis();
  while (millis() - t0 < ms) {
    if (Serial.available()) {
      parar();
      while (Serial.available()) Serial.read();
      Serial.println("interrompido: motores parados");
      return false;
    }
    atualizarVelocidade();
  }
  return true;
}

// ---------- Testes ----------
const int POT_TESTE = 150;

// Gira um motor 1 s e devolve quanto cada encoder andou
bool girarUm(bool esquerdo, long &dEsq, long &dDir) {
  long e0 = lerEsq(), d0 = lerDir();
  if (esquerdo) motores(POT_TESTE, 0); else motores(0, POT_TESTE);
  bool ok = esperar(1000);
  motores(0, 0);
  if (!ok) return false;
  if (!esperar(500)) return false;  // deixa a roda parar
  dEsq = lerEsq() - e0;
  dDir = lerDir() - d0;
  return true;
}

void conclusao(const char *motor, const char *encCerto, long certo, long outro) {
  const long POUCO = 20;  // menos que isso = não mexeu
  Serial.print("  -> motor "); Serial.print(motor); Serial.print(": ");
  if (abs(certo) < POUCO && abs(outro) < POUCO) {
    Serial.println("NENHUM encoder mexeu. O motor girou? Se nao: fonte do L298N, ENA/ENB, IN. Se sim: encoder sem 5V/GND ou fios de sinal soltos.");
  } else if (abs(outro) > abs(certo)) {
    Serial.print("mexeu o encoder ERRADO. Os encoders estao trocados: troque os pinos de ");
    Serial.println(encCerto);
  } else if (certo < 0) {
    Serial.println("encoder certo, mas a contagem DESCEU com potencia positiva.");
    Serial.println("     Se a roda girou PARA FRENTE: inverta o INV_ENC desse lado.");
    Serial.println("     Se a roda girou PARA TRAS: inverta o INVERTER desse lado (e confira o encoder de novo).");
  } else {
    Serial.println("OK (encoder certo, contagem subiu). Confira se a roda girou PARA FRENTE;");
    Serial.println("     se girou para tras, inverta o INVERTER e o INV_ENC desse lado.");
  }
}

void identificar() {
  Serial.println("Identificar: motor esquerdo (canal A) a 150 por 1 s...");
  long ae, ad, be, bd;
  if (!girarUm(true, ae, ad)) return;
  Serial.print("  encoder esq: "); mostrarGiro(ae, 0);
  Serial.print("   encoder dir: "); mostrarGiro(ad, 0); Serial.println();
  Serial.println("Agora o motor direito (canal B) a 150 por 1 s...");
  if (!girarUm(false, be, bd)) return;
  Serial.print("  encoder esq: "); mostrarGiro(be, 0);
  Serial.print("   encoder dir: "); mostrarGiro(bd, 0); Serial.println();
  conclusao("esquerdo (canal A)", "esq (18,19) com dir (2,3)", ae, ad);
  conclusao("direito (canal B)", "esq (18,19) com dir (2,3)", bd, be);
  Serial.println("Olhe as rodas: com potencia positiva as duas devem ir PARA FRENTE.");
}

void curva(bool esquerdo) {
  Serial.print("Curva do motor "); Serial.println(esquerdo ? "esquerdo (canal A)" : "direito (canal B)");
  Serial.println("  pot  cont/s   rpm");
  for (int p = 0; p <= 255; p += 15) {
    int pot = min(p, 255);
    if (esquerdo) motores(pot, 0); else motores(0, pot);
    if (!esperar(300)) return;               // acelera
    long c0 = esquerdo ? lerEsq() : lerDir();
    if (!esperar(500)) return;               // mede
    long c = (esquerdo ? lerEsq() : lerDir()) - c0;
    float cps = c * 2.0;                     // 500 ms
    Serial.print("  "); Serial.print(pot);
    Serial.print("\t"); Serial.print((long)cps);
    Serial.print("\t"); Serial.println(cps * 60.0 / CONT_POR_VOLTA, 0);
  }
  parar();
  Serial.println("  fim da curva. A potencia minima e o primeiro degrau com rpm > 0.");
}

// ---------- Comandos ----------
void ajuda() {
  Serial.println("Comandos (RODAS NO AR):");
  Serial.println("  M <esq> <dir> [ms]  os dois motores -255..255 (com ms: gira e mostra o resultado)");
  Serial.println("  A <pot> [ms]        so o esquerdo (canal A), padrao 1000 ms");
  Serial.println("  B <pot> [ms]        so o direito (canal B), padrao 1000 ms");
  Serial.println("  I                   identifica motores e encoders");
  Serial.println("  C A | C B           curva potencia x velocidade");
  Serial.println("  S                   para tudo");
  Serial.println("  T <ms>              tempo de seguranca do M sem ms (0 desliga)");
  Serial.println("  E / Z / R <ms>      encoders: le / zera / mostra a cada ms");
  Serial.println("  ?                   ajuda");
  Serial.println("Resposta E: cont_esq cont_dir vel_esq vel_dir (720 = 1 volta)");
}

void processar(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  char c = toupper(cmd.charAt(0));
  const char *args = cmd.c_str() + 1;

  if (c == 'M') {
    int esq = 0, dir = 0; long ms = 0;
    int n = sscanf(args, "%d %d %ld", &esq, &dir, &ms);
    if (n < 2) { Serial.println("ERRO: use M <esq> <dir> [ms], ex.: M 150 150 2000"); return; }
    iniciarGiro(esq, dir, n == 3 ? constrain(ms, 1, 30000) : 0);
    Serial.print("OK M "); Serial.print(potEsq); Serial.print(" "); Serial.println(potDir);

  } else if (c == 'A' || c == 'B') {
    int pot = 0; long ms = 1000;
    if (sscanf(args, "%d %ld", &pot, &ms) < 1) { Serial.println("ERRO: use A <pot> [ms] ou B <pot> [ms]"); return; }
    ms = constrain(ms, 1, 30000);
    if (c == 'A') iniciarGiro(pot, 0, ms); else iniciarGiro(0, pot, ms);
    Serial.print("OK "); Serial.print(c); Serial.print(" "); Serial.print(c == 'A' ? potEsq : potDir);
    Serial.print(" por "); Serial.print(ms); Serial.println(" ms");

  } else if (c == 'I') {
    parar();
    identificar();

  } else if (c == 'C') {
    String m = cmd.substring(1); m.trim(); m.toUpperCase();
    if (m != "A" && m != "B") { Serial.println("ERRO: use C A ou C B"); return; }
    parar();
    curva(m == "A");

  } else if (c == 'S') {
    bool girando = potEsq != 0 || potDir != 0;
    if (girando && fimMs > 0) relatorioGiro();
    parar();
    Serial.println("OK S");

  } else if (c == 'T') {
    long t = 0;
    if (sscanf(args, "%ld", &t) == 1 && t >= 0) { timeoutMs = t; Serial.print("OK T "); Serial.println(timeoutMs); }
    else Serial.println("ERRO: use T <ms>, ex.: T 2000");

  } else if (c == 'E') {
    enviarEncoders();

  } else if (c == 'Z') {
    zerarEncoders();
    Serial.println("OK Z");

  } else if (c == 'R') {
    long t = 0;
    if (sscanf(args, "%ld", &t) == 1 && t >= 0) { relatorioMs = t; Serial.print("OK R "); Serial.println(relatorioMs); }
    else Serial.println("ERRO: use R <ms>, ex.: R 200");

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
  Serial.println();
  Serial.println("=== Teste dos motores e encoders ===");
  ajuda();
}

void loop() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == '\n' || ch == '\r') { processar(linha); linha = ""; }
    else if (linha.length() < 40) linha += ch;
  }

  atualizarVelocidade();

  // Fim de um giro com tempo
  if (fimMs > 0 && (long)(millis() - fimMs) >= 0) {
    relatorioGiro();
    parar();
  }

  if (relatorioMs > 0 && millis() - ultimoRelatorio >= relatorioMs) {
    ultimoRelatorio = millis();
    enviarEncoders();
  }

  // Segurança: M sem tempo para depois de T ms
  if (fimMs == 0 && (potEsq != 0 || potDir != 0) && timeoutMs > 0 && millis() - ultimoComando > timeoutMs) {
    unsigned long ms = millis() - inicioMs;
    Serial.print("AVISO: sem comando, motores parados (timeout). Andou: esq ");
    mostrarGiro(lerEsq() - iniEsq, ms); Serial.print("  dir "); mostrarGiro(lerDir() - iniDir, ms); Serial.println();
    parar();
  }
}
