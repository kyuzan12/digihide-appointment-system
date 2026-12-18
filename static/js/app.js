/* Small enhancements: calendar date pickers (not typeable, weekends/past blocked), digits-only phone input, copy buttons, chat. */
(function () {
  function buildYearSelect(fp, el) {
    // Flatpickr only has a typeable year box. Replace it with a drop-down list of years.
    var month = fp.calendarContainer.querySelector(".flatpickr-current-month");
    var wrap = month && month.querySelector(".numInputWrapper");
    if (!wrap) return;
    wrap.style.display = "none";
    var now = new Date().getFullYear();
    var past = !!el.dataset.maxToday;                         // date of birth: today and earlier
    var minY = fp.config.minDate ? fp.config.minDate.getFullYear() : (past ? 1900 : now - 5);
    var maxY = fp.config.maxDate ? fp.config.maxDate.getFullYear() : (past ? now : now + 2);
    var sel = document.createElement("select"); sel.className = "flatpickr-year-select"; sel.setAttribute("aria-label", "Year");
    var years = []; for (var y = minY; y <= maxY; y++) years.push(y);
    if (past) years.reverse();
    years.forEach(function (y) { var o = document.createElement("option"); o.value = y; o.textContent = y; sel.appendChild(o); });
    wrap.parentNode.insertBefore(sel, wrap);
    sel.addEventListener("change", function () { fp.changeYear(parseInt(sel.value, 10)); });
    fp._yearSel = sel; sel.value = fp.currentYear;
  }
  function syncYear(_, __, fp) { if (fp._yearSel) fp._yearSel.value = fp.currentYear; }

  function initDates(root) {
    (root || document).querySelectorAll("input.js-date:not([data-fp])").forEach(function (el) {
      el.setAttribute("data-fp", "1");
      var wasRequired = el.required, inModal = !!el.closest(".modal");
      var disable = [];
      if (el.dataset.noWeekends) disable.push(function (d) { return d.getDay() === 0 || d.getDay() === 6; });
      if (el.dataset.max) {                                   // booking limit: grey out later days but let people browse months freely
        var limit = new Date(el.dataset.max + "T23:59:59");
        disable.push(function (d) { return d > limit; });
      }
      var opts = {
        altInput: true, altFormat: "F j, Y", dateFormat: "Y-m-d", allowInput: false, disableMobile: true, static: inModal,
        minDate: el.dataset.min || (el.dataset.minToday ? "today" : null), maxDate: el.dataset.maxToday ? "today" : null,
        defaultDate: el.value || null,
        onReady: [function (sd, ds, fp) { buildYearSelect(fp, el); }],
        onOpen: [syncYear], onMonthChange: [syncYear], onYearChange: [syncYear]
      };
      if (el.dataset.enable !== undefined) {                  // only the dates that really have available times
        var allowed = []; try { allowed = JSON.parse(el.dataset.enable || "[]"); } catch (e) {}
        if (allowed.length) opts.enable = allowed; else opts.disable = [function () { return true; }];
      } else if (disable.length) { opts.disable = disable; }
      var fp = flatpickr(el, opts);
      fp.altInput.required = wasRequired; el.required = false;
      fp.altInput.setAttribute("readonly", "readonly"); fp.altInput.style.cursor = "pointer";
      fp.altInput.placeholder = el.getAttribute("placeholder") || "Click to choose a date";
      var field = document.createElement("div"); field.className = "date-field";      // input + calendar icon
      fp.altInput.parentNode.insertBefore(field, fp.altInput); field.appendChild(fp.altInput);
      field.insertAdjacentHTML("beforeend", '<svg class="date-icon" xmlns="http://www.w3.org/2000/svg" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>');
      if (el.dataset.clearable) {        // optional filter dates: a small button to empty the field
        var group = document.createElement("div"); group.className = "input-group date-filter-group";
        field.parentNode.insertBefore(group, field); group.appendChild(field);
        var clear = document.createElement("button"); clear.type = "button"; clear.className = "btn btn-outline-secondary btn-clear-date";
        clear.setAttribute("aria-label", "Clear date"); clear.innerHTML = "&times;"; group.appendChild(clear);
        var updateClear = function () {
          clear.hidden = !fp.selectedDates.length;
          group.classList.toggle("has-date", !clear.hidden);
        };
        updateClear();
        fp.config.onChange.push(updateClear);
        clear.addEventListener("click", function () { fp.clear(); fp.altInput.focus(); });
      }
    });
  }
  document.addEventListener("dblclick", function (e) {    // double-click a service or doctor to continue straight away
    var t = e.target.closest("[data-dblsubmit]");
    var r = t && t.querySelector("input[type=radio]");
    if (!r) return;
    r.checked = true; r.dispatchEvent(new Event("change", { bubbles: true }));
    if (r.form && r.form.requestSubmit) r.form.requestSubmit(); else if (r.form) r.form.submit();
  });
  function initDigits(root) {
    (root || document).querySelectorAll("input[data-digits]:not([data-dg])").forEach(function (el) {
      el.setAttribute("data-dg", "1");
      el.addEventListener("input", function () { el.value = el.value.replace(/\D/g, "").slice(0, 11); });
    });
  }
  function initChat(root) {
    var body = (root || document).querySelector(".chat-body");
    if (body) body.scrollTop = body.scrollHeight;
    (root || document).querySelectorAll(".chat-compose textarea").forEach(function (ta) {
      ta.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (ta.value.trim()) ta.form.submit(); }
      });
    });
  }
  document.addEventListener("click", function (e) {      // highlight the chosen day in the calendar
    var cell = e.target.closest(".cal-cell");
    if (!cell) return;
    document.querySelectorAll(".cal td.selected").forEach(function (td) { td.classList.remove("selected"); });
    cell.closest("td").classList.add("selected");
  });
  function initAll(root) { initDates(root); initDigits(root); initChat(root); }
  document.addEventListener("DOMContentLoaded", function () { initAll(document); });
  document.addEventListener("htmx:afterSwap", function (e) { initAll(e.target); });

  var copyButtons = new WeakMap();
  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    var state = copyButtons.get(btn);
    if (!state) {
      state = { label: btn.textContent, timer: null };
      copyButtons.set(btn, state);
    }
    var text = btn.getAttribute("data-copy");
    var feedback = function (copied) {
      clearTimeout(state.timer);
      btn.textContent = copied ? "Copied!" : "Copy Failed";
      btn.classList.toggle("copied", copied);
      state.timer = setTimeout(function () {
        btn.textContent = state.label;
        btn.classList.remove("copied");
      }, 1800);
    };
    var fallback = function () {
      var input = document.createElement("textarea");
      input.value = text;
      input.style.position = "fixed";
      input.style.opacity = "0";
      document.body.appendChild(input);
      input.select();
      var copied = false;
      try { copied = document.execCommand("copy"); } catch (err) {}
      input.remove();
      btn.focus();
      feedback(copied);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(function () { feedback(true); }, fallback);
    } else {
      fallback();
    }
  });
})();
