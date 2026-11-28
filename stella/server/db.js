'use strict';
// Простая JSON-база с атомарной записью (без внешних зависимостей).
const fs = require('fs');
const path = require('path');

const DEFAULT_CONFIG = {
  buyUrl: '',
  buyText: 'Купить Stella Pro',
  regPerIpPerDay: 3,
  captcha: true,
  terms: 'Правила Stella\n\n1. Сервис предоставляется «как есть». Ответы ИИ могут содержать ошибки — проверяйте важное.\n2. Нельзя использовать сервис для незаконных действий, спама и обхода лимитов (несколько аккаунтов).\n3. Пробный период выдаётся один раз. Подписка Stella Pro снимает ограничения на время её действия.\n4. Ассистент может управлять вашим компьютером только с вашего разрешения; ответственность за подтверждённые действия несёте вы.\n5. Мы храним логин, e-mail, IP-адреса и статистику использования для работы сервиса и защиты от злоупотреблений. Сообщения передаются поставщикам ИИ и голоса для обработки.\n6. Администратор вправе заблокировать аккаунт за нарушение правил.',
};

const DEFAULT_PLANS = {
  // Пробный период: лимиты на всё время (не в день). ~900 символов ≈ 1 минута речи → 22 500 ≈ 25 минут.
  trial: { id: 'trial', name: 'Пробный', price: '0 ₽', messagesTotal: 40, ttsCharsTotal: 22500, sttTotal: 80, models: ['*'], tools: true, color: '#9ca3af' },
  free: { id: 'free', name: 'Stella Free', price: '0 ₽', messagesPerDay: 30, ttsCharsPerMonth: 3000, sttPerDay: 20, models: ['*'], tools: true, color: '#9ca3af' },
  plus: { id: 'plus', name: 'Stella Plus', price: '299 ₽/мес', messagesPerDay: 400, ttsCharsPerMonth: 100000, sttPerDay: 400, models: ['*'], tools: true, color: '#8b5cf6' },
  pro: { id: 'pro', name: 'Stella Pro', price: '799 ₽/мес', unlimited: true, messagesPerDay: 3000, ttsCharsPerMonth: 600000, sttPerDay: 3000, models: ['*'], tools: true, color: '#f59e0b' },
};

class DB {
  constructor(dir) {
    this.dir = dir;
    this.file = path.join(dir, 'stella-cloud.json');
    this.data = { users: [], sessions: [], plans: JSON.parse(JSON.stringify(DEFAULT_PLANS)), codes: [], bannedIps: [], usage: {}, log: [], config: { ...DEFAULT_CONFIG } };
    fs.mkdirSync(dir, { recursive: true });
    if (fs.existsSync(this.file)) {
      try { this.data = { ...this.data, ...JSON.parse(fs.readFileSync(this.file, 'utf8')) }; } catch { fs.copyFileSync(this.file, this.file + '.broken-' + Date.now()); }
      // миграция старых баз: пробный тариф, безлимитный Pro, настройки
      this.data.config = { ...DEFAULT_CONFIG, ...(this.data.config || {}) };
      if (!this.data.plans.trial) this.data.plans.trial = { ...DEFAULT_PLANS.trial };
      if (this.data.plans.pro && this.data.plans.pro.unlimited === undefined) this.data.plans.pro.unlimited = true;
    }
    this._t = null;
  }
  save(now = false) {
    const write = () => { const tmp = this.file + '.tmp'; fs.writeFileSync(tmp, JSON.stringify(this.data, null, 1)); fs.renameSync(tmp, this.file); this._t = null; };
    if (now) { clearTimeout(this._t); write(); return; }
    if (!this._t) this._t = setTimeout(write, 300);
  }
  flush() { if (this._t) { clearTimeout(this._t); this.save(true); } }
  log(type, data) {
    this.data.log.push({ ts: Date.now(), type, ...data });
    if (this.data.log.length > 2000) this.data.log.splice(0, this.data.log.length - 2000);
    this.save();
  }
}

module.exports = { DB, DEFAULT_PLANS, DEFAULT_CONFIG };
