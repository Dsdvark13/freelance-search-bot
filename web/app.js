"use strict";

const tg = window.Telegram?.WebApp;
const inTelegram = Boolean(tg?.initData);
const requestedScreen = new URLSearchParams(location.search).get("screen");
const root = document.querySelector("#app");
const state = {tab: "feed", session: null, draft: null, jobs: [], locked: 0, loading: false, agreed: false, busy: false};
function syncTelegramControls() {
  if (!inTelegram || !state.session) return;
  try {
    state.tab === "feed" ? tg.BackButton?.hide() : tg.BackButton?.show();
    if (!tg.MainButton) return;
    if (state.tab === "skills") {
      tg.MainButton.setParams({text: state.busy ? "Сохраняем…" : "Сохранить навыки", color:"#7357ec", text_color:"#ffffff", is_visible:true, is_active:!state.busy});
    } else if (state.tab === "plan" && !state.session.plan.is_pro && state.session.plan.payments_available) {
      tg.MainButton.setParams({text:`Подключить за ${state.session.plan.stars} Stars`, color:"#7357ec", text_color:"#ffffff", is_visible:true, is_active:state.agreed && !state.busy});
    } else tg.MainButton.hide();
  } catch (_) {}
}
function configureTelegram() {
  if (!inTelegram) return;
  document.body.classList.add("telegram-app");
  if (tg.MainButton) document.body.classList.add("telegram-native-actions");
  tg.ready(); tg.expand();
  try {tg.setHeaderColor?.("#f7f8fc"); tg.setBackgroundColor?.("#f7f8fc"); tg.setBottomBarColor?.("#ffffff");} catch (_) {}
  tg.BackButton?.onClick(() => switchTab("feed").catch(error => toast(error.message)));
  tg.MainButton?.onClick(() => {
    if (state.busy) return;
    if (state.tab === "skills") document.querySelector("#skills-form")?.requestSubmit();
    else if (state.tab === "plan") document.querySelector('[data-action="subscribe"]')?.click();
  });
}
function telegramGate(botUrl, message = "Открой Радар в Telegram: подборка, навыки и подписка доступны прямо внутри бота.") {
  root.innerHTML = `<div class="initial-loader auth-error"><img src="/icon.svg" alt="" width="64" height="64"><h1>Радар в Telegram</h1><p>${esc(message)}</p>${botUrl ? `<a class="primary-button" href="${esc(botUrl)}">Открыть бота в Telegram</a>` : '<p class="small-note">В чате бота нажми «Открыть приложение».</p>'}</div>`;
}
const icons = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
  code: '<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-3-13-2 16"/>',
  bolt: '<path d="m13 2-9 12h7l-1 8 10-13h-7z"/>',
  pen: '<path d="m16 3 5 5-12 12-6 1 1-6L16 3Zm-3 3 5 5M3 21l5-5"/>',
  database: '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v7c0 4 16 4 16 0V5M4 12v7c0 4 16 4 16 0v-7"/>',
  text: '<path d="M4 5h16M8 5v15m8-15v15M5 20h6m2 0h6"/>',
  chart: '<path d="M4 3v17h17M8 15l4-5 4 2 5-7"/>',
  play: '<rect x="3" y="4" width="18" height="16" rx="4"/><path d="m10 8 6 4-6 4V8Z"/>',
  table: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 10h18M9 10v10M3 15h18"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z"/>',
  filter: '<path d="M4 7h16M7 12h10M10 17h4"/>',
  refresh: '<path d="M20 7a8 8 0 1 0 1 8M20 3v5h-5"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM9 21h6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  lock: '<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 5v2"/>',
  external: '<path d="M14 3h7v7m0-7L10 14M10 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-5"/>',
};
function icon(name, cls = "") { return `<svg class="icon ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.grid}</svg>`; }
function esc(value) { return String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch])); }
function money(amount, currency) { return new Intl.NumberFormat("ru-RU").format(amount) + " " + ({RUB: "₽", USD: "$", EUR: "€", UAH: "₴"}[currency] || currency || ""); }
function plural(number, forms) { const ten=number%10, hundred=number%100; return forms[ten===1 && hundred!==11 ? 0 : ten>=2 && ten<=4 && !(hundred>=12 && hundred<=14) ? 1 : 2]; }
function dateLabel(timestamp) { return timestamp ? new Date(timestamp * 1000).toLocaleString("ru-RU", {timeZone:"Europe/Moscow", day:"numeric", month:"short", hour:"2-digit", minute:"2-digit"}) : "Недавно найден"; }
function toast(message) { const el = document.querySelector("#toast"); el.textContent = message; el.hidden = false; clearTimeout(toast.timer); toast.timer = setTimeout(() => {el.hidden = true;}, 4000); }
async function api(path, body = {}) {
  const response = await fetch(path, {method:"POST", headers:{"Content-Type":"application/json", "Authorization":"tma " + (tg?.initData || "")}, body:JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Не удалось выполнить запрос.");
  return data;
}
function draftFrom(profile) {
  return {...profile, directions:[...profile.directions], skill_ids:[...profile.skill_ids],
    excluded:profile.excluded.join(", "), extra_keywords:(profile.extra_keywords?.length ? profile.extra_keywords : (!profile.directions.length && !profile.about ? profile.keywords : [])).join(", ")};
}
function shell() {
  const {session} = state;
  root.innerHTML = `${session.demo ? '<div class="demo-ribbon">Демо · вымышленные заказы · без реальных платежей</div>' : ""}
    <div class="app-shell"><header class="topbar"><a class="brand" href="#feed" aria-label="Радар, подборка"><img src="/icon.svg" width="42" height="42" alt=""><span>радар<span class="brand-caption">твой следующий проект</span></span></a><span class="avatar" title="${esc(session.user.first_name)}">${esc(session.user.first_name.slice(0,1).toUpperCase())}</span></header>
    <main id="screen"></main><footer class="app-footer">Подходящие проекты. Меньше поиска.</footer></div>
    <nav class="bottom-nav" aria-label="Навигация">${[["feed","grid","Подборка"],["skills","filter","Мои навыки"],["plan","star","Радар Pro"]].map(([tab,name,label]) => `<button type="button" data-tab="${tab}" class="nav-item ${state.tab===tab ? "active" : ""}" aria-current="${state.tab===tab ? "page" : "false"}">${icon(name)}<span>${label}</span></button>`).join("")}</nav>`;
  renderScreen();
}
function renderScreen() {
  document.querySelectorAll("[data-tab]").forEach(button => {button.classList.toggle("active",button.dataset.tab===state.tab); button.setAttribute("aria-current",button.dataset.tab===state.tab ? "page" : "false");});
  if (state.tab === "skills") renderSkills(); else if (state.tab === "plan") renderPlan(); else renderFeed();
  syncTelegramControls();
}
function sourceChips() {
  return state.session.sources.map(source => `<span class="source-chip"><i class="status-dot ${source.error ? "offline" : ""}"></i>${esc(source.name)}${source.error ? '<span class="source-unavailable"> · пауза</span>' : ""}</span>`).join("");
}
function quotaCard() {
  const plan = state.session.plan;
  if (plan.is_pro) return `<section class="quota-card pro-small"><span class="eyebrow">ТВОЙ ПЛАН</span><div class="quota-heading"><strong>Радар Pro</strong><span class="pro-pill">∞</span></div><p>Все подходящие заказы без дневного лимита.</p><button class="text-button" data-tab="plan">Управлять подпиской ${icon("arrow")}</button></section>`;
  return `<section class="quota-card"><div class="quota-heading"><span>Бесплатный план</span><strong>${plan.used_today}<span class="muted"> / ${plan.free_limit}</span></strong></div><div class="quota-track">${Array.from({length:plan.free_limit},(_,i)=>`<span class="${i<plan.used_today ? "filled" : ""}"></span>`).join("")}</div><p>${plan.remaining_today ? `Ещё ${plan.remaining_today} ${plural(plan.remaining_today,["новый заказ","новых заказа","новых заказов"])} на сегодня` : "Все бесплатные заказы на сегодня показаны"}</p><button class="text-button" data-tab="plan">Больше заказов с Pro ${icon("arrow")}</button></section>`;
}
function jobCard(job) {
  const source = job.source_name.toLowerCase();
  const sourceClass = source.includes("kwork") ? "kwork" : source.includes("workspace") ? "workspace" : "fl";
  return `<article class="job-card"><div class="job-top"><span class="source-badge ${sourceClass}">${esc(job.source_name)}</span><span class="job-date">${dateLabel(job.published_at)}</span></div><h3>${esc(job.title)}</h3><div class="job-budget">${job.budget_label ? esc(job.budget_label) : (job.budget_amount ? esc(money(job.budget_amount,job.budget_currency)) : "Бюджет по договорённости")}</div><p class="job-description">${esc(job.description || "Подробности задачи — в объявлении на площадке.")}</p><div class="match-tags">${job.matched.slice(0,3).map(term=>`<span>${icon("check")}${esc(term)}</span>`).join("")}</div><button class="job-open" data-open-job="${esc(job.id)}">Посмотреть заказ ${icon("external")}</button></article>`;
}
function renderFeed() {
  const profile = state.session.profile;
  const selected = state.session.catalog.filter(item=>profile.directions.includes(item.id));
  const limitReached = !state.session.plan.is_pro && state.session.plan.remaining_today === 0 && state.locked > 0;
  document.querySelector("#screen").innerHTML = `<section class="feed-hero"><div class="hero-copy"><span class="eyebrow"><i class="status-dot"></i> ТВОЙ ЛИЧНЫЙ ПОИСК РАБОТЫ</span><h1>Твои навыки.<br><span>Твои возможности.</span></h1><p>Собираем подходящие проекты,<br>чтобы ты занимался тем, что умеешь.</p></div><div class="hero-radar" aria-hidden="true"><div class="radar-ring ring-one"></div><div class="radar-ring ring-two"></div><div class="radar-ring ring-three"></div><div class="radar-ray"></div><span class="radar-point point-one"></span><span class="radar-point point-two"></span><span class="radar-center">${icon("check")}</span></div></section>
    <div class="feed-layout"><div class="feed-main"><div class="section-heading"><div><span class="eyebrow">ПОД ТВОЙ ПРОФИЛЬ</span><h2>Подходящие заказы <span class="count-badge">${state.jobs.length}</span></h2></div><button class="icon-button" data-action="refresh" aria-label="Обновить заказы" ${state.loading ? "disabled" : ""}>${icon("refresh",state.loading?"spinning":"")}</button></div>
    ${profile.keywords.length ? `<div class="active-filters">${selected.slice(0,3).map(item=>`<button data-tab="skills">${icon(item.icon)}${esc(item.label)}</button>`).join("") || profile.keywords.slice(0,3).map(term=>`<button data-tab="skills">${esc(term)}</button>`).join("")}<button class="filter-edit" data-tab="skills">Изменить</button></div>` : ""}
    ${state.loading && !state.jobs.length ? '<div class="loading-card"><span class="spinner"></span><p>Ищем совпадения с твоими навыками…</p></div>' : !profile.keywords.length ? `<section class="empty-state"><span class="empty-icon">${icon("filter")}</span><h3>Начнём с твоих навыков</h3><p>Выбери направления и расскажи, что умеешь. Так Радар найдёт проекты именно для тебя.</p><button class="primary-button" data-tab="skills">Настроить подборку ${icon("arrow")}</button></section>` : !state.jobs.length && limitReached ? `<section class="empty-state"><span class="empty-icon">${icon("lock")}</span><h3>Лимит на сегодня исчерпан</h3><p>Под твои навыки найдены новые заказы. Бесплатные заказы на сегодня уже показаны. Лимит обновится в 00:00 МСК. Он учитывает новые заказы, а не число поисков. Смена навыков его не сбрасывает.</p><button class="primary-button" data-tab="plan">Открыть все заказы с Pro ${icon("arrow")}</button></section>` : !state.jobs.length ? `<section class="empty-state"><span class="empty-icon">${icon("grid")}</span><h3>Твой проект ещё впереди</h3><p>Пока совпадений нет. Попробуй добавить навыки или уменьшить минимальный бюджет. Новые заказы появятся после обновления площадок.</p><button class="secondary-button" data-tab="skills">Изменить навыки</button></section>` : `<div class="job-list">${state.jobs.map(jobCard).join("")}</div>`}
    ${state.locked && !state.session.plan.is_pro ? `<section class="locked-card"><span class="lock-icon">${icon("lock")}</span><div><h3>Ещё ${state.locked} ${plural(state.locked,["совпадение","совпадения","совпадений"])}</h3><p>Открой все подходящие заказы с Радар Pro.</p></div><button class="primary-button" data-tab="plan">Открыть Pro ${icon("arrow")}</button></section>` : ""}</div>
    <aside class="feed-sidebar">${quotaCard()}<section class="sources-card"><span class="eyebrow">ИСТОЧНИКИ ЗАКАЗОВ</span><div class="source-chips">${sourceChips()}</div><p>Новые совпадения — в твоём Telegram.</p><label class="notification-toggle"><span>${icon("bell")} Уведомления</span><input id="notifications" type="checkbox" ${profile.enabled ? "checked" : ""}><span class="switch" aria-hidden="true"></span></label></section><p class="small-note">Заказы остаются на площадках. Проверь актуальность и условия перед откликом.</p></aside></div>`;
}
function renderSkills() {
  const draft = state.draft;
  const selected = state.session.catalog.filter(item=>draft.directions.includes(item.id));
  document.querySelector("#screen").innerHTML = `<div class="page-heading"><span class="eyebrow">ТВОЙ ПРОФИЛЬ</span><h1>Что ты умеешь?</h1><p>Выбери свои направления. Можно несколько —<br class="desktop-break"> мы соберём одну подходящую подборку.</p></div><form id="skills-form" class="skills-form"><section><div class="step-heading"><span>01</span><h2>Направления</h2><small>Можно несколько</small></div><div class="directions-grid">${state.session.catalog.map(item=>`<button type="button" class="direction-card ${draft.directions.includes(item.id)?"selected":""}" data-direction="${item.id}" aria-pressed="${draft.directions.includes(item.id)}"><span class="direction-icon">${icon(item.icon)}</span><span class="direction-copy"><strong>${esc(item.label)}</strong><small>${esc(item.description)}</small></span><span class="selection-dot">${draft.directions.includes(item.id)?icon("check"):""}</span></button>`).join("")}</div></section>
    ${selected.length ? `<section class="skills-section"><div class="step-heading"><span>02</span><h2>Твои инструменты</h2><small>Уточним поиск</small></div>${selected.map(item=>`<div class="skill-group"><label>${esc(item.label)}</label><div class="skill-chips">${item.skills.map(skill=>`<button type="button" data-skill="${skill.id}" aria-pressed="${draft.skill_ids.includes(skill.id)}" class="skill-chip ${draft.skill_ids.includes(skill.id)?"selected":""}">${draft.skill_ids.includes(skill.id)?icon("check"):"<span>+</span>"}${esc(skill.label)}</button>`).join("")}</div></div>`).join("")}</section>` : ""}
    <section class="settings-card"><label class="field-label" for="about">Расскажи своими словами <span>необязательно</span></label><textarea id="about" name="about" rows="3" maxlength="1000" placeholder="Делаю Telegram-ботов на Python, настраиваю CRM и работаю с PostgreSQL…">${esc(draft.about)}</textarea><p class="field-hint">Распознаём инструменты в выбранных направлениях. Если инструмент редкий, добавь его в ключевые слова.</p><label class="field-label" for="extra-keywords">Свои ключевые слова</label><input id="extra-keywords" name="extra_keywords" maxlength="1200" value="${esc(draft.extra_keywords)}" placeholder="Например: Shopify, озвучка, чертежи"><p class="field-hint">Ключевые слова дополняют поиск в выбранных направлениях. Слова из других направлений не учитываются. Чтобы получать такие заказы, выбери и это направление.</p><div class="two-fields"><div><label class="field-label" for="budget">Минимальный бюджет, ₽</label><input id="budget" name="min_budget" type="number" min="0" max="100000000" value="${draft.min_budget}" inputmode="numeric"><p class="field-hint">0 — любой. С порогом показываем только суммы в рублях.</p></div><div><label class="field-label" for="excluded">Исключить слова</label><input id="excluded" name="excluded" value="${esc(draft.excluded)}" maxlength="1500" placeholder="Бесплатно, стажировка"><p class="field-hint">Через запятую. Заказы с этими словами скрываются.</p></div></div></section><div class="save-bar"><p>${draft.directions.length ? `Выбрано направлений: ${draft.directions.length}` : "Выбери направление или опиши навыки"}</p><button class="primary-button" type="submit" ${state.busy?"disabled":""}>${state.busy?"Сохраняем…":"Сохранить и найти заказы"}${icon("arrow")}</button></div></form>`;
}
function supportLink() {
  const contact = state.session.plan.support;
  return contact.startsWith("@") ? `https://t.me/${encodeURIComponent(contact.slice(1))}` : `mailto:${encodeURIComponent(contact)}`;
}
function renderPlan() {
  const plan = state.session.plan;
  const sub = plan.subscription;
  document.querySelector("#screen").innerHTML = `<div class="page-heading plan-heading"><span class="eyebrow">КОГДА ГОТОВ К БОЛЬШЕМУ</span><h1>Больше проектов.<br><span>Больше возможностей.</span></h1><p>Все найденные совпадения с твоими навыками —<br class="desktop-break"> без дневного лимита.</p></div><div class="plans-layout"><section class="premium-card"><span class="premium-label">${icon("star")} РАДАР PRO</span><h2>Твой следующий<br>уровень.</h2><div class="price">${plan.stars}<span>Stars <small>/ 30 дней</small></span></div><ul class="plan-features"><li>${icon("check")} Все подходящие заказы в подборке</li><li>${icon("check")} Уведомления без дневного лимита</li><li>${icon("check")} Все подключённые источники</li><li>${icon("check")} Фильтры по навыкам и бюджету</li></ul><div class="premium-divider"></div><p>Автопродление каждые 30 дней.<br>Можно отключить в любой момент.</p></section><div class="plan-details">${plan.is_pro ? `<section class="settings-card subscription-active"><span class="active-plan-badge">${icon("check")} Pro активен</span><h2>Всё готово для поиска</h2><p>Доступ до ${dateLabel(sub.expires_at)} МСК.</p><p>${sub.renewal_state==="canceled"?"Продление отключено. Доступ сохранится до конца оплаченного периода.":sub.renewal_state==="failed"?"Telegram не смог продлить подписку. Оплаченный доступ пока действует.":"Подписка продлевается автоматически."}</p><button class="primary-button" data-tab="feed">Перейти к заказам ${icon("arrow")}</button>${sub.renewal_state!=="canceled"?'<button class="text-button subtle" data-action="cancel-subscription">Отключить продление</button>':""}</section>` : `<section class="checkout-card"><span class="eyebrow">СЕЙЧАС У ТЕБЯ</span><h2>Бесплатный план</h2><p>${plan.free_limit} новых заказа каждый день.<br>С Pro — все найденные совпадения.</p><div class="plan-comparison"><span>Новых заказов в день</span><strong>${plan.free_limit} <span>→</span> ∞</strong></div><label class="terms-agreement"><input id="agree-terms" type="checkbox" ${state.agreed?"checked":""}><span>Принимаю условия подписки и соглашаюсь на автоматическое списание ${plan.stars} Stars каждые 30 дней.</span></label><button class="primary-button full-width" data-action="subscribe" ${!state.agreed || !plan.payments_available || state.busy?"disabled":""}>${state.busy?"Готовим оплату…":`Подключить за ${plan.stars} Stars`}${icon("arrow")}</button><p class="checkout-note">${state.session.demo?"В демоверсии реальные платежи отключены.":!plan.payments_available?"Подписка скоро станет доступна.":"Оплата проходит в Telegram. Стоимость Stars в рублях зависит от способа их покупки."}</p></section>`}<details class="terms-details"><summary>Условия подписки и возвраты</summary><div>${esc(plan.terms.replace(/<\/?b>/g,""))}</div></details><p class="support-line">Вопросы об оплате? <a href="${esc(supportLink())}" target="_blank" rel="noopener noreferrer">${esc(plan.support)}</a></p></div></div>`;
}
async function loadJobs() {
  state.loading = true;
  if (state.tab==="feed") renderFeed();
  try {const data=await api("/api/jobs"); state.jobs=data.jobs; state.locked=data.locked_count; state.session.plan=data.plan; state.session.sources=data.sources;}
  finally {state.loading=false; if (state.tab==="feed") renderFeed();}
}
async function switchTab(tab) {
  state.tab=tab; renderScreen(); window.scrollTo({top:0,behavior:inTelegram?"instant":"smooth"});
  if(tab==="feed") await loadJobs();
}
root.addEventListener("input", event => {
  const target=event.target;
  if(target.id==="agree-terms") {state.agreed=target.checked; renderPlan(); syncTelegramControls(); return;}
  if(target.closest("#skills-form") && target.name) state.draft[target.name]=target.name==="min_budget" ? target.value : target.value;
});
root.addEventListener("change", async event=>{
  if(event.target.id!=="notifications") return;
  try {const data=await api("/api/notifications",{enabled:event.target.checked}); state.session.profile=data.profile; toast(data.profile.enabled?"Уведомления включены":"Уведомления на паузе");}
  catch(error) {toast(error.message); renderFeed();}
});
root.addEventListener("submit", async event=>{
  if(event.target.id!=="skills-form") return;
  event.preventDefault(); if(state.busy) return; state.busy=true;
  const payload={...state.draft, min_budget:Number(state.draft.min_budget), extra_keywords:state.draft.extra_keywords.split(",").map(item=>item.trim()).filter(Boolean)};
  renderSkills();
  syncTelegramControls();
  try {const data=await api("/api/profile",payload); state.session.profile=data.profile; state.draft=draftFrom(data.profile); state.jobs=[]; state.locked=0; toast("Навыки сохранены. Собираем твою подборку."); await switchTab("feed");}
  catch(error) {toast(error.message);}
  finally {state.busy=false; if(state.tab==="skills") renderSkills(); syncTelegramControls();}
});
root.addEventListener("click",async event=>{
  const telegramLink = event.target.closest('a[href^="https://t.me/"]');
  if (inTelegram && telegramLink && tg.openTelegramLink) {event.preventDefault(); tg.openTelegramLink(telegramLink.href); return;}
  const button=event.target.closest("button"); if(!button || button.disabled) return;
  try {
    if(button.dataset.tab) {await switchTab(button.dataset.tab); return;}
    if(button.dataset.direction) {
      const id=button.dataset.direction; const list=state.draft.directions;
      state.draft.directions=list.includes(id)?list.filter(item=>item!==id):[...list,id];
      const allowed=new Set(state.session.catalog.filter(item=>state.draft.directions.includes(item.id)).flatMap(item=>item.skills.map(skill=>skill.id)));
      state.draft.skill_ids=state.draft.skill_ids.filter(id=>allowed.has(id)); renderSkills(); return;
    }
    if(button.dataset.skill) {const id=button.dataset.skill; state.draft.skill_ids=state.draft.skill_ids.includes(id)?state.draft.skill_ids.filter(item=>item!==id):[...state.draft.skill_ids,id]; renderSkills(); return;}
    if(button.dataset.openJob) {const job=state.jobs.find(item=>item.id===button.dataset.openJob); if(state.session.demo) toast("Это демонстрационный заказ. В рабочей версии здесь откроется площадка."); else if(job) {if(tg?.openLink) tg.openLink(job.url); else window.open(job.url,"_blank","noopener,noreferrer");} return;}
    if(button.dataset.action==="refresh") {await loadJobs(); toast("Подборка обновлена");}
    if(button.dataset.action==="cancel-subscription") {const data=await api("/api/cancel-subscription"); state.session.plan=data.plan; renderPlan(); toast("Продление отключено, оплаченный доступ сохранён.");}
    if(button.dataset.action==="subscribe") {
      if(state.busy) return;
      if(!inTelegram || !tg?.openInvoice) throw new Error("Для оплаты открой приложение внутри Telegram.");
      state.busy=true; renderPlan(); syncTelegramControls();
      try {const data=await api("/api/invoice",{agreed:state.agreed,terms_version:state.session.plan.terms_version});
        tg.openInvoice(data.url,async result=>{try {if(result==="paid") {toast("Telegram подтверждает платёж…"); for(let attempt=0;attempt<5;attempt++){await new Promise(resolve=>setTimeout(resolve,1000)); const fresh=await api("/api/session"); state.session.plan=fresh.plan; if(fresh.plan.is_pro) break;} if(state.tab==="plan") renderPlan(); if(state.session.plan.is_pro) toast("Радар Pro включён!");} else if(result==="failed") toast("Платёж не прошёл. Попробуй ещё раз.");} catch(error) {toast(error.message);} finally {syncTelegramControls();}});
      } finally {state.busy=false; renderPlan(); syncTelegramControls();}
    }
  } catch(error) {toast(error.message); state.busy=false;}
});
window.addEventListener("hashchange",()=>{const tab=location.hash.slice(1); if(["feed","skills","plan"].includes(tab)) switchTab(tab).catch(error=>toast(error.message));});
async function init() {
  let launch = {};
  try {
    launch = await fetch("/api/launch").then(response => response.json());
    if (!inTelegram && !launch.demo) {telegramGate(launch.bot_url); return;}
    state.session=await api("/api/session"); state.draft=draftFrom(state.session.profile);
    state.tab=["feed","skills","plan"].includes(requestedScreen) ? requestedScreen : state.session.profile.keywords.length ? "feed" : "skills";
    configureTelegram(); shell(); await loadJobs();
  }
  catch(error) {telegramGate(launch.bot_url,error.message);}
}
init();
