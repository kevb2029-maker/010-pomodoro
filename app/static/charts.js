/* Minimal SVG chart renderer — no libraries, no inline styles.
 *
 * Geometry is written as SVG presentation attributes and colour comes from CSS
 * classes, so nothing here needs a CSP relaxation.
 *
 * Every chart on this dashboard is single-series in one hue (#8B4513), which
 * is why there are no legends: with one colour, the title already says what is
 * plotted. Mark specs follow the house rules — bars capped at 24px with a 4px
 * rounded data-end squared off at the baseline, a 2px surface gap between
 * neighbours, hairline solid gridlines, and selective direct labels.
 */
window.Charts = (function () {
  'use strict';

  var NS = 'http://www.w3.org/2000/svg';
  var BAR_MAX = 24;
  var BAR_GAP = 2;
  var CORNER = 4;
  var CHAR_PX = 6.2; // rough advance width at 11px in the UI sans

  function node(name, attrs) {
    var n = document.createElementNS(NS, name);
    if (attrs) {
      Object.keys(attrs).forEach(function (k) {
        if (attrs[k] !== null && attrs[k] !== undefined) {
          n.setAttribute(k, String(attrs[k]));
        }
      });
    }
    return n;
  }

  function round(n) { return Math.round(n * 100) / 100; }

  /* Rounded at the data end, square at the baseline. */
  function columnPath(x, y, w, h) {
    var r = Math.min(CORNER, w / 2, h);
    if (h <= 0.5) return '';
    return (
      'M' + round(x) + ',' + round(y + h) +
      'L' + round(x) + ',' + round(y + r) +
      'Q' + round(x) + ',' + round(y) + ' ' + round(x + r) + ',' + round(y) +
      'L' + round(x + w - r) + ',' + round(y) +
      'Q' + round(x + w) + ',' + round(y) + ' ' + round(x + w) + ',' + round(y + r) +
      'L' + round(x + w) + ',' + round(y + h) + 'Z'
    );
  }

  function rowPath(x, y, w, h) {
    var r = Math.min(CORNER, h / 2, w);
    if (w <= 0.5) return '';
    return (
      'M' + round(x) + ',' + round(y) +
      'L' + round(x + w - r) + ',' + round(y) +
      'Q' + round(x + w) + ',' + round(y) + ' ' + round(x + w) + ',' + round(y + r) +
      'L' + round(x + w) + ',' + round(y + h - r) +
      'Q' + round(x + w) + ',' + round(y + h) + ' ' + round(x + w - r) + ',' + round(y + h) +
      'L' + round(x) + ',' + round(y + h) + 'Z'
    );
  }

  /* Axis ticks land on 1/2/5 × 10ⁿ so the reader gets round numbers. */
  function niceTicks(max, target) {
    if (!(max > 0)) return [0, 1];
    var rough = max / (target || 4);
    var mag = Math.pow(10, Math.floor(Math.log(rough) / Math.LN10));
    var norm = rough / mag;
    var step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10) * mag;
    var ticks = [];
    for (var v = 0; v < max + step * 0.999; v += step) ticks.push(round(v));
    if (ticks[ticks.length - 1] < max) ticks.push(round(ticks[ticks.length - 1] + step));
    return ticks;
  }

  function truncate(text, maxPx) {
    var maxChars = Math.max(3, Math.floor(maxPx / CHAR_PX));
    return text.length <= maxChars ? text : text.slice(0, maxChars - 1) + '…';
  }

  function reset(host) {
    var kept = host.querySelector('.chart-tooltip');
    while (host.firstChild) host.removeChild(host.firstChild);
    if (kept) {
      kept.hidden = true;
      host.appendChild(kept);
    }
    return kept;
  }

  function showEmpty(host, message) {
    var tip = reset(host);
    var p = document.createElement('p');
    p.className = 'chart-empty';
    p.textContent = message || 'No sessions recorded in this range yet.';
    host.insertBefore(p, tip || null);
  }

  /* Shared hover/focus layer: one overlay rect resolves the nearest index, so
     a 3px-wide column in a 365-day range is still comfortably hoverable. */
  function attachInteraction(cfg) {
    var svg = cfg.svg;
    var tip = cfg.tip;
    var host = cfg.host;
    var active = -1;

    function place(i) {
      if (i < 0 || i >= cfg.count) return hide();
      if (i !== active) {
        if (active >= 0 && cfg.marks[active]) cfg.marks[active].classList.remove('is-active');
        if (cfg.marks[i]) cfg.marks[i].classList.add('is-active');
        active = i;
      }
      if (!tip) return;
      var pos = cfg.anchor(i);
      var clampedX = Math.max(52, Math.min(cfg.width - 52, pos.x));
      tip.style.left = clampedX + 'px';
      tip.style.top = Math.max(18, pos.y - 8) + 'px';
      tip.textContent = cfg.describe(i);
      tip.hidden = false;
    }

    function hide() {
      if (active >= 0 && cfg.marks[active]) cfg.marks[active].classList.remove('is-active');
      active = -1;
      if (tip) tip.hidden = true;
    }

    svg.addEventListener('pointermove', function (event) {
      var rect = svg.getBoundingClientRect();
      var scale = rect.width ? cfg.width / rect.width : 1;
      place(cfg.indexAt(
        (event.clientX - rect.left) * scale,
        (event.clientY - rect.top) * scale
      ));
    });
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('blur', hide);
    svg.addEventListener('focus', function () { place(active >= 0 ? active : cfg.count - 1); });
    svg.addEventListener('keydown', function (event) {
      var delta = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      if (event.key === 'ArrowDown') delta = 1;
      if (event.key === 'ArrowUp') delta = -1;
      if (delta === 0) {
        if (event.key === 'Escape') hide();
        return;
      }
      event.preventDefault();
      var next = active < 0 ? 0 : active + delta;
      place(Math.max(0, Math.min(cfg.count - 1, next)));
    });

    host.addEventListener('pointerleave', hide);
  }

  /* ---- Vertical columns (daily, hourly) ------------------------------ */

  function column(host, opts) {
    var data = opts.data || [];
    var values = data.map(function (d) { return d.value; });
    var peak = values.length ? Math.max.apply(null, values) : 0;
    if (!data.length || peak <= 0) return showEmpty(host, opts.emptyMessage);

    var tip = reset(host);
    var width = Math.max(280, Math.round(host.clientWidth || 640));
    var padL = 46, padR = 14, padT = 24, padB = 30;
    var plotH = opts.plotHeight || 200;
    var height = padT + plotH + padB;
    var innerW = width - padL - padR;
    var count = data.length;
    var band = innerW / count;
    var barW = Math.max(2, Math.min(BAR_MAX, band - BAR_GAP));

    var ticks = niceTicks(peak, 4);
    var yMax = ticks[ticks.length - 1] || 1;
    var yOf = function (v) { return padT + plotH - (v / yMax) * plotH; };

    var svg = node('svg', {
      class: 'chart-svg',
      width: width,
      height: height,
      viewBox: '0 0 ' + width + ' ' + height,
      role: 'img',
      tabindex: '0',
      'aria-label': opts.summary || 'Column chart'
    });

    ticks.forEach(function (t) {
      var y = round(yOf(t));
      svg.appendChild(node('line', {
        class: 'grid-line', x1: padL, x2: width - padR, y1: y, y2: y
      }));
      var label = node('text', {
        class: 'axis-text', x: padL - 8, y: y + 4, 'text-anchor': 'end'
      });
      label.textContent = opts.formatTick ? opts.formatTick(t) : String(t);
      svg.appendChild(label);
    });

    svg.appendChild(node('line', {
      class: 'axis-line',
      x1: padL, x2: width - padR,
      y1: round(padT + plotH), y2: round(padT + plotH)
    }));

    var centerOf = function (i) { return padL + i * band + band / 2; };
    var marks = [];
    var peakIndex = values.indexOf(peak);

    data.forEach(function (d, i) {
      var h = (d.value / yMax) * plotH;
      var x = centerOf(i) - barW / 2;
      var path = node('path', { class: 'bar', d: columnPath(x, yOf(d.value), barW, h) });
      svg.appendChild(path);
      marks.push(path);
    });

    // One direct label — the extreme. The axis and tooltip carry the rest.
    if (peakIndex >= 0) {
      var capY = yOf(peak);
      var text = node('text', {
        class: 'value-label',
        x: round(Math.max(padL + 14, Math.min(width - padR - 14, centerOf(peakIndex)))),
        y: round(Math.max(padT - 6, capY - 7)),
        'text-anchor': 'middle'
      });
      text.textContent = opts.formatValue ? opts.formatValue(peak) : String(peak);
      svg.appendChild(text);
    }

    // X labels, thinned until they cannot collide. The stride is anchored at
    // the most recent point and steps backwards, so the right-hand label is
    // always present and evenly spaced — forward-anchoring and then forcing the
    // last label lets it land right next to its neighbour and overlap.
    var every = Math.max(1, Math.ceil(count / Math.max(1, Math.floor(innerW / 52))));
    data.forEach(function (d, i) {
      if ((count - 1 - i) % every !== 0) return;
      var label = node('text', {
        class: 'axis-text',
        x: round(centerOf(i)),
        y: round(padT + plotH + 18),
        'text-anchor': 'middle'
      });
      label.textContent = d.label;
      svg.appendChild(label);
    });

    host.insertBefore(svg, tip || null);

    attachInteraction({
      svg: svg, tip: tip, host: host, width: width, count: count, marks: marks,
      indexAt: function (x) {
        return Math.max(0, Math.min(count - 1, Math.floor((x - padL) / band)));
      },
      anchor: function (i) {
        return { x: centerOf(i), y: yOf(data[i].value) };
      },
      describe: function (i) {
        return data[i].tooltip || data[i].label + ': ' + data[i].value;
      }
    });
  }

  /* ---- Horizontal bars (tasks) --------------------------------------- */

  function bar(host, opts) {
    var data = opts.data || [];
    var values = data.map(function (d) { return d.value; });
    var peak = values.length ? Math.max.apply(null, values) : 0;
    if (!data.length || peak <= 0) return showEmpty(host, opts.emptyMessage);

    var tip = reset(host);
    var width = Math.max(280, Math.round(host.clientWidth || 640));
    var labelW = Math.min(190, Math.max(84, Math.round(width * 0.28)));
    var padR = 58, padT = 8, padB = 8;
    var rowH = 32;
    var barH = Math.min(BAR_MAX, rowH - BAR_GAP - 6);
    var height = padT + data.length * rowH + padB;
    var innerW = width - labelW - padR;

    var svg = node('svg', {
      class: 'chart-svg',
      width: width,
      height: height,
      viewBox: '0 0 ' + width + ' ' + height,
      role: 'img',
      tabindex: '0',
      'aria-label': opts.summary || 'Bar chart'
    });

    var marks = [];
    data.forEach(function (d, i) {
      var y = padT + i * rowH + (rowH - barH) / 2;
      var w = (d.value / peak) * innerW;

      var name = node('text', {
        class: 'axis-text', x: labelW - 10, y: round(y + barH / 2 + 4), 'text-anchor': 'end'
      });
      name.textContent = truncate(d.label, labelW - 16);
      var title = node('title');
      title.textContent = d.label;
      name.appendChild(title);
      svg.appendChild(name);

      var path = node('path', { class: 'bar', d: rowPath(labelW, y, w, barH) });
      svg.appendChild(path);
      marks.push(path);

      // Bars get their value at the tip; with <=8 rows this reads cleanly and
      // removes the need for an x-axis entirely.
      var value = node('text', {
        class: 'value-label',
        x: round(Math.min(width - 8, labelW + w + 8)),
        y: round(y + barH / 2 + 4)
      });
      value.textContent = opts.formatValue ? opts.formatValue(d.value) : String(d.value);
      svg.appendChild(value);
    });

    host.insertBefore(svg, tip || null);

    attachInteraction({
      svg: svg, tip: tip, host: host, width: width, count: data.length, marks: marks,
      indexAt: function (x, y) {
        return Math.max(0, Math.min(data.length - 1, Math.floor((y - padT) / rowH)));
      },
      anchor: function (i) {
        return {
          x: labelW + ((data[i].value / peak) * innerW) / 2,
          y: padT + i * rowH + (rowH - barH) / 2
        };
      },
      describe: function (i) {
        return data[i].tooltip || data[i].label + ': ' + data[i].value;
      }
    });
  }

  /* Re-render on resize so bars keep their spec instead of being stretched. */
  function onResize(handler) {
    var pending = null;
    function fire() {
      pending = null;
      handler();
    }
    function schedule() {
      if (pending !== null) window.clearTimeout(pending);
      pending = window.setTimeout(fire, 150);
    }
    if ('ResizeObserver' in window) {
      return new ResizeObserver(schedule);
    }
    window.addEventListener('resize', schedule);
    return { observe: function () {}, disconnect: function () {} };
  }

  return { column: column, bar: bar, onResize: onResize, showEmpty: showEmpty };
})();
