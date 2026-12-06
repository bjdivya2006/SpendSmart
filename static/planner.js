(() => {
  const $p = id => document.getElementById(id);
  const money = value => "₹" + Number(value || 0).toLocaleString("en-IN", {maximumFractionDigits: 2});
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#039;"}[c]));
  const todayISO = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
  };

  async function request(url, options={}) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      window.location.href = "/login";
      throw new Error("Please sign in again.");
    }
    if (!response.ok || data.ok === false) throw new Error(data.error || "Something went wrong.");
    return data;
  }

  const post = (url, body, method="POST") => request(url, {
    method, headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)
  });

  function notify(message) {
    const toast = $p("toast");
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    clearTimeout(window.plannerToastTimer);
    window.plannerToastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
  }

  async function loadPlanner() {
    try {
      const selectedMonth = $p("categoryBudgetMonth")?.value || todayISO().slice(0,7);
      const [planner, summary] = await Promise.all([
        request("/api/planner?budget_month=" + encodeURIComponent(selectedMonth)),
        request("/api/summary")
      ]);
      renderPlanner(planner, summary);
      await loadNotifications();
    } catch (e) {
      notify(e.message);
      console.error(e);
    }
  }

  function renderPlanner(d, summary) {
    $p("incomeTotal").textContent = `This month: ${money(d.income_total)}`;

    $p("incomeEntries").innerHTML = d.incomes.length ? d.incomes.map(x =>
      `<div class="planner-row"><div><b>${esc(x.source)}</b><small>${esc(x.entry_date)}</small></div><strong>${money(x.amount)}</strong><button class="mini-action danger" data-income-delete="${x.id}" aria-label="Delete income">×</button></div>`
    ).join("") : '<div class="empty">No income entries for this month.</div>';

    $p("savingsGoals").innerHTML = d.goals.length ? d.goals.map(g => {
      const pct = Math.min(100, Number(g.saved_amount) / Number(g.target_amount) * 100);
      return `<div class="goal-item"><div class="planner-row"><b>${esc(g.name)}</b><span>${money(g.saved_amount)} / ${money(g.target_amount)}</span></div>
        <div class="planner-progress"><span style="width:${pct}%"></span></div>
        <div class="planner-row"><small>${pct.toFixed(0)}% saved ${g.deadline ? "· due "+esc(g.deadline) : ""}</small>
        <div><button class="mini-action" data-goal-add="${g.id}" data-current="${g.saved_amount}" data-target="${g.target_amount}">＋ Update</button>
        <button class="mini-action danger" data-goal-delete="${g.id}">Delete</button></div></div></div>`;
    }).join("") : '<div class="empty">Create your first savings goal above.</div>';

    const budgets = d.category_budgets || [];
    $p("categoryBudgetList").innerHTML = budgets.length ? budgets.map(b => {
      const spent = Number(d.category_budget_spending[b.category] || 0);
      const pct = Math.min(100, spent / Number(b.amount) * 100);
      return `<div class="goal-item"><div class="planner-row"><b>${esc(b.category)}</b><span>${money(spent)} / ${money(b.amount)}</span></div><div class="planner-progress"><span style="width:${pct}%"></span></div><small>${pct.toFixed(0)}% used</small></div>`;
    }).join("") : '<div class="empty">No category limits saved for this month yet.</div>';

    $p("reminderList").innerHTML = d.reminders.length ? d.reminders.map(r =>
      `<div class="planner-row reminder-row ${r.paid ? "is-paid" : ""}"><div><b>${esc(r.title)}</b><small>Due ${esc(r.due_date)} · ${money(r.amount)}</small></div>
      <div><button class="mini-action" data-reminder-toggle="${r.id}" data-paid="${r.paid ? 0 : 1}">${r.paid ? "Undo" : "Mark paid"}</button>
      <button class="mini-action danger" data-reminder-delete="${r.id}">×</button></div></div>`
    ).join("") : '<div class="empty">No reminders yet.</div>';

    renderRecurring(d.recurring_expenses || []);

    const rule = d.fifty_rule;
    const segments = [
      ["Needs", rule.needs, rule.needs_target, rule.needs_percent],
      ["Wants", rule.wants, rule.wants_target, rule.wants_percent],
      ["Savings estimate", rule.saved, rule.savings_target, rule.saved_percent]
    ];
    $p("fiftyRule").innerHTML = `<div class="planner-total">Monthly income: ${money(rule.income)}</div>` + segments.map(s =>
      `<div class="rule-item"><div class="planner-row"><b>${s[0]}</b><span>${money(s[1])} / ${money(s[2])}</span></div><div class="planner-progress"><span style="width:${Math.min(100, s[3])}%"></span></div><small>${s[3].toFixed(1)}% of income · target ${s[0]==="Needs"?"50%":s[0]==="Wants"?"30%":"20%"}</small></div>`
    ).join("") + `<p class="planner-note">Savings estimate = income minus recorded expenses, floored at zero. This is a guide, not a bank balance.</p>`;

    $p("dailyLimit").value = d.daily_limit || "";
    $p("dailyLimitStatus").textContent = d.daily_limit > 0
      ? `Today's recorded spending: ${money(d.today_spent)} of ${money(d.daily_limit)}. ${d.today_spent > d.daily_limit ? "You are over your daily limit." : "You are within your daily limit."}`
      : "Set a daily limit to see how today's recorded spending compares.";

    if (d.semester) {
      $p("semesterName").value = d.semester.name;
      $p("semesterStart").value = d.semester.start_date;
      $p("semesterEnd").value = d.semester.end_date;
      $p("semesterSummary").textContent = `${d.semester.name}: ${money(d.semester.spent)} spent across ${d.semester.count} transactions (${d.semester.start_date} to ${d.semester.end_date}).`;
    }

    $p("challengeStatus").textContent = d.challenge
      ? `${d.challenge.no_spend_days} no-spend day(s) recorded out of ${d.challenge.elapsed_days} elapsed days. Target: ${d.challenge.goal_days} days. Challenge ends ${d.challenge.end_date}.`
      : "No active challenge yet. Start one above to track days without recorded expenses.";

    $p("categoryBudgetMonth").value = d.budget_month;
    renderHealthScore(summary);
  }

  function renderRecurring(items) {
    $p("recurringList").innerHTML = items.length ? items.map(item => {
      const status = item.active
        ? (item.recorded_this_month ? "Recorded this month" : `Due on day ${item.due_day} · Not recorded this month`)
        : "Paused";
      return `<div class="goal-item recurring-item">
        <div class="planner-row"><div><b>${esc(item.title)}</b><small>${esc(item.category)} · Day ${item.due_day} · ${status}</small></div><strong>${money(item.amount)}</strong></div>
        <div class="planner-row"><small>${esc(item.note || "Monthly recurring expense")}</small>
        <div>
          ${item.active && !item.recorded_this_month ? `<button class="mini-action" data-recurring-record="${item.id}">Record this month</button>` : ""}
          <button class="mini-action" data-recurring-toggle="${item.id}" data-active="${item.active ? 0 : 1}">${item.active ? "Pause" : "Resume"}</button>
          <button class="mini-action danger" data-recurring-delete="${item.id}">Delete</button>
        </div></div>
      </div>`;
    }).join("") : '<div class="empty">Add rent, subscriptions or other regular expenses to track them here.</div>';
  }

  function renderHealthScore(summary) {
    const score = Number(summary.health || 0);
    const parts = summary.health_breakdown || {};
    $p("healthScoreValue").textContent = `${score}/100`;
    $p("healthScoreBar").style.width = `${Math.max(0, Math.min(100, score))}%`;
    if ($p("healthValue")) $p("healthValue").textContent = `${score}/100`;
    if ($p("healthHint")) $p("healthHint").textContent =
      score >= 80 ? "Excellent control" : score >= 60 ? "Good progress" : "Review spending habits";
    $p("healthScoreLabel").textContent = score >= 80 ? "Strong money-management habits" : score >= 60 ? "Good progress — a few habits need attention" : score >= 40 ? "Room to improve your money habits" : "Start by recording your income and setting a budget";
    const rows = [
      ["Budget discipline", parts.budget_discipline, 40],
      ["Savings habit", parts.savings_habit, 30],
      ["Savings goals", parts.savings_goals, 20],
      ["Tracking habits", parts.tracking_habits, 10]
    ];
    $p("healthScoreDetails").innerHTML = rows.map(([label, value, max]) =>
      `<div class="health-score-row"><span>${label}</span><b>${Number(value || 0).toFixed(0)}/${max}</b></div>`
    ).join("");
  }

  async function loadNotifications() {
    try {
      const result = await request("/api/notifications");
      renderNotifications(result.notifications || []);
      showBrowserNotifications(result.notifications || []);
    } catch (error) {
      $p("notificationList").innerHTML = `<div class="empty">${esc(error.message)}</div>`;
    }
  }

  function renderNotifications(items) {
    $p("notificationCount").textContent = String(items.length);
    $p("notificationCount").classList.toggle("has-alerts", items.length > 0);
    $p("notificationList").innerHTML = items.length ? items.map(item =>
      `<div class="notification-item ${esc(item.level)}">
        <span class="notification-dot"></span>
        <div><b>${esc(item.title)}</b><p>${esc(item.message)}</p><small>${esc(item.date || "")}</small></div>
      </div>`
    ).join("") : '<div class="empty">You are all caught up. No current alerts.</div>';
  }

  function showBrowserNotifications(items) {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    let seen = [];
    try { seen = JSON.parse(localStorage.getItem("spendsmart_seen_notifications") || "[]"); } catch (_) {}
    const today = todayISO();
    items.forEach(item => {
      const key = `${today}:${item.id}`;
      if (seen.includes(key)) return;
      try {
        new Notification(item.title, { body: item.message, tag: key });
        seen.push(key);
      } catch (_) {}
    });
    try { localStorage.setItem("spendsmart_seen_notifications", JSON.stringify(seen.slice(-100))); } catch (_) {}
  }

  async function enableBrowserNotifications() {
    if (!("Notification" in window)) {
      $p("notificationPermission").textContent = "This browser does not support desktop notifications. In-app alerts still work.";
      return;
    }
    const permission = await Notification.requestPermission();
    $p("notificationPermission").textContent = permission === "granted"
      ? "Browser alerts enabled while SpendSmart is open."
      : "Browser alerts were not enabled. In-app alerts remain available.";
    if (permission === "granted") await loadNotifications();
  }

  async function submitForm(id, url, makePayload, success) {
    $p(id).addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post(url, makePayload());
        $p(id).reset();
        notify(success);
        await loadPlanner();
      } catch (err) { notify(err.message); }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    const today = todayISO();
    ["incomeDate","reminderDate","challengeStart"].forEach(id => { $p(id).value = today; });
    $p("categoryBudgetMonth").value = today.slice(0,7);
    $p("categoryBudgetMonth").addEventListener("change", loadPlanner);

    $p("incomeForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/incomes", {
          amount:$p("incomeAmount").value, source:$p("incomeSource").value,
          date:$p("incomeDate").value, note:$p("incomeNote").value
        });
        $p("incomeForm").reset(); $p("incomeDate").value=todayISO();
        notify("Income added"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("goalForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/goals", {
          name:$p("goalName").value, target_amount:$p("goalTarget").value,
          saved_amount:$p("goalSaved").value, deadline:$p("goalDeadline").value
        });
        $p("goalForm").reset(); $p("goalSaved").value=0;
        notify("Savings goal created"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("categoryBudgetForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/category-budgets", {
          category:$p("budgetCategory").value, amount:$p("categoryBudgetAmount").value,
          month:$p("categoryBudgetMonth").value
        });
        notify("Category budget saved"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("reminderForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/bill-reminders", {
          title:$p("reminderTitle").value, amount:$p("reminderAmount").value,
          due_date:$p("reminderDate").value
        });
        $p("reminderForm").reset(); $p("reminderDate").value=todayISO(); $p("reminderAmount").value=0;
        notify("Reminder added"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("dailyLimitForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/planner/settings", {
          daily_limit:$p("dailyLimit").value,
          semester_name:$p("semesterName").value,
          semester_start:$p("semesterStart").value,
          semester_end:$p("semesterEnd").value
        });
        notify("Daily limit saved"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("semesterForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/planner/settings", {
          daily_limit:$p("dailyLimit").value || 0,
          semester_name:$p("semesterName").value,
          semester_start:$p("semesterStart").value,
          semester_end:$p("semesterEnd").value
        });
        notify("Semester saved"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("challengeForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/no-spend-challenge", {
          start_date:$p("challengeStart").value,
          end_date:$p("challengeEnd").value,
          goal_days:$p("challengeDays").value
        });
        notify("No-spend challenge started"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("recurringForm").addEventListener("submit", async e => {
      e.preventDefault();
      try {
        await post("/api/recurring", {
          title:$p("recurringTitle").value, amount:$p("recurringAmount").value,
          category:$p("recurringCategory").value, due_day:$p("recurringDueDay").value,
          note:$p("recurringNote").value
        });
        $p("recurringForm").reset(); $p("recurringDueDay").value=5; $p("recurringCategory").value="subscriptions";
        notify("Recurring expense added"); await loadPlanner();
      } catch(err){notify(err.message);}
    });

    $p("assistantForm").addEventListener("submit", async e => {
      e.preventDefault();
      $p("assistantAnswer").textContent = "Thinking…";
      try {
        const d = await post("/api/assistant", { question:$p("assistantQuestion").value });
        $p("assistantAnswer").textContent=d.answer;
      } catch(err){ $p("assistantAnswer").textContent=err.message; }
    });

    $p("importForm").addEventListener("submit", async e => {
      e.preventDefault();
      const file = $p("importFile").files[0];
      if (!file) { notify("Choose a CSV or Excel file first."); return; }
      const formData = new FormData();
      formData.append("file", file);
      $p("importStatus").textContent = "Importing and validating your file…";
      try {
        const response = await fetch("/api/import/transactions", { method:"POST", body:formData });
        const data = await response.json().catch(() => ({}));
        if (response.status === 401) { window.location.href="/login"; return; }
        if (!response.ok || data.ok === false) {
          const details = (data.errors || []).join(" ");
          throw new Error((data.error || "Import failed.") + (details ? " " + details : ""));
        }
        $p("importStatus").textContent = `${data.imported} expense(s) imported. ${data.skipped} row(s) skipped.` +
          (data.errors?.length ? " Issues: " + data.errors.join(" ") : "");
        $p("importForm").reset();
        notify(`${data.imported} expenses imported`);
        window.dispatchEvent(new CustomEvent("spendsmart:data-changed"));
        await loadPlanner();
      } catch(err) {
        $p("importStatus").textContent = err.message;
        notify(err.message);
      }
    });

    $p("refreshNotifications").addEventListener("click", loadNotifications);
    $p("enableBrowserNotifications").addEventListener("click", enableBrowserNotifications);
    $p("notificationsBtn").addEventListener("click", () => {
      document.querySelector('.nav-item[data-section="planner"]')?.click();
      setTimeout(() => $p("notificationPanel").scrollIntoView({behavior:"smooth",block:"start"}), 100);
      loadNotifications();
    });

    document.addEventListener("click", async e => {
      const el = e.target.closest("[data-income-delete],[data-goal-add],[data-goal-delete],[data-reminder-toggle],[data-reminder-delete],[data-recurring-record],[data-recurring-toggle],[data-recurring-delete]");
      if (!el) return;
      try {
        if (el.dataset.incomeDelete) {
          await request(`/api/incomes/${el.dataset.incomeDelete}`,{method:"DELETE"});
        } else if (el.dataset.goalDelete) {
          await request(`/api/goals/${el.dataset.goalDelete}`,{method:"DELETE"});
        } else if (el.dataset.goalAdd) {
          const current = Number(el.dataset.current), target = Number(el.dataset.target);
          const entered = prompt(`Current saved: ${money(current)}. Enter your updated total saved amount (max ${money(target)}):`, current);
          if (entered === null) return;
          await post(`/api/goals/${el.dataset.goalAdd}`,{saved_amount:entered},"PATCH");
        } else if (el.dataset.reminderToggle) {
          await post(`/api/bill-reminders/${el.dataset.reminderToggle}`,{paid:el.dataset.paid==="1"},"PATCH");
        } else if (el.dataset.reminderDelete) {
          await request(`/api/bill-reminders/${el.dataset.reminderDelete}`,{method:"DELETE"});
        } else if (el.dataset.recurringRecord) {
          await post(`/api/recurring/${el.dataset.recurringRecord}/record`,{});
          notify("Recurring payment added to transactions");
          window.dispatchEvent(new CustomEvent("spendsmart:data-changed"));
        } else if (el.dataset.recurringToggle) {
          await post(`/api/recurring/${el.dataset.recurringToggle}`,{active:el.dataset.active==="1"},"PATCH");
        } else if (el.dataset.recurringDelete) {
          if (!confirm("Delete this recurring expense?")) return;
          await request(`/api/recurring/${el.dataset.recurringDelete}`,{method:"DELETE"});
        }
        await loadPlanner();
      } catch(err){notify(err.message);}
    });

    document.querySelectorAll('.nav-item[data-section="planner"]').forEach(b => b.addEventListener("click",loadPlanner));
    loadPlanner();
  });
})();