/* Shared fetch wrapper.
 *
 * Every state-changing request carries the CSRF token in the X-CSRFToken
 * header, which is what Flask-WTF checks for JSON endpoints. Responses are
 * only ever read as JSON and written to the DOM with textContent, so a
 * malicious string in the payload can never become markup.
 */
window.Pomo = (function () {
  'use strict';

  var meta = document.querySelector('meta[name="csrf-token"]');
  var CSRF = meta ? meta.getAttribute('content') : '';

  function ApiError(message, status) {
    this.name = 'ApiError';
    this.message = message || 'Request failed.';
    this.status = status || 0;
  }
  ApiError.prototype = Object.create(Error.prototype);

  function request(method, url, body) {
    var opts = {
      method: method,
      credentials: 'same-origin',
      redirect: 'error',
      headers: { Accept: 'application/json' }
    };
    if (method !== 'GET' && method !== 'HEAD') {
      opts.headers['X-CSRFToken'] = CSRF;
    }
    if (body !== undefined) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }

    return fetch(url, opts).then(function (res) {
      if (res.status === 401) {
        window.location.assign('/login');
        throw new ApiError('Signed out.', 401);
      }
      return res
        .json()
        .catch(function () { return {}; })
        .then(function (data) {
          if (!res.ok) {
            throw new ApiError(data.message || 'Request failed.', res.status);
          }
          return data;
        });
    });
  }

  var toastEl = document.getElementById('toast');
  var toastTimer = null;

  function toast(message) {
    if (!toastEl) return;
    toastEl.textContent = String(message);
    toastEl.hidden = false;
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toastEl.hidden = true; }, 4000);
  }

  /* ---- formatting -------------------------------------------------- */

  function pad2(n) { return n < 10 ? '0' + n : String(n); }

  function clock(totalSeconds) {
    var s = Math.max(0, Math.round(totalSeconds));
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var sec = s % 60;
    return h > 0 ? h + ':' + pad2(m) + ':' + pad2(sec) : pad2(m) + ':' + pad2(sec);
  }

  function minutesLabel(minutes) {
    var m = Math.max(0, Math.round(minutes));
    if (m < 60) return m + 'm';
    var h = Math.floor(m / 60);
    var rest = m % 60;
    return rest === 0 ? h + 'h' : h + 'h ' + rest + 'm';
  }

  function hourLabel(hour) {
    var h = ((hour % 24) + 24) % 24;
    if (h === 0) return '12am';
    if (h === 12) return '12pm';
    return h < 12 ? h + 'am' : h - 12 + 'pm';
  }

  /* ---- small DOM helpers (never innerHTML) -------------------------- */

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  return {
    ApiError: ApiError,
    get: function (url) { return request('GET', url); },
    post: function (url, body) { return request('POST', url, body || {}); },
    patch: function (url, body) { return request('PATCH', url, body || {}); },
    del: function (url) { return request('DELETE', url); },
    toast: toast,
    clock: clock,
    minutesLabel: minutesLabel,
    hourLabel: hourLabel,
    el: el,
    clear: clear
  };
})();
