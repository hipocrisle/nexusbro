'use strict';
// Controller regression tests with explicit media events. These are not native
// playback, real decoder, YouTube availability, or resource-acceptance evidence.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../desktop/src-tauri/src/youtube_player/player.js'), 'utf8');
function fixture(separate = true, qualities = null, extra = null) {
  class Element {
    constructor() { const classes = new Set(); this.classList = {add:x=>classes.add(x),remove:x=>classes.delete(x),contains:x=>classes.has(x),toggle:(x,on)=>on?classes.add(x):classes.delete(x)}; this.events = new Map(); this.paused = true; this.readyState = 4; this.currentTime = 12; this.duration = 120; this.options = []; this.value = ''; this.volume = 1; this.playCalls = 0; this.buffered = {length: 0, start() { return 0; }, end() { return 0; }}; }
    get selectedIndex() { return this.options.findIndex(o => o.value === this.value); }
    addEventListener(name, callback, options) {
      const entries = this.events.get(name) || []; entries.push({callback, once: options?.once}); this.events.set(name, entries);
    }
    removeEventListener(name, callback) { this.events.set(name, (this.events.get(name) || []).filter(x => x.callback !== callback)); }
    emit(name) { for (const entry of [...(this.events.get(name) || [])]) { if (entry.once) this.removeEventListener(name, entry.callback); entry.callback({target: this}); } }
    getBoundingClientRect() { return {left:0,top:0,width:1280,height:720}; }
    play() { this.playCalls++; this.paused = false; return Promise.resolve(); }
    pause() { this.paused = true; }
    load() {}
    removeAttribute(name) { delete this[name]; }
    append(option) { this.options.push(option); }
  }
  const elements = new Map(); const document = new Element(); document.hidden = false;
  document.getElementById = name => { if (!elements.has(name)) elements.set(name, new Element()); return elements.get(name); };
  document.createElement = () => new Element();
  const window = new Element(); let timers = 0, now = 0, wallOffset = 0; const intervals = new Map(); const timeouts = new Map(); const timeoutLog = [];
  vm.runInNewContext(source, {document, window, URL, Intl, console: {debug() {}},
    setInterval(callback) { timers++; intervals.set(timers,callback); return timers; },
    clearInterval(id) { intervals.delete(id); },
    setTimeout(callback, delay) { timers++; timeouts.set(timers,{callback,at:now+(delay||0)}); timeoutLog.push({id:timers,callback}); return timers; },
    clearTimeout(id) { timeouts.delete(id); },
    performance: {now: () => now},
    Date: class extends Date { static now() { return now + wallOffset; } }, innerWidth:1280, innerHeight:720, VTTCue: class {}});
  const video = document.getElementById('video'), audio = document.getElementById('audio');
  const config = {title: 'Fixture', video: qualities ? qualities[0].url : 'https://fixture.googlevideo.com/videoplayback?video', ...(separate ? {audio: 'https://fixture.googlevideo.com/videoplayback?audio'} : {}), ...(qualities ? {qualities} : {}), ...(extra || {})};
  assert.equal(window.NB_LIGHT.configure(config), true);
  const quality = document.getElementById('quality');
  const chosen = quality.options.find(o => o.selected); if (chosen) quality.value = chosen.value;
  return {video, audio, quality, player: window.NB_LIGHT, timeoutLog,
    button: document.getElementById('play'),
    shiftWall(ms) { wallOffset += ms; },
    select(id) { quality.value = id; quality.emit('change'); },
    fullscreen(on) { document.fullscreenElement=on?document.getElementById('player'):null;document.emit('fullscreenchange'); },
    controlsVisible() { return document.getElementById('player').classList.contains('controls-visible'); },
    pointerMove() { document.emit('pointermove'); },
    advance(ms) { now+=ms;for(const [id,t] of [...timeouts])if(t.at<=now){timeouts.delete(id);t.callback();}for(const callback of intervals.values())callback(); },
    click() { document.getElementById('play').emit('click'); },
    visibility(hidden) { document.hidden = hidden; document.emit('visibilitychange'); },
    status() { return document.getElementById('status').textContent; }};
}
const settle = async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); };
test('hidden video waiting does not pause separate audio', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.video.readyState = 2; f.video.emit('waiting');
  assert.equal(f.audio.paused, false); assert.notEqual(f.status(), 'Буферизация…');
});
test('audio buffering resumes in background without waiting for suspended video', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.video.readyState = 2; f.audio.readyState = 2; f.audio.emit('waiting');
  // Genuine audio underflow keeps the starved element natively running.
  assert.equal(f.audio.paused, false); assert.equal(f.status(), 'Буферизация…');
  const videoCalls = f.video.playCalls;
  f.audio.readyState = 4; f.audio.emit('canplay'); await settle();
  assert.equal(f.audio.paused, false); assert.equal(f.video.playCalls, videoCalls);
});
test('hiding during a visible video stall releases ready audio', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 2; f.video.emit('waiting'); assert.equal(f.audio.paused, true);
  f.visibility(true); await settle(); assert.equal(f.audio.paused, false);
});
test('visible two-track buffering still waits for both tracks', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 2; f.video.emit('waiting'); f.audio.emit('canplay'); await settle();
  assert.equal(f.audio.paused, true);
  f.video.readyState = 4; f.video.emit('canplay'); await settle(); assert.equal(f.audio.paused, false);
});
test('returning to foreground realigns video to the running audio clock', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.video.currentTime = 12; f.audio.currentTime = 45; f.video.paused = true;
  f.visibility(false); await settle();
  assert.equal(f.video.currentTime, 45); assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
});
test('user pause and disposal cannot be undone by visibility or canplay', async () => {
  const f = fixture(); f.click(); await settle(); f.click();
  f.visibility(true); f.visibility(false); f.audio.emit('canplay'); await settle();
  assert.equal(f.audio.paused, true); assert.equal(f.video.paused, true);
  f.player.dispose(); f.visibility(true); f.visibility(false); f.audio.emit('canplay'); await settle();
  assert.equal(f.audio.paused, true); assert.equal(f.video.paused, true);
});
test('muxed background media keeps its own buffering guard', async () => {
  const f = fixture(false); f.click(); await settle(); f.visibility(true);
  f.video.readyState = 2; f.video.emit('waiting'); assert.equal(f.video.paused, true);
  f.video.readyState = 4; f.video.emit('canplay'); await settle(); assert.equal(f.video.paused, false);
});

test('fullscreen controls overlay, hide while playing and return on pointer movement', async () => {
  const f=fixture();f.click();await settle();f.fullscreen(true);
  assert.equal(f.controlsVisible(),true);
  assert.equal(f.player.snapshot().fullscreen_video_fills_viewport,true);
  f.advance(2000);assert.equal(f.controlsVisible(),false);
  f.pointerMove();assert.equal(f.controlsVisible(),true);
  f.fullscreen(false);assert.equal(f.controlsVisible(),false);
  assert.equal(f.player.snapshot().fullscreen_video_fills_viewport,false);
});

test('media failure snapshot reports bounded codes without private error text', () => {
  const f=fixture();
  f.video.error={code:4,message:'private signed media URL'};
  f.audio.error={code:2,message:'private request headers'};
  f.video.networkState=3;f.video.readyState=0;
  const state=f.player.snapshot();
  assert.equal(state.video_error,4);assert.equal(state.audio_error,2);
  assert.equal(state.video_network,3);assert.equal(state.video_ready,0);
  assert.equal(JSON.stringify(state).includes('private'),false);
});

// Bounded same-height codec fallback. Fake elements only: these tests prove
// controller logic, never native playback or a real VP9/AV1 fix.
const QUALITIES = [
  {id:'v1080', label:'1080p', url:'https://fixture.googlevideo.com/videoplayback?v1080', height:1080, fps:60, codec:'vp9'},
  {id:'a1080', label:'1080p · AV1', url:'https://fixture.googlevideo.com/videoplayback?a1080', height:1080, fps:60, codec:'av1'},
  {id:'v720', label:'720p', url:'https://fixture.googlevideo.com/videoplayback?v720', height:720, fps:60, codec:'vp9'},
  {id:'a720', label:'720p · AV1', url:'https://fixture.googlevideo.com/videoplayback?a720', height:720, fps:60, codec:'av1'},
];
const TERMINAL = 'Не удалось воспроизвести видео. Можно открыть обычный YouTube.';

test('video error switches once to the same-height alternate codec and resumes with a persistent status', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  assert.equal(f.video.paused, false);
  f.video.currentTime = 33; f.audio.currentTime = 33;
  f.video.error = {code:4, message:'private signed URL'};
  f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.quality.selectedIndex, 1);
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?a1080');
  assert.equal(f.status(), 'Совместимый поток · 1080p');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.video.currentTime, 33); assert.equal(f.audio.currentTime, 33);
  assert.equal(f.status(), 'Совместимый поток · 1080p');
});

test('a second failure after the fallback stops with the existing error, no pingpong', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  f.video.emit('loadedmetadata'); await settle();
  f.video.error = {code:3}; f.video.emit('error');
  assert.equal(f.status(), TERMINAL);
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?a1080');
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
});

test('audio errors and aborted video never fall back', () => {
  const f = fixture(true, QUALITIES);
  f.audio.error = {code:2}; f.audio.emit('error');
  assert.equal(f.status(), TERMINAL);
  assert.equal(f.quality.value, 'v1080');
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?v1080');
  const g = fixture(true, QUALITIES);
  g.video.error = {code:1}; g.video.emit('error');
  assert.equal(g.status(), TERMINAL);
  assert.equal(g.quality.value, 'v1080');
});

test('no same-height candidate or invalid metadata keeps the existing error behavior', () => {
  const noAlt = fixture(true, [QUALITIES[0], QUALITIES[3]]);
  noAlt.video.error = {code:4}; noAlt.video.emit('error');
  assert.equal(noAlt.status(), TERMINAL); assert.equal(noAlt.quality.value, 'v1080');
  const badFps = fixture(true, [QUALITIES[0], {...QUALITIES[1], fps:'60'}]);
  badFps.video.error = {code:4}; badFps.video.emit('error');
  assert.equal(badFps.status(), TERMINAL); assert.equal(badFps.quality.value, 'v1080');
  const noCodec = fixture(true, [QUALITIES[0], {id:'x', label:'x', url:'https://fixture.googlevideo.com/videoplayback?x', height:1080, fps:60}]);
  noCodec.video.error = {code:4}; noCodec.video.emit('error');
  assert.equal(noCodec.status(), TERMINAL); assert.equal(noCodec.quality.value, 'v1080');
});

test('alternate choice prefers the closest fps at the same height and the lower fps on a tie', () => {
  const same = fixture(true, [QUALITIES[0],
    {...QUALITIES[1], id:'a30', url:'https://fixture.googlevideo.com/videoplayback?a30', fps:30},
    QUALITIES[1]]);
  same.video.error = {code:4}; same.video.emit('error');
  assert.equal(same.quality.value, 'a1080');
  const tie = fixture(true, [{...QUALITIES[0], fps:48},
    {...QUALITIES[1], id:'a66', url:'https://fixture.googlevideo.com/videoplayback?a66', fps:66},
    {...QUALITIES[1], id:'a30', url:'https://fixture.googlevideo.com/videoplayback?a30', fps:30}]);
  tie.video.error = {code:4}; tie.video.emit('error');
  assert.equal(tie.quality.value, 'a30');
});

test('stale pending switch never resumes after dispose; manual change resets the allowance', async () => {
  const disposed = fixture(true, QUALITIES);
  disposed.click(); await settle();
  disposed.video.error = {code:4}; disposed.video.emit('error');
  disposed.player.dispose();
  const calls = disposed.video.playCalls;
  disposed.video.emit('loadedmetadata'); await settle();
  assert.equal(disposed.video.playCalls, calls);
  assert.equal(disposed.video.paused, true);
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  f.select('v720');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.quality.value, 'a720');
  assert.equal(f.status(), 'Совместимый поток · 720p');
});

test('initial preload failure may select the alternative but never autoplays', async () => {
  const f = fixture(true, QUALITIES);
  f.video.error = {code:3}; f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.status(), 'Совместимый поток · 1080p');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  assert.equal(f.video.playCalls, 0);
  assert.equal(f.status(), 'Совместимый поток · 1080p');
});

test('error before pending metadata keeps the carried play intent and position', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  assert.equal(f.video.paused, false);
  f.video.currentTime = 50; f.audio.currentTime = 50;
  f.select('v720');
  f.video.error = {code:4, message:'private'};
  f.video.emit('error');
  assert.equal(f.quality.value, 'a720');
  assert.equal(f.status(), 'Совместимый поток · 720p');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.video.currentTime, 50); assert.equal(f.audio.currentTime, 50);
  assert.equal(f.status(), 'Совместимый поток · 720p');
});

test('one click during a pending resume pauses; metadata then stays paused', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.select('v720');
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.quality.value, 'a720');
  assert.equal(f.button.textContent, 'Пауза');
  const calls = f.video.playCalls;
  f.click();
  assert.equal(f.button.textContent, 'Воспроизвести');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.playCalls, calls);
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
});

test('rapid quality changes carry the pending resume; only the latest source resumes', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.video.currentTime = 40; f.audio.currentTime = 40;
  f.select('v720');
  f.select('a1080');
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?a1080');
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.video.currentTime, 40); assert.equal(f.audio.currentTime, 40);
});

test('an explicit pause cancels the pending intent; a later quality change stays paused', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.select('v720');
  f.click();
  f.select('a1080');
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  assert.equal(f.status(), 'Готово к воспроизведению');
});

test('a simultaneous audio failure forbids the codec fallback', () => {
  const f = fixture(true, QUALITIES);
  f.audio.error = {code:2};
  f.video.error = {code:4};
  f.video.emit('error');
  assert.equal(f.status(), TERMINAL);
  assert.equal(f.quality.value, 'v1080');
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?v1080');
});

test('a stale error event without a current MediaError is ignored and cannot kill the pending source', async () => {
  const f = fixture(true, QUALITIES);
  f.click(); await settle();
  f.select('v720');
  f.video.error = null;
  f.video.emit('error');
  assert.notEqual(f.status(), TERMINAL);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.quality.value, 'v720');
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
});

test('a play rejection without MediaError stays terminal and never falls back', async () => {
  const f = fixture(true, QUALITIES);
  f.video.play = () => Promise.reject(new Error('policy'));
  f.click(); await settle();
  assert.equal(f.status(), TERMINAL);
  assert.equal(f.quality.value, 'v1080');
});

test('repeated failing switches keep a single pending source metadata callback', async () => {
  const f = fixture(true, QUALITIES);
  const base = f.video.events.get('loadedmetadata').length;
  f.click(); await settle();
  f.select('v720');
  assert.equal(f.video.events.get('loadedmetadata').length, base + 1);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.video.events.get('loadedmetadata').length, base + 1);
  f.select('a1080');
  assert.equal(f.video.events.get('loadedmetadata').length, base + 1);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.video.events.get('loadedmetadata').length, base + 1);
  f.click();
  assert.equal(f.video.events.get('loadedmetadata').length, base);
});

test('dispose removes the pending source metadata callback', () => {
  const f = fixture(true, QUALITIES);
  const base = f.video.events.get('loadedmetadata').length;
  f.select('v720');
  assert.equal(f.video.events.get('loadedmetadata').length, base + 1);
  f.player.dispose();
  assert.equal(f.video.events.get('loadedmetadata').length, base - 1);
});

// Bounded same-source transport retry (native flag retry_transient_media).
const RETRY = {retry_transient_media: true};
const RECONNECT = 'Повторное подключение…';

test('transport retry reloads the SAME source once after 1500ms and resumes with position', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.currentTime = 30; f.audio.currentTime = 30;
  f.video.error = {code:4, message:'private'};
  f.video.emit('error');
  assert.equal(f.status(), RECONNECT);
  assert.equal(f.quality.value, 'v1080');
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  f.video.error = null;
  f.advance(1499);
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?v1080');
  f.advance(1);
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?v1080');
  assert.equal(f.status(), RECONNECT);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.video.currentTime, 30); assert.equal(f.audio.currentTime, 30);
  assert.equal(f.status(), '');
});

test('one retry then one alternate cap then terminal, budgets shared per selection', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  f.video.error = null; f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.status(), 'Совместимый поток · 1080p');
  f.video.error = null; f.video.emit('loadedmetadata'); await settle();
  f.video.error = {code:2}; f.video.emit('error');
  assert.equal(f.status(), TERMINAL);
  f.advance(3000);
  assert.equal(f.status(), TERMINAL);
});

test('decoder error 3 skips the transport retry and goes to the alternate directly', () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.video.error = {code:3}; f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.status(), 'Совместимый поток · 1080p');
});

test('simultaneous audio failure forbids the transport retry', () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.audio.error = {code:2}; f.video.error = {code:4};
  f.video.emit('error');
  assert.equal(f.status(), TERMINAL);
  f.advance(3000);
  assert.equal(f.status(), TERMINAL);
  assert.equal(f.quality.value, 'v1080');
});

test('explicit pause during a pending retry cancels the timer', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.button.textContent, 'Пауза');
  const calls = f.video.playCalls;
  f.click();
  assert.equal(f.button.textContent, 'Воспроизвести');
  f.video.error = null;
  f.advance(3000);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.playCalls, calls);
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
});

test('preload retry: Play before the timer upgrades resume without killing it', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.status(), RECONNECT);
  assert.equal(f.button.textContent, 'Воспроизвести');
  f.click();
  assert.equal(f.button.textContent, 'Пауза');
  f.video.error = null;
  f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
});

test('preload retry without Play never autoplays', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.video.error = {code:4}; f.video.emit('error');
  f.video.error = null;
  f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  assert.equal(f.video.playCalls, 0);
  assert.equal(f.status(), 'Готово к воспроизведению');
});

test('explicit quality change resets the retry budget', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  f.video.error = null; f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  f.select('v720');
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false);
  f.video.error = {code:2}; f.video.emit('error');
  assert.equal(f.status(), RECONNECT);
  assert.equal(f.quality.value, 'v720');
  f.video.error = null; f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false);
});

test('dispose cancels a pending retry timer', () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.video.error = {code:4}; f.video.emit('error');
  f.player.dispose();
  f.advance(3000);
  assert.equal(f.video.playCalls, 0);
  assert.equal(f.video.paused, true);
});

test('config without the flag keeps the previous alternate-first behavior', () => {
  const f = fixture(true, QUALITIES);
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.quality.value, 'a1080');
  assert.equal(f.status(), 'Совместимый поток · 1080p');
  f.advance(3000);
  assert.equal(f.quality.value, 'a1080');
});

test('a stale retry callback invoked after pause or a new choice consumes nothing', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.timeoutLog.length, 1);
  const stale = f.timeoutLog[0].callback;
  f.click();                                    // explicit pause cancels the retry
  const calls = f.video.playCalls;
  stale();                                      // manual stale invocation
  assert.equal(f.video.playCalls, calls);
  assert.equal(f.video.paused, true);
  const g = fixture(true, QUALITIES, RETRY);
  g.click(); await settle();
  g.video.error = {code:4}; g.video.emit('error');
  const stale2 = g.timeoutLog[0].callback;
  g.select('v720');                             // new explicit choice, epoch bumped
  g.video.error = null;
  g.video.emit('loadedmetadata'); await settle();
  assert.equal(g.video.paused, false);
  g.video.error = {code:2}; g.video.emit('error');   // NEW retry generation pending
  assert.equal(g.status(), RECONNECT);
  assert.equal(g.timeoutLog.length, 2);
  stale2();                                     // stale callback of the old generation
  assert.equal(g.status(), RECONNECT);          // must not consume the new pending retry
  g.video.error = null;
  g.advance(1500);
  assert.equal(g.video.src, 'https://fixture.googlevideo.com/videoplayback?v720');
  g.video.emit('loadedmetadata'); await settle();
  assert.equal(g.video.paused, false);          // the new generation resumed normally
});

test('explicit choice during a pending retry carries its resume and position', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.currentTime = 40; f.audio.currentTime = 40;
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.status(), RECONNECT);
  f.select('v720');                             // while the 1500ms timer waits
  assert.equal(f.quality.value, 'v720');
  assert.equal(f.status(), 'Смена качества…');
  f.video.error = null;
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.video.currentTime, 40); assert.equal(f.audio.currentTime, 40);
  f.advance(3000);                              // cancelled timer never fires a reload
  assert.equal(f.video.src, 'https://fixture.googlevideo.com/videoplayback?v720');
  f.video.error = {code:2}; f.video.emit('error');   // budget was reset by the choice
  assert.equal(f.status(), RECONNECT);
});

test('duplicate stale video errors during a pending retry are ignored', async () => {
  const f = fixture(true, QUALITIES, RETRY);
  f.click(); await settle();
  f.video.error = {code:4}; f.video.emit('error');
  assert.equal(f.status(), RECONNECT);
  f.video.error = {code:4}; f.video.emit('error');   // stale duplicate, old source
  f.video.error = {code:2}; f.video.emit('error');   // another duplicate
  assert.equal(f.status(), RECONNECT);
  assert.equal(f.quality.value, 'v1080');            // no format flip, timer alive
  assert.equal(f.timeoutLog.length, 1);              // still exactly one timer
  f.video.error = null;
  f.advance(1500);
  f.video.emit('loadedmetadata'); await settle();
  assert.equal(f.video.paused, false);
  f.video.error = {code:4}; f.video.emit('error');   // real post-retry failure
  assert.equal(f.quality.value, 'a1080');            // alternate cap as contracted
});

// Stale-waiting fix + readonly buffered facts (snapshot ABI 31 -> 34).
test('stale waiting with every active buffer ready is ignored', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4; f.audio.readyState = 4;
  f.video.emit('waiting');
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.notEqual(f.status(), 'Буферизация…');
  f.audio.emit('waiting');
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
});

test('a lost canplay recovers through the existing 250ms updateView tick', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 2; f.video.emit('waiting');
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  assert.equal(f.status(), 'Буферизация…');
  f.video.readyState = 4;                 // recovered, but canplay is lost
  f.advance(250); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.status(), '');
});

test('updateView recovery never overrides an explicit pause or dispose', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 2; f.video.emit('waiting');
  f.click();                              // explicit pause during the stall
  f.video.readyState = 4;
  f.advance(1000); await settle();
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  const g = fixture(); g.click(); await settle();
  g.video.readyState = 2; g.video.emit('waiting');
  g.player.dispose();
  g.video.readyState = 4;
  const calls = g.video.playCalls;
  g.advance(1000); await settle();
  assert.equal(g.video.playCalls, calls);
  assert.equal(g.video.paused, true);
});

test('hidden video waiting stays ignored; hidden audio honors only real stalls', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.audio.readyState = 4;
  f.audio.emit('waiting');                // stale for the hidden audio policy
  assert.equal(f.audio.paused, false);
  f.audio.readyState = 2;
  f.audio.emit('waiting');                // real audio underrun in background
  assert.equal(f.audio.paused, false);    // native underflow: element keeps running
  assert.equal(f.status(), 'Буферизация…');
  f.audio.readyState = 4;                 // lost canplay in background
  f.advance(250); await settle();
  assert.equal(f.audio.paused, false);
  assert.equal(f.status(), '');
});

test('buffered facts: ahead, start tolerance, gap, clamp, NaN and range cap', () => {
  const f = fixture();
  const ranges = list => ({length: list.length, start: i => list[i][0], end: i => list[i][1]});
  f.video.currentTime = 12; f.audio.currentTime = 12;
  f.video.buffered = ranges([[10, 25]]);
  f.audio.buffered = ranges([[0, 5], [11.97, 20]]);
  let s = f.player.snapshot();
  assert.equal(s.video_buffered_ms, 13000);
  assert.equal(s.audio_buffered_ms, 8000);       // start <= t+.05 tolerance
  f.video.buffered = ranges([[0, 5], [30, 40]]); // gap at currentTime
  assert.equal(f.player.snapshot().video_buffered_ms, 0);
  f.video.buffered = ranges([[0, 12 + 90000]]);  // clamp at 24h
  assert.equal(f.player.snapshot().video_buffered_ms, 86400000);
  f.video.buffered = ranges([[10, NaN]]);
  assert.equal(f.player.snapshot().video_buffered_ms, 0);
  f.video.currentTime = NaN;
  assert.equal(f.player.snapshot().video_buffered_ms, 0);
  f.video.currentTime = 12;
  const many = ranges(Array.from({length: 100}, (_, i) => i === 99 ? [10, 20] : [i * 1000 + 100, i * 1000 + 200]));
  f.video.buffered = many;                       // match beyond 64 ranges
  assert.equal(f.player.snapshot().video_buffered_ms, 0);
  f.video.buffered = {length: 1, start() { throw new Error('x'); }, end() { return 1; }};
  assert.equal(f.player.snapshot().video_buffered_ms, 0);
});

test('audio_ready mirrors the audio element readyState as a bounded number', () => {
  const f = fixture();
  f.audio.readyState = 3;
  assert.equal(f.player.snapshot().audio_ready, 3);
  f.audio.readyState = 0;
  assert.equal(f.player.snapshot().audio_ready, 0);
  f.audio.readyState = NaN;
  assert.equal(f.player.snapshot().audio_ready, 0);
});

// Audio-only circular wait: paused audio at readyState 2 with >=1s buffered.
// The genuine underflow event now leaves the starved audio element RUNNING
// (only video is held), so the rare already-paused state the fallback kick
// exists for is modeled explicitly with an extra audio.pause().
const audioStall = (f, aheadMs) => {
  f.audio.readyState = 2;
  f.audio.buffered = {length: 1, start: () => f.audio.currentTime - 1,
                      end: () => f.audio.currentTime + aheadMs / 1000};
  f.audio.emit('waiting');
  f.audio.pause();
};

test('paused audio at readyState 2 with >=1s buffered resumes via the tick', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4;
  audioStall(f, 1637);
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  assert.equal(f.status(), 'Буферизация…');
  f.advance(250); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.status(), '');
});

test('no kick below 1000ms buffered or when video is not ready', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4;
  audioStall(f, 500);
  f.advance(1000); await settle();
  assert.equal(f.audio.paused, true);
  const g = fixture(); g.click(); await settle();
  g.video.readyState = 2;              // other active track not ready
  g.audio.readyState = 2;
  g.audio.buffered = {length: 1, start: () => 11, end: () => 13};
  g.audio.emit('waiting');
  g.audio.pause();                     // rare already-paused state
  g.advance(1000); await settle();
  assert.equal(g.audio.paused, true);
});

test('hidden audio circular wait resumes without any video requirement', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.video.readyState = 0;              // suspended hidden video must not gate
  audioStall(f, 1637);
  assert.equal(f.audio.paused, true);
  f.advance(250); await settle();
  assert.equal(f.audio.paused, false);
});

test('the kick is rate limited to one per second while churn continues', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4;
  audioStall(f, 1637);
  f.advance(250); await settle();          // first kick at t=250
  assert.equal(f.audio.paused, false);
  audioStall(f, 1637);                     // immediate re-stall
  assert.equal(f.audio.paused, true);
  f.advance(250); await settle();          // t=500: inside cooldown
  assert.equal(f.audio.paused, true);
  f.advance(500); await settle();          // t=1000: cooldown edge... 750ms since kick
  assert.equal(f.audio.paused, true);
  f.advance(250); await settle();          // t=1250: >=1000ms since kick
  assert.equal(f.audio.paused, false);
});

test('explicit pause and dispose still win over the audio kick', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4;
  audioStall(f, 1637);
  f.click();                               // explicit pause during the stall
  f.advance(1000); await settle();
  assert.equal(f.audio.paused, true); assert.equal(f.video.paused, true);
  const g = fixture(); g.click(); await settle();
  g.video.readyState = 4;
  audioStall(g, 1637);
  g.player.dispose();
  const calls = g.audio.playCalls;
  g.advance(1000); await settle();
  assert.equal(g.audio.playCalls, calls);
  assert.equal(g.audio.paused, true);
});

test('ordinary ready-3 recovery is not limited by the kick cooldown', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4;
  audioStall(f, 1637);
  f.advance(250); await settle();          // kick consumes the cooldown slot
  assert.equal(f.audio.paused, false);
  f.audio.readyState = 2;                  // genuine re-stall below kick buffer
  f.audio.buffered = {length: 1, start: () => 11, end: () => 11.5};
  f.audio.emit('waiting');
  assert.equal(f.audio.paused, false);     // native underflow keeps it running
  assert.equal(f.video.paused, true);
  f.audio.readyState = 3;                  // ordinary canplay-equivalent state
  f.advance(250); await settle();          // bufferReady path, no cooldown
  assert.equal(f.video.paused, false);
  assert.equal(f.audio.paused, false);
});

test('audio recovery cooldown uses monotonic time across wall-clock corrections', async () => {
  const f = fixture(); f.click(); await settle();
  audioStall(f, 1637); f.advance(250); await settle();
  assert.equal(f.audio.paused, false);
  audioStall(f, 1637);
  f.shiftWall(3600000); f.advance(250); await settle();
  assert.equal(f.audio.paused, true);
  f.shiftWall(-7200000); f.advance(750); await settle();
  assert.equal(f.audio.paused, false);
});

// Genuine audio underflow keeps the starved element running; stale events
// are classified by the RECIPIENT readyState.
test('stale waiting is classified by the recipient: video ready 4 never pauses starving audio', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4; f.audio.readyState = 2;
  f.video.emit('waiting');                 // stale video event
  assert.equal(f.video.paused, false);
  assert.equal(f.audio.paused, false);     // starving audio untouched
  assert.notEqual(f.status(), 'Буферизация…');
});

test('stale waiting is classified by the recipient: audio ready 4 with video 2 is ignored', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 2; f.audio.readyState = 4;
  f.audio.emit('waiting');                 // stale audio event
  assert.equal(f.video.paused, false);
  assert.equal(f.audio.paused, false);
});

test('genuine audio underflow holds only the video and resumes both on ready 3', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4; f.audio.readyState = 2;
  f.audio.emit('waiting');
  assert.equal(f.video.paused, true);      // video held for sync
  assert.equal(f.audio.paused, false);     // starved engine keeps running
  assert.equal(f.status(), 'Буферизация…');
  f.advance(250); await settle();          // no premature tick resume (audio 2)
  assert.equal(f.video.paused, true);
  f.audio.readyState = 3; f.audio.emit('canplay'); await settle();
  assert.equal(f.video.paused, false); assert.equal(f.audio.paused, false);
  assert.equal(f.status(), '');
});

test('hidden audio underflow stays natively unpaused and recovers on the tick', async () => {
  const f = fixture(); f.click(); await settle(); f.visibility(true);
  f.video.readyState = 0; f.audio.readyState = 2;
  f.audio.emit('waiting');
  assert.equal(f.audio.paused, false);
  f.advance(250); await settle();          // audio still 2: no resume
  assert.equal(f.status(), 'Буферизация…');
  f.audio.readyState = 3;                  // lost canplay in background
  f.advance(250); await settle();
  assert.equal(f.audio.paused, false);
  assert.equal(f.status(), '');
});

test('explicit user pause during a genuine audio underflow wins over recovery', async () => {
  const f = fixture(); f.click(); await settle();
  f.video.readyState = 4; f.audio.readyState = 2;
  f.audio.emit('waiting');
  f.click();                               // explicit pause
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
  f.audio.readyState = 4;
  f.advance(1000); await settle();
  assert.equal(f.video.paused, true); assert.equal(f.audio.paused, true);
});
