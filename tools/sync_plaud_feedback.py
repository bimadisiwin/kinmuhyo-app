#!/usr/bin/env python3
"""Plaud 柔道指導ノート → ポータル個別FB下書き 自動連携.

Reads Obsidian Plaud/柔道指導 notes, matches roster names, generates
memberCommentDraft entries, and pushes to bimadisiwin/yonekura-dojo-data.

Does NOT publish to members — drafts only (iPad 💬フィードバックで確認・保存).

Env:
  DOJO_DATA_TOKEN   GitHub PAT (or use `gh auth token`)
  DOJO_DATA_OWNER   default bimadisiwin
  DOJO_DATA_REPO    default yonekura-dojo-data
  DOJO_DATA_PATH    default data/jleague.json
  DOJO_DATA_BRANCH  default main
  PLAUD_FB_DAYS     only notes created within N days (default 45; 0 = all)
  PLAUD_FB_DRY_RUN  if 1, print only / no GitHub write
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

APP_DIR = Path.home() / "Library/Application Support/plaud-sync"
LOG_DIR = APP_DIR / "logs"
STATE_PATH = APP_DIR / "feedback_sync_state.json"
VAULT_JUDO = (
    Path.home()
    / "Library/Mobile Documents/iCloud~md~obsidian/Documents/Plaud/柔道指導"
)

KEYWORD_PHRASES = {
    "あいさつ": "あいさつがはっきりできたね",
    "礼": "おれいがきれいだった",
    "れい": "おれいがきれいだった",
    "礼法": "礼法がとてもよかった",
    "受け身": "うけみで頭を守れた",
    "うけみ": "うけみで頭を守れた",
    "投げ": "投げの形がよくなった",
    "なげ": "投げの形がよくなった",
    "背負い": "背負い投げの形がよくなった",
    "がんばり": "最後までがんばっていた",
    "集中": "集中して練習できた",
    "声": "大きな声を出せた",
    "準備運動": "準備運動を最後までやれた",
    "乱取り": "乱取りで技を出せた",
    "安全": "安全に練習できた",
    "ブリッジ": "ブリッジにしっかり取り組めた",
    "組手": "組手が安定してきた",
    "組み手": "組手が安定してきた",
    "寝技": "寝技で粘れた",
    "打ち込み": "打ち込みがよくできた",
}

# ASR / summary spelling → roster display name
MANUAL_ALIASES = {
    "凪": "なぎ",
    "梛義": "なぎ",
    "湊": "みなと",
    "湊翔": "みなと",
    "新平": "しんぺい",
    "心平": "しんぺい",
    "結平": "きっぺい",
    "シュリ": "しゅり",
    "朱里": "しゅり",
    "エリカ": "えりか",
    "英里香": "えりか",
    "ハルタ": "はるた",
    "悠太": "はるた",
    "ヒカル": "ひかる",
    "大翔": "だいと",  # ambiguous — resolved later
    "大登": "だいと",
    "大智": "だいち",
    "大晴": "たいせい",
    "愛結": "めい",
    "光愛": "るあ",
    "心優": "みう",
    "笑子": "にこ",
    "優花": "ゆいか",
    "聡友": "そうすけ",
    "将心": "しょうき",
    "隆乃介": "りゅうのすけ",
    "赳太": "きゅうた",
    "優心": "ゆうしん",
    "航季": "こうき",
    "琥太郎": "たきい",
    "乃華": "のはな",
    "蒼士": "そうし",
    "煌士": "ごうし",
    "叶大": "かなた",
    "千咲": "ちさき",
    "出海": "いずみ",
    "辰海": "たつみ",
    "貫": "かん",
    "大粋": "だいき",
    "泰至": "たいし",
    "愛音": "うた",
    "孝治": "こうじ",
    "忠志": "ただし",
}

SEASON_DEFS = {
    "spring": ("春シーズン", "🌸"),
    "summer": ("夏シーズン", "☀️"),
    "autumn": ("秋シーズン", "🍁"),
    "winter": ("冬シーズン", "❄️"),
}

SKIP_ID_PREFIXES = ("r-staff-", "r-test-")


def log(msg: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{datetime.now().isoformat(timespec='seconds')} [feedback] {msg}"
    print(line)
    with (LOG_DIR / "sync.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def to_hira(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 0x30A1 <= o <= 0x30F6:
            out.append(chr(o - 0x60))
        else:
            out.append(ch)
    return "".join(out)


def to_kata(s: str) -> str:
    out = []
    for ch in s:
        o = ord(ch)
        if 0x3041 <= o <= 0x3096:
            out.append(chr(o + 0x60))
        else:
            out.append(ch)
    return "".join(out)


def normalize_name_key(name: str) -> str:
    s = re.sub(r"\s+", "", (name or "").replace("　", ""))
    return to_hira(s)


def github_token() -> str:
    env = os.environ.get("DOJO_DATA_TOKEN", "").strip()
    if env:
        return env
    try:
        out = subprocess.check_output(
            ["gh", "auth", "token", "-h", "github.com"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            return out
    except Exception:
        pass
    raise SystemExit("DOJO_DATA_TOKEN missing and gh auth token unavailable")


def gh_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "yonekura-plaud-feedback-sync",
    }


def fetch_state(token: str) -> tuple[dict, str]:
    owner = os.environ.get("DOJO_DATA_OWNER", "bimadisiwin")
    repo = os.environ.get("DOJO_DATA_REPO", "yonekura-dojo-data")
    path = os.environ.get("DOJO_DATA_PATH", "data/jleague.json")
    branch = os.environ.get("DOJO_DATA_BRANCH", "main")
    api = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
    url = api + "?ref=" + urllib.parse.quote(branch) + "&t=" + str(int(time.time()))
    req = urllib.request.Request(url, headers=gh_headers(token))
    with urllib.request.urlopen(req, timeout=60) as resp:
        meta = json.load(resp)
    raw = base64.b64decode(meta["content"])
    return json.loads(raw.decode("utf-8")), meta["sha"]


def push_state(token: str, state: dict, sha: str, message: str) -> str:
    owner = os.environ.get("DOJO_DATA_OWNER", "bimadisiwin")
    repo = os.environ.get("DOJO_DATA_REPO", "yonekura-dojo-data")
    path = os.environ.get("DOJO_DATA_PATH", "data/jleague.json")
    branch = os.environ.get("DOJO_DATA_BRANCH", "main")
    api = f"https://api.github.com/repos/{owner}/{repo}/contents/{path}"
    body = json.dumps(
        {
            "message": message,
            "content": base64.b64encode(
                json.dumps(state, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).decode("ascii"),
            "sha": sha,
            "branch": branch,
        }
    ).encode("utf-8")
    put = urllib.request.Request(
        api,
        data=body,
        method="PUT",
        headers={**gh_headers(token), "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(put, timeout=120) as resp:
        result = json.load(resp)
    return (result.get("commit") or {}).get("sha", "")[:7]


def load_local_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"processedFileIds": [], "lastRunAt": None}


def save_local_state(st: dict) -> None:
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def fiscal_year_and_season(now: datetime | None = None) -> tuple[str, str]:
    now = now or datetime.now()
    m = now.month
    fy = str(now.year if m >= 4 else now.year - 1)
    if 4 <= m <= 6:
        season = "spring"
    elif 7 <= m <= 9:
        season = "summer"
    elif 10 <= m <= 12:
        season = "autumn"
    else:
        season = "winter"
    return fy, season


def period_key(state: dict) -> str:
    if state.get("seasonId"):
        return str(state["seasonId"])
    fy, season = fiscal_year_and_season()
    if state.get("fiscalYear"):
        fy = str(state["fiscalYear"])
    if state.get("seasonKey"):
        season = str(state["seasonKey"])
    return f"{fy}-{season}"


def season_label(pk: str) -> str:
    if "-" not in pk:
        return pk
    fy, season = pk.split("-", 1)
    label, emoji = SEASON_DEFS.get(season, SEASON_DEFS["spring"])
    return f"{fy}年度 {emoji}{label}"


def active_roster(state: dict) -> list[dict]:
    out = []
    for m in state.get("roster") or []:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        if any(mid.startswith(p) for p in SKIP_ID_PREFIXES):
            continue
        if m.get("archived"):
            continue
        out.append(m)
    return out


def build_alias_index(roster: list[dict]) -> list[tuple[str, str, str]]:
    """Return list of (alias, roster_id, display_name) longest-first."""
    # display_name -> ids (detect ambiguity)
    by_name: dict[str, list[str]] = defaultdict(list)
    for m in roster:
        by_name[m.get("name") or ""].append(m["id"])

    pairs: dict[str, str] = {}  # alias -> roster_id

    def add(alias: str, roster_id: str) -> None:
        alias = (alias or "").strip()
        if not alias:
            return
        is_kanji = all("\u4e00" <= c <= "\u9fff" for c in alias)
        # 1文字は漢字のみ（凪・湊など）。ひらがな1文字は誤爆しやすいので不可
        if len(alias) < 2 and not is_kanji:
            return
        # ひらがな2文字は名簿の表示名そのものだけ（かん→つかんで 等を防ぐ）
        if len(alias) == 2 and all("ぁ" <= c <= "ん" for c in alias):
            name = next((m["name"] for m in roster if m["id"] == roster_id), "")
            if alias != name:
                return
        if alias in pairs and pairs[alias] != roster_id:
            pairs.pop(alias, None)
            pairs[f"__ambiguous__{alias}"] = ""
            return
        if f"__ambiguous__{alias}" in pairs:
            return
        pairs[alias] = roster_id

    for m in roster:
        mid = m["id"]
        name = m.get("name") or ""
        sposuru = (m.get("sposuruName") or "").strip()
        tokens = sposuru.split()
        # 姓の次の名（末尾は保護者名が付くことがあるので [-1] は使わない）
        given = tokens[1] if len(tokens) >= 2 else ""
        for v in (name, given, to_hira(name), to_kata(name), to_hira(given), to_kata(given)):
            add(v, mid)

    for alias, canon_name in MANUAL_ALIASES.items():
        ids = by_name.get(canon_name) or []
        if len(ids) == 1:
            add(alias, ids[0])
        # skip ambiguous (e.g. だいと x2)

    items = [(a, rid, next(m["name"] for m in roster if m["id"] == rid)) for a, rid in pairs.items() if not a.startswith("__ambiguous__") and rid]
    items.sort(key=lambda x: len(x[0]), reverse=True)
    return items


def note_body_for_search(text: str) -> str:
    """Prefer 要約 + 整形文字起こし; drop outline JSON noise."""
    parts = []
    if "## 要約" in text:
        chunk = text.split("## 要約", 1)[1]
        for stop in ("## アウトライン", "## 整形文字起こし"):
            if stop in chunk:
                chunk = chunk.split(stop, 1)[0]
                break
        parts.append(chunk)
    if "## 整形文字起こし" in text:
        parts.append(text.split("## 整形文字起こし", 1)[1])
    return "\n".join(parts) if parts else text


def find_mentions(text: str, aliases: list[tuple[str, str, str]]) -> dict[str, dict]:
    """roster_id -> {name, alias, contexts[]}"""
    body = note_body_for_search(text)
    found: dict[str, dict] = {}
    for alias, rid, name in aliases:
        if rid in found:
            continue
        # 直前は別トークン。直後の助詞（は/も/が）は許可し、カタカナ・漢字の連続だけ拒否
        pattern = (
            r"(?<![ぁ-んァ-ン一-龥A-Za-z0-9])"
            + re.escape(alias)
            + r"(?![ァ-ン一-龥A-Za-z0-9])"
        )
        for m in re.finditer(pattern, body):
            start = max(0, m.start() - 40)
            end = min(len(body), m.end() + 60)
            ctx = re.sub(r"\s+", " ", body[start:end]).strip()
            if rid not in found:
                found[rid] = {"name": name, "alias": alias, "contexts": []}
            if len(found[rid]["contexts"]) < 3:
                found[rid]["contexts"].append(ctx)
            break  # one hit enough to register; collect more below
        if rid in found:
            # gather up to 3 contexts
            ctxs = []
            for m in re.finditer(pattern, body):
                start = max(0, m.start() - 40)
                end = min(len(body), m.end() + 60)
                ctxs.append(re.sub(r"\s+", " ", body[start:end]).strip())
                if len(ctxs) >= 3:
                    break
            found[rid]["contexts"] = ctxs
    return found


def extract_keywords(note_title: str, contexts: list[str]) -> list[str]:
    blob = note_title + "\n" + "\n".join(contexts)
    found = []
    # longer keys first
    for kw in sorted(KEYWORD_PHRASES.keys(), key=len, reverse=True):
        if kw in blob and kw not in found:
            found.append(kw)
        if len(found) >= 4:
            break
    if not found:
        found = ["がんばり"]
    return found


def keyword_to_phrase(kw: str) -> str:
    if kw in KEYWORD_PHRASES:
        return KEYWORD_PHRASES[kw]
    return kw + "がすごかった"


def _clean_theme(note_title: str) -> str:
    theme = re.sub(r"^\d{1,2}-\d{1,2}\s*", "", note_title or "")
    theme = re.sub(r"^[^：:]+[：:]\s*", "", theme)
    if len(theme) > 28:
        theme = theme[:28] + "…"
    return theme


def _personal_snippet(alias: str, contexts: list[str]) -> str:
    """名前直後の短い褒めフレーズだけ抜き出す。共有文はキーワード文面に落とす。"""
    for ctx in contexts:
        if alias not in ctx:
            continue
        m = re.search(
            re.escape(alias) + r"(?:さん|くん|ちゃん)?(?:は|も|が)?([^。．\n]{2,24})",
            ctx,
        )
        if not m:
            continue
        bit = m.group(1).strip(" 、,")
        # 「シュリは歩けており、新平も…」→ 最初の節だけ
        bit = re.split(r"[、,]", bit)[0].strip()
        if any(
            x in bit
            for x in ("できた", "上手", "進め", "歩け", "取り組", "がんば", "守れた", "出せた", "真ん中", "形")
        ):
            if len(bit) > 28:
                bit = bit[:28] + "…"
            return f"{alias}は{bit}"
    return ""


def generate_draft(
    member_name: str,
    keywords: list[str],
    pk: str,
    note_title: str,
    contexts: list[str],
    alias: str = "",
) -> str:
    header = f"【{season_label(pk)}】"
    lines = [header, "今日も稽古、おつかれさま！", ""]

    done = []
    ganbari = ""
    for i, kw in enumerate(keywords):
        if "がんばり" in kw:
            ganbari = "最後までがんばっていた。すごい！"
            continue
        phrase = keyword_to_phrase(kw)
        if phrase and phrase not in done and len(done) < 3:
            done.append(phrase)

    praise = _personal_snippet(alias or member_name, contexts)
    if praise:
        lines.append(f"今日できていたこと：{praise}")
    else:
        done_text = "。".join(done) + "。" if done else "いつも通り、楽しく練習できたね。"
        lines.append(f"今日できていたこと：{done_text}")

    lines.append("")
    theme = _clean_theme(note_title)
    lines.append(f"次にがんばること：{theme or 'いつも通り、楽しくがんばろう。'}")
    lines.append("")
    teacher = ganbari or "これからも一緒にがんばろう！"
    lines.append(f"先生より：{teacher}")
    return "\n".join(lines)


def parse_note_meta(text: str, path: Path) -> dict:
    file_id = ""
    created = ""
    m = re.search(r"file_id:\s*`([^`]+)`", text)
    if m:
        file_id = m.group(1)
    m = re.search(r"作成:\s*(\d{4}-\d{2}-\d{2})", text)
    if m:
        created = m.group(1)
    title = text.split("\n", 1)[0].lstrip("# ").strip() or path.stem
    return {"file_id": file_id or path.stem, "created": created, "title": title}


def has_published_comment(member: dict, pk: str) -> bool:
    text = (member.get("memberComment") or "").strip()
    if text:
        meta = member.get("memberCommentMeta") or {}
        if not meta.get("periodKey") or meta.get("periodKey") == pk:
            return True
    seasons = member.get("memberSeasonComments") or {}
    if isinstance(seasons, dict) and pk in seasons:
        entry = seasons[pk] or {}
        if (entry.get("text") or "").strip():
            return True
    return False


def has_blocking_draft(member: dict) -> bool:
    draft = (member.get("memberCommentDraft") or "").strip()
    if not draft:
        return False
    meta = member.get("memberCommentDraftMeta") or {}
    # Allow overwrite only of older plaud drafts; never clobber slack/voice/manual
    src = meta.get("source") or ""
    if src in ("slack", "voice-shortcut", "api", "manual", "auto-draft"):
        return True
    if src == "plaud":
        return False  # refresh from newer note
    return True


def note_within_days(created: str, days: int) -> bool:
    if days <= 0:
        return True
    if not created:
        return True
    try:
        dt = datetime.strptime(created, "%Y-%m-%d")
    except ValueError:
        return True
    return dt >= datetime.now() - timedelta(days=days)


def sync_feedback(*, dry_run: bool = False, force: bool = False) -> int:
    if not VAULT_JUDO.exists():
        log(f"vault missing: {VAULT_JUDO}")
        return 0

    token = github_token()
    state, sha = fetch_state(token)
    roster = active_roster(state)
    aliases = build_alias_index(roster)
    by_id = {m["id"]: m for m in roster}
    pk = period_key(state)
    days = int(os.environ.get("PLAUD_FB_DAYS", "45"))
    local = load_local_state()
    processed = set(local.get("processedFileIds") or [])

    notes = sorted(VAULT_JUDO.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    updates: list[dict] = []
    scanned = 0
    skipped_old = 0

    for path in notes:
        text = path.read_text(encoding="utf-8")
        meta = parse_note_meta(text, path)
        if not note_within_days(meta["created"], days):
            skipped_old += 1
            continue
        scanned += 1
        mentions = find_mentions(text, aliases)
        if not mentions:
            if meta["file_id"] not in processed:
                processed.add(meta["file_id"])
            continue
        for rid, hit in mentions.items():
            member = by_id.get(rid)
            if not member:
                continue
            if not force and has_published_comment(member, pk):
                log(f"skip {member['name']}: already published comment")
                continue
            if not force and has_blocking_draft(member):
                log(f"skip {member['name']}: existing draft from {((member.get('memberCommentDraftMeta') or {}).get('source'))}")
                continue
            # Same plaud file already applied?
            meta_d = member.get("memberCommentDraftMeta") or {}
            if meta_d.get("source") == "plaud" and meta_d.get("fileId") == meta["file_id"]:
                continue
            kws = extract_keywords(meta["title"], hit["contexts"])
            draft = generate_draft(
                member["name"],
                kws,
                pk,
                meta["title"],
                hit["contexts"],
                alias=hit["alias"],
            )
            updates.append(
                {
                    "rosterId": rid,
                    "name": member["name"],
                    "draft": draft,
                    "keywords": kws,
                    "fileId": meta["file_id"],
                    "noteTitle": meta["title"],
                    "created": meta["created"],
                    "alias": hit["alias"],
                    "contexts": hit["contexts"],
                }
            )
        processed.add(meta["file_id"])

    # One draft per member: prefer most recent note (notes sorted newest first)
    chosen: dict[str, dict] = {}
    for u in updates:
        if u["rosterId"] not in chosen:
            chosen[u["rosterId"]] = u

    log(
        f"scanned={scanned} skipped_old={skipped_old} mention_updates={len(updates)} unique_members={len(chosen)} dry_run={dry_run}"
    )
    for u in chosen.values():
        log(f"  → {u['name']} ({u['alias']}) ← {u['noteTitle']} kws={u['keywords']}")

    if not chosen:
        local["processedFileIds"] = sorted(processed)[-500:]
        local["lastRunAt"] = datetime.now().isoformat(timespec="seconds")
        save_local_state(local)
        return 0

    if dry_run:
        for u in chosen.values():
            print("---", u["name"], "---")
            print(u["draft"])
            print()
        return len(chosen)

    now = int(time.time() * 1000)
    changed = 0
    for u in chosen.values():
        for i, m in enumerate(state.get("roster") or []):
            if not isinstance(m, dict) or m.get("id") != u["rosterId"]:
                continue
            state["roster"][i]["memberCommentDraft"] = u["draft"]
            state["roster"][i]["memberCommentDraftMeta"] = {
                "generatedAt": now,
                "periodKey": pk,
                "source": "plaud",
                "status": "draft",
                "keywords": u["keywords"],
                "fileId": u["fileId"],
                "noteTitle": u["noteTitle"],
                "transcript": u["alias"] + "、" + "、".join(u["keywords"]),
            }
            changed += 1
            break

    if changed:
        state["updatedAt"] = now
        names = "、".join(u["name"] for u in list(chosen.values())[:8])
        msg = f"chore: Plaud feedback drafts ({changed} members: {names})"
        commit = push_state(token, state, sha, msg)
        log(f"pushed {changed} drafts commit={commit}")

    local["processedFileIds"] = sorted(processed)[-500:]
    local["lastRunAt"] = datetime.now().isoformat(timespec="seconds")
    local["lastPushed"] = {
        "at": local["lastRunAt"],
        "count": changed,
        "members": [u["name"] for u in chosen.values()],
    }
    save_local_state(local)
    return changed


def main() -> int:
    dry = os.environ.get("PLAUD_FB_DRY_RUN", "").strip() in ("1", "true", "yes")
    force = "--force" in sys.argv
    if "--dry-run" in sys.argv:
        dry = True
    try:
        n = sync_feedback(dry_run=dry, force=force)
        log(f"done drafts={n}")
        return 0
    except Exception as e:
        log(f"ERROR: {e}")
        log(traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
