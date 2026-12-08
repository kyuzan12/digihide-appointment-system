/* Small enhancements: calendar date pickers (not typeable, weekends/past blocked), digits-only phone input, copy buttons, chat. */
(function () {
  function initDates(root) {
    (root || document).querySelectorAll("input.js-date:not([data-fp])").forEach(function (el) {
      el.setAttribute("data-fp", "1");
      var wasRequired = el.required, inModal = !!el.closest(".modal");
      var opts = {
        altInput: true, altFormat: "F j, Y", dateFormat: "Y-m-d", allowInput: false, disableMobile: true, static: inModal,
        minDate: el.dataset.min || (el.dataset.minToday ? "today" : null), maxDate: el.dataset.max || (el.dataset.maxToday ? "today" : null),
        defaultDate: el.value || null
      };
      if (el.dataset.noWeekends) opts.disable = [function (d) { return d.getDay() === 0 || d.getDay() === 6; }];
      var fp = flatpickr(el, opts);
      fp.altInput.required = wasRequired; el.required = false;
      fp.altInput.setAttribute("readonly", "readonly"); fp.altInput.style.cursor = "pointer";
      fp.altInput.placeholder = el.getAttribute("placeholder") || "Click to choose a date";
      if (el.dataset.clearable) {        // optional filter dates: a small button to empty the field
        var group = document.createElement("div"); group.className = "input-group";
        fp.altInput.parentNode.insertBefore(group, fp.altInput); group.appendChild(fp.altInput);
        var clear = document.createElement("button"); clear.type = "button"; clear.className = "btn btn-outline-secondary btn-clear-date";
        clear.setAttribute("aria-label", "Clear date"); clear.innerHTML = "&times;"; group.appendChild(clear);
        clear.addEventListener("click", function () { fp.clear(); });
      }
    });
  }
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

  document.addEventListener("click", function (e) {
    var btn = e.target.closest("[data-copy]");
    if (!btn) return;
    var text = btn.getAttribute("data-copy"), done = function () {
      var old = btn.textContent; btn.textContent = "Copied!"; btn.classList.add("btn-success");
      setTimeout(function () { btn.textContent = old; btn.classList.remove("btn-success"); }, 1800);
    };
    if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(text).then(done); }
    else { var t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select();
           try { document.execCommand("copy"); done(); } catch (err) {} document.body.removeChild(t); }
  });
})();
