/* Pomodoro timer.
 *
 * The countdown derives from a wall-clock deadline (endAt = now + remaining)
 * rather than accumulating interval ticks, so a throttled background tab or a
 * sleeping laptop cannot make the timer drift.
 *
 * Durations and toggles live in localStorage (they are preferences). Completed
 * blocks go to the server, which is the only record that matters. If a POST
 * fails the block is queued locally and retried, so a dropped connection never
 * silently loses a session.
 */
(function () {
  'use strict';

  var P = window.Pomo;
  var PREFS_KEY = 'pomodoro.web.v1';
  var QUEUE_KEY = 'pomodoro.web.queue.v1';
  var MAX_QUEUE = 50;
  var MIN_RECORDABLE_SECONDS = 60; // shorter fragments are noise, not data

  var MODES = {
    focus: { label: 'Focus block', pref: 'focusMinutes' },
    short_break: { label: 'Short break', pref: 'shortMinutes' },
    long_break: { label: 'Long break', pref: 'longMinutes' }
  };

  /* Bounds table. The stored blob is treated as untrusted input: every field
     is clamped individually rather than spread into state. */
  var BOUNDS = {
    focusMinutes: [1, 240, 25],
    shortMinutes: [1, 60, 5],
    longMinutes: [1, 120, 15],
    cycleLength: [2, 12, 4]
  };
  var FLAGS = {
    autoStartBreak: false,
    autoStartFocus: false,
    sound: true,
    notify: false
  };

  var prefs = loadPrefs();

  var state = {
    mode: 'focus',
    running: false,
    endAt: 0,
    remainingMs: 0,
    plannedMs: 0,
    blockStartedAt: null,
    focusDone: 0,
    taskId: ''
  };

  var tickHandle = null;
  var audioCtx = null;
  var baseTitle = document.title;

  /* ---- preferences --------------------------------------------------- */

  function clampInt(value, lo, hi, fallback) {
    var n = typeof value === 'number' ? value : parseInt(value, 10);
    if (!isFinite(n)) return fallback;
    n = Math.round(n);
    if (n < lo) return lo;
    if (n > hi) return hi;
    return n;
  }

  function loadPrefs() {
    var out = {};
    var key;
    for (key in BOUNDS) {
      if (Object.prototype.hasOwnProperty.call(BOUNDS, key)) out[key] = BOUNDS[key][2];
    }
    for (key in FLAGS) {
      if (Object.prototype.hasOwnProperty.call(FLAGS, key)) out[key] = FLAGS[key];
    }

    var raw;
    try {
      raw = JSON.parse(window.localStorage.getItem(PREFS_KEY) || '{}');
    } catch (err) {
      raw = {};
    }
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out;

    for (key in BOUNDS) {
      if (Object.prototype.hasOwnProperty.call(BOUNDS, key)) {
        out[key] = clampInt(raw[key], BOUNDS[key][0], BOUNDS[key][1], BOUNDS[key][2]);
      }
    }
    for (key in FLAGS) {
      if (Object.prototype.hasOwnProperty.call(FLAGS, key)) {
        out[key] = typeof raw[key] === 'boolean' ? raw[key] : FLAGS[key];
      }
    }
    return out;
  }

  function savePrefs() {
    try {
      window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch (err) {
      /* storage full or blocked; preferences just won't persist */
    }
  }

  function durationMs(mode) {
    if (mode === 'short_break') return prefs.shortMinutes * 60000;
    if (mode === 'long_break') return prefs.longMinutes * 60000;
    return prefs.focusMinutes * 60000;
  }

  /* ---- elements ------------------------------------------------------ */

  var display = document.getElementById('time-display');
  var caption = document.getElementById('timer-caption');
  var progress = document.getElementById('progress');
  var progressFill = document.getElementById('progress-fill');
  var cycleNote = document.getElementById('cycle-note');
  var btnStart = document.getElementById('btn-start');
  var btnReset = document.getElementById('btn-reset');
  var btnSkip = document.getElementById('btn-skip');
  var tabs = Array.prototype.slice.call(document.querySelectorAll('.mode-tab'));
  var taskSelect = document.getElementById('task-select');
  var taskForm = document.getElementById('task-form');
  var taskTitle = document.getElementById('task-title');
  var taskList = document.getElementById('task-list');

  var fields = {
    focusMinutes: document.getElementById('dur-focus'),
    shortMinutes: document.getElementById('dur-short'),
    longMinutes: document.getElementById('dur-long'),
    cycleLength: document.getElementById('cycle-length')
  };
  var flagInputs = {
    autoStartBreak: document.getElementById('opt-autostart-break'),
    autoStartFocus: document.getElementById('opt-autostart-focus'),
    sound: document.getElementById('opt-sound'),
    notify: document.getElementById('opt-notify')
  };

  /* ---- rendering ----------------------------------------------------- */

  function render() {
    var remaining = state.running
      ? Math.max(0, state.endAt - Date.now())
      : state.remainingMs;

    display.textContent = P.clock(remaining / 1000);

    var elapsed = state.plannedMs - remaining;
    var pct = state.plannedMs > 0 ? Math.min(100, (elapsed / state.plannedMs) * 100) : 0;
    progressFill.style.width = pct.toFixed(2) + '%';
    progress.setAttribute('aria-valuenow', String(Math.round(pct)));

    var label = MODES[state.mode].label;
    if (state.running) {
      caption.textContent = label + ' · running';
      document.title = P.clock(remaining / 1000) + ' · ' + baseTitle;
    } else if (elapsed > 0) {
      caption.textContent = label + ' · paused';
      document.title = baseTitle;
    } else {
      caption.textContent = label + ' · not started';
      document.title = baseTitle;
    }

    btnStart.textContent = state.running ? 'Pause' : elapsed > 0 ? 'Resume' : 'Start';

    var position = (state.focusDone % prefs.cycleLength) + 1;
    cycleNote.textContent =
      'Session ' + position + ' of ' + prefs.cycleLength + ' before a long break';

    tabs.forEach(function (tab) {
      tab.setAttribute('aria-selected', tab.dataset.mode === state.mode ? 'true' : 'false');
    });
  }

  function setMode(mode, keepElapsed) {
    if (!MODES[mode]) return;
    if (!keepElapsed) flushPartial();
    state.mode = mode;
    state.running = false;
    state.plannedMs = durationMs(mode);
    state.remainingMs = state.plannedMs;
    state.blockStartedAt = null;
    stopTicking();
    render();
  }

  function startTicking() {
    stopTicking();
    tickHandle = window.setInterval(onTick, 200);
  }

  function stopTicking() {
    if (tickHandle !== null) {
      window.clearInterval(tickHandle);
      tickHandle = null;
    }
  }

  function onTick() {
    if (!state.running) return;
    if (Date.now() >= state.endAt) {
      complete();
      return;
    }
    render();
  }

  /* ---- transitions --------------------------------------------------- */

  function start() {
    if (state.running) return;
    if (state.remainingMs <= 0) state.remainingMs = state.plannedMs;
    if (!state.blockStartedAt) state.blockStartedAt = new Date().toISOString();
    state.endAt = Date.now() + state.remainingMs;
    state.running = true;
    startTicking();
    render();
  }

  function pause() {
    if (!state.running) return;
    state.remainingMs = Math.max(0, state.endAt - Date.now());
    state.running = false;
    stopTicking();
    render();
  }

  function elapsedSeconds() {
    var remaining = state.running
      ? Math.max(0, state.endAt - Date.now())
      : state.remainingMs;
    return Math.round((state.plannedMs - remaining) / 1000);
  }

  /* Record an unfinished block, if it ran long enough to mean anything. */
  function flushPartial() {
    var elapsed = elapsedSeconds();
    if (elapsed >= MIN_RECORDABLE_SECONDS && state.blockStartedAt) {
      recordSession(false, elapsed);
    }
    state.blockStartedAt = null;
  }

  function complete() {
    state.running = false;
    state.remainingMs = 0;
    stopTicking();
    render();

    recordSession(true, Math.round(state.plannedMs / 1000));
    chime();
    notify(MODES[state.mode].label + ' finished.');

    var finished = state.mode;
    var next;
    if (finished === 'focus') {
      state.focusDone += 1;
      next = state.focusDone % prefs.cycleLength === 0 ? 'long_break' : 'short_break';
    } else {
      next = 'focus';
    }

    state.blockStartedAt = null;
    setMode(next, true);

    var autoStart =
      next === 'focus' ? prefs.autoStartFocus : prefs.autoStartBreak;
    if (autoStart) start();
  }

  function reset() {
    flushPartial();
    state.running = false;
    stopTicking();
    state.plannedMs = durationMs(state.mode);
    state.remainingMs = state.plannedMs;
    state.blockStartedAt = null;
    render();
  }

  function skip() {
    flushPartial();
    state.running = false;
    stopTicking();
    var next = state.mode === 'focus' ? 'short_break' : 'focus';
    setMode(next, true);
  }

  /* ---- persistence --------------------------------------------------- */

  function readQueue() {
    try {
      var parsed = JSON.parse(window.localStorage.getItem(QUEUE_KEY) || '[]');
      return Array.isArray(parsed) ? parsed.slice(0, MAX_QUEUE) : [];
    } catch (err) {
      return [];
    }
  }

  function writeQueue(items) {
    try {
      window.localStorage.setItem(QUEUE_KEY, JSON.stringify(items.slice(0, MAX_QUEUE)));
    } catch (err) {
      /* nothing useful to do */
    }
  }

  function recordSession(completed, actualSeconds) {
    var payload = {
      kind: state.mode,
      planned_seconds: Math.max(60, Math.round(state.plannedMs / 1000)),
      actual_seconds: Math.max(1, actualSeconds),
      completed: !!completed,
      started_at: state.blockStartedAt || new Date().toISOString()
    };
    if (state.taskId) payload.task_id = state.taskId;

    P.post('/api/sessions', payload)
      .then(function () {
        flushQueue();
        refreshToday();
      })
      .catch(function (err) {
        if (err && err.status === 400) {
          // The server rejected it as malformed; queuing would just loop.
          P.toast('Session not saved: ' + err.message);
          return;
        }
        var queue = readQueue();
        queue.push(payload);
        writeQueue(queue);
        P.toast('Offline — session saved locally and will sync.');
      });
  }

  function flushQueue() {
    var queue = readQueue();
    if (queue.length === 0) return;
    var next = queue[0];
    P.post('/api/sessions', next)
      .then(function () {
        writeQueue(queue.slice(1));
        flushQueue();
      })
      .catch(function (err) {
        if (err && err.status === 400) writeQueue(queue.slice(1));
      });
  }

  /* ---- feedback ------------------------------------------------------ */

  function chime() {
    if (!prefs.sound) return;
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === 'suspended') audioCtx.resume();

      var now = audioCtx.currentTime;
      [880, 1320].forEach(function (freq, i) {
        var osc = audioCtx.createOscillator();
        var gain = audioCtx.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, now + i * 0.18);
        gain.gain.exponentialRampToValueAtTime(0.22, now + i * 0.18 + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + i * 0.18 + 0.32);
        osc.connect(gain);
        gain.connect(audioCtx.destination);
        osc.start(now + i * 0.18);
        osc.stop(now + i * 0.18 + 0.35);
      });
    } catch (err) {
      /* audio is a nicety, never a failure path */
    }
  }

  function notify(message) {
    if (!prefs.notify) return;
    if (!('Notification' in window) || Notification.permission !== 'granted') return;
    try {
      new Notification('Pomodoro', { body: message, tag: 'pomodoro-block' });
    } catch (err) {
      /* ignore */
    }
  }

  /* ---- tasks --------------------------------------------------------- */

  function loadTasks() {
    return P.get('/api/tasks')
      .then(function (data) { renderTasks(data.tasks || []); })
      .catch(function (err) { P.toast(err.message); });
  }

  function renderTasks(tasks) {
    var previous = state.taskId;
    P.clear(taskSelect);
    taskSelect.appendChild(new Option('No task', ''));
    tasks.forEach(function (task) {
      taskSelect.appendChild(new Option(task.title, task.id));
    });
    var stillThere = tasks.some(function (t) { return t.id === previous; });
    taskSelect.value = stillThere ? previous : '';
    state.taskId = taskSelect.value;

    P.clear(taskList);
    tasks.forEach(function (task) {
      var row = P.el('li', 'task-row');
      row.appendChild(P.el('span', 'task-row-title', task.title));

      var archive = P.el('button', 'btn btn-ghost', 'Archive');
      archive.type = 'button';
      archive.addEventListener('click', function () {
        P.patch('/api/tasks/' + encodeURIComponent(task.id), { archived: true })
          .then(loadTasks)
          .catch(function (err) { P.toast(err.message); });
      });
      row.appendChild(archive);

      taskList.appendChild(row);
    });
  }

  /* ---- today panel --------------------------------------------------- */

  function refreshToday() {
    P.get('/api/analytics?days=7')
      .then(function (data) {
        var k = data.kpis || {};
        var daily = data.daily || [];
        var today = daily.length ? daily[daily.length - 1] : { sessions: 0 };
        document.getElementById('stat-today-minutes').textContent =
          P.minutesLabel(k.focus_minutes_today || 0);
        document.getElementById('stat-today-sessions').textContent =
          String(today.sessions || 0);
        document.getElementById('stat-streak').textContent =
          String(k.current_streak_days || 0);
      })
      .catch(function () { /* panel stays as-is */ });
  }

  /* ---- wiring -------------------------------------------------------- */

  btnStart.addEventListener('click', function () {
    if (state.running) pause(); else start();
  });
  btnReset.addEventListener('click', reset);
  btnSkip.addEventListener('click', skip);

  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () { setMode(tab.dataset.mode, false); });
  });

  Object.keys(fields).forEach(function (key) {
    var input = fields[key];
    if (!input) return;
    input.value = String(prefs[key]);
    input.addEventListener('change', function () {
      prefs[key] = clampInt(input.value, BOUNDS[key][0], BOUNDS[key][1], BOUNDS[key][2]);
      input.value = String(prefs[key]);
      savePrefs();
      if (!state.running && elapsedSeconds() === 0) setMode(state.mode, true);
      render();
    });
  });

  Object.keys(flagInputs).forEach(function (key) {
    var input = flagInputs[key];
    if (!input) return;
    input.checked = !!prefs[key];
    input.addEventListener('change', function () {
      prefs[key] = input.checked;
      savePrefs();
      if (key === 'notify' && input.checked && 'Notification' in window) {
        if (Notification.permission === 'default') {
          Notification.requestPermission().then(function (result) {
            if (result !== 'granted') {
              prefs.notify = false;
              input.checked = false;
              savePrefs();
              P.toast('Notification permission was not granted.');
            }
          });
        } else if (Notification.permission === 'denied') {
          prefs.notify = false;
          input.checked = false;
          savePrefs();
          P.toast('Notifications are blocked for this site in your browser.');
        }
      }
    });
  });

  taskSelect.addEventListener('change', function () { state.taskId = taskSelect.value; });

  taskForm.addEventListener('submit', function (event) {
    event.preventDefault();
    var title = taskTitle.value.trim();
    if (!title) return;
    P.post('/api/tasks', { title: title })
      .then(function () { taskTitle.value = ''; return loadTasks(); })
      .catch(function (err) { P.toast(err.message); });
  });

  document.addEventListener('keydown', function (event) {
    if (event.target && /^(INPUT|SELECT|TEXTAREA)$/.test(event.target.tagName)) return;
    if (event.code === 'Space') {
      event.preventDefault();
      if (state.running) pause(); else start();
    } else if (event.key === 'r' || event.key === 'R') {
      reset();
    }
  });

  // Re-sync immediately when the tab comes back, rather than on the next tick.
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && state.running) onTick();
  });

  // A running block is worth a confirmation before the page goes away.
  window.addEventListener('beforeunload', function (event) {
    if (state.running && elapsedSeconds() >= MIN_RECORDABLE_SECONDS) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  setMode('focus', true);
  flushQueue();
  loadTasks();
  refreshToday();
})();
