import { useEffect, useRef, useState } from "react";
import { api, stream } from "../api";
import { canListen, listen, speak } from "../voice";
import type { Cart, Message, Trace } from "../types";

const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
interface Conversation { id: string; title: string; updated_at: string; preview: string }
const isEmptyConversation = (conversation: Conversation) =>
  conversation.title === "New chat" && !conversation.preview.trim();

function TraceList({ traces }: { traces: Trace[] }) {
  return (
    <details className="trace">
      <summary>{traces.length} tool call{traces.length > 1 ? "s" : ""}: {traces.map((t) => t.name).join(" → ")}</summary>
      <ul>
        {traces.map((t) => (
          <li key={t.id} className={t.ok === false ? "failed" : ""}>
            <code>{t.name}({JSON.stringify(t.args)})</code>
            <div>{t.ok === undefined ? "running…" : `${t.ok ? "✓" : "✗"} ${t.summary} · ${t.ms} ms`}</div>
          </li>
        ))}
      </ul>
    </details>
  );
}

export function Chat({ onCart, onOrderChange }: { onCart: (cart: Cart) => void; onOrderChange: () => void }) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [conversationId, setConversationId] = useState("");
  const [historyReady, setHistoryReady] = useState(false);
  const [historyError, setHistoryError] = useState("");
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [listening, setListening] = useState(false);
  const [voiceReplies, setVoiceReplies] = useState(false);
  const [lang, setLang] = useState("en-IN");
  const [chips, setChips] = useState<{ reason: string; suggestions: string[] }>();
  const end = useRef<HTMLDivElement>(null);
  const stopListening = useRef<() => void>(() => {});
  const blankToKeep = conversations.find((conversation) =>
    conversation.id === conversationId && isEmptyConversation(conversation),
  ) ?? conversations.find(isEmptyConversation);
  const visibleConversations = conversations.filter((conversation) =>
    !isEmptyConversation(conversation) || conversation.id === blankToKeep?.id,
  );

  useEffect(() => { api<{ reason: string; suggestions: string[] }>("/suggestions").then(setChips).catch(() => {}); }, []);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [messages]);

  async function refreshConversations() {
    setConversations(await api<Conversation[]>("/chat/conversations"));
  }

  async function openConversation(id: string) {
    const conversation = await api<{ id: string; messages: Message[] }>(`/chat/conversations/${id}`);
    setConversationId(conversation.id);
    setMessages(conversation.messages);
    setHistoryOpen(false);
  }

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const saved = await api<Conversation[]>("/chat/conversations");
        if (!active) return;
        setConversations(saved);
        if (saved.length) {
          await openConversation(saved[0].id);
        } else {
          const created = await api<{ id: string }>("/chat/conversations", "POST");
          if (active) {
            setConversationId(created.id);
            setConversations([{
              id: created.id, title: "New chat", updated_at: new Date().toISOString(), preview: "",
            }]);
          }
        }
      } catch {
        if (active) setHistoryError("Could not load chat history. Please refresh and try again.");
      } finally {
        if (active) setHistoryReady(true);
      }
    })();
    return () => { active = false; };
  }, []);

  const update = (change: (m: Message) => Message) =>
    setMessages((all) => [...all.slice(0, -1), change(all[all.length - 1])]);

  async function send(text: string) {
    if (!text.trim() || busy || !historyReady) return;
    setBusy(true);
    setInput("");
    setMessages((all) => [...all, { role: "user", text }, { role: "genie", text: "", traces: [] }]);
    let reply = "";
    try {
      let activeConversation = conversationId;
      if (!activeConversation) {
        const created = await api<{ id: string }>("/chat/conversations", "POST");
        activeConversation = created.id;
        setConversationId(activeConversation);
      }
      await stream("/chat", (event) => {
        if (event.type === "token") { reply += event.text; update((m) => ({ ...m, text: m.text + event.text })); }
        else if (event.type === "error") update((m) => ({ ...m, text: event.text }));
        else if (event.type === "notice") update((m) => ({ ...m, notice: event.text }));
        else if (event.type === "tool_call") update((m) => ({ ...m, traces: [...(m.traces ?? []), event] }));
        else if (event.type === "tool_result")
          update((m) => ({ ...m, traces: m.traces?.map((t) => (t.id === event.id ? { ...t, ...event, args: t.args } : t)) }));
        else if (event.type === "preview") update((m) => ({ ...m, preview: event.preview }));
        else if (event.type === "cart") onCart(event.cart);
        else if (event.type === "done") {
          update((m) => ({ ...m, metrics: event.metrics }));
          onOrderChange();
          void refreshConversations().catch(() => setHistoryError("Could not refresh chat history."));
        }
      }, { message: text, conversation_id: activeConversation });
    } catch (e) {
      update((m) => ({ ...m, text: (e as Error).message }));
    }
    if (voiceReplies) speak(reply, lang);
    setBusy(false);
  }

  function toggleMic() {
    if (listening) return stopListening.current();
    setListening(true);
    stopListening.current = listen(lang, (text) => void send(text), () => setListening(false));
  }

  async function reset() {
    setHistoryError("");
    if (conversationId && !messages.length) {
      setHistoryOpen(false);
      return;
    }
    try {
      const created = await api<{ id: string }>("/chat/conversations", "POST");
      setConversationId(created.id);
      setMessages([]);
      setHistoryOpen(false);
      await refreshConversations();
    } catch (e) {
      setHistoryError((e as Error).message);
    }
  }

  return (
    <div className="chat-workspace">
      <aside id="chat-history" className={`chat-history-sidebar${historyOpen ? " open" : ""}`} aria-label="Chat history">
        <div className="chat-history-heading">
          <h2>Chats</h2>
          <button className="history-close" onClick={() => setHistoryOpen(false)} aria-label="Close chat history">×</button>
        </div>
        <button className="new-chat" onClick={() => void reset()} disabled={busy || !historyReady}>＋ New chat</button>
        {historyError && <p className="error">{historyError}</p>}
        <div className="chat-history-list">
          {visibleConversations.map((conversation) => (
            <button
              key={conversation.id}
              className={conversation.id === conversationId ? "on" : ""}
              disabled={busy}
              onClick={() => {
                setHistoryError("");
                void openConversation(conversation.id).catch((e) => setHistoryError((e as Error).message));
              }}
              title={conversation.preview}
            >
              {conversation.title}
            </button>
          ))}
        </div>
      </aside>
      <section className="chat">
        <button
          className="history-toggle"
          aria-expanded={historyOpen}
          aria-controls="chat-history"
          onClick={() => setHistoryOpen((open) => !open)}
        >
          ☰ Chat history
        </button>
        <div className="messages">
          {!messages.length && (
            <div className="empty">
              <h2>What are you craving?</h2>
              <p>Try “something spicy under ₹300 in 30 minutes, no peanuts”.</p>
            </div>
          )}
          {messages.map((m, i) => (
            <article key={i} className={m.role}>
              {m.notice && <p className="notice">{m.notice}</p>}
              {!!m.traces?.length && <TraceList traces={m.traces} />}
              <div className="bubble">{m.text || "…"}</div>
              {m.preview && i === messages.length - 1 && (
                <div className="card preview">
                  <strong>Confirm your order · {m.preview.cart.restaurant_name}</strong>
                  {m.preview.cart.items.map((l) => <div className="row" key={l.dish_id + l.added_by}><span>{l.quantity} × {l.name}</span><span>{rupees(l.line_total)}</span></div>)}
                  <div className="row total"><span>Total · {m.preview.cart.eta_minutes} min</span><span>{rupees(m.preview.cart.total)}</span></div>
                  {m.preview.warnings.map((w) => <p className="notice" key={w}>{w}</p>)}
                  <div className="actions">
                    <button className="primary" disabled={busy} onClick={() => send("yes")}>Yes, place it</button>
                    <button disabled={busy} onClick={() => send("no")}>Not now</button>
                  </div>
                </div>
              )}
              {m.metrics && <small>{m.metrics.mode} · {m.metrics.tool_calls} calls · {m.metrics.latency_ms} ms · ${m.metrics.cost_usd.toFixed(5)}</small>}
            </article>
          ))}
          <div ref={end} />
        </div>
        {chips && (
          <div className="chips">
            <span>{chips.reason}:</span>
            {[...chips.suggestions, "My usual"].map((c) => <button key={c} disabled={busy || !historyReady} onClick={() => send(c)}>{c}</button>)}
          </div>
        )}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(input); }}>
          {canListen && <button type="button" className={listening ? "live" : ""} onClick={toggleMic} disabled={busy || !historyReady} title="Speak your order" aria-label="Speak your order">🎤</button>}
          <input lang={lang} value={input} onChange={(e) => setInput(e.target.value)}
            placeholder={lang === "hi-IN" ? "हिंदी में लिखें या बोलें…" : "Type in English or Hinglish…"} aria-label="Message" />
          <button className="primary" disabled={busy || !historyReady || !input.trim()}>Send</button>
        </form>
        <div className="options">
          <label><input type="checkbox" checked={voiceReplies} onChange={(e) => setVoiceReplies(e.target.checked)} /> Speak replies</label>
          <label>Voice language
            <select value={lang} onChange={(e) => setLang(e.target.value)}><option value="en-IN">English (India)</option><option value="hi-IN">Hindi</option></select>
          </label>
        </div>
      </section>
    </div>
  );
}
