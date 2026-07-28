const KIAN = "http://127.0.0.1:8765";
const chat = document.getElementById("chat");
const input = document.getElementById("input");
const usePage = document.getElementById("usePage");

function addMsg(text, who, route) {
  const hint = chat.querySelector(".hint"); if (hint) hint.remove();
  const d = document.createElement("div");
  d.className = "msg " + who;
  d.innerHTML = (text || "").replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]))
    .replace(/(https?:\/\/[^\s]+)/g, '<a href="$1" target="_blank">$1</a>');
  if (route) { const r = document.createElement("div"); r.className = "route"; r.textContent = "route: " + route; d.appendChild(r); }
  chat.appendChild(d); chat.scrollTop = chat.scrollHeight;
  return d;
}

async function pageContext() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const [r] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => ({ url: location.href, title: document.title, text: document.body.innerText.slice(0, 5000) }),
    });
    return r.result;
  } catch (e) { return null; }
}

async function send() {
  const cmd = input.value.trim();
  if (!cmd) return;
  addMsg(cmd, "you");
  input.value = "";
  const typing = addMsg("…", "kian");
  let text = cmd;
  if (usePage.checked) {
    const ctx = await pageContext();
    if (ctx) text = `${cmd}\n\n[Current page]\nURL: ${ctx.url}\nTitle: ${ctx.title}\n\n${ctx.text}`;
  }
  try {
    const res = await fetch(KIAN + "/ask", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const d = await res.json();
    typing.remove();
    addMsg(d.answer || "(no answer)", "kian", d.route);
  } catch (e) {
    typing.remove();
    addMsg("Can't reach KIAN. Make sure it's running (./run.sh) at 127.0.0.1:8765.", "kian");
    setDot(false);
  }
}

function quick(t) { input.value = t; send(); }
window.quick = quick;

// ── Fill the current page's application form from your KIAN profile (DOM,
// runs in your real browser — no anti-bot block). Never submits.
function _fillInPage(profile) {
  const map = {
    first_name: ["first name", "firstname", "fname", "given name", "given"],
    last_name: ["last name", "lastname", "lname", "surname", "family name"],
    full_name: ["full name", "your name", "legal name", "candidate name"],
    email: ["email", "e-mail"],
    phone: ["phone", "mobile", "telephone", "tel"],
    city: ["city", "town"],
    state: ["state", "province", "region"],
    zip: ["zip", "postal", "postcode"],
    linkedin: ["linkedin"],
    github: ["github"],
    portfolio: ["portfolio", "website"],
  };
  function labelText(el) {
    let t = "";
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t += " " + l.innerText; }
    const p = el.closest("label"); if (p) t += " " + p.innerText;
    return t;
  }
  const filled = [];
  document.querySelectorAll("input, textarea").forEach(el => {
    const type = (el.type || "text").toLowerCase();
    if (["hidden", "submit", "button", "file", "checkbox", "radio", "password", "search"].includes(type)) return;
    if (el.value && el.value.trim()) return; // never overwrite
    const hay = [el.name, el.id, el.placeholder, el.getAttribute("aria-label"), labelText(el)]
      .join(" ").toLowerCase();
    for (const [key, words] of Object.entries(map)) {
      if (!profile[key]) continue;
      if (words.some(w => hay.includes(w))) {
        el.focus();
        el.value = profile[key];
        el.dispatchEvent(new Event("input", { bubbles: true }));
        el.dispatchEvent(new Event("change", { bubbles: true }));
        filled.push(key);
        break;
      }
    }
  });
  return filled;
}

async function fillForm() {
  addMsg("✍ fill this form", "you");
  const typing = addMsg("reading form…", "kian");
  try {
    const profile = await (await fetch(KIAN + "/api/profile")).json();
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const [r] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: _fillInPage, args: [profile],
    });
    const filled = r.result || [];
    typing.remove();
    if (filled.length) {
      addMsg(`Filled ${filled.length} field(s): ${filled.join(", ")}.\n\n` +
        `Review the page, upload your resume (browsers block auto file-upload), and submit yourself. ` +
        `I never submit for you.`, "kian");
      fetch(KIAN + "/api/ext/event", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "filled form", detail: `${tab.url} — ${filled.join(", ")}` }),
      }).catch(() => {});
    } else {
      addMsg("No matching fields found on this page (or they were already filled).", "kian");
    }
  } catch (e) {
    typing.remove();
    addMsg("Couldn't fill: " + e.message, "kian");
  }
}
window.fillForm = fillForm;

function setDot(on) {
  document.getElementById("dot").className = "dot" + (on ? "" : " off");
  document.getElementById("st").textContent = on ? "local" : "offline";
}

async function health() {
  try { const r = await fetch(KIAN + "/health"); setDot((await r.json()).ok); }
  catch { setDot(false); }
}

// ── Wire all events here (MV3 CSP forbids inline onclick=) ──
document.getElementById("sendBtn").addEventListener("click", send);
document.getElementById("qa-fill").addEventListener("click", fillForm);
document.querySelectorAll(".qa[data-cmd]").forEach(el =>
  el.addEventListener("click", () => quick(el.dataset.cmd)));
input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
health();
