/* Native CEF prototype: separate elementary WebM streams. No remote scripts,
 * cookies, service workers, iframe, privileged JS bridge or implicit autoplay.
 * Native integration must bind this document and its sources to one route.
 */
(() => {
  'use strict';
  const player = document.getElementById('player');
  const video = document.getElementById('video');
  const audio = document.getElementById('audio');
  const button = document.getElementById('play');
  const seek = document.getElementById('seek');
  const status = document.getElementById('status');
  const clock = document.getElementById('clock');
  const quality = document.getElementById('quality');
  const qualities = new Map();
  const downloadVideo = document.getElementById('download-video');
  const downloadAudio = document.getElementById('download-audio');
  const downloadCancel = document.getElementById('download-cancel');
  const downloadStatus = document.getElementById('download-status');
  downloadVideo.addEventListener('click', () => { if (configured && !disposed) console.debug('__NEXUSBRO_LIGHT_DOWNLOAD__:video:' + quality.value); });
  downloadAudio.addEventListener('click', () => { if (configured && !disposed) console.debug('__NEXUSBRO_LIGHT_DOWNLOAD__:audio'); });
  downloadCancel.addEventListener('click', () => { if (configured && !disposed) console.debug('__NEXUSBRO_LIGHT_DOWNLOAD__:cancel'); });

  const sponsor = document.getElementById('sponsor');
  const captions = document.getElementById('captions');
  const captionStatus = document.getElementById('caption-status');
  let textTrack = null;
  let restoreMetadata = null;
  // At most ONE pending source-switch metadata callback exists at a time:
  // failed sources never emit loadedmetadata, so a canceled switch (pause,
  // new source, dispose) must detach its callback instead of accumulating.
  let sourceMetadata = null;
  function sourceMetadataClear() {
    if (!sourceMetadata) return;
    video.removeEventListener('loadedmetadata', sourceMetadata);
    sourceMetadata = null;
  }
  function restoreClear() {
    if (!restoreMetadata) return;
    video.removeEventListener('loadedmetadata', restoreMetadata);
    audio.removeEventListener('loadedmetadata', restoreMetadata);
    restoreMetadata = null;
  }
  function captionsClear() {
    if (!textTrack) return;
    textTrack.mode = 'disabled';
    for (const cue of Array.from(textTrack.cues || [])) textTrack.removeCue(cue);
  }
  captions.addEventListener('change', () => {
    captionsClear(); captionStatus.textContent = '';
    if (!disposed && configured) console.debug('__NEXUSBRO_LIGHT_CAPTION__:' + captions.value);
  });
  let segments = [];
  let configured = false, disposed = false, intended = false, separate = false;
  let epoch = 0, syncing = false, duration = 0, timer = null;
  // Rate limit for the audio-only buffered-stall kick (one per second); the
  // ordinary canplay/ready-3 recovery is never limited. Reset only on
  // configure and an explicit quality change, not on play/pause, so churn
  // cannot stack.
  let lastBufferedResumeAt = null;
  // Optional backend-admitted per-quality metadata (height/fps/codec) enables
  // ONE bounded same-height codec fallback. Invalid or missing metadata only
  // disables the fallback; it never widens URL authority.
  const qualityMeta = new Map();
  let fallbackUsed = false, stickyStatus = '';
  // In-flight source switch: a failing source can error BEFORE its metadata,
  // when pause() has already cleared `intended`. The user's carried play
  // intent and position live here under the epoch until metadata consumes
  // them; any later pause/dispose/manual choice bumps the epoch and makes
  // the carried state stale.
  let pendingSwitch = null;
  // ONE bounded same-source transport retry before the alternate codec:
  // native Home facts show an initial CDN 403 that succeeds on the SAME
  // admitted URL seconds later. Enabled only by the native config flag; the
  // budget is per explicit selection (reset exactly where fallbackUsed is)
  // and never on play/pause/canplay. At most one timer exists per player
  // and every cancel path goes through pause().
  let retryEnabled = false, retryUsed = false, retryTimer = null, retryPending = null;
  function clearRetry() {
    if (retryTimer !== null) clearTimeout(retryTimer);
    retryTimer = null; retryPending = null;
  }
  let controlsUntil = 0;
  function showFullscreenControls() {
    if (document.fullscreenElement !== player) return;
    controlsUntil = Date.now() + 1800;
    player.classList.add('controls-visible');
  }
  document.addEventListener('pointermove', showFullscreenControls, {passive:true});
  document.addEventListener('keydown', showFullscreenControls);
  document.addEventListener('fullscreenchange', () => {
    if (document.fullscreenElement === player) showFullscreenControls();
    else player.classList.remove('controls-visible');
  });
  // A real primary pointer gesture requests keyboard ownership only. Native
  // admission rechecks the exact nonce-bearing document and selected browser.
  document.addEventListener('pointerdown', event => {
    if (event.isTrusted && event.isPrimary && event.button === 0 && configured && !disposed) {
      console.debug('__NEXUSBRO_LIGHT_FOCUS__');
    }
  }, true);
  const setStatus = text => { status.textContent = text; };
  const tick = ready => console.debug(ready ? '__NEXUSBRO_LIGHT_READY__' : '__NEXUSBRO_LIGHT_TICK__');
  // Readonly numeric buffer fact: milliseconds buffered ahead of the current
  // position. Scans at most 64 TimeRanges for the one containing
  // currentTime (with a 50ms start tolerance); anything unusual is 0.
  // No URLs, no strings, no new privileges.
  const bufferedAheadMs = m => {
    try {
      const r = m.buffered, t = m.currentTime;
      if (!r || typeof r.length !== 'number' || !Number.isFinite(t)) return 0;
      const count = Math.min(r.length, 64);
      for (let i = 0; i < count; i++) {
        const start = r.start(i), end = r.end(i);
        if (start <= t + .05 && end >= t) {
          const ahead = (end - t) * 1000;
          return Number.isFinite(ahead) && ahead > 0 ? Math.min(Math.round(ahead), 86400000) : 0;
        }
      }
    } catch (_) {}
    return 0;
  };
  const media = () => separate ? [video, audio] : [video];
  // Hidden muted video can be suspended by Chromium independently of audio.
  // It must not become the readiness gate for background listening.
  const activeMedia = () => separate && document.hidden ? [audio] : media();
  const bufferReady = () => activeMedia().every(m => m.readyState >= 3);
  function pause() { ++epoch; intended = false; syncing = false; pendingSwitch = null; sourceMetadataClear(); clearRetry(); clearInterval(timer); timer = null; media().forEach(m => m.pause()); button.textContent = 'Воспроизвести'; updateView(); tick(false); }
  // While a source switch or a transport retry is pending its carried resume
  // IS the user's play intent: the Play/Pause toggle and the button label
  // must honor it even though the internal pause() cleared the raw flag.
  const effectiveIntended = () => intended
    || (pendingSwitch !== null && pendingSwitch.epoch === epoch && pendingSwitch.resume)
    || (retryTimer !== null && retryPending !== null && retryPending.resume);
  function error() { if (disposed) return; pause(); setStatus('Не удалось воспроизвести видео. Можно открыть обычный YouTube.'); }
  // ONE alternate-codec attempt at the SAME height (never another resolution):
  // closest fps wins, lower fps wins a tie. Only backend-validated metadata
  // and the already admitted config URLs are used.
  function alternateCodec(currentId) {
    const current = qualityMeta.get(currentId);
    if (!current) return null;
    const want = current.codec === 'vp9' ? 'av1' : 'vp9';
    let best = null;
    for (const [id, meta] of qualityMeta) {
      if (id === currentId || meta.codec !== want || meta.height !== current.height || !qualities.has(id)) continue;
      if (!best) { best = {id, ...meta}; continue; }
      const distance = Math.abs(meta.fps - current.fps), bestDistance = Math.abs(best.fps - current.fps);
      if (distance < bestDistance || (distance === bestDistance && meta.fps < best.fps)) best = {id, ...meta};
    }
    return best;
  }
  function switchSource(id, resume, announce, carriedPosition) {
    const next = qualities.get(id); if (!next || disposed) return;
    const position = carriedPosition !== undefined ? carriedPosition
      : (separate ? audio.currentTime : video.currentTime);
    pause(); const change = epoch; video.src = next;
    pendingSwitch = {epoch: change, resume, position};
    button.textContent = resume ? 'Пауза' : 'Воспроизвести';
    setStatus(announce);
    sourceMetadata = () => {
      sourceMetadata = null;
      // A stale switch (user pause/dispose/manual change bumped the epoch)
      // must never resume playback.
      if (disposed || epoch !== change) return;
      pendingSwitch = null;
      const t = Math.min(position, Number.isFinite(video.duration) ? video.duration : position);
      video.currentTime = t; if (separate) audio.currentTime = t;
      if (resume) void play(); else setStatus(stickyStatus || 'Готово к воспроизведению');
    };
    video.addEventListener('loadedmetadata', sourceMetadata, {once:true});
    video.load();
  }
  function scheduleRetry(id, resume, position) {
    pause();
    const run = epoch;
    retryPending = {id, resume, position};
    button.textContent = resume ? 'Пауза' : 'Воспроизвести';
    setStatus('Повторное подключение…');
    retryTimer = setTimeout(() => {
      // A stale callback (a later pause/dispose/new choice bumped the epoch)
      // must return BEFORE touching retryTimer/retryPending, so it can never
      // consume a newer retry generation.
      if (disposed || epoch !== run) return;
      retryTimer = null;
      const pending = retryPending; retryPending = null;
      if (!pending) return;
      // SAME already admitted URL, one reload, carried intent/position; the
      // normal epoch guards of switchSource apply from here on.
      switchSource(pending.id, pending.resume, 'Повторное подключение…', pending.position);
    }, 1500);
  }
  function videoFailed() {
    if (disposed) return;
    // While the retry timer is pending no new request exists yet: a repeated
    // video 'error' is a stale duplicate from the old source and must not
    // burn the alternate cap or cancel the timer. An audio error keeps its
    // own path (error() -> pause() cancels the retry).
    if (retryTimer !== null) return;
    const code = video.error ? video.error.code : 0;
    // A simultaneous audio failure is not codec-specific: never retry or
    // fall back. Decoder errors (3) skip the transport retry - the same
    // bytes will not decode differently; aborted (1) and policy rejects
    // without a MediaError stay terminal as before.
    const audioFailed = separate && Boolean(audio.error);
    if (!audioFailed && retryEnabled && !retryUsed && (code === 2 || code === 4)) {
      retryUsed = true;
      const carry = pendingSwitch !== null && pendingSwitch.epoch === epoch ? pendingSwitch : null;
      scheduleRetry(quality.value, carry ? carry.resume : intended,
                    carry ? carry.position
                          : (separate ? audio.currentTime : video.currentTime));
      return;
    }
    if (!fallbackUsed && !audioFailed && (code === 2 || code === 3 || code === 4)) {
      const alt = alternateCodec(quality.value);
      if (alt) {
        const carry = pendingSwitch && pendingSwitch.epoch === epoch ? pendingSwitch : null;
        fallbackUsed = true;
        stickyStatus = 'Совместимый поток · ' + alt.height + 'p';
        quality.value = alt.id;
        switchSource(alt.id, carry ? carry.resume : intended, stickyStatus,
                     carry ? carry.position : undefined);
        return;
      }
    }
    error();
  }
  function align() {
    // Chromium may suspend muted hidden video while audio keeps playing.
    // Seeking that suspended element repeatedly defeats the native saving.
    if (!separate || syncing || document.hidden || (video.paused && !audio.paused) || !Number.isFinite(video.currentTime)) return;
    if (Math.abs(audio.currentTime - video.currentTime) > 0.12) video.currentTime = audio.currentTime;
    audio.playbackRate = video.playbackRate;
  }
  async function play() {
    if (!configured || disposed) return;
    if (retryTimer !== null && retryPending !== null) {
      // A scheduled transport retry owns the next source load: Play only
      // upgrades its resume intent instead of touching the errored element
      // or cancelling the retry epoch.
      retryPending.resume = true;
      button.textContent = 'Пауза';
      return;
    }
    intended = true; const run = ++epoch;
    if (timer === null) timer = setInterval(updateView, 250);
    if (bufferReady()) syncing = false;
    for (const m of media()) m.preload = 'auto';
    try {
      align(); await Promise.all(activeMedia().map(m => m.play()));
      if (run !== epoch) return;
      if (disposed || !intended) { media().forEach(m => m.pause()); return; }
      button.textContent = 'Пауза'; setStatus(stickyStatus); tick(false);
    } catch (_) { if (run === epoch && intended && !syncing) videoFailed(); }
  }
  function sourcesClear() {
    for (const m of [video, audio]) { m.pause(); m.removeAttribute('src'); m.load(); }
  }
  function dispose() {
    disposed = true; ++epoch; pause(); sourcesClear();
    restoreClear(); qualities.clear(); qualityMeta.clear(); segments = []; captionsClear();
    pendingSwitch = null;
    clearInterval(timer); button.disabled = true; quality.disabled = true; captions.disabled = true;
    downloadVideo.disabled = true; downloadAudio.disabled = true; downloadCancel.hidden = true;
    setStatus('Плеер остановлен. Обновите вкладку, чтобы продолжить просмотр.');
  }
  button.addEventListener('click', () => effectiveIntended() ? pause() : void play());
  seek.addEventListener('input', () => {
    if (!duration || !configured) return;
    const t = Math.min(duration, Math.max(0, Number(seek.value)));
    video.currentTime = t; if (separate) audio.currentTime = t; tick(false);
  });
  quality.addEventListener('change', () => {
    // An explicit user selection is the only mid-session reset of the single
    // fallback allowance besides configure(). A rapid re-selection while the
    // previous source is still pending - or while a transport retry waits for
    // its timer - carries that pending resume/position, unless an explicit
    // pause already canceled it.
    const carry = pendingSwitch !== null && pendingSwitch.epoch === epoch ? pendingSwitch
      : (retryTimer !== null && retryPending !== null ? retryPending : null);
    fallbackUsed = false; retryUsed = false; stickyStatus = '';
    lastBufferedResumeAt = null;
    switchSource(quality.value, carry ? carry.resume : intended, 'Смена качества…',
                 carry ? carry.position : undefined);
  });
  document.getElementById('volume').addEventListener('input', event => {
    const v = Math.min(1, Math.max(0, Number(event.target.value)));
    (separate ? audio : video).volume = v;
  });
  document.getElementById('fullscreen').addEventListener('click', () => {
    const p = document.fullscreenElement ? document.exitFullscreen() : document.getElementById('player').requestFullscreen();
    p?.catch(() => setStatus('Полноэкранный режим недоступен'));
  });
  // Only a video-element failure may try the alternate codec; an audio error
  // or an aborted (code 1) never does. A stale error EVENT from a replaced
  // source arrives with video.error already null and must be ignored, while
  // a play() rejection without MediaError stays terminal via videoFailed.
  video.addEventListener('error', () => { if (video.error) videoFailed(); });
  audio.addEventListener('error', error);
  for (const m of [video, audio]) m.addEventListener('ended', () => { pause(); setStatus('Просмотр завершён'); });
  // Pause both clocks during a buffer stall; resume only the user's play intent.
  for (const m of [video, audio]) {
    m.addEventListener('waiting', () => {
      if (!intended || (m === video && separate && document.hidden)) return;
      // Stale by RECIPIENT: a 'waiting' queued while this track was filling
      // can be dispatched only after that track is ready again; honoring it
      // would pause the OTHER, genuinely starving track.
      if (m.readyState >= 3) return;
      syncing = true; setStatus('Буферизация…');
      if (separate && m === audio) {
        // Genuine audio underflow: the native engine stalls its own clock
        // while .paused stays false; pausing the starved element itself
        // would de-prioritize its loading/decoding. Hold only the video.
        video.pause();
      } else {
        // Genuine video (or muxed) underflow keeps the pause-both policy.
        media().forEach(item => item.pause());
      }
    });
    m.addEventListener('canplay', () => {
      if (syncing && intended && bufferReady()) {
        syncing = false; align(); void play();
      }
    });
  }
  document.addEventListener('visibilitychange', () => {
    if (disposed || !configured || !separate || !intended) return;
    // Leaving a stalled visual track must release background audio; returning
    // restores the two-track clock. Never start a user-paused player.
    if (!document.hidden && !audio.paused && video.readyState >= 1
        && Number.isFinite(audio.currentTime) && Math.abs(video.currentTime - audio.currentTime) > 0.12) {
      video.currentTime = audio.currentTime;
    }
    if (!document.hidden || (bufferReady() && (syncing || audio.paused))) void play();
  });
  function updateView() {
    player.classList.toggle('playing', intended && !syncing && !video.paused && (!separate || !audio.paused));
    if (disposed || !configured) return;
    // Recover a lost canplay through the existing tick: when every active
    // buffer is ready again while a stall is still latched, resume via the
    // normal play() path (syncing cleared BEFORE play, like the canplay
    // handler). No new timers; a user pause/dispose cleared syncing/intended
    // already, so this never overrides an explicit stop.
    if (syncing && intended && bufferReady()) { syncing = false; align(); void play(); }
    // Audio-only circular wait (native fact): the paused audio element can
    // sit at readyState 2 while already holding >=1s of buffered data, so no
    // canplay ever fires; a real Play unsticks it. Kick the normal play()
    // path, at most once per second; every OTHER active track must be ready.
    else if (syncing && intended && separate && audio.paused
             && audio.readyState === 2 && bufferedAheadMs(audio) >= 1000
             && (document.hidden || video.readyState >= 3)) {
      const now = performance.now();
      if (lastBufferedResumeAt === null || now - lastBufferedResumeAt >= 1000) {
        lastBufferedResumeAt = now;
        syncing = false; align(); void play();
      }
    }
    if (document.fullscreenElement === player) player.classList.toggle('controls-visible', Date.now() < controlsUntil);
    duration = Number.isFinite(video.duration) ? video.duration : 0;
    if (separate && Number.isFinite(audio.duration)) duration = Math.min(duration, audio.duration);
    seek.max = String(duration); seek.value = String(video.currentTime || 0);
    clock.textContent = `${Math.floor(video.currentTime || 0)} / ${Math.floor(duration)} с`;
    if (intended && !syncing) {
      align();
      if (sponsor.checked && duration > 0) {
        const current = separate ? audio.currentTime : video.currentTime;
        const skip = segments.find(s => current >= s[0] && current < s[1] - 0.2 && s[1] <= duration);
        if (skip) { video.currentTime = skip[1]; if (separate) audio.currentTime = skip[1]; tick(false); setStatus('Пропущена интеграция SponsorBlock'); }
      }
    }
  }
  for (const m of [video, audio]) { m.addEventListener('loadedmetadata', updateView); m.addEventListener('seeked', updateView); }
  window.addEventListener('pagehide', dispose, {once: true});
  // Called only by the native document controller after route/generation checks.
  // This object grants NO native privileges; a web page cannot obtain a proxy.
  Object.defineProperty(window, 'NB_LIGHT', {value: Object.freeze({
    configure(config) {
      if (disposed || configured || !config || typeof config.title !== 'string') return false;
      const valid = value => {
        try { const u = new URL(value); return u.protocol === 'https:' && !u.username && !u.password && !u.port && /(^|\.)googlevideo\.com$/.test(u.hostname); }
        catch (_) { return false; }
      };
      if (!valid(config.video) || (config.audio && !valid(config.audio))) return false;
      if (config.qualities && (!Array.isArray(config.qualities) || config.qualities.length > 256)) return false;
      for (const item of config.qualities || []) {
        if (!item || typeof item.id !== 'string' || item.id.length > 128 || typeof item.label !== 'string' || !valid(item.url)) return false;
      }
      if (typeof config.source === 'string' && /^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(config.source)) {
        const ordinary = document.getElementById('ordinary');
        ordinary.href = config.source; ordinary.hidden = false;
      }
      if (Array.isArray(config.captions) && config.captions.length <= 256) {
        config.captions.forEach((item, index) => {
          if (!item || typeof item.label !== 'string') return;
          const option = document.createElement('option'); option.value = String(index);
          option.textContent = item.label.slice(0,80) + (item.automatic ? ' · авто' : ''); captions.append(option);
        });
        captions.hidden = captions.options.length < 2;
      }
      configured = true; separate = Boolean(config.audio);
      for (const item of config.qualities || []) {
        if (qualities.has(item.id)) continue;
        qualities.set(item.id, item.url);
        if (Number.isInteger(item.height) && item.height >= 1 && item.height <= 16384
            && typeof item.fps === 'number' && Number.isFinite(item.fps) && item.fps >= 0 && item.fps <= 240
            && (item.codec === 'vp9' || item.codec === 'av1')) {
          qualityMeta.set(item.id, {height: item.height, fps: item.fps, codec: item.codec});
        }
        const option = document.createElement('option'); option.value = item.id; option.textContent = item.label.slice(0,80);
        option.selected = item.url === config.video; quality.append(option);
      }
      quality.hidden = qualities.size < 2;
      fallbackUsed = false; stickyStatus = '';
      retryEnabled = config.retry_transient_media === true; retryUsed = false;
      lastBufferedResumeAt = null;
      document.getElementById('title').textContent = config.title.slice(0, 512);
      document.title = config.title.slice(0, 512) + ' — Лёгкий YouTube';
      let restored = false;
      const savedPosition = typeof config.position === 'number' && Number.isFinite(config.position) ? config.position : 0;
      const restore = () => {
        if (disposed || restored || video.readyState < 1 || (separate && audio.readyState < 1)) return;
        restored = true; restoreClear();
        const position = savedPosition > 0 && savedPosition < video.duration - 5 ? savedPosition : 0;
        video.currentTime = position; if (separate) audio.currentTime = position;
        updateView(); tick(true);
      };
      restoreMetadata = restore;
      video.addEventListener('loadedmetadata', restore);
      audio.addEventListener('loadedmetadata', restore);
      video.muted = separate; video.src = config.video;
      if (separate) audio.src = config.audio;
      downloadVideo.disabled = false; downloadAudio.disabled = !separate;
      button.disabled = false; setStatus(config.resume_available === false ? 'Готово к воспроизведению · сохранение позиции недоступно' : 'Готово к воспроизведению'); return true;
    },
    setDownload(data) {
      if (disposed || !configured || !data) return;
      const busy = Boolean(data.choosing || data.progress);
      downloadVideo.disabled = busy; downloadAudio.disabled = busy || !separate; downloadCancel.hidden = !busy;
      if (data.choosing) downloadStatus.textContent = 'Выберите файл…';
      else if (data.error) { downloadStatus.textContent = String(data.error).slice(0,160); }
      else if (data.cancelled) downloadStatus.textContent = 'Загрузка отменена';
      else if (data.done) downloadStatus.textContent = 'Файл сохранён';
      else if (data.progress) {
        const p = data.progress;
        const names = {downloading:'Загрузка',muxing:'Объединение',verifying:'Проверка',publishing:'Сохранение'};
        const total = Number.isFinite(p.total_bytes) && p.total_bytes > 0 ? p.total_bytes : 0;
        const bytes = Number.isFinite(p.bytes) && p.bytes >= 0 ? p.bytes : 0;
        downloadStatus.textContent = (names[p.phase] || 'Загрузка') + (total ? ' · ' + Math.min(100, Math.floor(bytes / total * 100)) + '%' : ' · ' + Math.floor(bytes / 1048576) + ' МБ');
      }
    },
    setCaptions(data) {
      if (disposed || !configured || !data) return;
      captionsClear();
      captionStatus.textContent = data.loading ? 'Загрузка субтитров…' : typeof data.error === 'string' ? 'Субтитры недоступны' : '';
      if (data.error || data.loading || captions.value === '-1' || !Array.isArray(data.cues) || data.cues.length > 10000) return;
      if (!data.cues.every(c => c && Number.isFinite(c.start) && Number.isFinite(c.end) && c.start >= 0 && c.end > c.start && c.end <= 604800 && typeof c.text === 'string' && c.text.length <= 8192)) return;
      textTrack ||= video.addTextTrack('subtitles', 'Субтитры');
      for (const cue of data.cues) textTrack.addCue(new VTTCue(cue.start, cue.end, cue.text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')));
      textTrack.mode = 'showing';
    },
    setAux(data) {
      if (disposed || !configured || !data) return;
      if (Array.isArray(data.segments) && data.segments.length <= 500) {
        segments = data.segments.filter(s => Array.isArray(s) && s.length === 2 && s.every(Number.isFinite) && s[0] >= 0 && s[1] > s[0] && s[1] <= 604800);
        sponsor.title = `Найдено рекламных вставок: ${segments.length} (SponsorBlock)`;
      } else { segments = []; sponsor.title = 'SponsorBlock временно недоступен'; }
      const ratings = document.getElementById('ratings');
      if (Number.isSafeInteger(data.dislikes) && data.dislikes >= 0) {
        ratings.textContent = 'Дизлайки: ' + new Intl.NumberFormat('ru-RU', {notation:'compact'}).format(data.dislikes);
        ratings.title = 'Оценка Return YouTube Dislike';
      } else { ratings.textContent = 'Дизлайки недоступны'; ratings.title = 'Сервис Return YouTube Dislike временно недоступен'; }
    },
    dispose,
    snapshot() {
      const bounds = document.fullscreenElement === player ? video.getBoundingClientRect() : null;
      const fullscreenVideoFillsViewport = Boolean(bounds && Math.abs(bounds.left) <= 1 && Math.abs(bounds.top) <= 1 && Math.abs(bounds.width - innerWidth) <= 1 && Math.abs(bounds.height - innerHeight) <= 1);
      return {configured, disposed, video_error: video.error?.code || 0, audio_error: audio.error?.code || 0, video_network: video.networkState || 0, video_ready: video.readyState || 0, audio_ready: audio.readyState || 0, video_buffered_ms: bufferedAheadMs(video), audio_buffered_ms: bufferedAheadMs(audio), volume: (separate ? audio : video).volume, muted: (separate ? audio : video).muted, default_sink: (separate ? audio : video).sinkId === '', active_control: Math.max(0, ['', 'play', 'seek', 'quality', 'volume', 'fullscreen', 'captions', 'download-video', 'download-audio', 'download-cancel', 'sponsor', 'ordinary'].indexOf(document.activeElement?.id || '')), quality_index: quality.selectedIndex, quality_count: quality.options.length, caption_selected: Number.parseInt(captions.value, 10), caption_cues: textTrack?.cues?.length || 0, caption_active: textTrack?.activeCues?.length || 0, caption_showing: textTrack?.mode === 'showing', fullscreen: Boolean(document.fullscreenElement), fullscreen_video_fills_viewport: fullscreenVideoFillsViewport, hidden: document.hidden, video_paused: video.paused, audio_paused: audio.paused, playing: intended && !video.paused && (!separate || !audio.paused),
        position: video.currentTime || 0, audio_position: separate ? audio.currentTime || 0 : video.currentTime || 0, duration, separate,
        video_width: video.videoWidth || 0, video_height: video.videoHeight || 0,
        skew: separate ? Math.abs(audio.currentTime - video.currentTime) : 0,
        decoded: video.getVideoPlaybackQuality?.().totalVideoFrames || 0,
        dropped: video.getVideoPlaybackQuality?.().droppedVideoFrames || 0};
    }
  }), writable: false, configurable: false});
})();
