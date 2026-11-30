// Renders the dashboard card with a stand-in hass object (Playwright, Chromium).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { chromium } = require('playwright');
(async () => {
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  try {
    const page = await browser.newPage({ viewport: { width: 500, height: 600 } });
    await page.setContent('<!doctype html><html><body></body></html>');
    // Minimal stand-ins for the frontend's elements.
    await page.addScriptTag({ content: `customElements.define('ha-card', class extends HTMLElement {});customElements.define('ha-icon', class extends HTMLElement {});customElements.define('ha-icon-button', class extends HTMLElement {});` });
    await page.addScriptTag({ content: fs.readFileSync('custom_components/room_companion/www/room-companion-timers-card.js', 'utf8') });
    await page.evaluate(() => {
      const now = Date.now() / 1000;
      window.calls = [];
      window.hass = { locale: { language: 'en' }, callService: (d, s, data) => { calls.push([d, s, data]); return Promise.resolve(); }, states: {
        'button.kitchen_stop_timer_alarm': { entity_id: 'button.kitchen_stop_timer_alarm', state: 'unknown', attributes: {} },
        'sensor.panel_timers': { entity_id: 'sensor.panel_timers', state: '3', attributes: { friendly_name: 'Panel timers', room_companion_timers: true, timers: [
          { label: 'Tea', status: 'ringing', duration: '0:04:00', remaining: '0:00:00', fire_time: now - 5, stop_button: 'button.kitchen_stop_timer_alarm' },
          { label: 'Pasta', status: 'active', duration: '0:10:00', remaining: '0:05:00', fire_time: now + 125 },
          { label: 'Bread', status: 'paused', duration: '0:10:00', remaining: '0:04:00', fire_time: null, control_entity: 'sensor.zero_maria_timers', timer_id: 'abc' },
        ] } },
        'sensor.empty_timers': { entity_id: 'sensor.empty_timers', state: '0', attributes: { room_companion_timers: true, timers: [] } },
      } };
      const card = document.createElement('room-companion-timers-card');
      card.setConfig({ entity: 'sensor.panel_timers' }); card.hass = hass; document.body.append(card); window.card = card;
    });
    const rows = () => page.evaluate(() => [...card.shadowRoot.querySelectorAll('.timer')].map((r) => [r.querySelector('.name').textContent, r.querySelector('.time').textContent, r.querySelector('.detail').textContent, r.className]));
    let list = await rows();
    assert.equal(list.length, 3);
    assert.deepEqual(list.map((r) => r[0]), ['Tea', 'Pasta', 'Bread']);
    assert.match(list[0][2], /Time is up/); assert.match(list[0][3], /ringing/);
    assert.match(list[1][1], /^2:0[45]$/); assert.match(list[1][2], /^Ends /);
    assert.equal(list[2][1], '4:00'); assert.match(list[2][2], /^Paused · 10:00 timer/);
    assert.equal(await page.evaluate(() => card.shadowRoot.querySelector('.header').textContent), 'Panel timers');
    await page.evaluate(() => card.shadowRoot.querySelector('[data-index="0"][data-action="stop"]').click());
    await page.evaluate(() => card.shadowRoot.querySelector('[data-index="2"][data-action="resume"]').click());
    await page.evaluate(() => card.shadowRoot.querySelector('[data-index="2"][data-action="add_minute"]').click());
    assert.deepEqual(await page.evaluate(() => calls), [
      ['button', 'press', { entity_id: 'button.kitchen_stop_timer_alarm' }],
      ['assistant_zero', 'control_timer', { entity_id: 'sensor.zero_maria_timers', timer_id: 'abc', action: 'resume' }],
      ['assistant_zero', 'control_timer', { entity_id: 'sensor.zero_maria_timers', timer_id: 'abc', action: 'add_minute' }],
    ]);
    assert.equal(await page.evaluate(() => card.shadowRoot.querySelectorAll('[data-index="1"][data-action]').length), 0, 'Satellite timers without a feed control show no buttons');
    // Live countdown without new states.
    const before = (await rows())[1][1]; await page.waitForTimeout(2100); assert.notEqual((await rows())[1][1], before);
    // Empty and hidden states; the stub config picks a timers sensor; bad config throws.
    await page.evaluate(() => { card.setConfig({ entity: 'sensor.empty_timers' }); });
    assert.match(await page.evaluate(() => card.shadowRoot.textContent), /No timers running/);
    await page.evaluate(() => { card.setConfig({ entity: 'sensor.empty_timers', hide_empty: true }); });
    assert.equal(await page.evaluate(() => card.style.display), 'none');
    assert.equal(await page.evaluate(() => customElements.get('room-companion-timers-card').getStubConfig(hass).entity), 'sensor.panel_timers');
    assert.equal(await page.evaluate(() => { try { card.setConfig({}); return 'ok'; } catch (e) { return 'threw'; } }), 'threw');
    assert.equal(await page.evaluate(() => window.customCards.some((c) => c.type === 'room-companion-timers-card')), true);
    await page.evaluate(() => { card.setConfig({ entity: 'sensor.panel_timers' }); });
    await page.screenshot({ path: process.env.CARD_SCREENSHOT || '/tmp/timers-card.png' });
    console.log('Timers card passed: rows, countdown, controls, empty/hidden, stub config');
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exit(1); });
