import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, fileUrl } from "../api";
import { zoomProps } from "../lib/zoom";
import AutofixButton from "../components/AutofixButton";
import ProposalCard from "../components/ProposalCard";
import useTypesets from "../lib/useTypesets";
import CanvasEditor from "../components/CanvasEditor";

const POLL_MS = 1500;
const SUGGESTIONS = [
  "Make a flyer for our summer challenge",
  "Infographic: our product by the numbers",
  "Show me the brand's logos and icons",
  "What are the brand rules?",
];

/** Brand chat: one conversation to ingest, generate and edit. */
export default function ChatPage() {
  const { brandId, chatId } = useParams();
  const navigate = useNavigate();
  const [chats, setChats] = useState([]);
  const [messages, setMessages] = useState([]);
  const [context, setContext] = useState({});
  const [error, setError] = useState("");
  const total = useRef(0);

  const refreshList = useCallback(() => api.chats(brandId).then(setChats).catch(() => {}), [brandId]);

  // land on the latest chat (or a new one)
  useEffect(() => {
    if (chatId) return;
    api.chats(brandId)
      .then((list) => (list.length ? list[0] : api.newChat(brandId)))
      .then((c) => navigate(`/b/${brandId}/chat/${c.id}`, { replace: true }))
      .catch((e) => setError(String(e.message || e)));
  }, [brandId, chatId, navigate]);

  useEffect(() => {
    refreshList();
  }, [refreshList, chatId]);

  // poll the thread for new messages (pipeline steps arrive on their own)
  useEffect(() => {
    if (!chatId) return undefined;
    setMessages([]);
    setContext({});
    let alive = true;
    let last = "";
    // the whole thread each tick: finished runs update earlier cards (draft, pick)
    const tick = () =>
      api.chat(brandId, chatId, 0)
        .then((c) => {
          const sig = JSON.stringify([c.total, c.context, c.messages[c.messages.length - 1]?.id, c.messages.map((m) => `${m.draft || ""}|${m.status || ""}`)]);
          if (!alive || sig === last) return;
          last = sig;
          setMessages(c.messages);
          setContext(c.context || {});
        })
        .catch((e) => alive && setError(String(e.message || e)));
    tick();
    const t = setInterval(tick, POLL_MS);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [brandId, chatId]);

  const newChat = () => api.newChat(brandId).then((c) => navigate(`/b/${brandId}/chat/${c.id}`));

  return (
    <div className="chat-shell">
      <aside className="chat-side">
        <div className="chat-brand">{brandId}</div>
        <BrandTypeset brandId={brandId} />
        <button className="chat-new" onClick={newChat}>+ New chat</button>
        <nav className="chat-list">
          {chats.map((c) => (
            <Link key={c.id} to={`/b/${brandId}/chat/${c.id}`} className={c.id === chatId ? "on" : ""}>
              {c.title || "New chat"}
            </Link>
          ))}
        </nav>
        <Link className="chat-classic" to={`/b/${brandId}`}>Classic studio →</Link>
      </aside>
      <section className="chat-main">
        <Thread messages={messages} context={context} onFocus={(jobId, draft) =>
          api.chatFocus(brandId, chatId, jobId, draft).then(() => setContext({ job_id: jobId, draft }))} />
        {error && <div className="chat-error">{error}</div>}
        {chatId && <Composer brandId={brandId} chatId={chatId} empty={!messages.length} onSent={refreshList} focused={context.draft} />}
      </section>
    </div>
  );
}

/** The brand's default typography; each proposal can still pick another. */
function BrandTypeset({ brandId }) {
  const typesets = useTypesets();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    api.brand(brandId).then((b) => setValue(b.typeset || "brand")).catch(() => setValue("brand"));
  }, [brandId]);
  const change = (next) => {
    setValue(next);
    setError("");
    api.setBrandTypeset(brandId, next).catch((e) => setError(e instanceof Error ? e.message : "not saved"));
  };
  return (
    <label className="chat-typeset">
      Typography
      <select value={value} onChange={(e) => change(e.target.value)}>
        {typesets.map((t) => <option key={t.id} value={t.id} title={t.about}>{t.label}</option>)}
      </select>
      {error && <span className="chat-error">{error}</span>}
    </label>
  );
}

function Thread({ messages, context = {}, onFocus }) {
  const { brandId, chatId } = useParams();
  const end = useRef(null);
  useEffect(() => {
    // braces matter: scrollIntoView returns a Promise in newer browsers, and
    // React would call a returned value as the effect's clean-up
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length]);
  const last = messages[messages.length - 1];
  const thinking = last && last.role === "user";
  return (
    <div className="chat-thread">
      <div className="chat-col">
        {!messages.length && (
          <div className="chat-hello">
            <h2>What should we make?</h2>
            <p>Describe a flyer, ad or infographic. Drop brand files with the clip to add them to the kit.</p>
          </div>
        )}
        {(() => {
          const shown = groupSteps(messages);
          // the design being edited opens its layers
          const current = [...shown].reverse().find((m) => m.draft && m.draft === context.draft && m.job_id === context.job_id)?.id;
          return shown.map((m) =>
            m.kind === "proposal" ? (
              <ProposalCard key={m.id} m={m} brandId={brandId} chatId={chatId} />
            ) : m.role === "run" ? (
              <RunCard key={m.id} run={m} context={context} onFocus={onFocus} />
            ) : (
              <Message key={m.id} m={m} startOpen={m.id === current}
                       focused={!!m.draft && m.draft === context.draft && m.job_id === context.job_id} onFocus={onFocus} />
            )
          );
        })()}
        {thinking && <div className="chat-thinking"><span /><span /><span /></div>}
        <div ref={end} />
      </div>
    </div>
  );
}

/** The layered result inside the chat: background and every piece separate,
 *  editable, exportable (flat PNG, background alone, layers manifest). */
function InlineEditor({ brandId, jobId, draft }) {
  const [job, setJob] = useState(null);
  const [manifest, setManifest] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    Promise.all([api.job(brandId, jobId), api.manifest(brandId, jobId, draft)])
      .then(([j, m]) => {
        setJob(j);
        setManifest(m);
      })
      .catch((e) => setErr(String(e.message || e)));
  }, [brandId, jobId, draft]);
  const layers = manifest?.layers || [];
  const bg = layers.find((l) => l.role === "background" || l.role === "design");
  const pieces = layers.filter((l) => l !== bg);
  return (
    <div className="inline-editor">
      <div className="inline-bar">
        <span>
          {manifest ? `${pieces.length} live layers on a separate background` : err || "Loading layers…"}
        </span>
        {bg?.src && (
          <a href={fileUrl(bg.src)} download={`${draft}-background.png`} className="step-open">Background PNG</a>
        )}
      </div>
      {manifest && (
        <div className="inline-canvas">
          <CanvasEditor job={job} manifest={manifest} variantId={job?.selected} />
        </div>
      )}
    </div>
  );
}

// the three steps under each final image, in the order they are made
const STEP_SLOTS = [
  ["assets", "brand assets", "The brand elements picked for this concept."],
  ["layout", "layout", "The design set on the grid: real text, assets and shapes, before any painting."],
  ["background", "background", "The painted background on its own: a separate layer, every piece sits on top of it."],
];

// the steps in the order this variant was made: background-first paints the
// scene before the layout is set on it; layout-first does the reverse
function stepsFor(trajectory, images = []) {
  const [assets, layout, background] = STEP_SLOTS;
  if (trajectory === "bg") return [assets, background, layout];
  // the guide shows only when the image model got one instead of the layout
  return images.some((x) => x.slot === "guide") ? [assets, layout, GUIDE_SLOT, background] : [assets, layout, background];
}

const GUIDE_SLOT = ["guide", "painter's guide", "what the image model saw: soft hazes where copy goes, shadows where art rests"];

/** The creative plan behind one variant: the story, the strategy, the colours. */
function PlanNote({ plan }) {
  if (!plan?.image_plan) return null;
  return (
    <details className="run-plan">
      <summary>plan</summary>
      {plan.insight && <p><b>insight</b> {plan.insight}</p>}
      {plan.trend && <p><b>style</b> {plan.trend}</p>}
      <p>{plan.image_plan}</p>
      {!!plan.palette?.length && (
        <div className="swatches">{plan.palette.map((c) => <span key={c} title={c} style={{ background: c }} />)}</div>
      )}
    </details>
  );
}

/** One cell per run: every variant of a job side by side — the final image
 *  large (winner tagged in its corner), the steps that made it small beneath,
 *  and Edit opening that variant's layers inside the same cell. */
function useNow(active) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!active) return undefined;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

function clock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function RunCard({ run, context, onFocus }) {
  const { brandId, chatId } = useParams();
  const [openDraft, setOpenDraft] = useState(null);
  const live = run.variants.some((v) => !v.draft && v.status !== "failed");
  const now = useNow(live);
  const started = Math.min(...run.variants.map((v) => v.ts || Infinity));
  const focused = context.job_id === run.job_id ? context.draft : null;
  return (
    <div className={`msg step run${openDraft ? " wide" : ""}`}>
      <div className="step-head">
        <span className="step-kind">{run.variants.length} variant{run.variants.length > 1 ? "s" : ""}</span>
        {live && Number.isFinite(started) && <span className="run-clock">{clock(now / 1000 - started)}</span>}
        {!!(run.notes?.length || run.variants[0]?.notes?.length) && (
          <details className="step-notes inline">
            <summary>concepts</summary>
            <ul>{(run.notes?.length ? run.notes : run.variants[0].notes).map((n, i) => <li key={i}>{n}</li>)}</ul>
          </details>
        )}
      </div>
      <div className="run-grid">
        {run.variants.map((v) => (
          <div key={v.id} className={`run-col${focused === v.draft ? " on" : ""}`}>
            <div className="run-final">
              {v.final ? (
                <img src={fileUrl(v.final)} alt={v.text} {...zoomProps(fileUrl(v.final), `${v.variant} · ${v.text}`)} />
              ) : (
                <div className={`slot-wait big${v.status === "failed" ? " failed" : ""}`}>
                  <span>{v.status === "failed" ? "this variant failed" : `${v.status || "planning"}…`}</span>
                </div>
              )}
              {v.pick && <span className="corner-tag">★ winner</span>}
              {focused === v.draft && <span className="corner-tag editing">editing</span>}
            </div>
            <div className="run-title">
              <b>{v.variant}</b> {v.text}
              {v.trajectory && <span className={`traj ${v.trajectory}`}>{v.trajectory === "bg" ? "background-first" : "layout-first"}</span>}
            </div>
            <PlanNote plan={v.plan} />
            <div className="run-steps">
              {stepsFor(v.trajectory, v.images).map(([slot, label, help]) => {
                let im = (v.images || []).find((x) => x.slot === slot || x.caption === label);
                if (!im && slot === "background" && v.final) {
                  // cards from before this slot existed: the layer sits next to the final
                  im = { path: v.final.replace(/_design\.png$/, "_bg.png") };
                }
                return (
                  <figure key={slot} title={help}>
                    {im ? (
                      <img src={fileUrl(im.path)} alt={label} {...zoomProps(fileUrl(im.path), `${v.variant} · ${label} — ${help}`)} />
                    ) : (
                      <div className="slot-wait" />
                    )}
                    <figcaption>{label}</figcaption>
                  </figure>
                );
              })}
            </div>
            {v.draft ? (
              <div className="run-actions">
                <button className={`run-edit${openDraft === v.draft ? " on" : ""}`}
                        onClick={() => {
                          if (openDraft !== v.draft) onFocus(run.job_id, v.draft);
                          setOpenDraft((d) => (d === v.draft ? null : v.draft));
                        }}>
                  {openDraft === v.draft ? "Close editor" : "Edit layers"}
                </button>
                <AutofixButton brandId={brandId} jobId={run.job_id} draft={v.draft} chatId={chatId} />
              </div>
            ) : (
              <span className="run-wait">{v.status === "ready" ? `${v.wait || "finishing"}…` : `${v.status || "planning"}…`}</span>
            )}
          </div>
        ))}
      </div>
      {openDraft && <InlineEditor brandId={brandId} jobId={run.job_id} draft={openDraft} />}
    </div>
  );
}

/** Variant cards of one job fold into a run cell (with its concepts); other
 *  consecutive cards of the same step read as one card. */
function groupSteps(messages) {
  const out = [];
  messages.forEach((m) => {
    const prev = out[out.length - 1];
    if (m.kind === "proposal") {  // each proposal is its own card
      out.push(m);
      return;
    }
    if (m.variant) {
      if (prev?.role === "run" && prev.job_id === m.job_id) {
        out[out.length - 1] = { ...prev, variants: [...prev.variants, m] };
      } else {
        const concepts = prev?.step === "Concepts planned" && prev.job_id === m.job_id ? out.pop() : null;
        out.push({ id: `run-${m.id}`, role: "run", job_id: m.job_id, variants: [m], notes: concepts?.notes || [] });
      }
      return;
    }
    if (m.role === "step" && prev?.role === "step" && prev.step === m.step && !m.editor && !prev.editor) {
      out[out.length - 1] = {
        ...prev,
        text: [prev.text, m.text].filter(Boolean).join("\n"),
        images: [...(prev.images || []), ...(m.images || [])],
        notes: [...(prev.notes || []), ...(m.notes || [])],
      };
      return;
    }
    out.push(m);
  });
  return out;
}

function Message({ m, startOpen = false, focused = false, onFocus }) {
  const { brandId, chatId } = useParams();
  const [open, setOpen] = useState(startOpen);
  useEffect(() => {
    if (startOpen) setOpen(true);
  }, [startOpen]);
  if (m.role === "user") return <div className="msg user">{m.text}</div>;
  if (m.role === "assistant") return <div className="msg bot"><Markdown text={m.text} /></div>;
  return (
    <div className={`msg step${open ? " wide" : ""}`}>
      <div className="step-head">
        <span className="step-kind">
          {m.step}
          {m.pick && <span className="badge pick">★ pick</span>}
          {focused && <span className="badge editing">editing</span>}
        </span>
        <span className="step-actions">
          {m.draft && !focused && onFocus && (
            <button className="step-focus" onClick={() => onFocus(m.job_id, m.draft)}>Edit this one</button>
          )}
          {m.draft && m.job_id && (
            <AutofixButton brandId={brandId} jobId={m.job_id} draft={m.draft} chatId={chatId} className="step-focus" />
          )}
          {m.draft && (
            <button className="step-layers" onClick={() => setOpen((o) => !o)}>
              {open ? "Hide layers" : "Layers & export"}
            </button>
          )}
          {m.editor && <Link to={m.editor} className="step-open">Full editor →</Link>}
        </span>
      </div>
      {m.text && <div className="step-text">{m.text}</div>}
      {!!m.images?.length && (
        <div className="step-imgs">
          {m.images.map((im) => (
            <figure key={im.path}>
              <img src={fileUrl(im.path)} alt={im.caption} loading="lazy" {...zoomProps(fileUrl(im.path), im.caption)} />
              <figcaption>{im.caption}</figcaption>
            </figure>
          ))}
        </div>
      )}
      {open && m.draft && <InlineEditor brandId={brandId} jobId={m.job_id} draft={m.draft} />}
      {!!m.notes?.length && (
        <details className="step-notes">
          <summary>details</summary>
          <ul>{m.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

/** Bold and bullet lists from the model's markdown, as React nodes (never raw HTML). */
function Markdown({ text }) {
  const inline = (s, k) =>
    s.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
      part.startsWith("**") && part.endsWith("**") ? <b key={`${k}-${i}`}>{part.slice(2, -2)}</b> : part
    );
  const blocks = [];
  let list = null;
  (text || "").split("\n").forEach((line, i) => {
    const bullet = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)$/);
    if (bullet) {
      list = list || [];
      list.push(<li key={i}>{inline(bullet[1], i)}</li>);
      return;
    }
    if (list) {
      blocks.push(<ul key={`ul-${i}`}>{list}</ul>);
      list = null;
    }
    if (line.trim()) blocks.push(<p key={i}>{inline(line.replace(/^#+\s*/, ""), i)}</p>);
  });
  if (list) blocks.push(<ul key="ul-end">{list}</ul>);
  return <>{blocks}</>;
}

function Composer({ brandId, chatId, empty, onSent, focused }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef(null);

  const send = async (value) => {
    const t = (value ?? text).trim();
    if (!t || busy) return;
    setBusy(true);
    try {
      await api.chatSend(brandId, chatId, t);
      setText("");
      onSent();
    } finally {
      setBusy(false);
    }
  };

  const upload = async (files) => {
    if (!files?.length) return;
    setBusy(true);
    try {
      await api.chatUpload(brandId, chatId, files);
    } finally {
      setBusy(false);
      if (file.current) file.current.value = "";
    }
  };

  return (
    <div className="chat-compose">
      <div className="chat-col">
        {empty && (
          <div className="chat-chips">
            {SUGGESTIONS.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}
          </div>
        )}
        <div className="chat-box">
          <button className="chat-clip" title="Add brand files" onClick={() => file.current?.click()} disabled={busy}>
            ＋
          </button>
          <input ref={file} type="file" multiple accept="image/png,image/jpeg,image/webp,image/svg+xml" hidden
                 onChange={(e) => upload(e.target.files)} />
          <textarea
            rows={1}
            value={text}
            placeholder={focused ? `Editing ${focused} — ask for a change, or for a new design…` : "Ask for a design…"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button className="chat-send" onClick={() => send()} disabled={busy || !text.trim()}>↑</button>
        </div>
      </div>
    </div>
  );
}
