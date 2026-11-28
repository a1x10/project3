#!/usr/bin/env node
// Сборка установщика Windows: electron-builder (папка) + нативный makensis.
// Работает на Windows (нужен NSIS: https://nsis.sourceforge.io) и Linux (apt install nsis) — wine не нужен.
import { execSync } from 'node:child_process';
import path from 'node:path';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';
import { releaseModels } from './check-models.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const { version } = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
const run = (cmd) => execSync(cmd, { cwd: ROOT, stdio: 'inherit' });
// Адрес сервера Stella Cloud можно вшить в установщик: STELLA_CLOUD_URL=http://мой-сервер:8787 npm run installer
const cloudFile = path.join(ROOT, 'assets', 'cloud.json');
if (process.env.STELLA_CLOUD_URL) { fs.writeFileSync(cloudFile, JSON.stringify({ url: process.env.STELLA_CLOUD_URL.trim().replace(/\/$/, '') }, null, 2)); console.log('Сервер в установщике:', process.env.STELLA_CLOUD_URL); }
// Релиз для публикации: модели без прав на распространение в установщик не попадают
const RELEASE = process.argv.includes('--release') || process.env.STELLA_RELEASE === '1';
const modelsDir = path.join(ROOT, 'assets', 'models');
const parked = path.join(ROOT, 'dist', '.parked-models');
const moved = [];
if (RELEASE) {
  const { allowed, blocked } = releaseModels(modelsDir);
  fs.mkdirSync(parked, { recursive: true });
  for (const b of blocked) { fs.renameSync(path.join(modelsDir, b.file), path.join(parked, b.file)); moved.push(b.file); console.log(`⛔ ${b.file} не войдёт в релиз: ${b.why}`); }
  console.log('✅ В релиз войдут модели:', allowed.join(', ') || 'нет');
}
try {
  run('npx electron-builder --win dir --x64 -c.win.signAndEditExecutable=false');
} finally {
  for (const f of moved) fs.renameSync(path.join(parked, f), path.join(modelsDir, f)); // возвращаем на место
}
const out = path.join(ROOT, 'dist', `Stella-Assistant-Setup-${version}${RELEASE ? '-release' : ''}.exe`);
run(`makensis -V2 "-DSRC=${path.join(ROOT, 'dist', 'win-unpacked')}" "-DOUT=${out}" -DVERSION=${version} "-DICON=${path.join(ROOT, 'assets', 'icons', 'icon.ico')}" "${path.join(ROOT, 'build', 'installer.nsi')}"`);
console.log('Готово:', out);
