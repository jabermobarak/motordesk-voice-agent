const $ = (id) => document.getElementById(id);
const make = (tag, cls, value) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (value !== undefined) node.textContent = value;
  return node;
};
const money = (x) => new Intl.NumberFormat("ru-RU").format(x) + " ₽";
const stages = {
  open: "New inquiry",
  browsing: "Browsing inventory",
  selecting: "Selecting time",
  confirming: "Awaiting confirmation",
  booked: "Appointment booked",
};
let session,
  config,
  busy = false,
  channel,
  opening = false;
function buttons(host, items) {
  host.replaceChildren();
  if (!items.length) return;
  const row = make("div", "chips");
  for (const [label, msg] of items) {
    const button = make("button", "chip", label);
    button.disabled = busy || Boolean(channel);
    button.onclick = () => send(msg);
    row.append(button);
  }
  host.append(row);
}
function suggest() {
  const s = session.state;
  if (s.phase === "open")
    return [
      ["Седаны до 2,3 млн", "Какие седаны есть до 2,3 млн?"],
      ["Посмотреть каталог", "Что есть в наличии?"],
    ];
  if (s.phase === "browsing")
    return s.matches.map((id) => [
      "Тест-драйв · " + car(id).model,
      "Хочу тест-драйв " + car(id).model,
    ]);
  if (s.phase === "selecting") return s.slots.map((slot) => [slot, slot]);
  if (s.phase === "confirming")
    return [
      ["Да, подтверждаю", "Да, подтверждаю"],
      ["Отмена", "Отмена"],
    ];
  return [];
}
const car = (id) => config.cars.find((c) => c.id === id);
function render() {
  const s = session.state,
    turns = session.turns;
  $("sessiontag").textContent = "#" + session.id.slice(0, 6).toUpperCase();
  $("stage").textContent = stages[s.phase];
  $("tracecount").textContent =
    turns.length + (turns.length === 1 ? " call" : " calls");
  $("runtime").textContent = "Router / " + config.router;
  const feed = $("turns");
  feed.replaceChildren();
  if (!turns.length) {
    const empty = make("div", "empty");
    empty.append(
      make("h3", "", "Start a customer inquiry"),
      make(
        "p",
        "",
        "Ask in Russian about a car or a budget. Choose a test-drive slot and confirm it to create a CRM booking.",
      ),
    );
    feed.append(empty);
  }
  for (const t of turns) {
    for (const [label, text, cls] of [
      ["Customer", t.text, "customer"],
      ["MotorDesk", t.reply, "agent"],
    ]) {
      const row = make("div", "msg " + cls);
      row.append(
        make("div", "role", label + " · " + t.at.slice(11, 16)),
        make("p", "", text),
      );
      feed.append(row);
    }
  }
  feed.scrollTop = feed.scrollHeight;
  const trace = $("trace");
  trace.replaceChildren();
  if (!turns.length)
    trace.append(
      make(
        "p",
        "hint",
        "Executed tools and their processing times appear here.",
      ),
    );
  for (const t of turns.slice(-5).reverse()) {
    const row = make("div", "traceitem");
    row.append(
      make("i", "", "✓"),
      make("code", "", t.tool),
      make("small", "", t.duration_ms + " ms"),
    );
    trace.append(row);
  }
  buttons($("options"), suggest());
  const record = $("record"),
    grid = make("div", "recordgrid");
  for (const [key, value] of [
    ["Vehicle", car(s.car)?.model || "Unselected"],
    ["Budget ceiling", s.budget ? money(s.budget) : "Unspecified"],
    ["Appointment (MSK)", session.booking?.slot || "Pending"],
    ["Conversation turns", turns.length],
    [
      "Input channels",
      [...new Set(turns.map((t) => t.channel))].join(" + ") || "—",
    ],
    ["Session", session.id.slice(0, 8)],
  ]) {
    const field = make("div", "field");
    field.append(make("span", "", key), make("strong", "", String(value)));
    grid.append(field);
  }
  record.replaceChildren(
    grid,
    make(
      "div",
      "summary",
      turns.at(-1)?.reply || "Waiting for the first customer message.",
    ),
  );
  $("send").disabled = busy || Boolean(channel);
  $("new").disabled = busy || Boolean(channel) || opening;
}
async function api(url, opts) {
  const response = await fetch(url, opts);
  if (!response.ok)
    throw new Error((await response.json()).detail || "Request failed");
  return response.json();
}
async function send(text) {
  if (busy || !text.trim() || channel) return;
  busy = true;
  $("status").textContent = "";
  render();
  try {
    session = await api("/api/sessions/" + session.id + "/turns", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ request_id: crypto.randomUUID(), text }),
    });
    $("message").value = "";
  } catch (e) {
    $("status").textContent = e.message;
    session = await api("/api/sessions/" + session.id);
  } finally {
    busy = false;
    render();
  }
}
async function fresh() {
  interruptReply();
  session = await api("/api/sessions", { method: "POST" });
  sessionStorage.setItem("motordesk-session", session.id);
  render();
}
function catalog() {
  const wrap = make("div", "tablewrap"),
    table = make("table"),
    head = table.createTHead().insertRow();
  for (const name of ["Vehicle", "Body", "Year", "Odometer", "Asking price"])
    head.append(make("th", "", name));
  const body = table.createTBody();
  for (const c of config.cars) {
    const row = body.insertRow();
    for (const val of [
      c.model,
      c.body.toUpperCase(),
      c.year,
      c.km.toLocaleString("ru-RU") + " km",
      money(c.price),
    ])
      row.append(make("td", "", String(val)));
  }
  wrap.append(table);
  $("catalog").replaceChildren(wrap);
}
document.querySelectorAll("nav button").forEach(
  (button) =>
    (button.onclick = () => {
      document
        .querySelectorAll("nav button")
        .forEach((x) => x.classList.toggle("active", x === button));
      document
        .querySelectorAll(".view")
        .forEach((x) => (x.hidden = x.id !== button.dataset.tab));
    }),
);
$("sendform").onsubmit = (e) => {
  e.preventDefault();
  send($("message").value);
};
$("new").onclick = () =>
  fresh().catch((e) => ($("status").textContent = e.message));
const levels = Array(80).fill(0);
function paint() {
  const canvas = $("wave"),
    ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, 640, 100);
  ctx.strokeStyle = "#345248";
  ctx.setLineDash([2, 5]);
  ctx.beginPath();
  for (const y of [15, 50, 85]) {
    ctx.moveTo(0, y);
    ctx.lineTo(640, y);
  }
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.fillStyle = "#c7ed82";
  levels.forEach((v, i) => {
    const h = Math.max(2, Math.min(96, v * 270));
    ctx.fillRect(i * 8, 50 - h / 2, 4, h);
  });
}
let playback;
function interruptReply() {
  window.speechSynthesis?.cancel();
  if (playback) {
    playback.pause();
    playback.removeAttribute("src");
    playback.load();
    playback = null;
  }
}
function voiceReply(turn) {
  interruptReply();
  if (config.tts === "piper") {
    const player = new Audio(
      "/api/sessions/" + session.id + "/turns/" + turn.request + "/speech",
    );
    playback = player;
    player.play().catch((e) => {
      if (playback === player)
        $("status").textContent = "Audio playback: " + e.message;
    });
  } else if (window.speechSynthesis) {
    const utterance = new SpeechSynthesisUtterance(turn.reply);
    utterance.lang = "ru-RU";
    speechSynthesis.speak(utterance);
  }
}
function finishVoice(c) {
  if (channel !== c) return;
  c.stream?.getTracks().forEach((t) => t.stop());
  c.ctx?.close().catch(() => {});
  if (c.ws && c.ws.readyState < 2) c.ws.close();
  channel = null;
  opening = false;
  $("mic").textContent = "◉ Start microphone";
  $("audioState").textContent = "Microphone idle";
  render();
}
async function toggleMic() {
  if (opening || busy) return;
  if (channel) {
    const c = channel;
    c.stream?.getTracks().forEach((t) => t.stop());
    c.stopping = true;
    if (c.ws?.readyState === 1) c.ws.send("stop");
    else finishVoice(c);
    return;
  }
  opening = true;
  const c = {};
  channel = c;
  render();
  $("status").textContent = "";
  try {
    c.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true },
    });
    c.ctx = new AudioContext({ sampleRate: 16000 });
    if (c.ctx.sampleRate !== 16000)
      throw Error("This browser cannot capture 16 kHz audio.");
    await c.ctx.audioWorklet.addModule("/capture.js");
    const worklet = new AudioWorkletNode(c.ctx, "capture");
    const source = c.ctx.createMediaStreamSource(c.stream);
    const mute = c.ctx.createGain();
    mute.gain.value = 0;
    source.connect(worklet).connect(mute).connect(c.ctx.destination);
    await c.ctx.resume();
    const ws = (c.ws = new WebSocket(
      (location.protocol === "https:" ? "wss://" : "ws://") +
        location.host +
        "/api/sessions/" +
        session.id +
        "/audio",
    ));
    ws.onopen = () => {
      opening = false;
      $("mic").textContent = "■ Stop microphone";
      $("audioState").textContent = "Listening";
    };
    worklet.port.onmessage = (e) => {
      if (ws.readyState !== 1 || c.stopping) return;
      ws.send(e.data);
      const samples = new Int16Array(e.data);
      let sum = 0;
      for (const x of samples) sum += (x / 32768) ** 2;
      levels.shift();
      levels.push(Math.sqrt(sum / samples.length));
      paint();
    };
    ws.onmessage = (e) => {
      const event = JSON.parse(e.data);
      if (event.type === "speech_start") {
        interruptReply();
        $("audioState").textContent = "Speech detected";
      }
      if (event.type === "processing")
        $("audioState").textContent = "Transcribing…";
      if (event.type === "empty") $("audioState").textContent = "Listening";
      if (event.type === "error") $("status").textContent = event.detail;
      if (event.type === "turn") {
        session = event.session;
        render();
        $("audioState").textContent = "ASR " + event.asr_ms + " ms";
        if ($("speak").checked) voiceReply(session.turns.at(-1));
      }
    };
    ws.onerror = () => {
      $("status").textContent = "Audio connection failed.";
    };
    ws.onclose = () => finishVoice(c);
  } catch (e) {
    $("status").textContent = e.message;
    finishVoice(c);
  }
}
$("mic").onclick = toggleMic;
try {
  config = await api("/api/config");
  catalog();
  paint();
  const id = sessionStorage.getItem("motordesk-session");
  if (id) {
    try {
      session = await api("/api/sessions/" + id);
    } catch {}
  }
  if (!session) await fresh();
  else render();
  $("connection").textContent = "Local workspace";
  if (!config.voice) {
    $("mic").disabled = true;
    $("mic").title =
      "Install requirements-voice.txt and restart to enable Whisper";
  }
} catch (e) {
  $("status").textContent = e.message;
  $("connection").textContent = "Unavailable";
}
