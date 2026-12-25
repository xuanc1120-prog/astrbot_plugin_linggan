"""Compare the creative text before adapter merging. Never persist a model quote."""

import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

# A camera setting, direction of gaze and expression may each come from
# different candidates. Never promote one cue into a whole shot.
# key -> (locking option, local field, human label)
CUES = {
    "pose": ("pose", "pose", "姿势"),
    "facing": ("pose", "facing", "朝向"),
    "view": ("frame", "view", "机位"),
    "frame": ("frame", "frame", "景别"),
    "method": ("frame", "method", "拍法"),
    "layout": ("frame", "layout", "构图"),
    "emotion": ("emotion", "face", "表情"),
    "gaze": ("emotion", "gaze", "视线"),
    "light": ("light", "light", "光影"),
}
IDS = {"pose": "id", "emotion": "face_id", "light": "light_id"}
NEAR = 0.90


class ConstraintError(ValueError):
    """The answer would overwrite an explicit instruction."""


def normalized(text):
    """Normalize presentation only. Preserve word boundaries and letter case."""
    value = unicodedata.normalize("NFKC", text).replace("\u200b", "")
    return " ".join(value.split())


def _content(text):
    return "".join(ch for ch in normalized(text).casefold() if ch.isalnum())


def check_constraints(draft, body, opt, *, supplementary):
    if not supplementary and any(s not in body for s in opt.get("preserve", ())):
        raise ConstraintError("missing required excerpt")
    span = opt.get("edit_span")
    if span:
        start, sep, end = draft.partition(span)
        if (
            supplementary
            or not sep
            or span in end
            or not body.startswith(start)
            or not body.endswith(end)
            or not body[len(start) : len(body) - len(end)].strip()
        ):
            raise ConstraintError("outside editable span")


def _matches(label, excerpt, old, *, inferred):
    # A complete local label must be identifiable in *new* material. E.g. a
    # borrowed hand gesture alone never consumes a full compound pose ID.
    needle = _content(label)
    minimum = 4 if inferred else 2
    return len(needle) >= minimum and needle not in old and needle in excerpt


def _evidence(draft, body, opt, shots, main, sources):
    old = _content(draft)
    inference = sources is None
    if inference:
        # Legacy protocol. The main number narrows the search, but supplies
        # no evidence by itself. Only exact, sufficiently long labels count.
        if not main:
            return {}, []
        sources = {k: [main, body] for k in CUES}
    if not isinstance(sources, dict) or len(sources) > len(CUES):
        return {}, []
    linked, original = {}, []
    for key, (parent, field, _) in CUES.items():
        claim = sources.get(key)
        if not isinstance(claim, list) or len(claim) != 2:
            continue
        idx, quote = claim
        if (
            type(idx) is not int
            or not 0 <= idx <= len(shots)
            or not isinstance(quote, str)
            or (not inference and (not 2 <= len(quote) <= 96 or quote not in body))
        ):
            continue
        excerpt = _content(quote)
        if len(excerpt) < 2 or excerpt in old:
            continue
        if opt.get(parent) == "keep":
            if not inference:
                raise ConstraintError("new detail reported on a locked dimension")
            continue
        if idx == 0:
            # A located original quote is a clue for review only. It never
            # creates a local ID, nor do we save or log the quote.
            if len(excerpt) >= 4 and excerpt not in original:
                original.append(excerpt)
            continue
        shot = shots[idx - 1]
        label = shot.get(field, "")
        if not _matches(label, excerpt, old, inferred=inference):
            continue
        if key in IDS and not shot.get(IDS[key]):
            continue
        linked[key] = idx
    return linked, original


def history_row(shots, linked, outfit_id, level):
    """Sparse rows remain compatible with v1.2.x readers and rollback."""
    if not linked and not outfit_id:
        return None
    row = {"id": "", "outfit_id": outfit_id, "level": level if outfit_id else 1}
    for key, index in linked.items():
        source = shots[index - 1]
        field = CUES[key][1]
        row[field] = source[field]
        row["level"] = max(row["level"], source["level"])
        if key in IDS:
            row[IDS[key]] = source[IDS[key]]
        if key == "pose":
            row["mature"] = bool(source.get("mature"))
    return row


@dataclass(frozen=True)
class Review:
    label: str
    before: int
    after: int
    similarity: float
    linked: dict
    original_count: int
    unchanged: bool

    def describe(self, main, outfit, *, supplementary=False, outfit_adopted=False):
        verified = [f"{CUES[k][2]}#{i}" for k, i in self.linked.items()]
        if outfit and outfit_adopted and not self.unchanged:
            verified.append(f"穿搭#{outfit}")
        adopted = "、".join(verified) or "无"
        comparison = "原稿→补充" if supplementary else "正文"
        return (
            f"{self.label} · {comparison} {self.before}→{self.after} 字符"
            f" · 相似度 {self.similarity:.1%} · 主方案 {main} / 穿搭 {outfit}"
            f" · 可核对采纳 {adopted} · 自拟片段 {self.original_count}"
        )


def assess(
    draft,
    body,
    opt,
    shots,
    main,
    sources,
    *,
    supplementary=False,
    garment="",
    outfit_changed=False,
):
    """The similarity and label are diagnostics, never acceptance thresholds."""
    left, right = normalized(draft), normalized(body)
    same = left == right
    ratio = 1.0 if same else SequenceMatcher(None, left, right, autojunk=False).ratio()
    if same and not outfit_changed:
        return Review("原稿保留", len(draft), len(body), ratio, {}, 0, True)

    check_constraints(draft, body, opt, supplementary=supplementary)
    free_text = body.replace(garment, "\n") if garment else body
    linked, original = _evidence(draft, free_text, opt, shots, main, sources)
    limited = (
        opt.get("edit_span")
        or opt.get("frame") == "close"
        or sum(opt.get(k) != "keep" for k in ("pose", "frame", "emotion", "light")) <= 1
    )
    if same:
        label = "仅调整穿搭"
    elif supplementary:
        label = "补充细节"
    elif limited:
        label = "受限微调"
    elif (
        ratio >= NEAR
        or _content(left) in _content(right)
        or _content(right) in _content(left)
    ):
        label = "低改写"
    elif len(linked) + len(original) >= 2:
        label = "有效重构（正文）"
    else:
        label = "正文改写"
    return Review(label, len(draft), len(body), ratio, linked, len(original), False)
