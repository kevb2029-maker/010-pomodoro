// Fills the hidden timezone field on the signup/login form. The server
// re-validates the value against the tz database and falls back to UTC, so a
// tampered value can never reach ZoneInfo unchecked.
(function () {
  'use strict';
  var field = document.getElementById('tz-field');
  if (!field) return;
  try {
    var tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (typeof tz === 'string' && tz.length > 0 && tz.length <= 64) {
      field.value = tz;
    }
  } catch (err) {
    /* keep the UTC default */
  }
})();
