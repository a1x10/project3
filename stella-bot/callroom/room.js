// Видеозвонок со Стеллой: вместо камеры — 3D-комната (three.js + VRM-модель Стеллы).
// Скрипт вставляется в WhatsApp Web (init script служб звонков) и подменяет камеру: getUserMedia({video})
// отдаёт поток с холста, на котором Стелла живёт в комнате. Губы двигаются по её голосу (звук агента).
// Сборка: cd callroom && npm install && npm run build  (результат — bot/static/callroom.js)
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils } from "@pixiv/three-vrm";

// WhatsApp Web отправляет видео с компьютера горизонтальным — кадр сразу 16:9 (без чёрных полос);
// небольшой размер и 12 кадров — сервер рисует без видеокарты
const W = 640, H = 360, FPS = 12;
// полный адрес: окно звонка бывает пустым (about:blank), относительный путь там не работает
const MODEL_URL = (typeof location !== "undefined" && /^https?:$/.test(location.protocol) ? location.origin
  : "https://web.whatsapp.com") + "/__stella/stella.vrm";
const DESK_Z = -1.2, CHAIR_Z = -1.85, SEAT_Y = 0.47;
const MONITOR = new THREE.Vector3(-0.45, 1.05, -1.1);
const PAINTING = new THREE.Vector3(0.95, 1.5, -2.95);
const CAMERA_POS = new THREE.Vector3(0.1, 1.42, 0.2);

const D = THREE.MathUtils.degToRad;
const rand = (a, b) => a + Math.random() * (b - a);
const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];
const ease = (t) => (t < 0 ? 0 : t > 1 ? 1 : t * t * (3 - 2 * t));

// ---------- текстуры, нарисованные на холсте ----------
function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function brickTexture() {
  const t = canvasTexture(512, 512, (g, w, h) => {
    g.fillStyle = "#c9d6c3"; g.fillRect(0, 0, w, h);
    const bw = 128, bh = 48;
    for (let row = 0; row * bh < h; row++) {
      const off = row % 2 ? bw / 2 : 0;
      for (let x = -bw; x < w + bw; x += bw) {
        const shade = 95 + Math.floor(Math.random() * 40);
        g.fillStyle = `rgb(${40 + Math.random() * 20},${shade + 30},${50 + Math.random() * 20})`;
        g.fillRect(x + off + 3, row * bh + 3, bw - 6, bh - 6);
        g.fillStyle = "rgba(0,0,0,0.08)";
        g.fillRect(x + off + 3, row * bh + bh - 10, bw - 6, 7);
      }
    }
  });
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(3, 2);
  return t;
}

function paintingTexture() {
  return canvasTexture(512, 400, (g, w, h) => {
    const sky = g.createLinearGradient(0, 0, 0, h);
    sky.addColorStop(0, "#7ec8f2"); sky.addColorStop(1, "#f7e3a1");
    g.fillStyle = sky; g.fillRect(0, 0, w, h);
    g.fillStyle = "#3f8f4a"; g.fillRect(0, h * 0.62, w, h * 0.38);
    // бобр в короне
    const cx = w / 2, cy = h * 0.57;
    g.fillStyle = "#7a4a26";
    g.beginPath(); g.ellipse(cx, cy + 30, 70, 85, 0, 0, Math.PI * 2); g.fill();
    g.beginPath(); g.arc(cx, cy - 55, 52, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#5c3518";
    g.beginPath(); g.ellipse(cx + 95, cy + 95, 70, 24, -0.3, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#fff"; g.fillRect(cx - 14, cy - 30, 12, 20); g.fillRect(cx + 2, cy - 30, 12, 20);
    g.fillStyle = "#111";
    g.beginPath(); g.arc(cx - 18, cy - 68, 7, 0, Math.PI * 2); g.arc(cx + 18, cy - 68, 7, 0, Math.PI * 2); g.fill();
    g.beginPath(); g.arc(cx, cy - 48, 9, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#f2c230";
    g.beginPath();
    g.moveTo(cx - 40, cy - 100); g.lineTo(cx - 40, cy - 130); g.lineTo(cx - 20, cy - 112); g.lineTo(cx, cy - 140);
    g.lineTo(cx + 20, cy - 112); g.lineTo(cx + 40, cy - 130); g.lineTo(cx + 40, cy - 100); g.closePath(); g.fill();
    g.fillStyle = "#fff"; g.strokeStyle = "#2b1a0e"; g.lineWidth = 8;
    g.font = "bold 58px sans-serif"; g.textAlign = "center";
    for (const [line, y] of [["БОБРЫ ПРАВЯТ", 62], ["МИРОМ", 380]]) { g.strokeText(line, cx, y); g.fillText(line, cx, y); }
  });
}

function screenTexture() {
  return canvasTexture(320, 200, (g, w, h) => {
    g.fillStyle = "#0e1726"; g.fillRect(0, 0, w, h);
    const colors = ["#7dd3fc", "#a7f3d0", "#fca5a5", "#fde68a", "#c4b5fd"];
    for (let y = 14; y < h - 6; y += 14) {
      let x = 10 + Math.floor(Math.random() * 3) * 16;
      while (x < w - 30 && Math.random() > 0.15) {
        const len = 12 + Math.random() * 50;
        g.fillStyle = pick(colors); g.fillRect(x, y, len, 6);
        x += len + 8;
      }
    }
  });
}

// ---------- предметы ----------
const mat = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.8, ...extra });

function box(w, h, d, material, x, y, z) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
  m.position.set(x, y, z);
  return m;
}

function buildRoom(scene) {
  const bricks = new THREE.MeshStandardMaterial({ map: brickTexture(), roughness: 0.95 });
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(8, 8), mat("#b98b5e"));
  floor.rotation.x = -Math.PI / 2; scene.add(floor);
  const back = new THREE.Mesh(new THREE.PlaneGeometry(8, 3.2), bricks);
  back.position.set(0, 1.6, -3); scene.add(back);
  for (const side of [-1, 1]) {
    const wall = new THREE.Mesh(new THREE.PlaneGeometry(6, 3.2), bricks);
    wall.position.set(side * 3, 1.6, 0); wall.rotation.y = -side * Math.PI / 2; scene.add(wall);
  }
  const ceiling = new THREE.Mesh(new THREE.PlaneGeometry(8, 8), mat("#eeeeea"));
  ceiling.rotation.x = Math.PI / 2; ceiling.position.y = 3.2; scene.add(ceiling);
  // стол
  const wood = mat("#6b4a2f");
  scene.add(box(1.6, 0.05, 0.7, wood, 0, 0.75, DESK_Z));
  for (const [x, z] of [[-0.75, -0.3], [0.75, -0.3], [-0.75, 0.3], [0.75, 0.3]])
    scene.add(box(0.05, 0.75, 0.05, wood, x, 0.375, DESK_Z + z));
  // компьютер: монитор повёрнут к Стелле, клавиатура, системник
  const monitor = new THREE.Group();
  monitor.add(box(0.62, 0.38, 0.03, mat("#1b1b1f"), 0, 0.27, 0));
  const screen = new THREE.Mesh(new THREE.PlaneGeometry(0.58, 0.34),
    new THREE.MeshBasicMaterial({ map: screenTexture() }));
  screen.position.set(0, 0.27, -0.017); screen.rotation.y = Math.PI; monitor.add(screen);
  monitor.add(box(0.06, 0.12, 0.06, mat("#1b1b1f"), 0, 0.06, 0));
  monitor.add(box(0.22, 0.015, 0.16, mat("#1b1b1f"), 0, 0.008, 0));
  monitor.position.set(MONITOR.x, 0.775, MONITOR.z);
  monitor.lookAt(0, 0.775, CHAIR_Z); monitor.rotateY(Math.PI);
  scene.add(monitor);
  scene.add(box(0.44, 0.02, 0.14, mat("#2a2a30"), 0.05, 0.785, DESK_Z - 0.2));
  scene.add(box(0.2, 0.45, 0.45, mat("#26262b"), 0.62, 0.225, DESK_Z - 0.05));
  const glow = new THREE.PointLight("#7dd3fc", 0.6, 2.5);
  glow.position.set(MONITOR.x, 1.05, MONITOR.z - 0.2); scene.add(glow);
  // стул
  const chair = new THREE.Group();
  const seatMat = mat("#2f3e9e");
  chair.add(box(0.48, 0.06, 0.46, seatMat, 0, SEAT_Y - 0.03, 0));
  chair.add(box(0.48, 0.55, 0.05, seatMat, 0, SEAT_Y + 0.3, -0.24));
  chair.add(box(0.05, SEAT_Y - 0.06, 0.05, mat("#222"), 0, (SEAT_Y - 0.06) / 2, 0));
  chair.position.set(0, 0, CHAIR_Z); scene.add(chair);
  // картина на стене
  const painting = new THREE.Group();
  painting.add(box(1.4, 1.12, 0.04, mat("#4a2f17"), 0, 0, 0));
  const canvas = new THREE.Mesh(new THREE.PlaneGeometry(1.28, 1.0), new THREE.MeshBasicMaterial({ map: paintingTexture() }));
  canvas.position.z = 0.022; painting.add(canvas);
  painting.position.copy(PAINTING); scene.add(painting);
  // полка с книгами
  scene.add(box(0.9, 0.04, 0.25, wood, -1.6, 1.3, -2.85));
  for (let i = 0; i < 7; i++)
    scene.add(box(0.07, rand(0.18, 0.26), 0.18, mat(pick(["#c0392b", "#2980b9", "#f1c40f", "#8e44ad", "#16a085"])),
      -1.95 + i * 0.1, 1.42, -2.85));
  // свет
  scene.add(new THREE.HemisphereLight("#fff8ee", "#556655", 1.1));
  const sun = new THREE.DirectionalLight("#ffffff", 1.4);
  sun.position.set(1.5, 3, 2); scene.add(sun);
  return { chair };
}

// пингвин из простых фигур
function buildPenguin() {
  const g = new THREE.Group();
  const black = mat("#15171c"), white = mat("#f5f5f5"), orange = mat("#f59e0b");
  const body = new THREE.Mesh(new THREE.SphereGeometry(0.14, 24, 16), black);
  body.scale.set(1, 1.35, 0.95); body.position.y = 0.19; g.add(body);
  const belly = new THREE.Mesh(new THREE.SphereGeometry(0.115, 24, 16), white);
  belly.scale.set(0.9, 1.25, 0.6); belly.position.set(0, 0.17, 0.07); g.add(belly);
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.09, 24, 16), black);
  head.position.y = 0.41; g.add(head);
  for (const s of [-1, 1]) {
    const eye = new THREE.Mesh(new THREE.SphereGeometry(0.018, 12, 8), white);
    eye.position.set(s * 0.035, 0.43, 0.075); g.add(eye);
    const pupil = new THREE.Mesh(new THREE.SphereGeometry(0.009, 8, 6), black);
    pupil.position.set(s * 0.035, 0.43, 0.09); g.add(pupil);
    const foot = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.015, 0.08), orange);
    foot.position.set(s * 0.05, 0.008, 0.04); g.add(foot);
    const wing = new THREE.Mesh(new THREE.SphereGeometry(0.06, 12, 8), black);
    wing.scale.set(0.3, 1.4, 0.8); wing.position.set(s * 0.14, 0.22, 0); wing.name = s < 0 ? "wingL" : "wingR";
    g.add(wing);
  }
  const beak = new THREE.Mesh(new THREE.ConeGeometry(0.025, 0.06, 12), orange);
  beak.rotation.x = Math.PI / 2; beak.position.set(0, 0.395, 0.1); g.add(beak);
  return g;
}

// ---------- позы ----------
// значения — углы (градусы) нормализованных костей VRM: [x, y, z]
const ARMS_DOWN = { leftUpperArm: [0, 0, -72], rightUpperArm: [0, 0, 72], leftLowerArm: [0, 0, -8], rightLowerArm: [0, 0, 8] };
const SIT_LEGS = { leftUpperLeg: [-88, 0, 4], rightUpperLeg: [-88, 0, -4], leftLowerLeg: [86, 0, 0], rightLowerLeg: [86, 0, 0] };
const TYPE_ARMS = {
  leftUpperArm: [0, 38, -62], rightUpperArm: [0, -38, 62],
  leftLowerArm: [0, 62, 0], rightLowerArm: [0, -62, 0],
};
const BOOK_ARMS = {
  leftUpperArm: [0, 30, -60], rightUpperArm: [0, -30, 60],
  leftLowerArm: [0, 95, 0], rightLowerArm: [0, -95, 0],
};
const PHONE_ARMS = { ...ARMS_DOWN, rightUpperArm: [0, -20, 65], rightLowerArm: [0, -140, 0], rightHand: [0, 0, -20] };
const WAVE_ARMS = { ...ARMS_DOWN, rightUpperArm: [0, 0, -15], rightLowerArm: [0, -20, -25] };
const LIFT_ARMS = { leftUpperArm: [0, 0, 10], rightUpperArm: [0, 0, -10], leftLowerArm: [0, 15, 0], rightLowerArm: [0, -15, 0] };
const LAP_ARMS = { leftUpperArm: [0, 25, -68], rightUpperArm: [0, -25, 68], leftLowerArm: [0, 70, 0], rightLowerArm: [0, -70, 0] };
const POINT_ARMS = { ...ARMS_DOWN, rightUpperArm: [0, -60, 5], rightLowerArm: [0, -5, 0] };

class Stella {
  constructor(scene, vrm, props) {
    this.scene = scene; this.vrm = vrm; this.props = props;
    this.root = vrm.scene;
    this.bones = {};
    for (const name of ["hips", "spine", "chest", "upperChest", "neck", "head", "leftUpperArm", "rightUpperArm",
      "leftLowerArm", "rightLowerArm", "leftHand", "rightHand", "leftUpperLeg", "rightUpperLeg", "leftLowerLeg",
      "rightLowerLeg", "leftFoot", "rightFoot"]) {
      const b = vrm.humanoid.getNormalizedBoneNode(name);
      if (b) this.bones[name] = b;
    }
    this.hipsRest = this.bones.hips ? this.bones.hips.position.clone() : new THREE.Vector3();
    // позы записаны для VRM 1.0 (смотрит на +z); у VRM 0.x оси костей развёрнуты — x и z с обратным знаком
    this.flip = vrm.meta && String(vrm.meta.metaVersion) === "0" ? -1 : 1;
    this.baseYaw = this.root.rotation.y; // VRM 0.x развёрнута на 180° (rotateVRM0) — сохраняем этот разворот
    // насколько опустить модель, чтобы таз лёг на сиденье (модели бывают разного роста)
    vrm.scene.updateMatrixWorld(true);
    const hipsY = this.bones.hips ? this.bones.hips.getWorldPosition(new THREE.Vector3()).y : 0.9;
    this.sitDrop = Math.max(0.1, hipsY - (SEAT_Y + 0.07));
    this.pos = new THREE.Vector3(0, 0, CHAIR_Z);
    this.yaw = 0;
    this.drop = 0; this.pitch = 0;
    this.queue = []; this.action = null; this.t = 0;
    this.speaking = 0; this.blinkAt = 2; this.happy = 0;
    this.look = null;
    this.start("sit_type");
  }

  // действие: {name, dur, update(dt, k) -> поза}
  start(name, opts = {}) {
    const make = ACTIONS[name] || ACTIONS.sit_type;
    // предметы прошлого действия — убрать (книга, телефон, пингвин на руках)
    this.props.book.visible = false; this.props.phone.visible = false; this.props.penguinHeld = null;
    this.action = { name, ...make(this, opts) };
    this.t = 0;
  }

  play(...names) {
    this.queue = names.slice(1);
    this.start(names[0]);
  }

  next() {
    if (this.queue.length) return this.start(this.queue.shift());
    const sitting = this.action && this.action.sitting;
    if (!sitting) return this.start("walk_back");
    this.start(pick(["sit_type", "sit_type", "sit_monitor", "sit_read", "sit_smile", "sit_penguin", "sit_phone",
      "sit_type", "stretch", Math.random() < 0.08 ? "fall" : "sit_monitor"]));
  }

  update(dt, time) {
    const a = this.action;
    this.t += dt;
    const k = a.dur ? Math.min(1, this.t / a.dur) : 0;
    const pose = a.update ? a.update(dt, k, time) || {} : {};
    if (a.dur && this.t >= a.dur) this.next();
    this.apply(pose, dt, time);
  }

  apply(pose, dt, time) {
    const speed = Math.min(1, dt * 7);
    const target = { ...(pose.sit ? SIT_LEGS : {}), ...ARMS_DOWN, ...(pose.arms || {}), ...(pose.legs || {}) };
    // голова: на камеру, когда говорит, иначе — куда смотрит действие
    const lookTarget = this.speaking > 0.05 && !pose.busyHead ? "camera" : pose.look || "camera";
    const head = this.headAngles(lookTarget, time);
    target.neck = [head[0] * 0.4, head[1] * 0.4, 0];
    target.head = [head[0] * 0.6, head[1] * 0.6, head[2] || 0];
    target.spine = pose.spine || [pose.sit ? 4 : 0, 0, 0];
    target.chest = [Math.sin(time * 1.6) * 1.2, 0, 0]; // дыхание
    for (const [name, b] of Object.entries(this.bones)) {
      if (name === "hips") continue;
      const v = target[name] || [0, 0, 0];
      const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(D(v[0]) * this.flip, D(v[1]), D(v[2]) * this.flip));
      b.quaternion.slerp(q, speed);
    }
    // корень: позиция, поворот, «падение»
    if (pose.pos) this.pos.lerp(pose.pos, speed);
    if (pose.yaw !== undefined) this.yaw += (pose.yaw - this.yaw) * speed;
    this.drop += ((pose.sit ? this.sitDrop : 0) + (pose.drop || 0) - this.drop) * speed;
    this.pitch += ((pose.pitch || 0) - this.pitch) * speed;
    this.root.position.set(this.pos.x, -this.drop + (pose.bob || 0), this.pos.z);
    this.root.rotation.set(D(this.pitch) * this.flip, this.yaw + this.baseYaw, 0, "YXZ");
    // лицо: моргание, улыбка, рот по голосу
    const em = this.vrm.expressionManager;
    if (em) {
      this.blinkAt -= dt;
      let blink = 0;
      if (this.blinkAt < 0) { blink = 1; if (this.blinkAt < -0.12) this.blinkAt = rand(2.5, 5.5); }
      this.happy += ((pose.happy || (this.speaking > 0.05 ? 0.25 : 0.08)) - this.happy) * speed;
      em.setValue("blink", blink);
      em.setValue("happy", this.happy);
      em.setValue("aa", Math.min(0.6, this.speaking * 0.9));
      em.setValue("oh", Math.min(0.3, this.speaking * 0.35 * (0.5 + 0.5 * Math.sin(time * 9))));
      if (pose.surprised !== undefined) em.setValue("surprised", pose.surprised);
    }
    this.vrm.update(dt);
  }

  headAngles(target, time) {
    const from = new THREE.Vector3(this.pos.x, 1.35 - this.drop, this.pos.z);
    let to;
    if (target === "camera") to = CAMERA_POS;
    else if (target === "monitor") to = MONITOR;
    else if (target === "down") return [22 + Math.sin(time) * 2, 0, 0];
    else if (target === "painting") to = PAINTING;
    else if (target instanceof THREE.Vector3) to = target;
    else return [0, 0, 0];
    const dir = to.clone().sub(from);
    let yaw = Math.atan2(dir.x, dir.z) - this.yaw;
    yaw = Math.atan2(Math.sin(yaw), Math.cos(yaw));
    const pitch = -Math.atan2(dir.y, Math.hypot(dir.x, dir.z));
    const clamp = (v, m) => Math.max(-m, Math.min(m, v));
    return [clamp(THREE.MathUtils.radToDeg(pitch), 30), clamp(THREE.MathUtils.radToDeg(yaw), 70),
      Math.sin(time * 0.7) * 3];
  }
}

// ---------- действия ----------
const CHAIR_POS = () => new THREE.Vector3(0, 0, CHAIR_Z);

function walkTo(s, points, then = {}) {
  // идём по точкам; ноги и руки качаются
  let i = 0;
  return {
    dur: 0,
    update(dt, k, time) {
      const target = points[i];
      const d = target.clone().sub(s.pos); d.y = 0;
      const dist = d.length();
      if (dist < 0.06) {
        i++;
        if (i >= points.length) { s.action.dur = 0.01; s.t = 1; }
      }
      const step = Math.min(dist, dt * 0.9);
      if (dist > 0.001) s.pos.add(d.normalize().multiplyScalar(step));
      const yaw = dist > 0.05 ? Math.atan2(d.x, d.z) : s.yaw;
      const sw = Math.sin(time * 7) * 28;
      return {
        yaw, look: then.look || "ahead", busyHead: true, bob: Math.abs(Math.sin(time * 7)) * 0.02,
        legs: { leftUpperLeg: [-sw, 0, 0], rightUpperLeg: [sw, 0, 0],
          leftLowerLeg: [Math.max(0, sw) * 1.2, 0, 0], rightLowerLeg: [Math.max(0, -sw) * 1.2, 0, 0] },
        arms: { leftUpperArm: [sw * 0.6, 0, -72], rightUpperArm: [-sw * 0.6, 0, 72] },
      };
    },
  };
}

const sitBase = (s, extra) => ({ sitting: true, ...extra });

const ACTIONS = {
  sit_talk: (s) => sitBase(s, {
    dur: 600,
    update: (dt, k, time) => ({
      sit: true, pos: CHAIR_POS(), yaw: 0, look: "camera", happy: 0.45,
      arms: {
        ...LAP_ARMS,
        rightUpperArm: [Math.sin(time * 1.3) * 8, -25, 62], rightLowerArm: [0, -80 + Math.sin(time * 2.1) * 15, 0],
      },
    }),
  }),
  sit_type: (s) => sitBase(s, {
    dur: rand(6, 11),
    update: (dt, k, time) => ({
      sit: true, pos: CHAIR_POS(), yaw: 0, look: Math.sin(time * 0.4) > -0.3 ? "monitor" : "down",
      arms: {
        ...TYPE_ARMS,
        leftLowerArm: [Math.sin(time * 13) * 4, 62, 0], rightLowerArm: [Math.cos(time * 11) * 4, -62, 0],
      },
    }),
  }),
  sit_monitor: (s) => sitBase(s, {
    dur: rand(4, 7),
    update: () => ({ sit: true, pos: CHAIR_POS(), yaw: 0, look: "monitor", arms: TYPE_ARMS }),
  }),
  sit_read: (s) => {
    s.props.book.visible = true;
    return sitBase(s, {
      dur: rand(6, 9),
      update: (dt, k) => {
        if (k > 0.97) s.props.book.visible = false;
        return { sit: true, pos: CHAIR_POS(), yaw: 0, look: "down", busyHead: true, arms: BOOK_ARMS };
      },
    });
  },
  sit_smile: (s) => sitBase(s, {
    dur: rand(3, 5),
    update: () => ({ sit: true, pos: CHAIR_POS(), yaw: 0, look: "camera", happy: 0.9 }),
  }),
  sit_phone: (s) => {
    s.props.phone.visible = true;
    return sitBase(s, {
      dur: rand(5, 8),
      update: (dt, k) => {
        if (k > 0.97) s.props.phone.visible = false;
        return { sit: true, pos: CHAIR_POS(), yaw: 0, look: "camera", arms: PHONE_ARMS, happy: 0.4 };
      },
    });
  },
  sit_penguin: (s) => {
    s.props.penguinHeld = "lap";
    return sitBase(s, {
      dur: rand(6, 9),
      update: (dt, k) => {
        if (k > 0.97) s.props.penguinHeld = null;
        return { sit: true, pos: CHAIR_POS(), yaw: 0, look: k < 0.6 ? "down" : "camera", arms: LAP_ARMS, happy: 0.8 };
      },
    });
  },
  stretch: (s) => sitBase(s, {
    dur: 3,
    update: () => ({ sit: true, pos: CHAIR_POS(), yaw: 0, look: "camera", arms: LIFT_ARMS, spine: [-8, 0, 0], happy: 0.3 }),
  }),
  fall: (s) => sitBase(s, {
    dur: 4.5,
    update: (dt, k) => {
      const f = ease(k / 0.25);
      return k < 0.7
        ? { sit: true, pos: CHAIR_POS().add(new THREE.Vector3(0, 0, -0.3 * f)), yaw: 0, pitch: -70 * f, drop: 0.25 * f,
          arms: LIFT_ARMS, surprised: 1, look: "camera" }
        : { sit: true, pos: CHAIR_POS(), yaw: 0, pitch: 0, look: "camera", happy: 1, surprised: 0 };
    },
  }),
  stand_up: () => ({
    dur: 1.2,
    update: () => ({ sit: false, pos: CHAIR_POS().add(new THREE.Vector3(0, 0, 0.35)), yaw: 0, look: "camera" }),
  }),
  walk_back: (s) => walkTo(s, [new THREE.Vector3(0.0, 0, CHAIR_Z + 0.45), CHAIR_POS()]),
  sit_down: () => sitBase({}, { dur: 1.2, update: () => ({ sit: true, pos: CHAIR_POS(), yaw: 0, look: "camera" }) }),
  greet: (s) => walkTo(s, [new THREE.Vector3(0.9, 0, -0.9), new THREE.Vector3(0.25, 0, -0.95)], { look: "camera" }),
  wave: () => ({
    dur: 3,
    update: (dt, k, time) => ({
      sit: false, yaw: 0, look: "camera", happy: 1,
      arms: { ...WAVE_ARMS, rightLowerArm: [0, -20, -25 + Math.sin(time * 9) * 25] },
    }),
  }),
  tour_painting: (s) => walkTo(s, [new THREE.Vector3(0.9, 0, -0.6), new THREE.Vector3(0.75, 0, -2.1)], { look: "painting" }),
  point_painting: () => ({
    dur: 4,
    update: () => ({ sit: false, yaw: Math.PI * 0.85, look: "painting", arms: POINT_ARMS, happy: 0.7 }),
  }),
  tour_shelf: (s) => walkTo(s, [new THREE.Vector3(-0.9, 0, -1.3), new THREE.Vector3(-1.3, 0, -2.2)], { look: "ahead" }),
  look_shelf: () => ({ dur: 3, update: () => ({ sit: false, yaw: Math.PI, look: "ahead", arms: POINT_ARMS }) }),
  turn_camera: () => ({ dur: 2, update: () => ({ sit: false, yaw: 0, look: "camera", happy: 0.6 }) }),
  penguin_up: (s) => {
    s.props.penguinHeld = "up";
    return {
      dur: 4,
      update: (dt, k) => {
        if (k > 0.97) s.props.penguinHeld = null;
        return { sit: false, yaw: 0, look: "camera", arms: LIFT_ARMS, happy: 1 };
      },
    };
  },
};

// сценарии по командам
const SCENES = {
  greet: ["stand_up", "greet", "wave", "turn_camera", "walk_back", "sit_down", "sit_smile"],
  tour: ["stand_up", "tour_painting", "point_painting", "tour_shelf", "look_shelf", "turn_camera", "walk_back",
    "sit_down", "sit_smile"],
  penguin: ["stand_up", "penguin_up", "sit_down", "sit_penguin"],
  fall: ["fall"], read: ["sit_read"], monitor: ["sit_monitor", "sit_type"], phone: ["sit_phone"],
  smile: ["sit_smile"], wave: ["stand_up", "wave", "sit_down"],
};

// ---------- комната целиком ----------
class Room {
  // opts: {width, height, manual — кадры по команде step() (запись кружка), circle — камера крупно, она говорит}
  constructor(opts = {}) {
    this.opts = opts;
    const w = opts.width || W, h = opts.height || H;
    this.canvas = document.createElement("canvas");
    this.canvas.width = w; this.canvas.height = h;
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: !!opts.circle, preserveDrawingBuffer: true,
      powerPreference: "low-power" });
    this.renderer.setPixelRatio(1);
    this.renderer.setSize(w, h, false);
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color("#a8c4a0");
    this.camera = new THREE.PerspectiveCamera(opts.circle ? 42 : (h > w ? 62 : 40), w / h, 0.05, 30);
    if (opts.circle) {  // кружок: крупно, лицо и плечи над столом
      this.camera.position.set(0.05, 1.28, -0.75);
      this.camera.lookAt(0, 1.08, CHAIR_Z);
    } else {
      this.camera.position.copy(CAMERA_POS);
      this.camera.lookAt(0, 1.12, CHAIR_Z);
    }
    buildRoom(this.scene);
    this.penguin = buildPenguin();
    this.penguinHome = new THREE.Vector3(-0.55, 0, -1.75);
    this.penguin.position.copy(this.penguinHome);
    this.scene.add(this.penguin);
    this.book = box(0.22, 0.03, 0.16, mat("#c0392b"), 0, 0, 0); this.book.visible = false; this.scene.add(this.book);
    this.phone = box(0.035, 0.14, 0.012, mat("#111"), 0, 0, 0); this.phone.visible = false; this.scene.add(this.phone);
    this.props = { book: this.book, phone: this.phone, penguinHeld: null };
    this.stella = null;
    this.level = 0;
    this.clock = new THREE.Clock();
    this.time = 0;
    this.fixedLevel = null;
    this.ready = this.load();
    this.tracks = new Set();
    if (!opts.manual) this.resume();
  }

  async load() {
    try {
      const loader = new GLTFLoader();
      loader.register((parser) => new VRMLoaderPlugin(parser));
      const gltf = await loader.loadAsync(MODEL_URL);
      const vrm = gltf.userData.vrm;
      VRMUtils.removeUnnecessaryVertices(gltf.scene);
      VRMUtils.rotateVRM0(vrm);
      vrm.scene.traverse((o) => { o.frustumCulled = false; });
      this.scene.add(vrm.scene);
      this.stella = new Stella(this.scene, vrm, this.props);
      if (this.opts.circle) {
        this.stella.start("sit_talk");
        for (let i = 0; i < 30; i++) this.stella.update(0.1, i * 0.1); // сразу в позе, без «вставания»
      } else this.stella.play(...SCENES.greet);
    } catch (e) {
      console.warn("stella room: модель не загрузилась", e);
    }
  }

  listen(track) {
    try {
      const ctx = new AudioContext();
      const src = ctx.createMediaStreamSource(new MediaStream([track]));
      this.analyser = ctx.createAnalyser();
      this.analyser.fftSize = 512;
      src.connect(this.analyser);
      this.buf = new Float32Array(this.analyser.fftSize);
    } catch (e) {
      console.warn("stella room: звук для губ недоступен", e);
    }
  }

  voiceLevel() {
    if (!this.analyser) return 0;
    this.analyser.getFloatTimeDomainData(this.buf);
    let sum = 0;
    for (const v of this.buf) sum += v * v;
    return Math.sqrt(sum / this.buf.length);
  }

  // рисуем только пока идёт видеозвонок: звонок кончился (камеру отпустили) — комната спит, процессор свободен
  resume() {
    if (!this.timer && !this.opts.manual) {
      this.clock.getDelta();
      this.timer = setInterval(() => this.frame(), 1000 / FPS);
    }
  }

  pause() {
    if (this.timer) { clearInterval(this.timer); this.timer = null; }
  }

  watch(track) {
    this.tracks.add(track);
    this.resume();
    const done = () => {
      this.tracks.delete(track);
      if (![...this.tracks].some((t) => t.readyState === "live")) this.pause();
    };
    track.addEventListener("ended", done);
    const stop = track.stop.bind(track);
    track.stop = () => { stop(); done(); };
  }

  act(name) {
    if (this.stella && SCENES[name]) this.stella.play(...SCENES[name]);
  }

  // запись кружка: один кадр с заданной громкостью голоса (0..1)
  step(dt, level) {
    this.fixedLevel = level;
    this.frame(dt);
    return this.canvas.toDataURL("image/jpeg", 0.85);
  }

  frame(fixedDt) {
    const dt = fixedDt || Math.min(0.1, this.clock.getDelta());
    this.time += dt;
    const lvl = this.fixedLevel !== null ? this.fixedLevel : Math.min(1, this.voiceLevel() * 8);
    this.level += (lvl - this.level) * (lvl > this.level ? 0.6 : 0.25);
    const s = this.stella;
    if (s) {
      s.speaking = this.level;
      s.update(dt, this.time);
      this.placeProps(s);
    }
    this.penguinIdle(dt);
    this.renderer.render(this.scene, this.camera);
    window.__stellaFrames = (window.__stellaFrames || 0) + 1;
  }

  handPos(s, name) {
    const b = s.vrm.humanoid.getRawBoneNode(name);
    return b ? b.getWorldPosition(new THREE.Vector3()) : s.pos.clone().add(new THREE.Vector3(0, 1, 0.2));
  }

  placeProps(s) {
    const l = this.handPos(s, "leftHand"), r = this.handPos(s, "rightHand");
    const mid = l.clone().add(r).multiplyScalar(0.5);
    if (this.book.visible) { this.book.position.copy(mid).add(new THREE.Vector3(0, 0.04, 0.03)); this.book.rotation.x = -0.9; }
    if (this.phone.visible) { this.phone.position.copy(r); this.phone.rotation.set(0, 0, 0.3); }
    const held = this.props.penguinHeld;
    if (held === "lap") {
      this.penguin.position.set(s.pos.x + 0.05, SEAT_Y + 0.1, s.pos.z + 0.3);
      this.penguin.rotation.set(0, 0, 0);
      this.penguin.scale.setScalar(0.7);
    } else if (held === "up") {
      this.penguin.position.copy(mid).add(new THREE.Vector3(0, -0.05, 0.05));
      this.penguin.rotation.set(0, 0, Math.sin(this.time * 4) * 0.2);
    }
  }

  penguinIdle(dt) {
    if (this.props.penguinHeld) return;
    this.penguin.scale.setScalar(1);
    const p = this.penguin, t = this.time;
    const home = this.penguinHome.clone().add(new THREE.Vector3(Math.sin(t * 0.3) * 0.25, 0, Math.cos(t * 0.23) * 0.15));
    p.position.lerp(home, Math.min(1, dt * 2));
    p.position.y = Math.abs(Math.sin(t * 6)) * 0.015;
    p.rotation.set(0, Math.sin(t * 0.3) * 0.8, Math.sin(t * 6) * 0.08);
    const flap = Math.sin(t * 3) > 0.9 ? Math.sin(t * 30) * 0.6 : 0;
    const wl = p.getObjectByName("wingL"), wr = p.getObjectByName("wingR");
    if (wl) wl.rotation.z = 0.2 + flap;
    if (wr) wr.rotation.z = -0.2 - flap;
  }
}

// ---------- подмена камеры в WhatsApp Web ----------
function install() {
  const md = typeof navigator !== "undefined" && navigator.mediaDevices;
  if (!md || md.__stellaHooked) return;
  md.__stellaHooked = true;
  let room = null;
  const ensure = () => (room = room || new Room());
  const origGUM = md.getUserMedia.bind(md);
  md.getUserMedia = async (c) => {
    try { (window.__stellaGUM = window.__stellaGUM || []).push(JSON.stringify(c)); } catch (e) {}
    if (!c || !c.video) return origGUM(c);
    const audio = c.audio ? await origGUM({ audio: c.audio }) : null;
    const r = ensure();
    window.__stellaVideo = true;
    const tracks = r.canvas.captureStream(FPS).getVideoTracks();
    tracks.forEach((t) => r.watch(t));
    if (audio) {
      tracks.push(...audio.getAudioTracks());
      r.listen(audio.getAudioTracks()[0]);
    } else {
      origGUM({ audio: true }).then((a) => r.listen(a.getAudioTracks()[0])).catch(() => {});
    }
    return new MediaStream(tracks);
  };
  const origEnum = md.enumerateDevices.bind(md);
  md.enumerateDevices = async () => {
    const list = await origEnum();
    if (!list.some((d) => d.kind === "videoinput"))
      list.push({ deviceId: "stella-room", groupId: "stella", kind: "videoinput", label: "Stella Room",
        toJSON() { return { deviceId: this.deviceId, groupId: this.groupId, kind: this.kind, label: this.label }; } });
    return list;
  };
  window.__stella = {
    make: (opts) => new Room(opts),
    act: (name) => { if (room) room.act(name); return !!room; },
    room: () => room,
    start: () => ensure(),
  };
}

install();
