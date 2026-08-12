/* Analytics dashboard.
 *
 * One filter row scopes every chart; they all re-render from a single fetch.
 * On refetch the previous render is held at reduced opacity rather than
 * replaced by a skeleton, so nothing jumps.
 */
(function () {
  'use strict';

  var P = window.Pomo;
  var C = window.Charts;

  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  var hosts = {
    daily: document.getElementById('chart-daily-host'),
    hourly: document.getElementById('chart-hourly-host'),
    tasks: document.getElementById('chart-tasks-host')
  };

  var state = { days: 30, payload: null, timezone: 'UTC' };

  /* ---- helpers ------------------------------------------------------- */

  function dayLabel(iso, dense) {
    var parts = String(iso).split('-');
    var month = MONTHS[parseInt(parts[1], 10) - 1] || '';
    var day = parseInt(parts[2], 10);
    return dense ? month : day + ' ' + month;
  }

  function fullDayLabel(iso) {
    var parts = String(iso).split('-');
    return parseInt(parts[2], 10) + ' ' + (MONTHS[parseInt(parts[1], 10) - 1] || '') +
      ' ' + parts[0];
  }

  function setStale(on) {
    Object.keys(hosts).forEach(function (key) {
      if (hosts[key]) hosts[key].classList.toggle('is-stale', !!on);
    });
  }

  function fillTable(tableId, rows) {
    var body = document.querySelector('#' + tableId + ' tbody');
    if (!body) return;
    P.clear(body);
    rows.forEach(function (cells) {
      var tr = document.createElement('tr');
      cells.forEach(function (cell, index) {
        var td = P.el('td', index > 0 ? 'num' : null, cell);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
  }

  /* ---- rendering ----------------------------------------------------- */

  function renderKpis(k, days) {
    document.getElementById('kpi-today').textContent = P.minutesLabel(k.focus_minutes_today);
    document.getElementById('kpi-today-sub').textContent =
      'daily average ' + P.minutesLabel(k.daily_average_minutes);

    document.getElementById('kpi-range').textContent = P.minutesLabel(k.focus_minutes_range);
    document.getElementById('kpi-range-sub').textContent =
      k.sessions_completed + ' blocks over ' + days + ' days';

    document.getElementById('kpi-rate').textContent =
      k.sessions_started ? k.completion_rate + '%' : '—';
    document.getElementById('kpi-rate-sub').textContent =
      k.sessions_started
        ? k.sessions_completed + ' of ' + k.sessions_started + ' blocks finished'
        : 'no blocks started yet';

    document.getElementById('kpi-streak').textContent =
      k.current_streak_days + (k.current_streak_days === 1 ? ' day' : ' days');
    document.getElementById('kpi-streak-sub').textContent =
      'best ' + k.longest_streak_days +
      (k.longest_streak_days === 1 ? ' day' : ' days') +
      (k.best_hour !== null && k.best_hour !== undefined
        ? ' · peak hour ' + P.hourLabel(k.best_hour)
        : '');
  }

  function renderDaily(daily, days) {
    var dense = days > 90;
    C.column(hosts.daily, {
      data: daily.map(function (d) {
        return {
          label: dayLabel(d.date, dense),
          value: d.minutes,
          tooltip: fullDayLabel(d.date) + ' · ' + P.minutesLabel(d.minutes) +
            ' · ' + d.sessions + (d.sessions === 1 ? ' block' : ' blocks')
        };
      }),
      plotHeight: 210,
      formatValue: P.minutesLabel,
      formatTick: function (t) { return String(Math.round(t)); },
      summary: 'Focus minutes for each of the last ' + days + ' days',
      emptyMessage: 'No focus time recorded in this range yet.'
    });

    fillTable('table-daily', daily.map(function (d) {
      return [fullDayLabel(d.date), String(d.minutes), String(d.sessions)];
    }));
  }

  function renderHourly(hourly) {
    C.column(hosts.hourly, {
      data: hourly.map(function (h) {
        return {
          label: h.hour % 3 === 0 ? P.hourLabel(h.hour) : P.hourLabel(h.hour),
          value: h.minutes,
          tooltip: P.hourLabel(h.hour) + '–' + P.hourLabel(h.hour + 1) + ' · ' +
            P.minutesLabel(h.minutes)
        };
      }),
      plotHeight: 170,
      formatValue: P.minutesLabel,
      formatTick: function (t) { return String(Math.round(t)); },
      summary: 'Total focus minutes by hour of day',
      emptyMessage: 'No focus time recorded in this range yet.'
    });

    fillTable('table-hourly', hourly.map(function (h) {
      return [P.hourLabel(h.hour) + '–' + P.hourLabel(h.hour + 1), String(h.minutes)];
    }));
  }

  function renderTasks(tasks) {
    C.bar(hosts.tasks, {
      data: tasks.map(function (t) {
        return {
          label: t.title,
          value: t.minutes,
          tooltip: t.title + ' · ' + P.minutesLabel(t.minutes)
        };
      }),
      formatValue: P.minutesLabel,
      summary: 'Focus minutes by task',
      emptyMessage: 'No task-tagged focus time in this range yet.'
    });

    fillTable('table-tasks', tasks.map(function (t) {
      return [t.title, String(t.minutes)];
    }));
  }

  function renderRecent(sessions, timezone) {
    var body = document.querySelector('#table-recent tbody');
    if (!body) return;
    P.clear(body);

    if (!sessions.length) {
      var empty = document.createElement('tr');
      var cell = P.el('td', null, 'Nothing recorded yet. Run a block on the timer.');
      cell.colSpan = 6;
      empty.appendChild(cell);
      body.appendChild(empty);
      return;
    }

    var fmt;
    try {
      fmt = new Intl.DateTimeFormat(undefined, {
        timeZone: timezone, month: 'short', day: 'numeric',
        hour: 'numeric', minute: '2-digit'
      });
    } catch (err) {
      fmt = new Intl.DateTimeFormat(undefined, {
        month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'
      });
    }

    var KIND_LABEL = {
      focus: 'Focus', short_break: 'Short break', long_break: 'Long break'
    };

    sessions.forEach(function (s) {
      var tr = document.createElement('tr');
      tr.appendChild(P.el('td', null, fmt.format(new Date(s.started_at))));
      tr.appendChild(P.el('td', null, KIND_LABEL[s.kind] || s.kind));
      tr.appendChild(P.el('td', null, s.task_title || '—'));
      tr.appendChild(P.el('td', 'num', P.minutesLabel(s.actual_seconds / 60)));
      tr.appendChild(P.el('td', null, s.completed ? 'Yes' : 'Stopped early'));

      var actions = document.createElement('td');
      var del = P.el('button', 'btn btn-ghost', 'Delete');
      del.type = 'button';
      del.addEventListener('click', function () {
        P.del('/api/sessions/' + encodeURIComponent(s.id))
          .then(function () { P.toast('Session deleted.'); return load(); })
          .catch(function (err) { P.toast(err.message); });
      });
      actions.appendChild(del);
      tr.appendChild(actions);

      body.appendChild(tr);
    });
  }

  /* ---- data ---------------------------------------------------------- */

  function load() {
    setStale(true);
    return Promise.all([
      P.get('/api/analytics?days=' + encodeURIComponent(state.days)),
      P.get('/api/sessions?limit=25')
    ])
      .then(function (results) {
        var data = results[0];
        state.payload = data;
        state.timezone = data.timezone || 'UTC';

        document.getElementById('tz-label').textContent = state.timezone;
        document.getElementById('tz-input').placeholder = state.timezone;
        document.getElementById('range-note').textContent =
          'Focus time recorded against your account, bucketed in ' + state.timezone + '.';

        renderKpis(data.kpis || {}, data.range_days);
        renderDaily(data.daily || [], data.range_days);
        renderHourly(data.hourly || []);
        renderTasks(data.tasks || []);
        renderRecent((results[1] && results[1].sessions) || [], state.timezone);
      })
      .catch(function (err) { P.toast(err.message); })
      .then(function () { setStale(false); });
  }

  function redraw() {
    if (!state.payload) return;
    renderDaily(state.payload.daily || [], state.payload.range_days);
    renderHourly(state.payload.hourly || []);
    renderTasks(state.payload.tasks || []);
  }

  /* ---- wiring -------------------------------------------------------- */

  Array.prototype.forEach.call(document.querySelectorAll('.chip'), function (chip) {
    chip.addEventListener('click', function () {
      var days = parseInt(chip.dataset.days, 10);
      if (!days || days === state.days) return;
      state.days = days;
      Array.prototype.forEach.call(document.querySelectorAll('.chip'), function (other) {
        var on = other === chip;
        other.classList.toggle('is-active', on);
        if (on) other.setAttribute('aria-pressed', 'true');
        else other.removeAttribute('aria-pressed');
      });
      load();
    });
  });

  var tzForm = document.getElementById('tz-form');
  var tzInput = document.getElementById('tz-input');

  tzForm.addEventListener('submit', function (event) {
    event.preventDefault();
    var value = tzInput.value.trim();
    if (!value) return;
    P.patch('/api/me', { timezone: value })
      .then(function (data) {
        if (data.timezone !== value) {
          P.toast('“' + value + '” is not a known timezone; kept ' + data.timezone + '.');
        } else {
          P.toast('Timezone updated.');
        }
        tzInput.value = '';
        return load();
      })
      .catch(function (err) { P.toast(err.message); });
  });

  document.getElementById('tz-detect').addEventListener('click', function () {
    try {
      tzInput.value = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch (err) {
      P.toast('Your browser did not report a timezone.');
    }
  });

  var observer = C.onResize(redraw);
  Object.keys(hosts).forEach(function (key) {
    if (hosts[key] && observer.observe) observer.observe(hosts[key]);
  });

  load();
})();
