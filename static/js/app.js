/* Small enhancements: calendar date pickers (not typeable, weekends/past blocked), digits-only phone input, copy buttons, chat. */
(function () {
  function initDates(root) {
    (root || document).querySelectorAll("input.js-date:not([data-fp])").forEach(function (el) {
      el.setAttribute("data-fp", "1");
      var wasRequired = el.required, inModal = !!el.closest(".modal");
      var opts = {
        altInput: true, altFormat: "F j, Y", dateFormat: "Y-m-d", allowInput: false, disableMobile: true, static: inModal,
        minDate: el.dataset.min || null, maxDate: el.dataset.max || (el.dataset.maxToday ? "today" : null),
        defaultDate: el.value || null
      };
      if (el.dataset.noWeekends) opts.disable = [function (d) { return d.getDay() === 0 || d.getDay() === 6; }];
      var fp = flatpickr(el, opts);
      fp.altInput.required = wasRequired; el.required = false;
      fp.altInput.setAttribute("readonly", "readonly"); fp.altInput.style.cursor = "pointer";
      fp.altInput.placeholder = el.getAttribute("placeholder") || "Click to choose a date";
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
