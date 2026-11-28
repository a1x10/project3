import { $, $$, h, escapeHtml, toast } from './dom.js';
import { icon } from './icons.js';

/** Экран регистрации/входа. Возвращает Promise<account>. */
export function showAuth(ctx, { mode = 'register' } = {}) {
  return new Promise((resolve) => {
    const root = $('#auth');
    root.classList.remove('hidden');
    let persona = 'stella';
    let cloudUrl = '';
    let useCloud = true;
    const render = async () => {
      const accounts = await window.stella.invoke('account:list');
      if (!cloudUrl) cloudUrl = (await window.stella.invoke('cloud:info').catch(() => ({}))).url || (await window.stella.invoke('cloud:default').catch(() => '')) || '';
      if (mode === 'login' && !accounts.length) mode = 'register';
      const P = ctx.info.personas;
      root.innerHTML = mode === 'register' ? `
        <div class="auth-card">
          <h2>Создание аккаунта</h2>
          <p class="lead">Познакомимся! Выбери, кто будет твоим ассистентом.</p>
          <div class="field"><label>Какую модель вы хотите?</label>
            <div class="persona-cards">${Object.values(P).map((x) => `<button class="persona-card ${x.id === persona ? 'active' : ''}" data-persona="${x.id}" style="--pc:${x.color}"><span class="check">${icon('check', 14)}</span><span class="emoji">${x.id === 'mark' ? '🧑‍💻' : '👩‍🚀'}</span><b>${x.name}</b><small>${escapeHtml(x.tagline)}</small></button>`).join('')}</div>
          </div>
          <div class="field"><label>Как тебя зовут?</label><input class="input" id="a-name" placeholder="Например, Алекс" maxlength="40"></div>
          <div class="field"><label>Логин</label><input class="input" id="a-user" placeholder="alex" maxlength="32" autocomplete="username"></div>
          <div class="field"><label>Email <span class="hint">необязательно</span></label><input class="input" id="a-email" placeholder="you@example.com" autocomplete="email"></div>
          <div class="field"><label>Пароль ${useCloud ? '<span class="hint">от 6 символов</span>' : '<span class="hint">необязательно</span>'}</label><input class="input" type="password" id="a-pass" placeholder="${useCloud ? 'Нужен для входа на сервер' : 'Можно оставить пустым'}" autocomplete="new-password"></div>
          ${useCloud ? `<div class="field"><label>Сервер Stella <span class="hint">ИИ и голос без ключей</span></label><input class="input" id="a-cloud" placeholder="http://адрес-сервера:8787" value="${escapeHtml(cloudUrl)}"></div>` : ''}
          <div class="auth-switch" style="margin:-4px 0 10px;text-align:left"><a id="a-mode">${useCloud ? 'Без сервера — у меня свои ключи' : 'Через сервер Stella (без своих ключей)'}</a></div>
          <div class="err" id="a-err"></div>
          <button class="btn primary" id="a-go" style="width:100%;padding:12px">${icon('sparkles', 16)} Начать</button>
          ${accounts.length ? '<div class="auth-switch">Уже есть аккаунт? <a id="a-switch">Войти</a></div>' : ''}
        </div>` : `
        <div class="auth-card">
          <h2>С возвращением!</h2>
          <p class="lead">Выбери аккаунт и войди.</p>
          <div class="field"><label>Логин</label><select class="select" id="a-user">${accounts.map((a) => `<option value="${escapeHtml(a.username)}">${escapeHtml(a.displayName)} (@${escapeHtml(a.username)})</option>`).join('')}</select></div>
          <div class="field"><label>Пароль</label><input class="input" type="password" id="a-pass" placeholder="Если задан" autocomplete="current-password"></div>
          ${cloudUrl ? `<p class="hint" style="margin:-6px 0 10px">Сервер: ${escapeHtml(cloudUrl)}</p>` : ''}
          <div class="err" id="a-err"></div>
          <button class="btn primary" id="a-go" style="width:100%;padding:12px">Войти</button>
          <div class="auth-switch">Нет аккаунта? <a id="a-switch">Создать</a></div>
        </div>`;
      const modeLink = $('#a-mode', root);
      if (modeLink) modeLink.onclick = () => { const c = $('#a-cloud', root); if (c) cloudUrl = c.value.trim(); useCloud = !useCloud; render(); };
      const sw = $('#a-switch', root);
      if (sw) sw.onclick = () => { mode = mode === 'register' ? 'login' : 'register'; render(); };
      $$('.persona-card', root).forEach((el) => el.onclick = () => {
        persona = el.dataset.persona;
        $$('.persona-card', root).forEach((x) => x.classList.toggle('active', x === el));
        ctx.previewPersona(persona);
      });
      const name = $('#a-name', root), user = $('#a-user', root);
      if (name) name.addEventListener('input', () => { if (!user.dataset.touched) user.value = translit(name.value).toLowerCase().replace(/[^a-z0-9_.-]/g, '').slice(0, 32); });
      if (user && user.tagName === 'INPUT') user.addEventListener('input', () => { user.dataset.touched = '1'; });
      const go = async () => {
        const err = $('#a-err', root); err.textContent = '';
        try {
          const username = mode === 'register' ? (user.value.trim() || translit(name.value).toLowerCase()) : user.value;
          const password = $('#a-pass', root).value;
          if (mode === 'register' && useCloud) {
            // сначала аккаунт на сервере: ключи ИИ и голоса живут там
            cloudUrl = ($('#a-cloud', root)?.value || '').trim();
            if (!cloudUrl) throw new Error('Укажи адрес сервера Stella (его даст владелец сервера) — или нажми «Без сервера»');
            if (password.length < 6) throw new Error('Пароль для сервера — от 6 символов');
            { const b = $('#a-go', root); b.disabled = true; b.textContent = 'Подключаюсь к серверу…'; }
            try { await window.stella.invoke('cloud:auth', { url: cloudUrl, username, password, mode: 'register' }); }
            catch (e) {
              if (!/уже есть/i.test(e.message)) throw e;
              await window.stella.invoke('cloud:auth', { url: cloudUrl, username, password, mode: 'login' }); // аккаунт на сервере уже был
            }
          }
          const acc = mode === 'register'
            ? await window.stella.invoke('account:register', { displayName: name.value.trim(), username, email: $('#a-email', root).value.trim(), password, persona })
            : await window.stella.invoke('account:login', { username, password });
          if (mode === 'login' && cloudUrl) {
            const info = await window.stella.invoke('cloud:info').catch(() => ({}));
            if (!info.connected) await window.stella.invoke('cloud:auth', { url: cloudUrl, username: acc.username, password, mode: 'login' }).catch((e) => toast('Сервер Stella: ' + e.message, 'error', 6000));
          }
          root.classList.add('hidden'); root.innerHTML = '';
          resolve(acc);
        } catch (e) { err.textContent = e.message; ctx.avatar.play('shake'); const g = $('#a-go', root); if (g) { g.disabled = false; g.innerHTML = mode === 'register' ? `${icon('sparkles', 16)} Начать` : 'Войти'; } }
      };
      const goBtn = $('#a-go', root);
      goBtn.onclick = go;
      root.querySelectorAll('input').forEach((i) => i.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); }));
      setTimeout(() => (name || $('#a-pass', root))?.focus(), 100);
    };
    render();
  });
}

const MAP = { а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z', и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r', с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch', ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya', ' ': '_' };
export function translit(s) { return String(s || '').toLowerCase().split('').map((c) => MAP[c] ?? c).join(''); }
