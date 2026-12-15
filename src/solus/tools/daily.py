"""4 minimalist daily tools + dynamic intent injection for Qwen3-1.7B."""

from __future__ import annotations

import ast
import math
import operator
import re
from dataclasses import dataclass

from solus.memory.store import MemoryStore

_ALLOWED_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_ALLOWED_FUNCS = {
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "min": min,
    "max": max,
}

_TOOL_CALL_RE = re.compile(r"\[TOOL_CALL:\s*([a-z_]+)(?:\s*\|\s*([^\]]*))?\]", re.IGNORECASE)
_MATH_HINT_RE = re.compile(r"\d+\s*[\+\-\*\/\%\^×÷xX]\s*\d+")
_X_MUL_RE = re.compile(r"(?<=[\d\)\.])\s*[xX]\s*(?=[\d\(])")


def _normalize_math_expr(text: str) -> str:
    norm = text.replace("×", "*").replace("÷", "/")
    return _X_MUL_RE.sub(" * ", norm)

TOOL_DESCRIPTIONS: dict[str, str] = {
    "note_list": "note_list | add:<teks> ATAU list ATAU done:<id> ATAU del:<id>  (kelola catatan/to-do harian)",
    "reminder": "reminder | add:<teks>|<waktu> ATAU list ATAU done:<id> ATAU del:<id>  (kelola pengingat/agenda)",
    "quick_calc": "quick_calc | <ekspresi matematika>  (hitung angka eksak)",
    "memory_recall": "memory_recall | <kata kunci>  (cari ingatan lama pemilik)",
}


def safe_calc(expression: str) -> str:
    """Safely evaluate basic arithmetic expressions via AST (no eval)."""
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", _normalize_math_expr(expression.strip()).replace("^", "**"))
    if not cleaned or len(cleaned) > 120:
        return "Ekspresi matematika tidak valid."

    def _eval(node: ast.AST) -> float | int:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Pangkat terlalu besar")
            return _ALLOWED_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
            return _ALLOWED_UNARY[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _ALLOWED_FUNCS.get(node.func.id)
            if fn is None:
                raise ValueError("Fungsi tidak diizinkan")
            args = [_eval(a) for a in node.args]
            return fn(*args)
        raise ValueError("Operasi tidak diizinkan")

    try:
        tree = ast.parse(cleaned, mode="eval")
        result = _eval(tree)
        if isinstance(result, float) and result.is_integer():
            return str(int(result))
        if isinstance(result, float):
            return f"{result:.4f}".rstrip("0").rstrip(".")
        return str(result)
    except Exception as exc:
        return f"Gagal menghitung: {exc}"


_EXPLICIT_SAVE_RE = re.compile(
    r"^(?:tolong\s+)?(?:ingat\s+(?!gak\b|tidak\b|nggak\b|ngga\b|kah\b)(?:bahwa\s+|ya\s+)?|inget\s+ya\s+|simpan\s+memori\s+|simpan\s+tentang\s+saya\s+|catat\s+tentang\s+saya\s+)[:\s,]*(.+)$",
    re.IGNORECASE,
)

def extract_explicit_memory_save(user_text: str) -> str | None:
    m = _EXPLICIT_SAVE_RE.match(user_text.strip())
    if not m: return None
    fact = m.group(1).strip().rstrip(".")
    return fact if len(fact) >= 3 else None

_EXPLICIT_NOTE_RE = re.compile(r"^(?:tolong\s+)?(?:catat(?:kan)?|tambah\s+catatan|buat\s+catatan)[:\s,]+(.+)$", re.IGNORECASE)
_EXPLICIT_REMINDER_RE = re.compile(r"^(?:tolong\s+)?(?:ingatkan(?:\s+saya|\s+aku)?|buat\s+pengingat|tambah\s+pengingat)[:\s,]+(.+)$", re.IGNORECASE)

_DAILY_DONE_RE = re.compile(
    r"^(?:tolong\s+)?(?:selesai(?:kan)?|tandai\s+selesai|centang)\s+(catatan|to-?do|pengingat|reminder)\s*#?(\d+)\b"
    r"|^(?:tolong\s+)?tandai\s+(catatan|to-?do|pengingat|reminder)\s*#?(\d+)\s+selesai\b",
    re.IGNORECASE,
)
_DAILY_DEL_RE = re.compile(
    r"^(?:tolong\s+)?(?:hapus|buang|delete)\s+(catatan|to-?do|pengingat|reminder)\s*#?(\d+)\b",
    re.IGNORECASE,
)


def extract_explicit_daily_action(user_text: str) -> tuple[str, str] | None:
    """Detect explicit done/delete commands for notes or reminders by ID."""
    text = user_text.strip()
    m_done = _DAILY_DONE_RE.match(text)
    if m_done:
        kind = (m_done.group(1) or m_done.group(3) or "").lower()
        item_id = m_done.group(2) or m_done.group(4)
        tool = "reminder" if kind in {"pengingat", "reminder"} else "note_list"
        return tool, f"done:{item_id}"
    m_del = _DAILY_DEL_RE.match(text)
    if m_del:
        kind = m_del.group(1).lower()
        item_id = m_del.group(2)
        tool = "reminder" if kind in {"pengingat", "reminder"} else "note_list"
        return tool, f"del:{item_id}"
    return None


def extract_explicit_note_add(user_text: str) -> str | None:
    if extract_explicit_memory_save(user_text): return None
    m = _EXPLICIT_NOTE_RE.match(user_text.strip())
    return m.group(1).strip().rstrip(".") if m and len(m.group(1).strip().rstrip(".")) >= 2 else None

_REMINDER_DUE_RE = re.compile(
    r"\s+((?:(?:besok|lusa|hari\s+(?:senin|selasa|rabu|kamis|jumat|sabtu|minggu))\s+)?(?:jam|pukul)\s+\d{1,2}(?:[.:]\d{2})?(?:\s*(?:pagi|siang|sore|malam))?|besok|lusa)$",
    re.IGNORECASE,
)


def extract_explicit_reminder_add(user_text: str) -> str | None:
    m = _EXPLICIT_REMINDER_RE.match(user_text.strip())
    if not m:
        return None
    body = m.group(1).strip().rstrip(".")
    if len(body) < 2:
        return None
    if "|" in body:
        return body
    due_m = _REMINDER_DUE_RE.search(body)
    if due_m:
        content = body[: due_m.start()].strip(" ,:-")
        due = due_m.group(1).strip()
        if content:
            return f"{content} | {due}"
    return body


_EXPLICIT_CALC_RE = re.compile(
    r"^(?:(?:tolong\s+)?(?:hitung(?:kan)?|kalkulasi(?:kan)?|berapa(?:\s+hasil)?)(?:\s+dari)?\s+)?([0-9\s\+\-\*\/\%\^\(\)\.,×÷xX]+)$",
    re.IGNORECASE,
)


def extract_explicit_calc(user_text: str) -> str | None:
    m = _EXPLICIT_CALC_RE.match(user_text.strip().rstrip("?="))
    if not m:
        return None
    expr = _normalize_math_expr(m.group(1).strip())
    if not _MATH_HINT_RE.search(expr):
        return None
    return expr


_NOTE_LIST_QUERY_RE = re.compile(
    r"\b(?:apa|daftar|cek|lihat|tampilkan|list|ada)\b.*\b(?:catatan|to-?do|daftar\s+belanja|list\s+tugas)\b"
    r"|\b(?:catatan|to-?do)\s+(?:saya|aku|hari\s+ini)\b",
    re.IGNORECASE,
)
_REMINDER_LIST_QUERY_RE = re.compile(
    r"\b(?:apa|daftar|cek|lihat|tampilkan|list|ada)\b.*\b(?:pengingat|reminder|agenda|jadwal)\b"
    r"|\b(?:pengingat|reminder|agenda|jadwal)\s+(?:saya|aku|hari\s+ini)\b",
    re.IGNORECASE,
)


_OPINION_QUERY_RE = re.compile(
    r"\b(?:menurutmu|pendapatmu|komentarmu|saran|evaluasi|kenapa|mengapa|bagaimana|gimana)\b",
    re.IGNORECASE,
)


def is_note_list_query(user_text: str) -> bool:
    if extract_explicit_note_add(user_text) or _OPINION_QUERY_RE.search(user_text):
        return False
    return bool(_NOTE_LIST_QUERY_RE.search(user_text.strip()))


def is_reminder_list_query(user_text: str) -> bool:
    if extract_explicit_reminder_add(user_text) or _OPINION_QUERY_RE.search(user_text):
        return False
    return bool(_REMINDER_LIST_QUERY_RE.search(user_text.strip()))

def detect_needed_tools(user_text: str) -> list[str]:
    """Return only relevant tool names based on lightweight intent signals."""
    low = user_text.lower()
    needed: list[str] = []

    if _MATH_HINT_RE.search(low) or any(
        k in low for k in ("hitung", "kalkulasi", "berapa total", "persen", "bagi ", "kali ")
    ):
        needed.append("quick_calc")

    is_opinion = bool(_OPINION_QUERY_RE.search(low))
    if not is_opinion and any(k in low for k in ("catat", "catatan", "to-do", "todo", "daftar belanja", "list tugas")):
        needed.append("note_list")

    if not is_opinion and any(k in low for k in ("ingatkan", "pengingat", "reminder", "jadwal", "agenda")):
        needed.append("reminder")

    if any(k in low for k in ("ingat gak", "pernah cerita", "cari memori", "arsip", "dulu aku", "ingat bahwa", "inget ya", "tolong ingat", "simpan memori", "simpan tentang saya", "catat tentang saya")):
        needed.append("memory_recall")

    return needed


def parse_tool_call(text: str) -> tuple[str, str] | None:
    """Extract [TOOL_CALL: name | argument] if emitted by the model."""
    match = _TOOL_CALL_RE.search(text)
    if not match:
        return None
    return match.group(1).strip().lower(), (match.group(2) or "").strip()


@dataclass(frozen=True)
class ToolExecution:
    tool_name: str
    argument: str
    result: str


class DailyToolset:
    """Executes the 4 minimalist daily tools against MemoryStore and safe_calc."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    @staticmethod
    def build_tool_prompt(tool_names: list[str]) -> str:
        if not tool_names:
            return ""
        lines = [
            "[Tool Harian Tersedia]",
            "Jika perlu memakai tool, balas HANYA dengan satu baris format:",
            "[TOOL_CALL: nama_tool | argumen]",
        ]
        for name in tool_names:
            desc = TOOL_DESCRIPTIONS.get(name)
            if desc:
                lines.append(f"- {desc}")
        return "\n".join(lines)

    def execute(self, tool_name: str, argument: str) -> ToolExecution:
        name = tool_name.strip().lower()
        arg = argument.strip()

        if name == "quick_calc":
            return ToolExecution(name, arg, safe_calc(arg))

        if name == "note_list":
            low = arg.lower()
            if low.startswith("add:"):
                text = arg[4:].strip()
                nid = self.store.add_note(text)
                return ToolExecution(name, arg, f"Catatan #{nid} tersimpan: {text}")
            if low.startswith("done:"):
                try:
                    nid = int(arg[5:].strip())
                    ok = self.store.mark_note_done(nid)
                    return ToolExecution(
                        name, arg, f"Catatan #{nid} ditandai selesai." if ok else f"Catatan #{nid} tidak ditemukan."
                    )
                except ValueError:
                    return ToolExecution(name, arg, "ID catatan harus berupa angka.")
            if low.startswith(("del:", "delete:")):
                raw_id = arg.split(":", 1)[1].strip()
                try:
                    nid = int(raw_id)
                    ok = self.store.delete_note(nid)
                    return ToolExecution(
                        name, arg, f"Catatan #{nid} dihapus." if ok else f"Catatan #{nid} tidak ditemukan."
                    )
                except ValueError:
                    return ToolExecution(name, arg, "ID catatan harus berupa angka.")
            notes = self.store.list_notes()
            if not notes:
                return ToolExecution(name, arg, "Belum ada catatan aktif.")
            formatted = "; ".join(f"#{n.id} {n.content}" for n in notes)
            return ToolExecution(name, arg, f"Catatan aktif: {formatted}")

        if name == "reminder":
            low = arg.lower()
            if low.startswith("add:"):
                body = arg[4:].strip()
                if "|" in body:
                    text, due = [p.strip() for p in body.split("|", 1)]
                else:
                    text, due = body, ""
                rid = self.store.add_reminder(text, due)
                due_info = f" ({due})" if due else ""
                return ToolExecution(name, arg, f"Pengingat #{rid} disimpan: {text}{due_info}")
            if low.startswith("done:"):
                try:
                    rid = int(arg[5:].strip())
                    ok = self.store.mark_reminder_done(rid)
                    return ToolExecution(
                        name, arg, f"Pengingat #{rid} ditandai selesai." if ok else f"Pengingat #{rid} tidak ditemukan."
                    )
                except ValueError:
                    return ToolExecution(name, arg, "ID pengingat harus berupa angka.")
            if low.startswith(("del:", "delete:")):
                raw_id = arg.split(":", 1)[1].strip()
                try:
                    rid = int(raw_id)
                    ok = self.store.delete_reminder(rid)
                    return ToolExecution(
                        name, arg, f"Pengingat #{rid} dihapus." if ok else f"Pengingat #{rid} tidak ditemukan."
                    )
                except ValueError:
                    return ToolExecution(name, arg, "ID pengingat harus berupa angka.")
            items = self.store.list_reminders()
            if not items:
                return ToolExecution(name, arg, "Belum ada pengingat aktif.")
            formatted = "; ".join(
                f"#{r.id} {r.content}" + (f" [{r.due_at}]" if r.due_at else "")
                for r in items
            )
            return ToolExecution(name, arg, f"Pengingat aktif: {formatted}")

        if name == "memory_recall":
            if arg.lower().startswith("save:"):
                body = arg[5:].strip()
                cat, content = [p.strip() for p in body.split("|", 1)] if "|" in body else ("personal", body)
                if not content: return ToolExecution(name, arg, "Isi memori tidak boleh kosong.")
                content = re.sub(r"^\s*(?:saya|aku|gue|gw)\b", "Partner", content, count=1, flags=re.IGNORECASE)
                cc = cat.lower() if cat.lower() in {"personal", "work", "preference", "profile", "general"} else "personal"
                key = re.sub(r"[^a-z0-9]+", "_", content.lower()).strip("_")[:40] or "fact"
                self.store.upsert_memory(key=key, content=content, category=cc, importance=2)
                return ToolExecution(name, arg, f"Memori tersimpan [{cc}]: {content}")
            hits = self.store.search_memories(arg, limit=5)
            if not hits:
                return ToolExecution(name, arg, "Tidak ditemukan memori terkait kata kunci tersebut.")
            formatted = "; ".join(f"[{h.category}] {h.content}" for h in hits)
            return ToolExecution(name, arg, f"Hasil memori: {formatted}")

        return ToolExecution(name, arg, f"Tool '{name}' tidak dikenal.")
