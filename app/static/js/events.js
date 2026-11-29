/* Progressive enhancement for the Upcoming Events calendar (/events).
   Renders the month calendar, custom month dropdown, and in-place event list. */
(() => {
  const dataEl = document.getElementById("wo-events-data");
  const layout = document.querySelector(".wo-cal-layout");
  if (!dataEl || !layout) return;

  let EVENTS = [];
  try {
    EVENTS = JSON.parse(dataEl.textContent || "[]");
  } catch {
    return;
  }
  if (!EVENTS.length) return;

  const TODAY_STR = layout.dataset.today || EVENTS[0].date;
  const [todayY, todayM] = TODAY_STR.split("-").map(Number);

  const MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];
  const MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const DAY_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  let viewYear = todayY;
  let viewMonth = todayM - 1;
  let selectedDate = null;
  let freeOnly = false;
  let menuOpen = false;

  const calCard = document.getElementById("woCalCard");
  const agendaBar = document.getElementById("woAgendaBar");
  const dropdown = document.getElementById("woCalDropdown");
  const monthBtn = document.getElementById("woCalMonthBtn");
  const monthDisplay = document.getElementById("woCalMonthDisplay");
  const monthMenu = document.getElementById("woCalMonthMenu");
  const prevBtn = document.getElementById("woCalPrev");
  const nextBtn = document.getElementById("woCalNext");
  const todayBtn = document.getElementById("woCalToday");
  const gridEl = document.getElementById("woCalGrid");
  const metaEl = document.getElementById("woCalMeta");
  const agendaTitle = document.getElementById("woAgendaTitle");
  const freeBtn = document.getElementById("woFreeOnly");
  const container = document.getElementById("woEventsContainer");

  calCard.hidden = false;
  agendaBar.hidden = false;

  const pad2 = (n) => String(n).padStart(2, "0");
  const ymKey = (y, m) => `${y}-${pad2(m + 1)}`;
  const parseDate = (str) => {
    const [y, m, d] = str.split("-").map(Number);
    return new Date(y, m - 1, d);
  };
  const esc = (s) =>
    String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const filteredEvents = () => (freeOnly ? EVENTS.filter((e) => e.is_free) : EVENTS);

  const availableMonths = () => {
    const counts = {};
    for (const e of filteredEvents()) {
      const k = e.date.slice(0, 7);
      counts[k] = (counts[k] || 0) + 1;
    }
    return { keys: Object.keys(counts).sort(), counts };
  };

  function setMenuOpen(open) {
    menuOpen = open;
    monthMenu.hidden = !open;
    monthBtn.setAttribute("aria-expanded", String(open));
    dropdown.classList.toggle("wo-cal-dd--open", open);
    if (open) {
      const active = monthMenu.querySelector('[aria-selected="true"]');
      if (active) active.scrollIntoView({ block: "nearest" });
    }
  }

  function renderMonthDropdown() {
    const { keys } = availableMonths();
    let activeKey = ymKey(viewYear, viewMonth);

    if (keys.length && !keys.includes(activeKey)) {
      const next = keys.find((k) => k >= activeKey) || keys[keys.length - 1];
      const [y, m] = next.split("-").map(Number);
      viewYear = y;
      viewMonth = m - 1;
      selectedDate = null;
      activeKey = next;
    }

    monthDisplay.textContent = MONTH_NAMES[viewMonth];
    monthMenu.innerHTML = keys
      .map((k) => {
        const [y, m] = k.split("-").map(Number);
        const sel = k === activeKey;
        return `<li role="option" class="wo-cal-dd__opt" tabindex="-1" data-ym="${k}" aria-selected="${sel}">${MONTH_NAMES[m - 1]} ${y}</li>`;
      })
      .join("");

    monthMenu.querySelectorAll(".wo-cal-dd__opt").forEach((opt) => {
      opt.addEventListener("click", () => {
        const [y, m] = opt.dataset.ym.split("-").map(Number);
        viewYear = y;
        viewMonth = m - 1;
        selectedDate = null;
        setMenuOpen(false);
        render();
        monthBtn.focus();
      });
    });

    const idx = keys.indexOf(activeKey);
    prevBtn.disabled = idx <= 0;
    nextBtn.disabled = idx === -1 || idx >= keys.length - 1;
  }

  function renderCalendar() {
    renderMonthDropdown();

    const byDate = {};
    for (const e of filteredEvents()) {
      if (!byDate[e.date]) byDate[e.date] = [];
      byDate[e.date].push(e);
    }

    const firstDay = new Date(viewYear, viewMonth, 1).getDay();
    const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
    const prevMonthDays = new Date(viewYear, viewMonth, 0).getDate();

    let html = "";
    for (let i = firstDay - 1; i >= 0; i--) {
      html += `<div class="wo-cal-day wo-cal-day--pad" aria-hidden="true">${prevMonthDays - i}</div>`;
    }

    for (let d = 1; d <= daysInMonth; d++) {
      const dateStr = `${viewYear}-${pad2(viewMonth + 1)}-${pad2(d)}`;
      const evs = byDate[dateStr] || [];
      const cls = ["wo-cal-day"];
      if (evs.length) cls.push("wo-cal-day--has-events");
      if (dateStr === TODAY_STR) cls.push("wo-cal-day--today");
      if (dateStr === selectedDate) cls.push("wo-cal-day--selected");

      const dots = evs.length
        ? `<span class="wo-cal-dots" aria-hidden="true"><span class="wo-cal-dot"></span></span>`
        : `<span class="wo-cal-dots" aria-hidden="true"></span>`;

      const label = `${MONTH_NAMES[viewMonth]} ${d}, ${viewYear}${
        evs.length ? `, ${evs.length} event${evs.length > 1 ? "s" : ""}` : ""
      }`;
      html += `<button type="button" class="${cls.join(" ")}" data-date="${dateStr}" aria-label="${label}" aria-pressed="${
        dateStr === selectedDate
      }">${d}${dots}</button>`;
    }

    const totalCells = firstDay + daysInMonth;
    const trailing = (7 - (totalCells % 7)) % 7;
    for (let i = 1; i <= trailing; i++) {
      html += `<div class="wo-cal-day wo-cal-day--pad" aria-hidden="true">${i}</div>`;
    }

    gridEl.innerHTML = html;
    gridEl.querySelectorAll("button.wo-cal-day").forEach((btn) => {
      btn.addEventListener("click", () => {
        const clicked = btn.dataset.date;
        selectedDate = selectedDate === clicked ? null : clicked;
        render();
      });
    });
  }

  function renderEvents() {
    const key = ymKey(viewYear, viewMonth);
    const all = filteredEvents();
    const monthEvs = all.filter((e) => e.date.startsWith(key));
    const list = selectedDate ? monthEvs.filter((e) => e.date === selectedDate) : monthEvs;

    metaEl.textContent = `${monthEvs.length} Event${monthEvs.length === 1 ? "" : "s"} in ${
      MONTH_NAMES[viewMonth]
    } ${viewYear}`;

    if (selectedDate) {
      const dt = parseDate(selectedDate);
      agendaTitle.textContent = `${DAY_SHORT[dt.getDay()]}, ${MONTH_NAMES[dt.getMonth()]} ${dt.getDate()}, ${dt.getFullYear()}`;
    } else {
      agendaTitle.textContent = `${MONTH_NAMES[viewMonth]} ${viewYear}`;
    }

    if (!list.length) {
      container.innerHTML = `<div class="empty-state"><p>No ${freeOnly ? "free " : ""}events scheduled ${
        selectedDate ? "on this day" : `in ${MONTH_NAMES[viewMonth]} ${viewYear}`
      }.</p></div>`;
      return;
    }

    container.innerHTML = `<ul class="wo-events event-list">${list
      .map((e) => {
        const dt = parseDate(e.date);
        const mon = MONTH_SHORT[dt.getMonth()];
        const day = dt.getDate();
        const dow = DAY_SHORT[dt.getDay()];
        const timeStr = e.end_time ? `${e.start_time} – ${e.end_time}` : e.start_time;
        const venueStr = e.venue ? ` · ${esc(e.venue)}` : "";
        const freeBadge = e.is_free ? ` <span class="badge badge--free">Free</span>` : "";
        const modBadge = (e.mod && e.mod !== "approved") ? ` <span class="badge badge--pending">${esc(e.mod.charAt(0).toUpperCase() + e.mod.slice(1))}</span>` : "";
        const adminBtn = layout.dataset.isAdmin === "1" ? ` · <form method="post" action="/events/${encodeURIComponent(e.id)}/remove" class="admin-remove-form"><button type="submit" class="admin-remove" data-confirm="Do you want to remove this event? It disappears from the calendar for everyone.">Remove</button></form>` : "";
        const desc = e.description ? `<p class="wo-event__desc">${esc(e.description)}</p>` : "";
        return `
          <li class="wo-event">
            <div class="wo-date" aria-hidden="true">
              <span class="wo-date__mon">${mon}</span>
              <span class="wo-date__day">${day}</span>
            </div>
            <div class="wo-event__body">
              <p class="wo-event__title"><a href="/events/${encodeURIComponent(e.id)}">${esc(e.title)}</a>${freeBadge}${modBadge}</p>
              <p class="wo-event__when">${dow} ${mon} ${day}, ${esc(timeStr)}${venueStr}${adminBtn}</p>
              ${desc}
            </div>
          </li>`;
      })
      .join("")}</ul>`;
  }

  function render() {
    renderCalendar();
    renderEvents();
  }

  monthBtn.addEventListener("click", () => setMenuOpen(!menuOpen));

  monthBtn.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown" || ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      setMenuOpen(true);
      const active = monthMenu.querySelector('[aria-selected="true"]') || monthMenu.firstElementChild;
      if (active) active.focus();
    } else if (ev.key === "Escape" && menuOpen) {
      setMenuOpen(false);
    }
  });

  monthMenu.addEventListener("keydown", (ev) => {
    const opts = Array.from(monthMenu.querySelectorAll(".wo-cal-dd__opt"));
    const cur = opts.indexOf(document.activeElement);
    if (ev.key === "ArrowDown") {
      ev.preventDefault();
      if (cur < opts.length - 1) opts[cur + 1].focus();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      if (cur > 0) opts[cur - 1].focus();
    } else if (ev.key === "Enter" || ev.key === " ") {
      ev.preventDefault();
      if (cur >= 0) opts[cur].click();
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      setMenuOpen(false);
      monthBtn.focus();
    }
  });

  document.addEventListener("click", (ev) => {
    if (menuOpen && !dropdown.contains(ev.target)) setMenuOpen(false);
  });

  prevBtn.addEventListener("click", () => {
    const { keys } = availableMonths();
    const idx = keys.indexOf(ymKey(viewYear, viewMonth));
    if (idx > 0) {
      const [y, m] = keys[idx - 1].split("-").map(Number);
      viewYear = y;
      viewMonth = m - 1;
      selectedDate = null;
      render();
    }
  });

  nextBtn.addEventListener("click", () => {
    const { keys } = availableMonths();
    const idx = keys.indexOf(ymKey(viewYear, viewMonth));
    if (idx !== -1 && idx < keys.length - 1) {
      const [y, m] = keys[idx + 1].split("-").map(Number);
      viewYear = y;
      viewMonth = m - 1;
      selectedDate = null;
      render();
    }
  });

  todayBtn.addEventListener("click", () => {
    viewYear = todayY;
    viewMonth = todayM - 1;
    selectedDate = null;
    render();
  });

  freeBtn.addEventListener("click", () => {
    freeOnly = !freeOnly;
    freeBtn.setAttribute("aria-pressed", String(freeOnly));
    render();
  });

  render();
})();
