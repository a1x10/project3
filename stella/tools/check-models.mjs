// Проверка прав на модели перед публикацией.
import fs from 'node:fs';
import path from 'node:path';

/** Какие файлы моделей можно включать в релиз, а какие нет. */
export function releaseModels(dir) {
  const lic = JSON.parse(fs.readFileSync(path.join(dir, 'licenses.json'), 'utf8'));
  const files = fs.readdirSync(dir).filter((f) => /\.(vrm|glb)$/i.test(f));
  const allowed = [], blocked = [];
  for (const f of files) {
    const l = lic[f];
    if (l && l.redistribution === true && l.commercial === true) allowed.push(f);
    else blocked.push({ file: f, why: l ? l.note || 'нет прав на распространение' : 'нет записи в licenses.json — права неизвестны' });
  }
  return { allowed, blocked };
}
