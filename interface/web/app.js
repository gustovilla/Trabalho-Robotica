import { BRACO, cinematicaDireta, cinematicaInversa } from "./cinematica.js";

const $ = (id) => document.getElementById(id);
const cor = (nome) => getComputedStyle(document.documentElement).getPropertyValue(nome).trim();

// estado da interface (o que o operador está comandando) e o último pacote de telemetria
const ui = {
  modo: "ESPERA",
  estop: false,
  braco: { base: 90, ombro: 60, cotovelo: 90, garra: 0, ferramenta: "pinca_1" },
  cinematica: "direta",
  alvo: null, // {x, z} em cm, só na cinemática inversa
};
let telem = null;
let modoSerial = false; // TESTE: servidor rodando com --serial (Arduino direto pela USB)

// ------------------------------------------------------------------------------------ utilidades
async function enviar(cmd) {
  try {
    const r = await fetch("/api/comando", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...cmd, t: Date.now() / 1000 }),
    });
    return await r.json();
  } catch {
    aviso("Sem resposta do servidor");
    return { ok: false };
  }
}

let avisoTimer;
function aviso(texto) {
  const el = $("aviso");
  el.textContent = texto;
  el.hidden = false;
  clearTimeout(avisoTimer);
  avisoTimer = setTimeout(() => (el.hidden = true), 2500);
}

const limitar = (v, [a, b]) => Math.min(b, Math.max(a, v));
const graus = (rad) => (rad * 180) / Math.PI;
const rad = (g) => (g * Math.PI) / 180;
const fmt = (v, casas = 0) => (v == null || Number.isNaN(v) ? "—" : Number(v).toFixed(casas));

// canvas nítido em telas de alta densidade; chama desenhar() sempre que o tamanho muda
function prepararCanvas(canvas, desenhar) {
  const ctx = canvas.getContext("2d");
  const ajustar = () => {
    const r = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(r.width * dpr));
    canvas.height = Math.max(1, Math.round(r.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    desenhar();
  };
  new ResizeObserver(ajustar).observe(canvas);
  return { ctx, largura: () => canvas.getBoundingClientRect().width, altura: () => canvas.getBoundingClientRect().height };
}

const pontoNoCanvas = (canvas, ev) => {
  const r = canvas.getBoundingClientRect();
  return [ev.clientX - r.left, ev.clientY - r.top];
};

function distSegmento([px, py], [ax, ay], [bx, by]) {
  const dx = bx - ax, dy = by - ay;
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1)));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

// ---------------------------------------------------------------------------- modo e emergência
document.querySelectorAll("[data-modo]").forEach((b) =>
  b.addEventListener("click", async () => {
    if (ui.estop) return aviso("Libere a parada de emergência antes de trocar o modo");
    await enviar({ tipo: "modo", modo: b.dataset.modo });
  })
);

$("btn-estop").addEventListener("click", async () => {
  if (!ui.estop) return enviar({ tipo: "estop", ativo: true });
  if (confirm("Liberar a parada de emergência?")) await enviar({ tipo: "estop", ativo: false });
});

function atualizarTravas() {
  const manual = ui.modo === "MANUAL" && !ui.estop;
  $("trava-braco").hidden = manual;
  $("trava-conducao").hidden = manual || modoSerial; // no teste serial a trava cobre só os sliders
  $("trava-serial").hidden = manual;
  if (!manual && modoSerial) zerarSliders();
}

// --------------------------------------------------------------------------------- cronômetro
const DURACAO = 4 * 60 * 1000;
let restante = DURACAO, inicioTempo = null;
function tempoRestante() {
  return inicioTempo == null ? restante : Math.max(0, restante - (performance.now() - inicioTempo));
}
function desenharTempo() {
  const ms = tempoRestante();
  const s = Math.ceil(ms / 1000);
  const el = $("tempo");
  el.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  el.classList.toggle("acabando", ms > 0 && ms <= 30000);
  el.classList.toggle("fim", ms === 0);
  if (ms === 0 && inicioTempo != null) {
    restante = 0;
    inicioTempo = null;
    $("btn-tempo").textContent = "Iniciar";
    aviso("Fim da tentativa");
  }
}
$("btn-tempo").addEventListener("click", () => {
  if (inicioTempo == null) {
    if (restante === 0) restante = DURACAO;
    inicioTempo = performance.now();
    $("btn-tempo").textContent = "Pausar";
  } else {
    restante = tempoRestante();
    inicioTempo = null;
    $("btn-tempo").textContent = "Iniciar";
  }
});
$("btn-tempo-zerar").addEventListener("click", () => {
  restante = DURACAO;
  inicioTempo = null;
  $("btn-tempo").textContent = "Iniciar";
  desenharTempo();
});
setInterval(desenharTempo, 200);

// ------------------------------------------------------------------------------------- vídeos
let videos = [];
async function carregarVideos() {
  try {
    videos = await (await fetch("/api/videos")).json();
  } catch {
    videos = [];
  }
  const grade = $("grade-videos");
  grade.innerHTML = "";
  for (const v of videos) {
    const el = document.createElement("div");
    el.className = "video";
    el.dataset.id = v.id;
    el.innerHTML = `<img alt="${v.nome}" src="/video/${v.id}.mjpg?t=${Date.now()}">
      <span class="rotulo"></span><span class="info">conectando…</span>
      <button class="foto" title="Salvar foto deste vídeo neste computador (tecla F)">📷</button>
      <button class="foto girar" style="right:56px" title="Girar este vídeo 180° (no PC)">⟳</button>`;
    el.querySelector(".girar").addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const r = await fetch("/api/visao", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ girar_video: v.id }) }).then((x) => x.json()).catch(() => ({ ok: false }));
      aviso(r.ok ? `${v.nome}: ${r.girar ? "girado 180°" : "sem giro"}` : "Não foi possível girar");
    });
    el.querySelector(".rotulo").textContent = v.nome;
    el.querySelector(".foto").addEventListener("click", (ev) => {
      ev.stopPropagation(); // não ampliar o vídeo
      tirarFoto(v.id, el);
    });
    el.addEventListener("click", () => el.classList.toggle("ampliado"));
    el.addEventListener("dblclick", () => el.requestFullscreen?.());
    grade.append(el);
  }
  ajustarColunas();
}
function ajustarColunas() {
  const sel = $("sel-colunas").value;
  const n = videos.length;
  const col = sel === "auto" ? (n <= 1 ? 1 : n <= 4 ? 2 : 3) : Number(sel);
  $("grade-videos").style.setProperty("--colunas", col);
}
function atualizarInfoVideos(lista) {
  for (const v of lista || []) {
    const info = document.querySelector(`.video[data-id="${v.id}"] .info`);
    if (!info) continue;
    const vivo = v.status.startsWith("ao vivo");
    info.textContent = vivo ? `${v.status} · ${v.fps} fps · ${v.resolucao ?? ""}` : v.status;
    info.classList.toggle("off", !vivo);
  }
}
// ------------------------------------------------------------------------------------- fotos
function mostrarContagem(total) {
  $("l-fotos").textContent = `salvas: ${total.calibracao} calibração · ${total.artefatos} artefatos`;
}

// várias fotos podem estar a caminho ao mesmo tempo: a câmera captura uma por vez (~1 s) e a
// transferência (a parte lenta, pelo Wi-Fi do Pi) de uma acontece enquanto a próxima é capturada
let fotosPendentes = 0;
function mostrarPendentes(tile) {
  tile.querySelector(".foto").textContent = fotosPendentes ? `⏳ ${fotosPendentes}` : "📷";
}

async function tirarFoto(id, tile) {
  fotosPendentes++;
  mostrarPendentes(tile);
  tile.classList.remove("flash");
  void tile.offsetWidth; // reinicia a animação
  tile.classList.add("flash");
  const r = await fetch("/api/foto", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ video: id, categoria: $("sel-foto-cat").value, nome: $("txt-foto-nome").value.trim() }),
  }).then((x) => x.json()).catch(() => ({ ok: false, erro: "sem resposta do servidor" }));
  fotosPendentes--;
  mostrarPendentes(tile);
  if (!r.ok) return aviso(`Foto não salva: ${r.erro}`);
  mostrarContagem(r.total);
  if (r.xadrez === false) aviso(`Salva, mas o xadrez ${r.xadrez_padrao} NÃO foi encontrado: refaça com o tabuleiro inteiro e nítido`);
  else aviso(`Salva (${r.resolucao}): ${r.arquivo}${r.xadrez ? " · xadrez encontrado ✓" : ""}`);
}

fetch("/api/fotos").then((x) => x.json()).then(mostrarContagem).catch(() => {});

$("sel-colunas").addEventListener("change", ajustarColunas);
$("btn-videos").addEventListener("click", carregarVideos);
carregarVideos();

// ----------------------------------------------------------------------------- gráficos simples
class Grafico {
  constructor(canvas, series, { min, max } = {}) {
    this.series = series.map((s) => ({ ...s, dados: [] }));
    this.min = min;
    this.max = max;
    this.tela = prepararCanvas(canvas, () => this.desenhar());
  }
  adicionar(valores) {
    this.series.forEach((s, i) => {
      s.dados.push(valores[i]);
      if (s.dados.length > 300) s.dados.shift(); // 30 s a 10 Hz
    });
  }
  desenhar() {
    const { ctx } = this.tela, w = this.tela.largura(), h = this.tela.altura();
    ctx.clearRect(0, 0, w, h);
    const todos = this.series.flatMap((s) => s.dados).filter((v) => v != null);
    if (!todos.length) return;
    let lo = this.min ?? Math.min(...todos), hi = this.max ?? Math.max(...todos);
    if (hi - lo < 1e-6) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.1;
    lo -= pad; hi += pad;
    if (this.min != null) lo = Math.max(lo, this.min);
    const y = (v) => h - 4 - ((v - lo) / (hi - lo)) * (h - 8);
    ctx.strokeStyle = cor("--grade");
    ctx.lineWidth = 1;
    if (lo < 0 && hi > 0) { ctx.beginPath(); ctx.moveTo(0, y(0)); ctx.lineTo(w, y(0)); ctx.stroke(); }
    for (const s of this.series) {
      ctx.strokeStyle = cor(s.cor);
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      s.dados.forEach((v, i) => {
        const x = (i / 299) * w;
        i ? ctx.lineTo(x, y(v)) : ctx.moveTo(x, y(v));
      });
      ctx.stroke();
    }
    ctx.fillStyle = cor("--texto-2");
    ctx.font = "10px " + cor("--mono");
    ctx.fillText(hi.toFixed(1), 4, 11);
    ctx.fillText(lo.toFixed(1), 4, h - 4);
  }
}
const gBat = new Grafico($("g-bat"), [{ cor: "--ok" }]);
const gTof = new Grafico($("g-tof"), [{ cor: "--destaque" }], { min: 0 });
const gRodas = new Grafico($("g-rodas"), [{ cor: "--esq" }, { cor: "--dir" }]);

// ------------------------------------------------------------------------------------ mapa
const ZONA_RESGATE = { x: 0, y: 0, lado: 0.5 }; // canto da área verde (m); ajustar à arena real
const rastro = [];
const mapa = prepararCanvas($("mapa"), desenharMapa);
function desenharMapa() {
  const { ctx } = mapa, w = mapa.largura(), h = mapa.altura();
  const m = 10, s = (Math.min(w, h) - 2 * m) / 2; // px por metro
  const P = (x, y) => [m + x * s, h - m - y * s];
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = cor("--painel-2");
  ctx.fillRect(m, h - m - 2 * s, 2 * s, 2 * s);
  ctx.strokeStyle = cor("--grade");
  ctx.lineWidth = 1;
  for (let i = 0.5; i < 2; i += 0.5) {
    ctx.beginPath(); ctx.moveTo(...P(i, 0)); ctx.lineTo(...P(i, 2)); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(...P(0, i)); ctx.lineTo(...P(2, i)); ctx.stroke();
  }
  ctx.strokeStyle = cor("--zona");
  ctx.lineWidth = 2;
  const [zx, zy] = P(ZONA_RESGATE.x, ZONA_RESGATE.y + ZONA_RESGATE.lado);
  ctx.strokeRect(zx, zy, ZONA_RESGATE.lado * s, ZONA_RESGATE.lado * s);
  ctx.strokeStyle = cor("--texto-2");
  ctx.strokeRect(m, h - m - 2 * s, 2 * s, 2 * s);

  if (rastro.length > 1) {
    ctx.strokeStyle = cor("--destaque");
    ctx.globalAlpha = 0.4;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    rastro.forEach(([x, y], i) => (i ? ctx.lineTo(...P(x, y)) : ctx.moveTo(...P(x, y))));
    ctx.stroke();
    ctx.globalAlpha = 1;
  }
  const pose = telem?.pose;
  desenharAutonomia(ctx, P, pose);
  if (!pose) return;
  const [rx, ry] = P(pose.x_m, pose.y_m);
  const a = -rad(pose.yaw_deg); // y da tela cresce para baixo
  ctx.save();
  ctx.translate(rx, ry);
  ctx.rotate(a);
  ctx.fillStyle = cor("--destaque");
  ctx.beginPath();
  ctx.moveTo(12, 0); ctx.lineTo(-8, 7); ctx.lineTo(-8, -7); ctx.closePath();
  ctx.fill();
  ctx.restore();
}

// ----------------------------------------------------------------- autonomia (servidor --autonomia)
// No mapa: tags e artefatos da arena simulada (os já descarregados esmaecidos, os derrubados com X),
// o alvo atual (anel) e as tags que a câmera está vendo (linhas a partir da frente do robô).
// Embaixo do mapa: estado · subestado, modo e o motivo da última transição; botão Y.
const L_CAMERA = 0.08; // câmera a 8 cm do centro do robô (igual à simulação)
let autoVisto = null; // {aviso_seq, braco_seq} já tratados

function desenharAutonomia(ctx, P, pose) {
  const au = telem?.autonomia;
  if (!au || !au.estado) return;
  const mu = au.mundo;
  let posAlvo = null;
  ctx.font = "10px " + cor("--mono");
  ctx.textAlign = "center";
  if (mu) {
    const [dx, dy] = P(mu.descarga.x, mu.descarga.y);
    ctx.fillStyle = cor("--zona");
    ctx.fillRect(dx - 6, dy - 6, 12, 12);
    ctx.fillStyle = "#111";
    ctx.fillText("D", dx, dy + 3.5);
    if (au.alvo === "descarga") posAlvo = [dx, dy];
    for (const a of mu.artefatos) {
      if (a.status === "carregado") continue; // está na garra (desenhado junto do robô)
      const [ax, ay] = P(a.x, a.y);
      ctx.globalAlpha = a.status === "no_chao" ? 1 : 0.3;
      ctx.fillStyle = ARTEFATOS[a.classe]?.cor ?? "#fff";
      ctx.beginPath(); ctx.arc(ax, ay, 6, 0, 2 * Math.PI); ctx.fill();
      ctx.fillStyle = cor("--texto-2");
      ctx.fillText(String(a.tag), ax, ay - 9);
      if (a.status === "derrubado") {
        ctx.strokeStyle = cor("--perigo");
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(ax - 7, ay - 7); ctx.lineTo(ax + 7, ay + 7);
        ctx.moveTo(ax + 7, ay - 7); ctx.lineTo(ax - 7, ay + 7);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      if (a.tag === au.alvo) posAlvo = [ax, ay];
    }
  }
  // pose que a FSM estima (soma dos comandos): círculo vazado; ponto de observação do plano B: x
  const pe = au.pose_estimada;
  if (pe) {
    const [ex, ey] = P(pe.x_m, pe.y_m);
    ctx.strokeStyle = cor("--texto-2");
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.arc(ex, ey, 9, 0, 2 * Math.PI); ctx.stroke();
    const [hx, hy] = P(pe.x_m + 0.12 * Math.cos(rad(pe.yaw_deg)), pe.y_m + 0.12 * Math.sin(rad(pe.yaw_deg)));
    ctx.beginPath(); ctx.moveTo(ex, ey); ctx.lineTo(hx, hy); ctx.stroke();
    ctx.setLineDash([]);
  }
  if (au.ponto_observacao) {
    const [ox, oy] = P(au.ponto_observacao[0], au.ponto_observacao[1]);
    ctx.strokeStyle = cor("--destaque");
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(ox - 6, oy - 6); ctx.lineTo(ox + 6, oy + 6);
    ctx.moveTo(ox + 6, oy - 6); ctx.lineTo(ox - 6, oy + 6);
    ctx.stroke();
  }
  ctx.textAlign = "start";
  if (!pose) return;
  const yaw = rad(pose.yaw_deg);
  const cx = pose.x_m + L_CAMERA * Math.cos(yaw), cy = pose.y_m + L_CAMERA * Math.sin(yaw);
  // tags vistas agora: linha da câmera até a posição medida (dist, ângulo; + = à direita)
  ctx.strokeStyle = cor("--alerta");
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 3]);
  for (const t of au.tags ?? []) {
    const a = yaw - rad(t.ang_deg);
    const [tx, ty] = P(cx + t.dist_m * Math.cos(a), cy + t.dist_m * Math.sin(a));
    ctx.beginPath(); ctx.moveTo(...P(cx, cy)); ctx.lineTo(tx, ty); ctx.stroke();
    ctx.strokeRect(tx - 3, ty - 3, 6, 6);
    if (!mu && t.id === (au.alvo === "descarga" ? au.id_descarga : au.alvo)) posAlvo = [tx, ty];
  }
  ctx.setLineDash([]);
  if (posAlvo) {
    ctx.strokeStyle = cor("--alerta");
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(...posAlvo, 11, 0, 2 * Math.PI); ctx.stroke();
  }
  if (au.carregando) {
    const [gx, gy] = P(cx, cy);
    ctx.fillStyle = cor("--alerta");
    ctx.beginPath(); ctx.arc(gx, gy, 4, 0, 2 * Math.PI); ctx.fill();
  }
}

function vibrar(forte = true) {
  const gp = [...(navigator.getGamepads?.() ?? [])].find((p) => p && p.connected);
  gp?.vibrationActuator?.playEffect?.("dual-rumble", {
    duration: forte ? 500 : 200, strongMagnitude: forte ? 1 : 0.4, weakMagnitude: forte ? 0.7 : 0.3,
  }).catch(() => {});
}

async function apertarY() {
  const r = await fetch("/api/controle", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ evento: "y" }),
  }).then((x) => x.json()).catch(() => ({ ok: false, erro: "sem resposta do servidor" }));
  if (!r.ok) aviso(`Y: ${r.erro}`);
}
$("btn-y").addEventListener("click", apertarY);

function atualizarAutonomia(au) {
  $("auto").hidden = !au;
  $("c-y-garra").textContent = au ? "encerrar coleta / descarga" : "próxima ferramenta";
  $("c-y-carrinho").textContent = au ? "encerrar coleta / descarga" : "—";
  if (!au || !au.estado) return;
  // aviso novo da FSM: mostra e vibra o controle; Recolher: o braço do controle passa a valer de lá
  if (autoVisto && au.aviso_seq > autoVisto.aviso_seq) {
    aviso(au.aviso);
    vibrar();
  }
  if (autoVisto && au.braco_seq > autoVisto.braco_seq && ctl.cfg) {
    const r = au.recolher;
    definirJuntas({ base_deg: r.base_deg, ombro_deg: r.ombro_deg, cotovelo_deg: r.cotovelo_deg });
    ctl.mexeu = true;
  }
  autoVisto = { aviso_seq: au.aviso_seq, braco_seq: au.braco_seq };

  const coleta = au.estado === "COLETA";
  definir("auto-estado", `${au.estado}${au.sub ? " · " + au.sub : ""}`, "estado");
  const alvo = au.alvo == null ? "—" : au.alvo === "descarga" ? `descarga (tag ${au.id_descarga})` : `tag ${au.alvo}`;
  $("auto-modo").textContent = `${au.modo_contrato} · alvo ${alvo}${au.carregando ? " · carregando" : ""}`;
  const y = $("btn-y");
  y.textContent = coleta && au.sub === "DESCARGA" ? "Y · objeto solto" : "Y · objeto preso";
  y.disabled = !coleta;
  y.classList.toggle("chamando", coleta);
  $("auto-linha").textContent = au.motivo;
  const mu = au.mundo;
  const vistas = (au.tags ?? []).map((t) => `${t.id}@${Math.round(t.dist_m * 100)}cm`).join(" ") || "nenhuma";
  $("auto-extra").textContent = `tags à vista: ${vistas} · inventário ${au.inventario?.length ?? 0}` +
    (mu ? ` · descarregados ${mu.artefatos.filter((a) => a.status === "descarregado").length}` +
          ` · derrubados ${mu.derrubados.length} · simulação ${Math.floor(mu.restante_s / 60)}:${String(Math.floor(mu.restante_s % 60)).padStart(2, "0")}`
        : ` · ${au.arena_fonte}`);
}

// ---------------------------------------------------------------------------------- telemetria
function definir(id, texto, classe) {
  const el = $(id);
  el.textContent = texto;
  if (classe !== undefined) el.className = classe;
}

function receberTelemetria(d) {
  telem = d;
  ui.modo = d.modo;
  ui.estop = d.estop;

  $("selo-servidor").classList.add("on");
  $("selo-mqtt").classList.toggle("on", !!d.mqtt);
  $("selo-simulado").hidden = !d.simulado;
  if (d.serial && !modoSerial) iniciarSerial();
  document.querySelectorAll("[data-modo]").forEach((b) => b.classList.toggle("ativo", b.dataset.modo === d.modo));
  const estop = $("btn-estop");
  estop.classList.toggle("ativo", d.estop);
  estop.textContent = d.estop ? "LIBERAR" : "PARAR";
  definir("estado-fsm", d.estado, "estado" + (d.estado === "SAFE_STOP" || d.estado === "FAULT" ? " falha" : ""));
  atualizarTravas();

  const b = d.bateria;
  definir("t-bat-v", `${fmt(b.tensao_v, 2)} V`, b.tensao_v < 11.1 ? "perigo" : b.tensao_v < 11.4 ? "alerta" : "");
  definir("t-bat-pct", `${fmt(b.percentual)}% estimado`);
  $("t-bat-barra").style.width = `${b.percentual}%`;
  $("t-bat-barra").style.background = cor(b.percentual < 20 ? "--perigo" : b.percentual < 40 ? "--alerta" : "--ok");
  definir("t-bat-a", `${fmt(b.corrente_a, 2)} A`);
  definir("t-tof", `${fmt(d.tof_mm)} mm`, d.tof_mm < 120 ? "alerta" : "");
  definir("t-yaw", `${fmt(d.pose.yaw_deg, 1)}°`);
  definir("t-giro", `giro ${fmt(d.imu.giro_z_dps, 1)} °/s`);
  definir("t-esq", fmt(d.rodas.esq_cm_s, 1));
  definir("t-dir", fmt(d.rodas.dir_cm_s, 1));
  definir("t-lat", `${fmt(d.link.latencia_ms)} ms`, d.link.latencia_ms > 150 ? "alerta" : "");
  definir("t-link", `${d.link.rssi_dbm} dBm · perda ${fmt(d.link.perda_pct, 1)}%`);
  definir("t-pi-temp", `${fmt(d.pi.temp_c, 1)} °C`, d.pi.temp_c > 75 ? "alerta" : "");
  definir("t-pi-cpu", `CPU ${fmt(d.pi.cpu_pct)}%`);
  definir("t-pose", `x ${fmt(d.pose.x_m, 2)} · y ${fmt(d.pose.y_m, 2)} m`);

  gBat.adicionar([b.tensao_v]);
  gTof.adicionar([d.tof_mm]);
  gRodas.adicionar([d.rodas.esq_cm_s, d.rodas.dir_cm_s]);
  rastro.push([d.pose.x_m, d.pose.y_m]);
  if (rastro.length > 600) rastro.shift();
  atualizarInfoVideos(d.videos);
  atualizarVisao(d.visao, d.juiz);
  atualizarTags(d.apriltags, d.modo);
  atualizarControlePi(d.controle);
  atualizarAutonomia(d.autonomia);
}

// ------------------------------------------------------------------------- reconhecimento (YOLO)
// mesmas cores das caixas desenhadas pelo servidor (lá em BGR, aqui em RGB)
const ARTEFATOS = {
  anel_com_base: { nome: "Argola sobre base", cor: "rgb(60,170,255)" },
  corpo_estreitado: { nome: "Carretel", cor: "rgb(255,200,60)" },
  anel_haste_base: { nome: "Argola sobre haste", cor: "rgb(200,90,255)" },
  pino_haste_base: { nome: "Haste cilíndrica", cor: "rgb(120,220,80)" },
  placa_oval_furada: { nome: "Barra com furo", cor: "rgb(255,120,60)" },
  icosaedro_d20: { nome: "Icosaedro", cor: "rgb(60,230,230)" },
};
let visaoIniciada = false;

function atualizarJuiz(j) {
  $("juiz").hidden = !j;
  $("th-juiz").hidden = !j;
  if (!j) return;
  const st = $("j-status");
  st.textContent = `${j.host} · ${j.conectado ? "conectado" : "desconectado"}`;
  st.classList.toggle("on", j.conectado);
  const lista = $("j-lista");
  lista.innerHTML = "";
  if (!j.enviadas.length) {
    lista.innerHTML = j.auto
      ? `<li class="vazio">nada enviado ainda · envio automático com conf ≥ ${j.conf_envio.toFixed(2)} em ${j.quadros_envio} inferências seguidas</li>`
      : `<li class="vazio">nada enviado ainda · envio só pelo botão Enviar de cada artefato</li>`;
  }
  for (const e of j.enviadas) {
    const li = document.createElement("li");
    li.textContent = `${e.hora}  ${e.artifact}  conf ${e.conf.toFixed(2)}  (${e.modo})`;
    lista.append(li);
  }
}

// coluna "Juiz" de cada detecção: já enviado, progresso do envio automático ou botão para mandar à mão
function celulaJuiz(d, j) {
  const td = document.createElement("td");
  const nome = j.mapa[d.classe];
  if (!nome) {
    td.textContent = "—";
  } else if (j.ja_enviados.includes(nome)) {
    td.innerHTML = `<span class="ok">✓ enviado</span>`;
  } else {
    const b = document.createElement("button");
    const n = j.progresso[d.classe] ?? 0;
    b.textContent = j.auto && n ? `Enviar (${n}/${j.quadros_envio})` : "Enviar";
    b.title = `Mandar "${nome}" ao juiz agora`;
    b.dataset.classe = d.classe;
    b.dataset.conf = d.conf;
    td.append(b);
  }
  return td;
}

async function enviarAoJuiz(classe, conf) {
  const r = await fetch("/api/visao", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enviar: classe, conf }),
  }).then((x) => x.json()).catch(() => ({ ok: false, erro: "sem resposta do servidor" }));
  aviso(r.ok ? `Enviado ao juiz: ${classe} (${conf.toFixed(2)})` : `Não enviado: ${r.erro}`);
}

// a tabela é refeita 10x por segundo: o "click" se perderia se o botão fosse trocado entre apertar e
// soltar, então o envio reage ao apertar, num ouvinte só na tabela
$("v-lista").addEventListener("pointerdown", (ev) => {
  const b = ev.target.closest("button[data-classe]");
  if (b) enviarAoJuiz(b.dataset.classe, Number(b.dataset.conf));
});

$("btn-liberar").addEventListener("click", async () => {
  if (!confirm("Liberar o reenvio? Os tipos já enviados poderão ser enviados de novo.")) return;
  await ajustarVisao({ liberar: true });
});

function atualizarVisao(v, j) {
  $("visao").hidden = !v;
  if (!v) return;
  atualizarJuiz(j);
  if (!visaoIniciada) {
    // controles começam com o que está no servidor
    $("chk-caixas").checked = v.mostrar;
    $("rng-conf").value = Math.round(v.conf_min * 100);
    $("l-conf").textContent = v.conf_min.toFixed(2);
    const sel = $("sel-modelo");
    for (const m of v.modelos ?? []) sel.append(new Option(m, m));
    visaoIniciada = true;
  }
  if (!trocandoModelo && document.activeElement !== $("sel-modelo")) $("sel-modelo").value = v.modelo_caminho;
  const velho = v.idade_ms == null || v.idade_ms > 1500;
  $("v-info").textContent = velho
    ? `${v.modelo} · sem quadros novos`
    : `${v.modelo} · ${v.fps} det/s · ${v.ms} ms`;
  const corpo = $("v-lista");
  if (velho || !v.dets.length) {
    corpo.innerHTML = `<tr><td colspan="5" class="vazio">${velho ? "aguardando vídeo" : "nenhum artefato à vista"}</td></tr>`;
    return;
  }
  corpo.innerHTML = "";
  for (const d of v.dets) {
    const a = ARTEFATOS[d.classe] ?? { nome: d.classe, cor: "#fff" };
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><i class="ponto"></i></td><td>${d.conf.toFixed(2)}</td>
      <td>${d.ang_deg == null ? "—" : `${d.ang_deg > 0 ? "+" : ""}${d.ang_deg.toFixed(1)}°`}</td><td>${d.pontos ?? "—"}</td>`;
    tr.querySelector(".ponto").style.background = a.cor;
    tr.firstElementChild.append(a.nome);
    if (j) tr.append(celulaJuiz(d, j));
    corpo.append(tr);
  }
}

// ---- AprilTags: lista, mira e botão "Seguir AprilTag" (servidor: SeguidorTags)
let seguirTag = false;
function atualizarTags(a, modo) {
  $("tags").hidden = !a;
  if (!a) return;
  seguirTag = a.seguir;
  const btn = $("btn-seguir");
  btn.classList.toggle("ativo", a.seguir);
  btn.textContent = a.seguir ? "Parar de seguir" : "Seguir AprilTag";
  $("btn-coletado").classList.toggle("ativo", !!a.retorno);
  $("btn-coletado").textContent = a.retorno ? "Voltando à base…" : "Artefato coletado → base";
  const [v, w] = a.cmd_pi;
  $("tg-motivo").textContent = a.ativo
    ? `${a.motivo} · Pi: linear ${v.toFixed(2)} · giro ${w.toFixed(2)}${a.pi ? "" : " (Pi desconectado)"}`
    : a.motivo + (a.seguir && modo !== "AUTONOMO" ? " — aperte Autônomo" : "");
  $("tg-info").textContent = a.fps ? `${a.familia} · ${a.fps} quadros/s · ${a.ms} ms` : `${a.familia} · sem quadros novos`;
  const mira = $("tg-mira");
  mira.querySelectorAll(".marca").forEach((m) => m.remove());
  for (const t of a.tags) {
    const m = document.createElement("i");
    m.className = "marca" + (a.ativo && t.id === a.alvo ? " alvo" : "");
    m.style.left = `${50 + Math.max(-50, Math.min(50, (t.ang_deg / 31) * 50))}%`;
    m.title = `tag ${t.id}`;
    mira.append(m);
  }
  const corpo = $("tg-lista");
  if (!a.tags.length) {
    corpo.innerHTML = `<tr><td colspan="4" class="vazio">nenhuma tag à vista</td></tr>`;
    return;
  }
  corpo.innerHTML = a.tags.map((t) => {
    const lado = Math.abs(t.ang_deg) < 3 ? "de frente" : t.ang_deg > 0 ? "direita →" : "← esquerda";
    const alvo = a.ativo && t.id === a.alvo ? " ◎" : "";
    return `<tr><td>${t.id}${alvo}</td><td>${(t.dist_m * 100).toFixed(0)} cm</td>
      <td>${t.ang_deg > 0 ? "+" : ""}${t.ang_deg.toFixed(1)}°</td><td>${lado}</td></tr>`;
  }).join("");
}
$("btn-coletado").addEventListener("click", async () => {
  const r = await fetch("/api/visao", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ coletado: true }),
  }).then((x) => x.json()).catch(() => ({ ok: false }));
  aviso(r.ok ? "Artefato coletado: indo devagar até a base de descarga" : (r.erro ?? "Não foi possível"));
});
$("btn-seguir").addEventListener("click", async () => {
  const r = await fetch("/api/visao", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ seguir_tag: !seguirTag }),
  }).then((x) => x.json()).catch(() => ({ ok: false }));
  aviso(r.ok ? (r.seguir ? "Seguir AprilTag: ligado (age no modo Autônomo)" : "Seguir AprilTag: desligado") : (r.erro ?? "Não foi possível"));
});

async function ajustarVisao(dados) {
  const r = await fetch("/api/visao", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(dados),
  }).then((x) => x.json()).catch(() => ({ ok: false }));
  if (!r.ok) aviso("Não foi possível ajustar o reconhecimento");
}
$("chk-caixas").addEventListener("change", (e) => ajustarVisao({ mostrar: e.target.checked }));
let trocandoModelo = false;
$("sel-modelo").addEventListener("change", async (e) => {
  trocandoModelo = true;
  e.target.disabled = true;
  aviso(`Carregando ${e.target.value} …`);
  await ajustarVisao({ modelo: e.target.value });
  e.target.disabled = false;
  trocandoModelo = false;
  aviso(`Modelo: ${e.target.value}`);
});
$("rng-conf").addEventListener("input", (e) => ($("l-conf").textContent = (e.target.value / 100).toFixed(2)));
$("rng-conf").addEventListener("change", (e) => ajustarVisao({ conf: e.target.value / 100 }));

// desenha em ritmo de tela, não a cada pacote
function quadro() {
  gBat.desenhar(); gTof.desenhar(); gRodas.desenhar(); desenharMapa();
  requestAnimationFrame(quadro);
}
requestAnimationFrame(quadro);

const sse = new EventSource("/api/telemetria");
sse.onmessage = (e) => receberTelemetria(JSON.parse(e.data));
sse.onerror = () => {
  $("selo-servidor").classList.remove("on");
  $("selo-mqtt").classList.remove("on");
};

// ---------------------------------------------------------------------- braço: vista lateral
// Só um desenho controlado pelo mouse. O traçado usa os ângulos para posicionar os elos na tela;
// as contas de verdade (com offsets dos servos etc.) ficam em cinematica.js.
const lat = { canvas: $("c-lateral"), arrastando: null };
lat.tela = prepararCanvas(lat.canvas, desenharLateral);

function geometriaLateral() {
  const w = lat.tela.largura(), h = lat.tela.altura();
  const alcance = BRACO.L1_cm + BRACO.L2_cm;
  const xMin = -10, xMax = alcance + 4, zMin = -BRACO.alturaOmbro_cm - 3, zMax = alcance + 3;
  const s = Math.min(w / (xMax - xMin), h / (zMax - zMin));
  const ox = (w - (xMax - xMin) * s) / 2 - xMin * s;
  const oz = h - (h - (zMax - zMin) * s) / 2 + zMin * s;
  const px = (x, z) => [ox + x * s, oz - z * s];
  const cm = ([x, y]) => [(x - ox) / s, (oz - y) / s];
  const a1 = rad(ui.braco.ombro), a2 = rad(ui.braco.ombro + ui.braco.cotovelo);
  const cotovelo = [BRACO.L1_cm * Math.cos(a1), BRACO.L1_cm * Math.sin(a1)];
  const ponta = [cotovelo[0] + BRACO.L2_cm * Math.cos(a2), cotovelo[1] + BRACO.L2_cm * Math.sin(a2)];
  return { w, h, s, px, cm, ombro: px(0, 0), cotovelo: px(...cotovelo), ponta: px(...ponta), a2 };
}

function desenharLateral() {
  const { ctx } = lat.tela;
  const g = geometriaLateral();
  ctx.clearRect(0, 0, g.w, g.h);

  // chão, chassi e alcance
  ctx.strokeStyle = cor("--grade");
  ctx.lineWidth = 1;
  const [, yChao] = g.px(0, -BRACO.alturaOmbro_cm);
  ctx.beginPath(); ctx.moveTo(0, yChao); ctx.lineTo(g.w, yChao); ctx.stroke();
  ctx.fillStyle = cor("--borda");
  const [cx0, cy0] = g.px(-9, -BRACO.alturaOmbro_cm + 9);
  ctx.fillRect(cx0, cy0, 18 * g.s, 7 * g.s);
  ctx.setLineDash([4, 5]);
  ctx.beginPath();
  ctx.arc(...g.ombro, (BRACO.L1_cm + BRACO.L2_cm) * g.s, -Math.PI, 0.25);
  ctx.stroke();
  ctx.setLineDash([]);

  // alvo da cinemática inversa
  if (ui.cinematica === "inversa" && ui.alvo) {
    const [tx, ty] = g.px(ui.alvo.x, ui.alvo.z);
    ctx.strokeStyle = cor("--alerta");
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(tx, ty, 9, 0, 2 * Math.PI);
    ctx.moveTo(tx - 15, ty); ctx.lineTo(tx + 15, ty);
    ctx.moveTo(tx, ty - 15); ctx.lineTo(tx, ty + 15);
    ctx.stroke();
  }

  // elos
  const elo = (a, b, destaque) => {
    ctx.strokeStyle = destaque ? cor("--destaque") : cor("--texto-2");
    ctx.lineWidth = 9;
    ctx.lineCap = "round";
    ctx.beginPath(); ctx.moveTo(...a); ctx.lineTo(...b); ctx.stroke();
  };
  elo(g.ombro, g.cotovelo, lat.arrastando === "ombro");
  elo(g.cotovelo, g.ponta, lat.arrastando === "cotovelo");

  // garra: dois dedos que abrem e fecham conforme o controle
  if (ui.braco.ferramenta !== "vassoura") {
    const abertura = rad(35 * (1 - ui.braco.garra / 100) + 4);
    const dir = -g.a2; // tela tem y para baixo
    ctx.strokeStyle = cor("--texto");
    ctx.lineWidth = 3;
    for (const sinal of [1, -1]) {
      const a = dir + sinal * abertura;
      ctx.beginPath();
      ctx.moveTo(...g.ponta);
      ctx.lineTo(g.ponta[0] + 18 * Math.cos(a), g.ponta[1] + 18 * Math.sin(a));
      ctx.stroke();
    }
  } else {
    const a = -g.a2 + Math.PI / 2;
    ctx.strokeStyle = cor("--alerta");
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.moveTo(g.ponta[0] + 14 * Math.cos(a), g.ponta[1] + 14 * Math.sin(a));
    ctx.lineTo(g.ponta[0] - 14 * Math.cos(a), g.ponta[1] - 14 * Math.sin(a));
    ctx.stroke();
  }

  // juntas
  ctx.fillStyle = cor("--painel");
  ctx.strokeStyle = cor("--texto");
  ctx.lineWidth = 2;
  for (const p of [g.ombro, g.cotovelo]) {
    ctx.beginPath(); ctx.arc(...p, 7, 0, 2 * Math.PI); ctx.fill(); ctx.stroke();
  }
}

function eloSobOMouse(p) {
  const g = geometriaLateral();
  const d1 = distSegmento(p, g.ombro, g.cotovelo);
  const d2 = Math.min(distSegmento(p, g.cotovelo, g.ponta), Math.hypot(p[0] - g.ponta[0], p[1] - g.ponta[1]) - 6);
  if (Math.min(d1, d2) > 22) return null;
  return d2 <= d1 ? "cotovelo" : "ombro";
}

function moverLateral(p) {
  const g = geometriaLateral();
  const [x, z] = g.cm(p);
  if (ui.cinematica === "inversa") {
    const alcance = BRACO.L1_cm + BRACO.L2_cm;
    const r = Math.hypot(x, z);
    ui.alvo = r > alcance ? { x: (x * alcance) / r, z: (z * alcance) / r } : { x, z };
    const sol = cinematicaInversa(ui.alvo.x, ui.alvo.z);
    if (sol) {
      ui.braco.ombro = limitar(sol.ombro, BRACO.limites.ombro);
      ui.braco.cotovelo = limitar(sol.cotovelo, BRACO.limites.cotovelo);
    }
  } else if (lat.arrastando === "ombro") {
    ui.braco.ombro = limitar(graus(Math.atan2(z, x)), BRACO.limites.ombro);
  } else if (lat.arrastando === "cotovelo") {
    const [ex, ez] = g.cm(g.cotovelo);
    let rel = graus(Math.atan2(z - ez, x - ex)) - ui.braco.ombro;
    rel = ((rel + 540) % 360) - 180;
    ui.braco.cotovelo = limitar(rel, BRACO.limites.cotovelo);
  }
  mudouBraco();
}

lat.canvas.addEventListener("pointerdown", (ev) => {
  const p = pontoNoCanvas(lat.canvas, ev);
  lat.arrastando = ui.cinematica === "inversa" ? "alvo" : eloSobOMouse(p);
  if (!lat.arrastando) return;
  lat.canvas.setPointerCapture(ev.pointerId);
  moverLateral(p);
});
lat.canvas.addEventListener("pointermove", (ev) => {
  const p = pontoNoCanvas(lat.canvas, ev);
  if (lat.arrastando) return moverLateral(p);
  lat.canvas.style.cursor = ui.cinematica === "inversa" ? "crosshair" : eloSobOMouse(p) ? "grab" : "default";
});
const soltarLateral = () => {
  lat.arrastando = null;
  desenharLateral();
};
lat.canvas.addEventListener("pointerup", soltarLateral);
lat.canvas.addEventListener("pointercancel", soltarLateral);

document.querySelectorAll("[data-cin]").forEach((b) =>
  b.addEventListener("click", () => {
    ui.cinematica = b.dataset.cin;
    document.querySelectorAll("[data-cin]").forEach((x) => x.classList.toggle("ativo", x === b));
    $("dica-braco").textContent =
      ui.cinematica === "inversa"
        ? "Clique ou arraste para posicionar o alvo da ponta"
        : "Arraste o elo 1 (ombro) ou o elo 2 (cotovelo)";
    if (ui.cinematica === "inversa" && !ui.alvo) {
      ui.alvo = { x: BRACO.L1_cm * 0.9, z: 0 };
    }
    mudouBraco(false);
  })
);

// ------------------------------------------------------------------------- braço: vista de cima
const topo = { canvas: $("c-topo"), arrastando: false };
topo.tela = prepararCanvas(topo.canvas, desenharTopo);

function geometriaTopo() {
  const w = topo.tela.largura(), h = topo.tela.altura();
  const r = Math.min(w / 2 - 16, h - 28);
  return { w, h, r, c: [w / 2, h - 14] };
}

function desenharTopo() {
  const { ctx } = topo.tela;
  const { w, h, r, c } = geometriaTopo();
  ctx.clearRect(0, 0, w, h);
  ctx.strokeStyle = cor("--grade");
  ctx.lineWidth = 1;
  ctx.beginPath(); ctx.arc(...c, r, Math.PI, 2 * Math.PI); ctx.lineTo(c[0] - r, c[1]); ctx.stroke();
  ctx.fillStyle = cor("--texto-2");
  ctx.font = "10px " + cor("--mono");
  for (const g of [0, 45, 90, 135, 180]) {
    const a = rad(g);
    const [x, y] = [c[0] + (r + 2) * Math.cos(a), c[1] - (r + 2) * Math.sin(a)];
    ctx.textAlign = g < 90 ? "left" : g > 90 ? "right" : "center";
    ctx.fillText(`${g}°`, x, y - 3);
  }
  ctx.fillStyle = cor("--borda");
  ctx.fillRect(c[0] - 18, c[1] - 10, 36, 20); // chassi
  const a = rad(ui.braco.base);
  const fim = [c[0] + r * 0.82 * Math.cos(a), c[1] - r * 0.82 * Math.sin(a)];
  ctx.strokeStyle = topo.arrastando ? cor("--destaque") : cor("--texto-2");
  ctx.lineWidth = 7;
  ctx.lineCap = "round";
  ctx.beginPath(); ctx.moveTo(...c); ctx.lineTo(...fim); ctx.stroke();
  ctx.fillStyle = cor("--destaque");
  ctx.beginPath(); ctx.arc(...fim, 8, 0, 2 * Math.PI); ctx.fill();
}

function moverTopo(p) {
  const { c } = geometriaTopo();
  let g = graus(Math.atan2(c[1] - p[1], p[0] - c[0]));
  if (g < -90) g = 180; // abaixo da linha da base, à esquerda
  else if (g < 0) g = 0;
  ui.braco.base = limitar(g, BRACO.limites.base);
  mudouBraco();
}
topo.canvas.addEventListener("pointerdown", (ev) => {
  topo.arrastando = true;
  topo.canvas.setPointerCapture(ev.pointerId);
  moverTopo(pontoNoCanvas(topo.canvas, ev));
});
topo.canvas.addEventListener("pointermove", (ev) => topo.arrastando && moverTopo(pontoNoCanvas(topo.canvas, ev)));
topo.canvas.addEventListener("pointerup", () => { topo.arrastando = false; desenharTopo(); });
topo.canvas.style.cursor = "grab";

// ---------------------------------------------------------------------- braço: garra e envio
$("rng-garra").addEventListener("input", (e) => {
  ui.braco.garra = Number(e.target.value);
  mudouBraco();
});
$("sel-ferramenta").addEventListener("change", (e) => {
  ui.braco.ferramenta = e.target.value;
  $("rng-garra").disabled = ui.braco.ferramenta === "vassoura";
  mudouBraco();
});
$("btn-recolher").addEventListener("click", () => {
  ui.braco.ombro = 110;
  ui.braco.cotovelo = -140;
  mudouBraco();
});
$("btn-enviar-braco").addEventListener("click", () => enviarBraco(true));

function atualizarLeituras() {
  const b = ui.braco;
  $("l-base").textContent = `${fmt(b.base)}°`;
  $("l-ombro").textContent = `${fmt(b.ombro)}°`;
  $("l-cotovelo").textContent = `${fmt(b.cotovelo)}°`;
  $("l-garra").textContent = b.ferramenta === "vassoura" ? "—" : `${b.garra}%`;
  const p = cinematicaDireta(b.ombro, b.cotovelo);
  $("l-ponta").textContent = p ? `x ${fmt(p.x_cm, 1)} · z ${fmt(p.z_cm, 1)} cm` : "— (FK pendente)";
  if (ui.cinematica === "inversa" && ui.alvo) {
    const sol = cinematicaInversa(ui.alvo.x, ui.alvo.z);
    $("l-alvo").textContent = `x ${fmt(ui.alvo.x, 1)} · z ${fmt(ui.alvo.z, 1)} cm${sol ? "" : " (IK pendente)"}`;
  } else {
    $("l-alvo").textContent = "—";
  }
}

let ultimoEnvio = 0, envioPendente = null;
function mudouBraco(enviarAgora = true) {
  desenharLateral();
  desenharTopo();
  atualizarLeituras();
  if (!enviarAgora || !$("chk-envio").checked) return;
  // no máximo 10 comandos por segundo enquanto arrasta; o último sempre é enviado
  const espera = 100 - (performance.now() - ultimoEnvio);
  clearTimeout(envioPendente);
  if (espera <= 0) enviarBraco();
  else envioPendente = setTimeout(enviarBraco, espera);
}

function enviarBraco(explicito = false) {
  if (ui.modo !== "MANUAL" || ui.estop) {
    if (explicito) aviso("O braço só é comandado no modo Manual");
    return;
  }
  ultimoEnvio = performance.now();
  const b = ui.braco;
  enviar({
    tipo: "braco",
    base: Math.round(b.base), ombro: Math.round(b.ombro), cotovelo: Math.round(b.cotovelo),
    garra: b.garra, ferramenta: b.ferramenta, cinematica: ui.cinematica,
    alvo: ui.cinematica === "inversa" && ui.alvo ? { x_cm: +ui.alvo.x.toFixed(1), z_cm: +ui.alvo.z.toFixed(1) } : null,
  });
}
atualizarLeituras();

// ------------------------------------------------------------------------------------ condução
const teclas = new Set();
const MAPA_TECLAS = { w: "frente", arrowup: "frente", s: "re", arrowdown: "re", a: "esq", arrowleft: "esq", d: "dir", arrowright: "dir" };
let ultimoCmd = { v: 0, w: 0 };

function comandoConducao() {
  const vmax = Number($("rng-vmax").value) / 100; // m/s
  const v = (teclas.has("frente") ? vmax : 0) - (teclas.has("re") ? vmax : 0);
  const w = ((teclas.has("esq") ? 1 : 0) - (teclas.has("dir") ? 1 : 0)) * vmax * 6; // rad/s
  return { v: +v.toFixed(3), w: +w.toFixed(3) };
}

function atualizarPad() {
  document.querySelectorAll("[data-dir]").forEach((b) => b.classList.toggle("pressionado", teclas.has(b.dataset.dir)));
  const c = comandoConducao();
  $("l-cmd").textContent = `v ${(c.v * 100).toFixed(0)} cm/s · ω ${c.w.toFixed(2)} rad/s`;
}

// enquanto houver tecla apertada, reenvia a 10 Hz (o robô para sozinho se o comando sumir)
setInterval(() => {
  if (modoSerial) return; // no teste serial o pad fica escondido
  if (ui.modo !== "MANUAL" || ui.estop) {
    teclas.clear();
    atualizarPad();
    return;
  }
  const c = comandoConducao();
  const parado = !c.v && !c.w;
  if (parado && !ultimoCmd.v && !ultimoCmd.w) return;
  enviar({ tipo: "conducao", ...c });
  ultimoCmd = c;
}, 100);

const digitando = (ev) => ["INPUT", "SELECT", "TEXTAREA"].includes(ev.target.tagName) && ev.target.type !== "range";
window.addEventListener("keydown", (ev) => {
  if (digitando(ev)) return;
  if (ev.key.toLowerCase() === "f" && !ev.repeat && !ev.ctrlKey && !ev.altKey && !ev.metaKey) {
    // foto do vídeo ampliado; sem nenhum ampliado, do primeiro vídeo
    const tile = document.querySelector(".video.ampliado") || document.querySelector(".video");
    if (tile) tirarFoto(tile.dataset.id, tile);
    return;
  }
  if (ev.key.toLowerCase() === "y" && !ev.repeat && telem?.autonomia) {
    apertarY(); // como o Y do controle
    return;
  }
  if (ev.code === "Space") {
    ev.preventDefault();
    if (!ui.estop) enviar({ tipo: "estop", ativo: true }); // espaço só aciona; liberar é pelo botão
    return;
  }
  const dir = MAPA_TECLAS[ev.key.toLowerCase()];
  if (!dir) return;
  ev.preventDefault();
  if (modoSerial || ui.modo !== "MANUAL" || ui.estop) return;
  teclas.add(dir);
  atualizarPad();
});
window.addEventListener("keyup", (ev) => {
  const dir = MAPA_TECLAS[ev.key.toLowerCase()];
  if (dir) { teclas.delete(dir); atualizarPad(); }
});
window.addEventListener("blur", () => { teclas.clear(); atualizarPad(); });

document.querySelectorAll("[data-dir]").forEach((b) => {
  const soltar = () => { teclas.delete(b.dataset.dir); atualizarPad(); };
  b.addEventListener("pointerdown", (ev) => {
    if (ui.modo !== "MANUAL" || ui.estop) return;
    b.setPointerCapture(ev.pointerId);
    teclas.add(b.dataset.dir);
    atualizarPad();
  });
  b.addEventListener("pointerup", soltar);
  b.addEventListener("pointercancel", soltar);
});
$("rng-vmax").addEventListener("input", (e) => {
  $("l-vmax").textContent = `${e.target.value} cm/s`;
  atualizarPad();
});
atualizarPad();

// ------------------------------------------------------------- TESTE: Arduino direto pela USB
// Só ativo com servidor.py --serial. Sliders por roda mandam "M <esq> <dir>" (potência -255..255),
// reenviados a cada 200 ms enquanto algum for diferente de 0 (o Arduino para sozinho após 2 s sem
// comando). Encoders e log serial vêm de GET /api/serial a cada 200 ms.
const enviarSerial = (cmd) =>
  fetch("/api/serial", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cmd) })
    .then((r) => r.json())
    .catch(() => ({ ok: false, erro: "sem resposta do servidor" }));

const potencias = () => ({ esq: Number($("rng-esq").value), dir: Number($("rng-dir").value) });
let ultimaPot = { esq: 0, dir: 0 };

function mostrarPotencias() {
  const p = potencias();
  $("l-esq").textContent = p.esq;
  $("l-dir").textContent = p.dir;
}

async function enviarPotencias() {
  if (ui.modo !== "MANUAL" || ui.estop) return;
  const p = potencias();
  if (!p.esq && !p.dir && !ultimaPot.esq && !ultimaPot.dir) return;
  ultimaPot = p;
  const r = await enviarSerial({ acao: "motores", ...p });
  if (!r.ok && r.erro) aviso(`Serial: ${r.erro}`);
}

function zerarSliders() {
  const tinha = Number($("rng-esq").value) || Number($("rng-dir").value);
  $("rng-esq").value = 0;
  $("rng-dir").value = 0;
  ultimaPot = { esq: 0, dir: 0 };
  mostrarPotencias();
  return tinha;
}

for (const id of ["rng-esq", "rng-dir"]) {
  $(id).addEventListener("input", (e) => {
    if ($("chk-juntas").checked) $(id === "rng-esq" ? "rng-dir" : "rng-esq").value = e.target.value;
    mostrarPotencias();
    enviarPotencias();
  });
}
$("btn-serial-parar").addEventListener("click", () => {
  zerarSliders();
  enviarSerial({ acao: "parar" });
});
$("btn-serial-zerar").addEventListener("click", () => enviarSerial({ acao: "zerar" }));
$("chk-ocultar-e").addEventListener("change", desenharLog);

const logSerial = [];
let ultimoN = 0;
function desenharLog() {
  const el = $("log-serial");
  const noFim = el.scrollTop + el.clientHeight >= el.scrollHeight - 4;
  const ocultarE = $("chk-ocultar-e").checked;
  el.textContent = "";
  for (const l of logSerial) {
    if (ocultarE && l.dir === "RX" && l.texto.startsWith("E ")) continue;
    const linha = document.createElement("span");
    linha.className = l.dir === "TX" ? "tx" : l.dir === "RX" ? "rx" : "sis";
    const hora = new Date(l.t * 1000).toLocaleTimeString("pt-BR", { hour12: false }) + "." + String(Math.floor((l.t % 1) * 1000)).padStart(3, "0");
    linha.textContent = `${hora} ${l.dir.padEnd(2)} ${l.texto}\n`;
    el.append(linha);
  }
  if (noFim) el.scrollTop = el.scrollHeight;
}

async function lerSerial() {
  let d;
  try {
    d = await (await fetch(`/api/serial?desde=${ultimoN}`)).json();
  } catch {
    return;
  }
  const selo = $("selo-serial");
  selo.classList.toggle("on", d.conectado);
  $("l-serial-status").textContent = d.conectado ? `conectado · ${d.porta}` : `desconectado · ${d.porta}${d.erro ? " · " + d.erro : ""}`;
  $("l-serial-status").classList.toggle("selo-erro", !d.conectado);
  const e = d.encoders;
  $("e-cont-esq").textContent = e ? e.cont_esq : "—";
  $("e-cont-dir").textContent = e ? e.cont_dir : "—";
  $("e-vel-esq").textContent = e ? e.vel_esq : "—";
  $("e-vel-dir").textContent = e ? e.vel_dir : "—";
  if (d.log.length) {
    // o servidor guarda 200 linhas; se ele reiniciou, a numeração recomeça
    if (d.log[0].n <= ultimoN) logSerial.length = 0;
    logSerial.push(...d.log);
    logSerial.splice(0, Math.max(0, logSerial.length - 200));
    ultimoN = d.log[d.log.length - 1].n;
    desenharLog();
  }
}

function iniciarSerial() {
  modoSerial = true;
  teclas.clear();
  atualizarPad();
  $("painel-pad").hidden = true;
  $("painel-serial").hidden = false;
  $("selo-serial").hidden = false;
  mostrarPotencias();
  atualizarTravas();
  setInterval(enviarPotencias, 200);
  setInterval(lerSerial, 200);
  lerSerial();
}

// --------------------------------------------------------------------------------- controle de Xbox
// Lido pela API de gamepad do navegador; o estado vai ao servidor (POST /api/controle) 20x por segundo
// e de lá ao Raspberry por WebSocket (pi/comandos_pi.py). Mapeamento combinado com a equipe:
//   View: carrinho <-> garra   B: PARAR   Menu: Manual <-> Autônomo
//   carrinho: RT frente, LT ré, analógico esq. ←→ gira
//   garra (cinemática direta): setas ← → = base, analógico esq. ↑↓ = ombro, dir. ↑↓ = cotovelo,
//          RT fecha, LT abre, RB/LB pá (+/- graus), Y próxima ferramenta, A recolher
// Ombro e cotovelo usam "âncora relativa": o analógico define um alvo a partir de onde a junta parou
// (com curva de resposta: mais fino perto do centro); a junta caminha até o alvo com velocidade
// máxima limitada, então movimentos bruscos do analógico viram movimento contínuo. Ao soltar, a junta
// para onde está e esse ângulo vira o novo centro. A base gira com velocidade constante nas setas.
const BOTAO = { A: 0, B: 1, X: 2, Y: 3, LB: 4, RB: 5, LT: 6, RT: 7, VIEW: 8, MENU: 9, ESQ: 14, DIR: 15 };
const ctl = {
  cfg: null,
  modo: "carrinho",
  juntas: null, // {base_deg, ombro_deg, cotovelo_deg} comandado (suavizado), na convenção de cinematica.js
  alvo: null, // para onde cada junta está indo
  ancora: null,
  garra: 0,
  pa: null, // ângulo do servo da pá (null até o Arduino informar ou o config dar o inicial)
  ferramenta: 0,
  antes: [], // botões apertados no ciclo anterior (para detectar o toque)
  t: performance.now(),
  mexeu: false, // o operador já mexeu no braço (não sobrescrever com a posição vinda do Arduino)
  posOk: false, // o Arduino já disse onde braço, garra e pá estão (antes disso não se manda nada a eles)
  conectado: false,
  enviando: false,
};

fetch("/api/controle").then((r) => r.json()).then((r) => {
  ctl.cfg = r.config;
  const j = r.config.juntas_inicial;
  definirJuntas(j);
  ctl.ferramenta = 0;
  mostrarControle();
}).catch(() => {});

const limitar2 = (v, [a, b]) => Math.min(b, Math.max(a, v));

function zonaMorta(v) {
  const dz = ctl.cfg?.zona_morta ?? 0.12;
  return Math.abs(v) < dz ? 0 : Math.sign(v) * (Math.abs(v) - dz) / (1 - dz);
}

// posição imediata (início, Recolher no alvo, resposta do Arduino): junta, alvo e âncora juntos
function definirJuntas(j) {
  ctl.juntas = { base_deg: j.base_deg, ombro_deg: j.ombro_deg, cotovelo_deg: j.cotovelo_deg };
  ctl.alvo = { ...ctl.juntas };
  ctl.ancora = { ...ctl.juntas };
}

// eixo com âncora: solto -> a junta para onde está e vira o centro; inclinado -> alvo = centro + curva(v) * alcance
function eixoAncorado(nome, v, alcance) {
  if (v === 0) {
    if (!ctl.recolhendo) ctl.alvo[nome] = ctl.ancora[nome] = ctl.juntas[nome];
    return;
  }
  if (ctl.recolhendo) {
    // mexeu no analógico durante o Recolher: cancela e passa a valer de onde as juntas estão
    ctl.recolhendo = false;
    ctl.ancora = { ...ctl.juntas };
    ctl.alvo = { ...ctl.juntas };
  }
  ctl.mexeu = true;
  const curvado = Math.sign(v) * Math.abs(v) ** ctl.cfg.suavizacao.curva;
  ctl.alvo[nome] = limitar2(ctl.ancora[nome] + curvado * alcance, ctl.cfg.limites[nome]);
}

// leva cada junta em direção ao alvo, no máximo junta_deg_s graus por segundo
function aproximarJuntas(dt, degS = ctl.cfg.suavizacao.junta_deg_s) {
  const passo = degS * dt;
  let chegou = true;
  for (const n of ["ombro_deg", "cotovelo_deg", "base_deg"]) {
    const falta = ctl.alvo[n] - ctl.juntas[n];
    ctl.juntas[n] += Math.abs(falta) <= passo ? falta : Math.sign(falta) * passo;
    chegou &&= Math.abs(falta) <= passo;
  }
  if (chegou) ctl.recolhendo = false;
}

function tocou(gp, b) {
  return gp.buttons[b]?.pressed && !ctl.antes[b];
}

async function postarControle(estado) {
  try {
    const r = await fetch("/api/controle", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(estado),
    }).then((x) => x.json());
    ctl.enviando = r.ok;
    if (!r.ok) $("c-aviso").textContent = r.erro;
  } catch {
    ctl.enviando = false;
  }
}

function lerControle() {
  const gp = [...(navigator.getGamepads?.() ?? [])].find((p) => p && p.connected);
  const agora = performance.now();
  const dt = Math.min(0.2, (agora - ctl.t) / 1000);
  ctl.t = agora;
  if (!gp || !ctl.cfg || !ctl.juntas) {
    if (ctl.conectado) {
      postarControle({ stop: true }); // controle sumiu: parada imediata
      ctl.conectado = false;
      ctl.vel = [0, 0];
      refletirNaInterface();
    }
    mostrarControle();
    return;
  }
  ctl.conectado = true;
  ctl.nome = gp.id;

  // Só a janela em foco comanda. Sem foco o navegador entrega o controle zerado, e uma segunda aba da
  // interface aberta (ou esta, atrás de outra janela) ficaria mandando "parado" por cima de quem dirige.
  if (!document.hasFocus()) {
    if (ctl.comFoco) postarControle({ stop: true }); // acabou de perder o foco: para, uma vez
    ctl.comFoco = false;
    ctl.antes = [];
    ctl.vel = [0, 0];
    mostrarControle();
    $("c-aviso").textContent = "Esta janela não está em foco: clique nela para comandar o robô.";
    return;
  }
  ctl.comFoco = true;

  // Entrada no Manual: braço, garra e pá vão DEVAGAR até a posição base (config posicao_manual).
  // Enquanto isso o operador dirige, mas não mexe no braço; ao chegar, ele volta a mandar.
  const emManual = ui.modo === "MANUAL" && !ui.estop;
  const pm = ctl.cfg.posicao_manual;
  // Só uma troca de modo PARA o Manual dispara a ida à posição base. Queda e volta da ligação com o
  // Pi (posOk falso por um instante) ou soltar a emergência NÃO disparam: o braço fica onde está.
  const modoManual = ui.modo === "MANUAL";
  if (modoManual && !ctl.estavaManual) ctl.entradaPendente = true;
  if (!modoManual) ctl.entradaPendente = false;
  ctl.estavaManual = modoManual;
  if (emManual && ctl.entradaPendente && ctl.posOk && pm) {
    ctl.entradaPendente = false;
    ctl.entrando = true;
    ctl.mexeu = true; // a posição que chega do Arduino não pode mais sobrescrever o alvo
    ctl.alvo ={ base_deg: pm.base_deg, ombro_deg: pm.ombro_deg, cotovelo_deg: pm.cotovelo_deg };
    ctl.ancora = { ...ctl.alvo };
    aviso("Manual: braço indo devagar para a posição base");
  }
  if (!emManual) ctl.entrando = false;
  if (ctl.entrando) {
    const chegouJuntas = (() => { aproximarJuntas(dt, pm.junta_deg_s); return ["base_deg", "ombro_deg", "cotovelo_deg"]
      .every((n) => Math.abs(ctl.juntas[n] - ctl.alvo[n]) < 0.01); })();
    const ir = (v, alvo, vel) => (Math.abs(alvo - v) <= vel * dt ? alvo : v + Math.sign(alvo - v) * vel * dt);
    ctl.garra = ir(ctl.garra, pm.garra_pct, pm.garra_pct_s);
    if (ctl.pa !== null) ctl.pa = ir(ctl.pa, pm.pa_deg, pm.pa_deg_s);
    if (chegouJuntas && ctl.garra === pm.garra_pct && (ctl.pa === null || ctl.pa === pm.pa_deg)) {
      ctl.entrando = false;
      ctl.mexeu = true;
      aviso("Braço na posição base");
    }
  }

  // botões que valem nos dois modos
  if (tocou(gp, BOTAO.B) && !ui.estop) enviar({ tipo: "estop", ativo: true });
  if (tocou(gp, BOTAO.VIEW)) ctl.modo = ctl.modo === "carrinho" ? "garra" : "carrinho";
  // com a autonomia ligada, Y (nos dois modos) encerra a coleta/descarga; não há troca de ferramenta
  const comAutonomia = !!telem?.autonomia;
  if (comAutonomia && tocou(gp, BOTAO.Y)) apertarY();
  if (tocou(gp, BOTAO.MENU)) {
    if (ui.estop) aviso("Libere a parada de emergência antes de trocar o modo");
    else enviar({ tipo: "modo", modo: ui.modo === "MANUAL" ? "AUTONOMO" : "MANUAL" });
  }

  const rt = gp.buttons[BOTAO.RT]?.value ?? 0;
  const lt = gp.buttons[BOTAO.LT]?.value ?? 0;
  const lx = zonaMorta(gp.axes[0] ?? 0);
  const ly = zonaMorta(gp.axes[1] ?? 0);
  const ry = zonaMorta(gp.axes[3] ?? 0);
  let linear = 0;
  let angular = 0;

  if (ctl.modo === "carrinho") {
    linear = rt - lt;
    angular = -lx; // contrato: angular + = girar à esquerda; analógico para a direita gira à direita
    if (!ctl.entrando) {
      ctl.ancora = { ...ctl.juntas }; // braço termina o movimento em curso e fica parado enquanto dirige
      ctl.alvo = { ...ctl.juntas };
    }
  } else if (!ctl.entrando) {
    const a = ctl.cfg.ancora;
    eixoAncorado("ombro_deg", -ly, a.ombro_deg); // para cima = ombro sobe
    eixoAncorado("cotovelo_deg", -ry, a.cotovelo_deg); // para cima = cotovelo sobe
    // base nas setas: → gira para a direita (ângulo menor), ← para a esquerda, velocidade constante
    const giro = (gp.buttons[BOTAO.ESQ]?.pressed ? 1 : 0) - (gp.buttons[BOTAO.DIR]?.pressed ? 1 : 0);
    if (giro) {
      ctl.mexeu = true;
      ctl.alvo.base_deg = ctl.juntas.base_deg =
        limitar2(ctl.juntas.base_deg + giro * ctl.cfg.base_setas_deg_s * dt, ctl.cfg.limites.base_deg);
    }
    aproximarJuntas(dt);
    ctl.garra = limitar2(ctl.garra + (rt - lt) * ctl.cfg.garra_por_segundo * dt, [0, 100]);
    const pa = (gp.buttons[BOTAO.RB]?.pressed ? 1 : 0) - (gp.buttons[BOTAO.LB]?.pressed ? 1 : 0);
    if (pa && ctl.cfg.pa && ctl.pa !== null) {
      ctl.mexeu = true;
      ctl.pa = limitar2(ctl.pa + pa * ctl.cfg.pa.deg_s * dt, ctl.cfg.pa.limites_deg);
    }
    if (!comAutonomia && tocou(gp, BOTAO.Y)) {
      ctl.ferramenta = (ctl.ferramenta + 1) % ctl.cfg.ferramentas.length;
      aviso(`Ferramenta: ${ctl.cfg.ferramentas[ctl.ferramenta]}`);
    }
    if (tocou(gp, BOTAO.A)) {
      // vai até a posição de Recolher com a mesma suavização (não salta)
      const r = ctl.cfg.recolher;
      ctl.alvo = { base_deg: r.base_deg, ombro_deg: r.ombro_deg, cotovelo_deg: r.cotovelo_deg };
      ctl.ancora = { ...ctl.alvo };
      ctl.recolhendo = true;
      ctl.mexeu = true;
      aviso("Recolher");
    }
  }
  ctl.antes = gp.buttons.map((b) => b.pressed);
  ctl.vel = [linear, angular];
  refletirNaInterface();

  // como o resto da interface: o robô só é comandado no modo Manual e sem parada de emergência
  if (ui.modo === "MANUAL" && !ui.estop) {
    const j = ctl.juntas;
    postarControle({
      vel: [+linear.toFixed(3), +angular.toFixed(3)],
      // braço, garra e pá só depois que o Arduino disse onde estão (senão o 1º comando os faria saltar)
      juntas: ctl.posOk ? [+j.base_deg.toFixed(1), +j.ombro_deg.toFixed(1), +j.cotovelo_deg.toFixed(1)] : null,
      garra: ctl.posOk ? Math.round(ctl.garra) : null,
      pa: ctl.posOk && ctl.pa !== null ? +ctl.pa.toFixed(1) : null,
      ferramenta: ctl.cfg.ferramentas[ctl.ferramenta],
      stop: false,
    });
  }
  mostrarControle();
}

// mostra nos painéis que já existiam o que o controle está fazendo: braço (juntas desenhadas nas
// vistas lateral e de cima, garra, ferramenta) e condução (setas e v/ω); o mapa da arena anda pela
// telemetria simulada, que o servidor alimenta com o mesmo comando (POST /api/controle)
function refletirNaInterface() {
  if (ctl.conectado) {
    // os ângulos são de servo (0-180); o desenho tem outra referência, acertada por config.desenho
    const d = ctl.cfg.desenho ?? { base_deg: 0, ombro_deg: 0, cotovelo_deg: 0 };
    ui.braco.base = ctl.juntas.base_deg + d.base_deg;
    ui.braco.ombro = ctl.juntas.ombro_deg + d.ombro_deg;
    ui.braco.cotovelo = ctl.juntas.cotovelo_deg + d.cotovelo_deg;
    ui.braco.garra = Math.round(ctl.garra);
    ui.braco.ferramenta = ctl.cfg.ferramentas[ctl.ferramenta];
    $("rng-garra").value = ui.braco.garra;
    $("rng-garra").disabled = ui.braco.ferramenta === "vassoura";
    $("sel-ferramenta").value = ui.braco.ferramenta;
  }
  desenharLateral();
  desenharTopo();
  atualizarLeituras();
  const [l, a] = ctl.vel ?? [0, 0];
  const setas = { frente: l > 0.05, re: l < -0.05, esq: a > 0.05, dir: a < -0.05 };
  document.querySelectorAll("[data-dir]").forEach((b) =>
    b.classList.toggle("pressionado", teclas.has(b.dataset.dir) || (ctl.conectado && setas[b.dataset.dir])));
  if (ctl.conectado && (l || a)) $("l-cmd").textContent = `controle: linear ${l.toFixed(2)} · giro ${a.toFixed(2)}`;
}

function mostrarControle() {
  $("selo-gamepad").classList.toggle("on", ctl.conectado);
  $("selo-gamepad").textContent = ctl.conectado ? "Controle conectado" : "Controle desconectado";
  const m = $("c-modo");
  m.textContent = ctl.conectado ? (ctl.modo === "carrinho" ? "MODO CARRINHO" : "MODO GARRA") : "—";
  m.className = "c-modo" + (ctl.conectado ? " " + ctl.modo : "");
  const v = ctl.vel ?? [0, 0];
  $("c-vel").textContent = `linear ${v[0].toFixed(2)} · giro ${v[1].toFixed(2)}`;
  if (ctl.juntas) {
    $("c-juntas").textContent = `ombro ${ctl.juntas.ombro_deg.toFixed(0)}° · cotovelo ${ctl.juntas.cotovelo_deg.toFixed(0)}°`;
    $("c-base").textContent = `${ctl.juntas.base_deg.toFixed(0)}°`;
  }
  $("c-garra").textContent = `${Math.round(ctl.garra)}% fechada` + (ctl.pa === null ? "" : ` · pá ${ctl.pa.toFixed(0)}°`);
  $("c-ferr").textContent = ctl.cfg ? ctl.cfg.ferramentas[ctl.ferramenta] : "—";
  if (ctl.conectado) {
    $("c-aviso").textContent = ui.modo !== "MANUAL" || ui.estop
      ? "Robô fora do modo Manual (ou em parada): o controle não move nada. Menu = Manual."
      : `Comandando · ${ctl.nome}`;
  }
}

// ângulos iniciais das juntas vêm do Arduino (pergunta Q); status da ligação com o Pi
function atualizarControlePi(c) {
  const selo = $("selo-pi");
  if (!c) {
    selo.textContent = "Pi: servidor sem --pi-ws";
    selo.classList.remove("on");
    $("c-pi").textContent = "Inicie a interface com --pi-ws para mandar os comandos ao Raspberry.";
    return;
  }
  selo.textContent = c.conectado ? "Raspberry conectado" : "Raspberry desconectado";
  selo.classList.toggle("on", c.conectado);
  const s = c.status_pi;
  const ja = s?.juntas_arduino; // o que o Arduino diz ter aplicado (fonte da verdade)
  $("c-pi").textContent = !c.conectado
    ? `tentando ${c.url} …`
    : `serial: ${s?.serial ? s.porta : "sem Arduino"} · último: ${s?.ultimo_tx ?? "—"}` +
      (ja ? ` · Arduino: base ${ja[0]}° ombro ${ja[1]}° cotovelo ${ja[2]}°` : "") +
      (c.parado_por ? ` · parado (${c.parado_por})` : "");
  // começa de onde o Arduino diz que o braço está (resposta ao Q ou o que ele informou ao ligar)
  const j = c.posicao?.juntas ?? ja;
  // garra e pá também começam de onde o Arduino diz que estão; até lá nada vai a eles
  const completo = j && s?.garra_arduino && s?.pa_arduino != null;
  if (completo && ctl.juntas && (!ctl.mexeu || !ctl.posOk)) {
    definirJuntas({ base_deg: j[0], ombro_deg: j[1], cotovelo_deg: j[2] });
    ctl.garra = s.garra_arduino.pct;
    ctl.pa = s.pa_arduino;
    ctl.posOk = true;
  }
  if (!c.conectado || !s?.serial) ctl.posOk = false; // Pi ou Arduino caiu: espera a posição de novo
}

window.addEventListener("gamepadconnected", (e) => aviso(`Controle conectado: ${e.gamepad.id}`));
window.addEventListener("gamepaddisconnected", () => {
  postarControle({ stop: true });
  aviso("Controle desconectado: robô parado");
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) postarControle({ stop: true }); // aba escondida: o navegador para de ler o controle
});
setInterval(lerControle, 50);
