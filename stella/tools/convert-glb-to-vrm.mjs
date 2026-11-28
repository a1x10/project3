#!/usr/bin/env node
// Конвертация сгенерированной (Higgsfield / Meshy) GLB-модели со скелетом в VRM 1.0.
// node tools/convert-glb-to-vrm.mjs <вход.glb> <выход.vrm> [--name=Stella] [--height=1.6] [--mouth-dy=-0.07] [--preview=путь]
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';
import { buildVrmFromGlb } from './convert-fbx-to-vrm.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

// Скелет Meshy/Mixamo → гуманоид VRM 1.0
export const MESHY_BONES = {
  hips: 'Hips', spine: 'Spine02', chest: 'Spine01', upperChest: 'Spine', neck: 'neck', head: 'Head',
  leftShoulder: 'LeftShoulder', leftUpperArm: 'LeftArm', leftLowerArm: 'LeftForeArm', leftHand: 'LeftHand',
  rightShoulder: 'RightShoulder', rightUpperArm: 'RightArm', rightLowerArm: 'RightForeArm', rightHand: 'RightHand',
  leftUpperLeg: 'LeftUpLeg', leftLowerLeg: 'LeftLeg', leftFoot: 'LeftFoot', leftToes: 'LeftToeBase',
  rightUpperLeg: 'RightUpLeg', rightLowerLeg: 'RightLeg', rightFoot: 'RightFoot', rightToes: 'RightToeBase',
  leftEye: 'leftEye', rightEye: 'rightEye', // создаются конвертером (--eyes)
};

// своя модель проекта (сгенерирована через Higgsfield): разрешаем распространение
export const OWN_META = { authors: ['Stella Assistant (Higgsfield: Nano Banana 2 + Meshy 7)'], avatarPermission: 'everyone', commercialUsage: 'corporation', creditNotation: 'unnecessary', allowRedistribution: true, modification: 'allowModificationRedistribution' };

const arg = (k, d) => process.argv.find((a) => a.startsWith(`--${k}=`))?.slice(k.length + 3) ?? d;

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const [input, output] = process.argv.slice(2).filter((a) => !a.startsWith('--'));
  if (!input || !output) { console.error('Использование: node tools/convert-glb-to-vrm.mjs вход.glb выход.vrm'); process.exit(1); }
  const srcBuf = fs.readFileSync(input);
  const srv = http.createServer((req, res) => {
    const u = decodeURIComponent(req.url.split('?')[0]);
    if (u === '/__input.glb') { res.writeHead(200, { 'Content-Type': 'model/gltf-binary' }); res.end(srcBuf); return; }
    const p = path.join(ROOT, u);
    if (!p.startsWith(ROOT) || !fs.existsSync(p)) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'Content-Type': p.endsWith('.html') ? 'text/html' : p.endsWith('.js') ? 'text/javascript' : 'application/octet-stream' });
    fs.createReadStream(p).pipe(res);
  });
  await new Promise((r) => srv.listen(0, '127.0.0.1', r));
  const browser = await chromium.launch({ args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] });
  const page = await browser.newPage();
  page.on('console', (m) => { if (m.type() === 'error') console.log('[page]', m.text()); });
  await page.goto(`http://127.0.0.1:${srv.address().port}/tools/fbx-convert.html`);
  await page.waitForFunction(() => window.ready);
  const info = await page.evaluate((o) => window.convert(o), {
    glb: '/__input.glb', height: Number(arg('height', 1.6)),
    tpose: process.argv.includes('--no-tpose') ? null : { LeftArm: 'LeftArm', LeftForeArm: 'LeftForeArm', LeftHand: 'LeftHand', RightArm: 'RightArm', RightForeArm: 'RightForeArm', RightHand: 'RightHand',
      unbind: process.argv.includes('--no-unbind') ? null : { to: 'Spine', near: Number(arg('unbind-near', 0.09)), far: Number(arg('unbind-far', 0.15)), segments: [['LeftShoulder', 'LeftArm'], ['LeftArm', 'LeftForeArm'], ['LeftForeArm', 'LeftHand'], ['LeftHand', 'LeftHand'], ['RightShoulder', 'RightArm'], ['RightArm', 'RightForeArm'], ['RightForeArm', 'RightHand'], ['RightHand', 'RightHand']] } },
    mouth: { bone: 'Head', dy: Number(arg('mouth-dy', -0.07)), w: Number(arg('mouth-w', 0.018)), h: 0.003, curve: 0.006 },
    eyes: arg('eyes') ? { bone: 'Head', cam: [0, 1.42, 0.7, 1.42], ...JSON.parse(fs.readFileSync(arg('eyes'), 'utf8')) } : null,
    probe: ['Head', 'LeftHand', 'RightHand', 'LeftFoot', 'neck'],
    views: JSON.parse(arg('views', '[[0, 0.85, 3.6, 0.8], [0, 1.42, 0.7, 1.42], [3.6, 0.85, 0, 0.8]]')),
  });
  await browser.close(); srv.close();
  const prev = arg('preview');
  if (prev) info.views.forEach((v, i) => fs.writeFileSync(`${prev}_${i}.png`, Buffer.from(v.split(',')[1], 'base64')));
  console.log(JSON.stringify({ eyes: info.eyes, unbound: info.unbound, mouthHit: info.mouthHit, mouthZ: info.mouthZ, meshes: info.meshes, height: info.height, scale: info.scale, pos: info.pos }, null, 1));
  const { vrm, missing } = buildVrmFromGlb(Buffer.from(info.glb, 'base64'), { name: arg('name', 'Stella'), boneMap: MESHY_BONES, mouthTargets: info.mouthTargets, meta: OWN_META });
  if (missing.length) console.log('Не найдены кости:', missing);
  fs.writeFileSync(output, vrm);
  console.log(`Готово: ${output} (${(vrm.length / 1024 / 1024).toFixed(1)} МБ)`);
}
