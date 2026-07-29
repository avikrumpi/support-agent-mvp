/*
 * Vanilla JS on purpose: this page is a thin demo client for the API, not a
 * product surface that needs component state management. The React page
 * (flow.html) is where a framework earns its keep, because that page has
 * real polling/derived-state logic.
 */
(() => {
  const chatWindow = document.getElementById("chatWindow");
  const input = document.getElementById("messageInput");
  const sendBtn = document.getElementById("sendBtn");
  const micBtn = document.getElementById("micBtn");
  const accountSelect = document.getElementById("accountSelect");

  let conversationId = null;
  let mediaRecorder = null;
  let audioChunks = [];

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function renderMessage({ role, content, trace, escalated }) {
    const wrap = el("div", `msg ${role}${escalated ? " escalated" : ""}`);
    const bubble = el("div", "bubble", content);
    wrap.appendChild(bubble);

    if (role === "assistant" && trace) {
      const metaRow = el("div", "meta-row");
      metaRow.appendChild(el("span", "tag", trace.intent));
      metaRow.appendChild(el("span", "tag", `${trace.latency_ms}ms`));
      metaRow.appendChild(el("span", "tag", trace.model_provider || "n/a"));
      if (escalated) metaRow.appendChild(el("span", "tag escalated", "escalated"));

      const toggle = el("button", "trace-toggle", "why this reply? ▾");
      const tracePanel = el("div", "trace-panel");
      tracePanel.style.display = "none";
      tracePanel.innerHTML = `
        <div><span class="k">intent:</span> ${trace.intent} (confidence ${trace.intent_confidence})</div>
        <div><span class="k">detected language:</span> ${trace.detected_language}</div>
        <div><span class="k">crm context used:</span> ${
          trace.crm_context_used.length
            ? trace.crm_context_used.map((c) => `${c.source} -- ${c.detail}`).join("; ")
            : "none"
        }</div>
        <div><span class="k">escalated:</span> ${trace.escalation_triggered} ${
          trace.escalation_reason ? `(${trace.escalation_reason})` : ""
        }</div>
        <div><span class="k">model:</span> ${trace.model_provider} / ${trace.model_name}</div>
        <div><span class="k">tokens:</span> in=${trace.prompt_tokens ?? "n/a"} out=${trace.completion_tokens ?? "n/a"}</div>
        <div style="margin-top:6px;"><a href="/flow.html?trace=${trace.trace_id}" target="_blank" style="color:var(--accent-flow);text-decoration:none;">
          see full agent-by-agent trace (latency, cost, MCP calls) →
        </a></div>
      `;
      toggle.addEventListener("click", () => {
        const showing = tracePanel.style.display !== "none";
        tracePanel.style.display = showing ? "none" : "block";
        toggle.textContent = showing ? "why this reply? ▾" : "why this reply? ▴";
      });

      wrap.appendChild(metaRow);
      wrap.appendChild(toggle);
      wrap.appendChild(tracePanel);
    }

    chatWindow.appendChild(wrap);
    chatWindow.scrollTop = chatWindow.scrollHeight;
  }

  async function sendMessage(text) {
    if (!text.trim()) return;
    renderMessage({ role: "user", content: text });
    input.value = "";
    sendBtn.disabled = true;

    const thinking = el("div", "msg assistant");
    thinking.appendChild(el("div", "bubble", "..."));
    chatWindow.appendChild(thinking);
    chatWindow.scrollTop = chatWindow.scrollHeight;

    try {
      const resp = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: conversationId,
          message: text,
          customer_email: accountSelect.value || null,
        }),
      });
      if (!resp.ok) throw new Error(`API error ${resp.status}`);
      const data = await resp.json();
      conversationId = data.conversation_id;

      thinking.remove();
      renderMessage({
        role: "assistant",
        content: data.reply,
        trace: data.trace,
        escalated: data.escalated,
      });
    } catch (err) {
      thinking.remove();
      renderMessage({
        role: "assistant",
        content: "Sorry -- I couldn't reach the support agent service. Please try again.",
      });
      console.error(err);
    } finally {
      sendBtn.disabled = false;
    }
  }

  sendBtn.addEventListener("click", () => sendMessage(input.value));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendMessage(input.value);
  });

  // --- voice input -----------------------------------------------------
  micBtn.addEventListener("click", async () => {
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaRecorder = new MediaRecorder(stream);
      audioChunks = [];
      mediaRecorder.ondataavailable = (e) => audioChunks.push(e.data);
      mediaRecorder.onstop = async () => {
        micBtn.classList.remove("recording");
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(audioChunks, { type: "audio/webm" });
        const form = new FormData();
        form.append("file", blob, "voice-message.webm");

        input.placeholder = "Transcribing...";
        try {
          const resp = await fetch("/api/voice/transcribe", { method: "POST", body: form });
          const data = await resp.json();
          input.value = data.text;
          input.placeholder = "Ask about an order, a charge, or anything else...";
          input.focus();
        } catch (err) {
          input.placeholder = "Transcription failed -- type your message instead.";
          console.error(err);
        }
      };
      mediaRecorder.start();
      micBtn.classList.add("recording");
    } catch (err) {
      alert("Microphone access is needed for voice input.");
      console.error(err);
    }
  });

  // Greeting
  renderMessage({
    role: "assistant",
    content:
      "Hi! I'm the support assistant. Ask me about an order, a charge, or anything else -- " +
      "pick a demo account above so I can look up real order data.",
  });
})();
