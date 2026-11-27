"""Hand replayer: the hand as a list of table states ("frames"), and a self-contained HTML view.

:func:`frames` does all the poker logic in Python, so it can be tested. :func:`render` turns
the frames into a page that runs in the browser: an oval table with the seats round it (the
hero at the bottom), stacks and bets in big blinds or dollars, the pot and board in the
middle, and an action bar grouped by street. Back/Next, the arrow keys, Home/End, or
clicking an action move between frames without a round trip to the server.

Beside the table is the hand history as text, in the PokerStars layout most tools use. It
shows only what was known at the current frame: seats, blinds, the hero's cards, the action
so far and the board dealt so far. Shown cards, winnings and the summary appear on the
result frame.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from replay_buffer.equity import describe

STREETS = ("preflop", "flop", "turn", "river")
BOARD_SIZE = {"preflop": 0, "flop": 3, "turn": 4, "river": 5}
VERBS = {"post_sb": "SB", "post_bb": "BB", "fold": "Fold", "check": "Check", "call": "Call",
         "bet": "Bet", "raise": "Raise"}  # fmt: skip


@dataclass
class Frame:
    street: str  # preflop | flop | turn | river | showdown
    label: str
    stacks: dict[str, int]
    bets: dict[str, int]  # in front of each player on this street
    pot: int  # chips already gathered into the middle
    board: list[str]
    folded: list[str]
    allin: list[str]
    actor: str | None = None  # who just acted
    action: int | None = None  # index into the action bar
    result: dict[str, int] = field(default_factory=dict)  # net per player, final frame only
    lines: int = 0  # how many hand-history lines are known at this frame


def frames(
    players: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    board: list[str],
    meta: dict[str, Any] | None = None,
) -> tuple[list[Frame], list[dict[str, Any]], list[str]]:
    """Table states through the hand, the action bar (one chip per action after the blinds),
    and the hand history as text lines (each frame says how many of them it shows).

    ``players``: name, seat, position, start_stack, hole_cards, is_hero, win, net, uncalled.
    ``actions``: street, player, type_name, amount, amount_to, facing, is_allin, in order.
    ``board``: all known board cards. ``meta`` (for the history header and summary):
    gamecode, tablename, tablesize, sb, bb, startdate, dealer_seat, total_pot, rake.
    """
    stacks = {p["name"]: int(p["start_stack"]) for p in players}
    pos = {p["name"]: _text(p["position"]) for p in players}
    bets = dict.fromkeys(stacks, 0)
    pot = 0
    folded: list[str] = []
    allin: list[str] = []
    out: list[Frame] = []
    bar: list[dict[str, Any]] = []
    log: list[str] = []

    def snap(street: str, label: str, shown: int, **kw: Any) -> None:
        out.append(Frame(street, label, dict(stacks), dict(bets), pot, board[:shown],
                         list(folded), list(allin), lines=len(log), **kw))  # fmt: skip

    def gather() -> None:
        nonlocal pot
        pot += sum(bets.values())
        for k in bets:
            bets[k] = 0

    def apply(a: dict[str, Any]) -> None:
        who = a["player"]
        stacks[who] -= int(a["amount"])
        bets[who] += int(a["amount"])
        if a["type_name"] == "fold":
            folded.append(who)
        if a["is_allin"]:
            allin.append(who)

    log += _header(players, meta)
    blinds = [a for a in actions if a["street"] == "blinds"]
    rest = [a for a in actions if a["street"] != "blinds"]
    for a in blinds:
        apply(a)
        log.append(_action_line(a))
    log.append("*** HOLE CARDS ***")
    for p in players:
        if p["is_hero"] and _text(p["hole_cards"]):
            log.append(f"Dealt to {p['name']} [{_text(p['hole_cards'])}]")
    snap("preflop", "Blinds posted", 0)

    street = "preflop"
    for a in rest:
        if a["street"] != street:
            gather()
            street = a["street"]
            log.append(_street_line(street, board))
            snap(street, f"{street.capitalize()} dealt", BOARD_SIZE[street])
        apply(a)
        log.append(_action_line(a))
        verb = VERBS[a["type_name"]]
        amount = int(a["amount_to"]) if a["type_name"] in ("bet", "raise") else int(a["amount"])
        bar.append({"street": street, "pos": pos[a["player"]], "player": a["player"],
                    "verb": verb, "kind": a["type_name"], "amount": amount,
                    "allin": bool(a["is_allin"]), "frame": len(out)})  # fmt: skip
        snap(street, f"{pos[a['player']]} {verb.lower()}", BOARD_SIZE[street],
             actor=a["player"], action=len(bar) - 1)  # fmt: skip

    gather()
    # all-in runout: deal what's left of the board street by street
    for s in STREETS[STREETS.index(street) + 1 :]:
        if len(board) >= BOARD_SIZE[s]:
            log.append(_street_line(s, board))
            snap(s, f"{s.capitalize()} dealt", BOARD_SIZE[s])
    # result: uncalled bets back, winnings paid out
    uncalled = sum(int(p.get("uncalled") or 0) for p in players)
    pot -= uncalled  # the uncalled bet went back; what's left is the pot that was won
    for p in players:
        stacks[p["name"]] = int(p["start_stack"]) + int(p["net"])
    log += _result_lines(players, folded, board, meta)
    snap("showdown", "Result", len(board),
         result={p["name"]: int(p["net"]) for p in players if _text(p["position"])})  # fmt: skip
    return out, bar, log


# ------------------------------------------------------------ hand-history text


def _usd(cents: int | float) -> str:
    return f"${cents / 100:.2f}"


def _header(players: list[dict[str, Any]], meta: dict[str, Any] | None) -> list[str]:
    lines: list[str] = []
    if meta:
        when = datetime.fromisoformat(str(meta["startdate"])).strftime("%Y/%m/%d %H:%M:%S")
        table = str(meta["tablename"]).split(",")[0]
        lines += [
            f"Hand #{meta['gamecode']}: Hold'em No Limit ({_usd(meta['sb'])}/{_usd(meta['bb'])})"
            f" - {when}",
            f"Table '{table}' {meta['tablesize']}-max Seat #{meta['dealer_seat']} is the button",
        ]
    for p in sorted(players, key=lambda p: p["seat"]):
        out = "" if _text(p["position"]) else " is sitting out"
        lines.append(f"Seat {p['seat']}: {p['name']} ({_usd(p['start_stack'])} in chips){out}")
    return lines


def _action_line(a: dict[str, Any]) -> str:
    who, kind = a["player"], a["type_name"]
    amount, to = int(a["amount"]), int(a["amount_to"])
    text = {
        "post_sb": f"posts small blind {_usd(amount)}",
        "post_bb": f"posts big blind {_usd(amount)}",
        "fold": "folds",
        "check": "checks",
        "call": f"calls {_usd(amount)}",
        "bet": f"bets {_usd(amount)}",
        "raise": f"raises {_usd(to - int(a['facing']))} to {_usd(to)}",
    }[kind]
    return f"{who}: {text}" + (" and is all-in" if a["is_allin"] else "")


def _street_line(street: str, board: list[str]) -> str:
    if street == "flop":
        return f"*** FLOP *** [{' '.join(board[:3])}]"
    n = BOARD_SIZE[street]
    return f"*** {street.upper()} *** [{' '.join(board[: n - 1])}] [{board[n - 1]}]"


def _result_lines(
    players: list[dict[str, Any]], folded: list[str], board: list[str],
    meta: dict[str, Any] | None,
) -> list[str]:  # fmt: skip
    lines = [f"Uncalled bet ({_usd(p['uncalled'])}) returned to {p['name']}"
             for p in players if int(p.get("uncalled") or 0) > 0]  # fmt: skip
    live = [p for p in players if _text(p["position"]) and p["name"] not in folded]
    if len(live) >= 2:
        lines.append("*** SHOW DOWN ***")
        for p in live:
            cards = _text(p["hole_cards"]).split()
            if cards:
                words = f" ({describe(cards + board)})" if len(cards + board) >= 5 else ""
                lines.append(f"{p['name']}: shows [{' '.join(cards)}]{words}")
            else:
                lines.append(f"{p['name']}: mucks hand")
    for p in players:
        if int(p.get("win") or 0) > 0:
            lines.append(f"{p['name']} collected {_usd(p['win'])} from pot")
    lines.append("*** SUMMARY ***")
    if meta:
        lines.append(f"Total pot {_usd(meta['total_pot'])} | Rake {_usd(meta['rake'])}")
    if board:
        lines.append(f"Board [{' '.join(board)}]")
    return lines


def render(
    players: list[dict[str, Any]],
    frames_: list[Frame],
    bar: list[dict[str, Any]],
    log: list[str],
    bb: int,
    c: dict[str, str],
    hero_cards_only: bool = False,
) -> str:
    """The replayer page. Opponents' known cards show from the start, or only on the result
    frame when hidden: ``hero_cards_only`` is the default until the viewer picks with the
    Cards toggle (remembered in the browser)."""  # fmt: skip
    seats = sorted(players, key=lambda p: p["seat"])
    hero = next((i for i, p in enumerate(seats) if p["is_hero"]), 0)
    seats = seats[hero:] + seats[:hero]  # hero first = bottom of the table
    data = {
        "seats": [
            {
                "name": p["name"],
                "pos": _text(p["position"]),
                "hero": bool(p["is_hero"]),
                "cards": _text(p["hole_cards"]).split(),
                "dealt": bool(_text(p["position"])),
            }
            for p in seats
        ],
        "frames": [f.__dict__ for f in frames_],
        "bar": bar,
        "log": log,
        "bb": bb,
        "heroOnly": hero_cards_only,
    }
    payload = json.dumps(data).replace("</", "<\\/")
    return _TEMPLATE.replace("/*DATA*/", payload).replace(
        "/*CSS_VARS*/", "".join(f"--{k}:{html.escape(v)};" for k, v in _vars(c).items())
    )


def _text(v: object) -> str:
    """A text column's value, or "" for None/NaN (pandas fills missing text with NaN)."""
    return v if isinstance(v, str) else ""


def _vars(c: dict[str, str]) -> dict[str, str]:
    dark = c["ink"].lower() != "#0b0b0b"
    return {
        "ink": c["ink"], "ink2": c["ink2"], "muted": c["muted"], "up": c["up"], "down": c["down"],
        "card-bg": c["card_bg"], "border": c["card_border"],
        "felt": "#1d3b2f" if dark else "#2a5a45", "rail": "#0f1f19" if dark else "#1c3a2d",
        "seat-bg": "#262624" if dark else "#ffffff", "chip": "#e9c46a",
        "fold": c["muted"], "pass": c["s3"], "aggr": c["s2"], "allin": c["neg"],
        "accent": c["s1"],
        # four-colour deck: spades, hearts, diamonds, clubs
        "s": "#3a3a3a" if not dark else "#5b5b5b", "h": "#c8343a", "d": "#2f6fd6", "c": "#2e8b4e",
    }  # fmt: skip


_TEMPLATE = r"""<!doctype html><html><head><meta charset="utf-8"><style>
:root{/*CSS_VARS*/}
*{box-sizing:border-box}
body{margin:0;font-family:"Source Sans Pro",system-ui,sans-serif;color:var(--ink);background:transparent;
  user-select:none;outline:none}
.wrap{display:flex;flex-direction:column;gap:10px;max-width:1200px;margin:0 auto}
.main{display:flex;gap:12px;align-items:stretch}
.hh{flex:0 0 340px;height:410px;margin:0;overflow:auto;padding:10px 12px;border:1px solid var(--border);border-radius:9px;background:var(--seat-bg);color:var(--ink2);font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre-wrap;word-break:break-word;user-select:text}
.hh .cur{color:var(--ink);font-weight:700;background:color-mix(in srgb,var(--accent) 14%,transparent);border-radius:3px}
.hh .st{color:var(--muted)}
.table{position:relative;flex:1;min-width:0;max-width:820px;height:410px}
.felt{position:absolute;left:12%;right:12%;top:17%;bottom:13%;border-radius:999px;background:radial-gradient(
  ellipse at center,color-mix(in srgb,var(--felt) 88%,#fff) 0%,var(--felt) 70%);border:10px solid var(--rail);
  box-shadow:inset 0 0 30px rgba(0,0,0,.35)}
.center{position:absolute;left:50%;top:52%;transform:translate(-50%,-50%);text-align:center}
.pot{color:#f1f1ec;font-size:14px;margin-bottom:6px;font-variant-numeric:tabular-nums}
.pot b{font-size:16px}
.board{display:flex;gap:5px;justify-content:center;min-height:50px}
.card{width:34px;height:48px;border-radius:5px;display:flex;flex-direction:column;align-items:center;
  justify-content:center;color:#fff;font-weight:700;line-height:1;box-shadow:0 1px 2px rgba(0,0,0,.35)}
.card .r{font-size:18px}.card .su{font-size:12px;opacity:.9}
.card.back{background:repeating-linear-gradient(45deg,#6b7a8f 0 4px,#5a687c 4px 8px);border:2px solid #e8e8e8}
.card.small{width:28px;height:40px}.card.small .r{font-size:15px}.card.small .su{font-size:10px}
.slot{width:34px;height:48px;border-radius:5px;border:1px dashed rgba(255,255,255,.25)}
.seat{position:absolute;transform:translate(-50%,-50%);display:flex;flex-direction:column;align-items:center;gap:3px;
  transition:opacity .15s}
.seat .cards{display:flex;gap:3px;height:40px}
.seat .box{min-width:112px;padding:4px 10px;border-radius:8px;background:var(--seat-bg);border:1px solid var(--border);
  text-align:center;box-shadow:0 1px 3px rgba(0,0,0,.25)}
.seat.hero .box{border:2px solid var(--accent)}
.seat.actor .box{box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 55%,transparent)}
.seat.folded{opacity:.38}
.seat .nm{font-size:12px;color:var(--ink2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:120px}
.seat .stk{font-size:15px;font-weight:700;font-variant-numeric:tabular-nums}
.seat .tag{font-size:10px;font-weight:700;color:var(--muted);letter-spacing:.04em}
.seat .res{font-size:13px;font-weight:700;font-variant-numeric:tabular-nums}
.btn-d{position:absolute;width:20px;height:20px;border-radius:50%;background:#fff;color:#111;font-size:11px;
  font-weight:800;display:flex;align-items:center;justify-content:center;transform:translate(-50%,-50%);
  box-shadow:0 1px 2px rgba(0,0,0,.4)}
.wager{position:absolute;transform:translate(-50%,-50%);display:flex;align-items:center;gap:4px;color:#f6f6f1;
  font-size:13px;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.wager i{width:12px;height:12px;border-radius:50%;background:var(--chip);border:2px dashed #fff8;display:inline-block}
.controls{display:flex;align-items:center;gap:8px}
.controls button,.unit button{border:1px solid var(--border);background:var(--seat-bg);color:var(--ink);border-radius:7px;
  padding:5px 12px;font-size:14px;cursor:pointer}
.controls button:disabled{opacity:.4;cursor:default}
.controls .lbl{flex:1;text-align:center;color:var(--ink2);font-size:14px}
.unit{display:flex}.unit button{border-radius:0;padding:5px 10px}
.unit button:first-of-type{border-radius:7px 0 0 7px}.unit button:last-of-type{border-radius:0 7px 7px 0}
.unit .ulbl{align-self:center;color:var(--muted);font-size:12px;margin-right:6px}
.unit button.on{background:var(--accent);color:#fff;border-color:var(--accent)}
.bar{display:flex;gap:8px;overflow-x:auto;padding-bottom:4px}
.street{flex:1 1 0;border:1px solid var(--border);border-radius:9px;padding:6px;min-width:150px}
.street h4{margin:0 0 6px 2px;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);
  display:flex;align-items:center;gap:6px;font-weight:700}
.street h4 .card{width:20px;height:28px;border-radius:3px}.street h4 .card .r{font-size:11px}
.street h4 .card .su{font-size:8px}
.chips{display:flex;flex-wrap:wrap;gap:4px;max-width:320px;align-items:flex-start}
.chipb{border:none;border-radius:6px;padding:4px 8px;font-size:13px;cursor:pointer;color:#fff;white-space:nowrap;
  font-variant-numeric:tabular-nums;opacity:.85}
.chipb.fold{background:var(--fold)}.chipb.check,.chipb.call{background:var(--pass)}
.chipb.bet,.chipb.raise{background:var(--aggr)}.chipb.allin{background:var(--allin)}
.chipb.future{opacity:.35}.chipb.now{opacity:1;outline:2px solid var(--ink);outline-offset:1px}
.chipb .p{font-weight:700;margin-right:4px}
</style></head><body tabindex="0"><div class="wrap"><div class="main">
<div class="table" id="table"><div class="felt"></div><div class="center"><div class="pot" id="pot"></div>
<div class="board" id="board"></div></div></div><pre class="hh" id="hh"></pre></div>
<div class="controls"><button id="first" title="Start (Home)">«</button><button id="prev" title="Back (←)">◀ Back</button>
<div class="lbl" id="lbl"></div><button id="next" title="Next (→)">Next ▶</button>
<button id="last" title="End (End)">»</button>
<div class="unit" title="Opponents' cards before the showdown"><span class="ulbl">Cards</span><button id="cshow">Show</button><button id="chide">Hide</button></div><div class="unit"><button id="ubb">bb</button><button id="uusd">$</button></div></div>
<div class="bar" id="bar"></div></div>
<script>
const D = /*DATA*/;
const SUIT = {s:"♠",h:"♥",d:"♦",c:"♣"};
let i = 0, unit = "bb", hide = D.heroOnly;
try { unit = localStorage.getItem("rb-unit") || "bb"; } catch (e) {}
try { const h = localStorage.getItem("rb-hide-cards"); if (h !== null) hide = h === "1"; } catch (e) {}
const N = D.seats.length;
const fmt = v => unit === "bb"
  ? (Math.round(v / D.bb * 10) / 10).toLocaleString(undefined, {maximumFractionDigits: 1}) + " bb"
  : (v < 0 ? "-$" : "$") + (Math.abs(v) / 100).toFixed(2);
const signed = v => (v > 0 ? "+" : "") + fmt(v);
function card(cd, small) {
  if (!cd) return `<div class="card back ${small ? "small" : ""}"></div>`;
  const r = cd[0] === "T" ? "10" : cd[0], s = cd[1];
  return `<div class="card ${small ? "small" : ""}" style="background:var(--${s})"><span class="r">${r}</span>`
    + `<span class="su">${SUIT[s]}</span></div>`;
}
function place(k, rx, ry) {  // seat k clockwise from the bottom
  const a = Math.PI / 2 + 2 * Math.PI * k / N;
  return [50 + rx * Math.cos(a), 53 + ry * Math.sin(a)];
}
function draw() {
  const f = D.frames[i], last = i === D.frames.length - 1;
  const t = document.getElementById("table");
  t.querySelectorAll(".seat,.wager,.btn-d").forEach(e => e.remove());
  D.seats.forEach((s, k) => {
    const [x, y] = place(k, 40, 37), [bx, by] = place(k, 27, 21);
    const el = document.createElement("div");
    const cls = ["seat"]; if (s.hero) cls.push("hero"); if (f.actor === s.name) cls.push("actor");
    if (!s.dealt || f.folded.includes(s.name)) cls.push("folded");
    el.className = cls.join(" ");
    el.style.left = x + "%"; el.style.top = y + "%";
    const show = s.cards.length && (s.hero || !hide || last);
    const cards = !s.dealt ? "" : show ? s.cards.map(cd => card(cd, true)).join("") : card(null, true) + card(null, true);
    const res = last && s.name in f.result
      ? `<div class="res" style="color:${f.result[s.name] > 0 ? "var(--up)" : f.result[s.name] < 0 ? "var(--down)" : "var(--muted)"}">${signed(f.result[s.name])}</div>` : "";
    const allin = f.allin.includes(s.name) && f.stacks[s.name] === 0 && !last ? "ALL-IN" : fmt(f.stacks[s.name]);
    el.innerHTML = `<div class="cards">${cards}</div><div class="box"><div class="tag">${s.pos || "&nbsp;"}</div>`
      + `<div class="nm">${s.name.replace(/[&<>"]/g, ch => "&#" + ch.charCodeAt(0) + ";")}</div>`
      + `<div class="stk">${allin}</div>${res}</div>`;
    t.appendChild(el);
    if (f.bets[s.name] > 0) {
      const b = document.createElement("div"); b.className = "wager";
      b.style.left = bx + "%"; b.style.top = by + "%";
      b.innerHTML = `<i></i>${fmt(f.bets[s.name])}`; t.appendChild(b);
    }
    if (s.pos === "BTN") {
      const [dx, dy] = place(k + 0.32, 33, 30), d = document.createElement("div");
      d.className = "btn-d"; d.textContent = "D"; d.style.left = dx + "%"; d.style.top = dy + "%"; t.appendChild(d);
    }
  });
  const inFront = Object.values(f.bets).reduce((a, b) => a + b, 0);
  const won = Object.entries(f.result).filter(([, v]) => v > 0).map(([k]) => k);
  document.getElementById("pot").innerHTML = last
    ? `Pot <b>${fmt(f.pot)}</b>` + (won.length ? ` <span style="opacity:.75">· ${won.join(", ")}</span>` : "") :
    `Pot <b>${fmt(f.pot + inFront)}</b>`;
  const shown = f.board.map(cd => card(cd)).join("");
  document.getElementById("board").innerHTML = shown + (f.street === "preflop" ? "" : "");
  const esc = t => t.replace(/[&<>]/g, ch => "&#" + ch.charCodeAt(0) + ";");
  const shownLines = D.log.slice(0, f.lines);
  const hh = document.getElementById("hh");
  hh.innerHTML = shownLines.map((t, k) => {
    const cls = k === shownLines.length - 1 && i > 0 ? "cur" : t.startsWith("***") ? "st" : "";
    return cls ? `<span class="${cls}">${esc(t)}</span>` : esc(t);
  }).join("\n");
  hh.scrollTop = hh.scrollHeight;
  document.getElementById("lbl").textContent = `${f.label}  ·  ${i + 1} / ${D.frames.length}`;
  document.getElementById("prev").disabled = document.getElementById("first").disabled = i === 0;
  document.getElementById("next").disabled = document.getElementById("last").disabled = last;
  document.querySelectorAll(".chipb").forEach(b => {
    const fr = +b.dataset.frame;
    b.classList.toggle("future", fr > i); b.classList.toggle("now", fr === i);
  });
  document.getElementById("ubb").classList.toggle("on", unit === "bb");
  document.getElementById("uusd").classList.toggle("on", unit === "$");
  document.getElementById("cshow").classList.toggle("on", !hide);
  document.getElementById("chide").classList.toggle("on", hide);
  drawBar();
}
let barUnit = null;
function drawBar() {
  if (barUnit === unit) return; barUnit = unit;
  const bar = document.getElementById("bar"); bar.innerHTML = "";
  const boardAt = {preflop: [], flop: D.frames.at(-1).board.slice(0, 3), turn: D.frames.at(-1).board.slice(3, 4),
                   river: D.frames.at(-1).board.slice(4, 5)};
  ["preflop", "flop", "turn", "river"].forEach(st => {
    const acts = D.bar.filter(a => a.street === st);
    if (!acts.length && !boardAt[st].length) return;
    const col = document.createElement("div"); col.className = "street";
    col.innerHTML = `<h4>${st}${boardAt[st].map(cd => card(cd)).join("")}</h4><div class="chips"></div>`;
    acts.forEach(a => {
      const b = document.createElement("button");
      b.className = "chipb " + (a.allin && a.kind !== "fold" ? "allin" : a.kind);
      b.dataset.frame = a.frame;
      const amt = a.amount && a.kind !== "check" && a.kind !== "fold" ? " " + fmt(a.amount).replace(" bb", "") : "";
      b.innerHTML = `<span class="p">${a.pos}</span>${a.verb}${amt}${a.allin ? " (all-in)" : ""}`;
      b.onclick = () => { i = a.frame; draw(); document.body.focus(); };
      col.querySelector(".chips").appendChild(b);
    });
    bar.appendChild(col);
  });
  draw();
}
const go = k => { i = Math.max(0, Math.min(D.frames.length - 1, k)); draw(); };
document.getElementById("first").onclick = () => go(0);
document.getElementById("prev").onclick = () => go(i - 1);
document.getElementById("next").onclick = () => go(i + 1);
document.getElementById("last").onclick = () => go(D.frames.length - 1);
const setUnit = u => { unit = u; try { localStorage.setItem("rb-unit", u); } catch (e) {} draw(); };
document.getElementById("ubb").onclick = () => setUnit("bb");
document.getElementById("uusd").onclick = () => setUnit("$");
const setHide = h => { hide = h; try { localStorage.setItem("rb-hide-cards", h ? "1" : "0"); } catch (e) {} draw(); };
document.getElementById("cshow").onclick = () => setHide(false);
document.getElementById("chide").onclick = () => setHide(true);
document.addEventListener("keydown", e => {
  if (e.key === "ArrowRight") { go(i + 1); e.preventDefault(); }
  else if (e.key === "ArrowLeft") { go(i - 1); e.preventDefault(); }
  else if (e.key === "Home") go(0); else if (e.key === "End") go(D.frames.length - 1);
});
document.body.addEventListener("click", () => document.body.focus());
draw();
</script></body></html>"""
