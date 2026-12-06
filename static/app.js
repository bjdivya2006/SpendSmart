const $ = (id) => document.getElementById(id);
let DATA = null;

const CATEGORIES = [
  ["food", "Food & Dining", "🍱"], ["travel", "Travel", "🚌"], ["college", "College", "🎓"],
  ["groceries", "Groceries", "🛒"], ["shopping", "Shopping", "🛍️"], ["health", "Health", "💊"],
  ["entertainment", "Entertainment", "🎬"], ["subscriptions", "Subscriptions", "📱"],
  ["fitness", "Fitness", "🏋️"], ["other", "Other", "📦"]
];

window.addEventListener("DOMContentLoaded", () => {
  const today = new Date();
  $("todayText").textContent = today.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
  $("date").value = toISODate(today);
  $("historyDay").value = toISODate(today);
  $("historyMonth").value = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}`;
  populateControls(today);
  bindEvents();
  loadDashboard();
});

function populateControls(today) {
  $("category").innerHTML = CATEGORIES.map(c => `<option value="${c[0]}">${c[2]} ${c[1]}</option>`).join("");
  $("filterCategory").innerHTML = '<option value="all">All categories</option>' + CATEGORIES.map(c => `<option value="${c[0]}">${c[2]} ${c[1]}</option>`).join("");
  $("historyYear").value = today.getFullYear();
  updateHistoryControls();
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => showSection(button.dataset.section)));
  document.querySelectorAll("[data-section-target]").forEach(button => button.addEventListener("click", () => showSection(button.dataset.sectionTarget)));
  $("addTopBtn").addEventListener("click", openExpense);
  $("addPageBtn").addEventListener("click", openExpense);
  $("budgetBtn").addEventListener("click", openBudget);
  $("budgetBtn2").addEventListener("click", openBudget);
  $("expenseForm").addEventListener("submit", saveExpense);
  $("budgetForm").addEventListener("submit", saveBudget);
  $("demoBtn").addEventListener("click", demoData);
  $("resetBtn").addEventListener("click", resetData);
  $("category").addEventListener("change", toggleOtherName);
  $("searchInput").addEventListener("input", renderTransactions);
  $("filterCategory").addEventListener("change", renderTransactions);
  $("menuBtn").addEventListener("click", () => $("sidebar").classList.toggle("open"));
  $("historyPeriod").addEventListener("change", () => { updateHistoryControls(); loadHistory(); });
  ["historyDay", "historyMonth", "historyYear"].forEach(id => $(id).addEventListener("change", loadHistory));
  document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", closeModals));
  document.querySelectorAll(".modal-backdrop").forEach(modal => modal.addEventListener("click", event => { if (event.target === modal) closeModals(); }));
  document.addEventListener("keydown", event => { if (event.key === "Escape") closeModals(); });
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  let payload = {};
  try { payload = await response.json(); } catch (_) { payload = {}; }
  if (response.status === 401) { window.location.href = "/login"; throw new Error("Please sign in again."); }
  if (!response.ok) throw new Error(payload.error || "Something went wrong.");
  return payload;
}

async function loadDashboard() {
  try {
    DATA = await api("/api/summary");
    renderDashboard();
    await loadSavedOtherNames();
  } catch (error) {
    toast(error.message);
    console.error(error);
  }
}

function renderDashboard() {
  if (!DATA) return;
  const d = DATA;

  $("budgetValue").textContent = money(d.budget);
  $("spentValue").textContent = money(d.spent);
  $("remainingValue").textContent = money(d.remaining);
  $("healthValue").textContent = `${d.health}/100`;
  $("spentHint").textContent = `${d.spent_pct}% of budget`;
  $("remainingHint").textContent = d.remaining >= 0 ? "Available to spend" : "Budget exceeded";
  $("healthHint").textContent = d.health >= 80 ? "Excellent control" : d.health >= 60 ? "Needs attention" : "Review spending";
  $("budgetHint").textContent = d.budget ? "Your monthly target" : "Set your target";
  $("budgetInput").value = d.budget || "";

  renderRing(d);
  renderTrend(d.trend);
  renderCategoryBars(d.by_category, $("categoryChart"));
  renderInsight(d);
  renderRecent(d.recent);
  renderTransactions();
  renderAnalytics(d);
}

function renderRing(d) {
  const percent = Math.min(100, Math.max(0, d.spent_pct));
  $("budgetPercent").textContent = `${d.spent_pct}%`;
  $("ringValue").textContent = `${d.spent_pct}%`;
  $("ringSpent").textContent = money(d.spent);
  $("ringRemaining").textContent = money(d.remaining);
  const degrees = percent * 3.6;
  const color = d.remaining < 0 ? "#ef4444" : "#635bff";
  $("progressRing").style.background = `conic-gradient(${color} ${degrees}deg,#edf0f7 ${degrees}deg)`;
}

function renderTrend(points) {
  const element = $("trendChart");
  if (!points || !points.length) {
    element.innerHTML = '<div class="empty">No spending data yet.</div>';
    return;
  }

  const width = 760, height = 220, pad = 30;
  const maxValue = Math.max(...points.map(point => point.amount), 1);
  const x = index => pad + index * (width - pad * 2) / Math.max(points.length - 1, 1);
  const y = value => height - pad - (value / maxValue) * (height - pad * 2);
  const line = points.map((point, index) => `${x(index)},${y(point.amount)}`).join(" ");
  const area = `${pad},${height-pad} ${line} ${x(points.length-1)},${height-pad}`;

  const grid = [0, .5, 1].map(value =>
    `<line class="grid-line" x1="${pad}" x2="${width-pad}" y1="${y(maxValue*value)}" y2="${y(maxValue*value)}"/>`
  ).join("");

  const dots = points.map((point, index) =>
    `<circle class="trend-dot" cx="${x(index)}" cy="${y(point.amount)}" r="3"><title>${point.label}: ${money(point.amount)}</title></circle>`
  ).join("");

  const labels = points.map((point, index) =>
    index % 2 === 0 ? `<text class="axis-label" x="${x(index)}" y="${height-2}" text-anchor="middle">${escapeHtml(point.label.split(" ")[0])}</text>` : ""
  ).join("");

  element.innerHTML = `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">${grid}<polygon class="trend-area" points="${area}"/><polyline class="trend-line" points="${line}"/>${dots}${labels}</svg>`;
}

function renderCategoryBars(categories, target) {
  const visible = (categories || []).filter(category => category.amount > 0).slice(0, 7);
  const max = Math.max(...visible.map(category => category.amount), 1);

  target.innerHTML = visible.length ? visible.map(category => `
    <div class="cat-row">
      <div class="cat-name">${category.icon} ${escapeHtml(category.name)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${category.amount / max * 100}%"></div></div>
      <div class="cat-amount">${money(category.amount)}</div>
    </div>
  `).join("") : '<div class="empty">No expenses this month. Add your first expense.</div>';
}

function renderInsight(d) {
  let title, body;

  if (!d.budget) {
    title = "Start with a monthly budget.";
    body = "Set a realistic target and SpendSmart will calculate your remaining balance automatically.";
  } else if (d.spent === 0) {
    title = "Great start!";
    body = "No spending has been recorded this month. Add expenses as they happen.";
  } else if (d.remaining < 0) {
    title = "Your budget has been crossed.";
    body = `You are ${money(Math.abs(d.remaining))} over your plan. Review your top category and reduce non-essential spending.`;
  } else if (d.spent_pct >= 80) {
    title = "You are getting close to your limit.";
    body = `${d.spent_pct}% of the budget is already used. Protect the remaining ${money(d.remaining)}.`;
  } else {
    title = "You are on a healthy track.";
    body = `You have ${money(d.remaining)} left. Consider saving part of the balance.`;
  }

  $("insightBox").innerHTML = `<strong>${title}</strong><br>${body}`;
}

function transactionRow(transaction, includeDelete = true) {
  const title = transaction.display_name || transaction.category_name;
  const note = transaction.note ? ` · ${transaction.note}` : "";
  const dateLabel = formatDate(transaction.tx_date);

  return `<div class="tx-row">
    <div class="tx-icon">${transaction.icon || "📦"}</div>
    <div>
      <div class="tx-title">${escapeHtml(title)}</div>
      <div class="tx-meta">${escapeHtml(transaction.category_name || "Other")} · ${dateLabel}${escapeHtml(note)}</div>
    </div>
    <div class="tx-amount">${money(transaction.amount)}</div>
    ${includeDelete ? `<button class="delete-btn" data-id="${transaction.id}" title="Delete expense">×</button>` : ""}
  </div>`;
}

function renderRecent(transactions) {
  $("recentList").innerHTML = transactions.length
    ? transactions.map(item => transactionRow(item)).join("")
    : '<div class="empty">No transactions yet. Add one to see it here.</div>';

  hookDeleteButtons();
}

function renderTransactions() {
  if (!DATA) return;

  const query = $("searchInput").value.toLowerCase().trim();
  const category = $("filterCategory").value;

  const visible = DATA.recent.filter(item => {
    const text = `${item.display_name} ${item.category_name} ${item.note}`.toLowerCase();
    return (category === "all" || item.category === category) && (!query || text.includes(query));
  });

  $("allTransactions").innerHTML = visible.length
    ? visible.map(item => transactionRow(item)).join("")
    : '<div class="empty">No matching transactions. Use History to explore older records.</div>';

  hookDeleteButtons();
}

function hookDeleteButtons() {
  document.querySelectorAll(".delete-btn").forEach(button => {
    button.onclick = () => deleteTransaction(button.dataset.id);
  });
}

function renderAnalytics(d) {
  const total = d.spent || 1;
  const categories = (d.by_category || []).filter(category => category.amount > 0);

  $("analyticsCategories").innerHTML = categories.length ? categories.map(category => `
    <div class="analytics-cat">
      <div class="analytics-cat-head">
        <span>${category.icon} ${escapeHtml(category.name)}</span>
        <b>${money(category.amount)} · ${(category.amount / total * 100).toFixed(1)}%</b>
      </div>
      <div class="bar-track" style="margin-top:8px">
        <div class="bar-fill" style="width:${category.amount / total * 100}%"></div>
      </div>
    </div>
  `).join("") : '<div class="empty">No category data yet.</div>';

  const top = d.top_category ? `${d.top_category.icon} ${d.top_category.name}` : "—";
  const average = d.transaction_count ? d.spent / d.transaction_count : 0;

  $("metrics").innerHTML = `
    <div class="metric"><span>Transactions this month</span><b>${d.transaction_count}</b></div>
    <div class="metric"><span>Top category</span><b>${escapeHtml(top)}</b></div>
    <div class="metric"><span>Average per transaction</span><b>${money(average)}</b></div>
    <div class="metric"><span>Budget usage</span><b>${d.spent_pct}%</b></div>
    <div class="metric"><span>Remaining balance</span><b>${money(d.remaining)}</b></div>`;
}

function updateHistoryControls() {
  const period = $("historyPeriod").value;
  $("dayFilterWrap").hidden = period !== "day";
  $("monthFilterWrap").hidden = period !== "month";
  $("yearFilterWrap").hidden = period !== "year";

  const title = { day: "Daily", month: "Monthly", year: "Yearly", all: "All-time" }[period];
  $("historyHeading").textContent = `${title} transactions`;
}

async function loadHistory() {
  const period = $("historyPeriod").value;
  const params = new URLSearchParams({ period });

  if (period === "day") params.set("date", $("historyDay").value);
  if (period === "month") params.set("month", $("historyMonth").value);
  if (period === "year") params.set("year", $("historyYear").value);

  try {
    const result = await api(`/api/transactions?${params.toString()}`);

    $("historyTotal").textContent = money(result.total);
    $("historyCount").textContent = result.count;
    $("historyLabel").textContent = result.label;
    $("historyRowsCount").textContent = `${result.count} record${result.count === 1 ? "" : "s"}`;

    $("historyCategories").innerHTML = result.by_category.length ? result.by_category.map(category => `
      <div class="history-category-row">
        <span>${category.icon} ${escapeHtml(category.name)}</span>
        <div class="bar-track">
          <div class="bar-fill" style="width:${category.amount / (result.total || 1) * 100}%"></div>
        </div>
        <b style="text-align:right;font-size:11px">${money(category.amount)}</b>
      </div>
    `).join("") : '<div class="empty">No expenses in this period.</div>';

    $("historyList").innerHTML = result.transactions.length
      ? result.transactions.map(item => transactionRow(item, true)).join("")
      : '<div class="empty">No transactions found for this period.</div>';

    hookDeleteButtons();
  } catch (error) {
    toast(error.message);
  }
}

async function loadSavedOtherNames() {
  try {
    const result = await api("/api/custom-names");
    const names = result.names || [];

    $("otherNameSuggestions").innerHTML = names.map(name =>
      `<option value="${escapeHtml(name)}"></option>`
    ).join("");

    $("savedOtherNames").innerHTML = names.length
      ? names.map(name => `<span class="name-chip">📦 ${escapeHtml(name)}</span>`).join("")
      : '<span class="tx-meta">Your saved Other expense names will appear here.</span>';
  } catch (error) {
    console.error(error);
  }
}

function toggleOtherName() {
  const isOther = $("category").value === "other";
  $("otherNameWrap").hidden = !isOther;
  $("otherName").required = isOther;

  if (!isOther) $("otherName").value = "";
  if (isOther) $("otherName").focus();
}

async function saveExpense(event) {
  event.preventDefault();

  const payload = {
    amount: $("amount").value,
    category: $("category").value,
    date: $("date").value,
    note: $("note").value,
    other_name: $("otherName").value.trim()
  };

  try {
    const result = await api("/api/transactions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });

    DATA = result.summary;
    closeModals();
    $("expenseForm").reset();
    $("date").value = toISODate(new Date());
    $("otherNameWrap").hidden = true;
    $("otherName").required = false;

    renderDashboard();
    await loadSavedOtherNames();

    if ($("history").classList.contains("active-section")) loadHistory();
    toast("Expense added ✓");
  } catch (error) {
    toast(error.message);
  }
}

async function saveBudget(event) {
  event.preventDefault();

  try {
    const result = await api("/api/budget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ budget: $("budgetInput").value })
    });

    DATA = result.summary;
    closeModals();
    renderDashboard();
    toast("Budget updated ✓");
  } catch (error) {
    toast(error.message);
  }
}

async function deleteTransaction(id) {
  if (!confirm("Delete this expense?")) return;

  try {
    const result = await api(`/api/transactions/${id}`, { method: "DELETE" });
    DATA = result.summary;
    renderDashboard();

    if ($("history").classList.contains("active-section")) loadHistory();
    toast("Expense deleted");
  } catch (error) {
    toast(error.message);
  }
}

async function demoData() {
  if (!confirm("Load sample transactions across the last 12 months? This works only when your account has no saved transactions.")) return;

  try {
    const result = await api("/api/demo", { method: "POST" });
    DATA = result.summary;
    renderDashboard();
    await loadSavedOtherNames();

    if ($("history").classList.contains("active-section")) loadHistory();
    toast("Demo data loaded ✨");
  } catch (error) {
    toast(error.message);
  }
}

async function resetData() {
  if (!confirm("Reset all your transactions, saved Other names and monthly budget? This cannot be undone.")) return;

  try {
    const result = await api("/api/reset", { method: "POST" });
    DATA = result.summary;
    renderDashboard();
    await loadSavedOtherNames();

    if ($("history").classList.contains("active-section")) loadHistory();
    toast("Your data has been reset");
  } catch (error) {
    toast(error.message);
  }
}

function showSection(name) {
  document.querySelectorAll(".page-section").forEach(section => section.classList.remove("active-section"));
  $(name).classList.add("active-section");

  document.querySelectorAll(".nav-item").forEach(button =>
    button.classList.toggle("active", button.dataset.section === name)
  );

  $("pageTitle").textContent = ({
    dashboard: "Student Budget Dashboard",
    transactions: "Transactions",
    history: "Transaction History",
    analytics: "Analytics",
    planner: "Student Money Tools"
  })[name];

  $("sidebar").classList.remove("open");
  window.scrollTo({ top: 0, behavior: "smooth" });

  if (name === "history") loadHistory();
  if (name === "analytics") loadSavedOtherNames();
}

function openExpense() {
  $("expenseModal").classList.add("show");
  loadSavedOtherNames();
  setTimeout(() => $("amount").focus(), 50);
}

function openBudget() {
  $("budgetInput").value = DATA?.budget || "";
  $("budgetModal").classList.add("show");
  setTimeout(() => $("budgetInput").focus(), 50);
}

function closeModals() {
  document.querySelectorAll(".modal-backdrop").forEach(modal => modal.classList.remove("show"));
}

function money(value) {
  return "₹" + Number(value || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });
}

function formatDate(value) {
  return new Date(`${value}T00:00:00`).toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric"
  });
}

function toISODate(value) {
  const year = value.getFullYear();
  const month = String(value.getMonth() + 1).padStart(2, "0");
  const day = String(value.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, character => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;"
  })[character]);
}

function toast(message) {
  const element = $("toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(window.toastTimer);
  window.toastTimer = setTimeout(() => element.classList.remove("show"), 2400);
}

// Refresh the dashboard after recurring payments or imported expenses are recorded.
window.addEventListener("spendsmart:data-changed", loadDashboard);