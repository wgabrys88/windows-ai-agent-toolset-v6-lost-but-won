# FILE: utils.py

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# -----------------------------
# Common JSON payload helpers
# -----------------------------

def ok_payload(extra: Optional[Dict[str, Any]] = None) -> str:
    d: Dict[str, Any] = {"ok": True}
    if extra:
        d.update(extra)
    return json.dumps(d, ensure_ascii=True, separators=(",", ":"))


def err_payload(error_type: str, message: str) -> str:
    return json.dumps(
        {"ok": False, "error": {"type": error_type, "message": message}},
        ensure_ascii=True,
        separators=(",", ":"),
    )


def parse_args(arg_str: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Tool arguments may arrive as:
      - dict (already parsed)
      - JSON string
      - None
    Returns: (args_dict, err_json_string_or_None)
    """
    if arg_str is None:
        return {}, None
    if isinstance(arg_str, dict):
        return arg_str, None
    if not isinstance(arg_str, str):
        return None, err_payload("invalid_args", "arguments must be a dict or JSON string")

    try:
        val = json.loads(arg_str) if arg_str else {}
    except json.JSONDecodeError as e:
        return None, err_payload("invalid_json", f"arguments must be valid JSON: {e}")

    if not isinstance(val, dict):
        return None, err_payload("invalid_args", "arguments JSON must parse to an object")

    return val, None


# -----------------------------
# Box parsing (robust)
# -----------------------------

def parse_box(box: Any) -> Tuple[Optional[Tuple[float, float, float, float]], Optional[str]]:
    """
    Parse click/region targets in normalized 0-1000 coordinates.

    Accepted formats:
      - Point: [x, y]
      - Flat bbox: [x1, y1, x2, y2]
      - Legacy bbox: [[x1, y1], [x2, y2]]

    Returns: (x1, y1, x2, y2) clamped to [0,1000], or (None, err_json).
    """

    def clamp(v: float) -> float:
        return max(0.0, min(1000.0, v))

    try:
        # Point: [x, y]
        if (
            isinstance(box, list)
            and len(box) == 2
            and all(isinstance(v, (int, float)) for v in box)
        ):
            x, y = clamp(float(box[0])), clamp(float(box[1]))
            return (x, y, x, y), None  # zero-area bbox; center == point

        # Flat bbox: [x1, y1, x2, y2]
        if (
            isinstance(box, list)
            and len(box) == 4
            and all(isinstance(v, (int, float)) for v in box)
        ):
            x1, y1, x2, y2 = map(float, box)
            x1, y1, x2, y2 = clamp(x1), clamp(y1), clamp(x2), clamp(y2)
            if x1 > x2:
                x1, x2 = x2, x1
            if y1 > y2:
                y1, y2 = y2, y1
            return (x1, y1, x2, y2), None

        # Legacy bbox: [[x1,y1],[x2,y2]]
        if not isinstance(box, list) or len(box) != 2:
            return None, err_payload(
                "invalid_box",
                "box must be [x,y], [x1,y1,x2,y2], or [[x1,y1],[x2,y2]]",
            )

        p1, p2 = box
        if (
            not (isinstance(p1, list) and isinstance(p2, list))
            or len(p1) != 2
            or len(p2) != 2
        ):
            return None, err_payload(
                "invalid_box",
                "box must be [x,y], [x1,y1,x2,y2], or [[x1,y1],[x2,y2]]",
            )

        x1, y1 = float(p1[0]), float(p1[1])
        x2, y2 = float(p2[0]), float(p2[1])

        x1, y1, x2, y2 = clamp(x1), clamp(y1), clamp(x2), clamp(y2)
        if x1 > x2:
            x1, x2 = x2, x1
        if y1 > y2:
            y1, y2 = y2, y1

        return (x1, y1, x2, y2), None

    except (TypeError, ValueError) as e:
        return None, err_payload("invalid_box", f"coordinates must be numbers: {e}")


def box_center(x1: float, y1: float, x2: float, y2: float) -> Tuple[float, float]:
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


# -----------------------------
# Agent message hygiene
# -----------------------------

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def strip_think(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    return _THINK_RE.sub("", text).strip()


def prune_old_screenshots(messages: List[Dict[str, Any]], keep_last: int) -> List[Dict[str, Any]]:
    idxs = []
    for i, m in enumerate(messages):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if not isinstance(c, list):
            continue
        if any(isinstance(p, dict) and p.get("type") == "image_url" for p in c):
            idxs.append(i)

    if len(idxs) <= keep_last:
        return messages

    for i in idxs[:-keep_last]:
        messages[i]["content"] = "captured image data (omitted)"
    return messages


def prune_old_thinks(messages: List[Dict[str, Any]], keep_last: int) -> List[Dict[str, Any]]:
    idxs = []
    for i, m in enumerate(messages):
        if m.get("role") != "assistant":
            continue
        c = m.get("content")
        if isinstance(c, str) and "<think>" in c and "</think>" in c:
            idxs.append(i)

    if len(idxs) <= keep_last:
        return messages

    for i in idxs[:-keep_last]:
        c = messages[i].get("content")
        if isinstance(c, str):
            messages[i]["content"] = _THINK_RE.sub("", c).strip()
    return messages


# -----------------------------
# HTTP helper
# -----------------------------

def post_json(payload: Dict[str, Any], endpoint: str, timeout: int) -> Dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


# -----------------------------
# Env helpers (used in main.py)
# -----------------------------

def get_env_str(name: str, default: str) -> str:
    import os
    v = os.environ.get(name, "").strip()
    return v if v else default


def get_env_int(name: str, default: int) -> int:
    import os
    v = os.environ.get(name, "").strip()
    return default if not v else int(v)


def get_env_float(name: str, default: float) -> float:
    import os
    v = os.environ.get(name, "").strip()
    return default if not v else float(v)


# -----------------------------
# LM Studio log export utilities
# -----------------------------

def extract_json_from_position(lines: List[str], start_idx: int) -> Tuple[Optional[dict], int]:
    """
    Attempt to parse a JSON object starting at lines[start_idx], continuing until braces are balanced.
    Returns: (obj_or_None, next_index_after_json_block_relative_to_input_lines)
    """
    json_lines: List[str] = []
    brace_count = 0
    in_string = False
    escape_next = False
    i = start_idx

    while i < len(lines):
        line = lines[i]
        for ch in line:
            if escape_next:
                escape_next = False
                continue
            if ch == "\\":
                escape_next = True
                continue
            if ch == '"' and not escape_next:
                in_string = not in_string
            if not in_string:
                if ch == "{":
                    brace_count += 1
                elif ch == "}":
                    brace_count -= 1
        json_lines.append(line)
        if brace_count == 0 and json_lines:
            break
        i += 1

    try:
        obj = json.loads("\n".join(json_lines))
        return obj, i + 1
    except json.JSONDecodeError:
        return None, i + 1


def summarize_data_image_url(url: str) -> str:
    if not isinstance(url, str) or not url.startswith("data:image/"):
        return url
    comma = url.find(",")
    if comma == -1:
        return url
    header = url[: comma + 1]
    payload = url[comma + 1:]
    if len(payload) < 100:
        return url
    sha = hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{header}[b64 sha={sha} len={len(payload)}]"


def truncate_base64_images(obj: Any) -> Any:
    if isinstance(obj, dict):
        for k, v in list(obj.items()):
            if k == "url" and isinstance(v, str):
                obj[k] = summarize_data_image_url(v)
            else:
                truncate_base64_images(v)
    elif isinstance(obj, list):
        for it in obj:
            truncate_base64_images(it)
    return obj


def clean_log_file(input_path: Path) -> Path:
    """
    Convert LM Studio server logs into a more readable file:
      - Extract request/response JSON blocks
      - Replace giant base64 data: URLs with hashes
    """
    content = input_path.read_text(encoding="utf-8", errors="replace")
    lines = content.split("\n")

    cleaned: List[str] = []
    i = 0

    while i < len(lines):
        line = lines[i]

        if "Received request: POST to /v1/chat/completions with body" in line:
            ts_match = re.match(r"\[([^\]]+)\]", line)
            ts = ts_match.group(1) if ts_match else "TIMESTAMP"
            cleaned.append(f"\n{'='*80}")
            cleaned.append(f"[{ts}] REQUEST TO MODEL:")
            cleaned.append("=" * 80)

            brace_pos = line.find("{")
            first_line = line[brace_pos:] if brace_pos != -1 else ""
            temp_lines = [first_line] + lines[i + 1:]
            obj, offset = extract_json_from_position(temp_lines, 0)

            if obj is not None:
                truncate_base64_images(obj)
                cleaned.append(json.dumps(obj, indent=2))
                i += offset
            else:
                cleaned.append("[ERROR: Could not parse JSON]")
                i += 1
            continue

        if "Generated prediction:" in line:
            ts_match = re.match(r"\[([^\]]+)\]", line)
            ts = ts_match.group(1) if ts_match else "TIMESTAMP"
            cleaned.append(f"\n{'='*80}")
            cleaned.append(f"[{ts}] RESPONSE FROM MODEL:")
            cleaned.append("=" * 80)

            brace_pos = line.find("{")
            first_line = line[brace_pos:] if brace_pos != -1 else ""
            temp_lines = [first_line] + lines[i + 1:]
            obj, offset = extract_json_from_position(temp_lines, 0)

            if obj is not None:
                truncate_base64_images(obj)
                cleaned.append(json.dumps(obj, indent=2))
                i += offset
            else:
                cleaned.append("[ERROR: Could not parse JSON]")
                i += 1
            continue

        i += 1

    out_path = input_path.with_name(input_path.stem + "_clean" + input_path.suffix)
    out_path.write_text("\n".join(cleaned), encoding="utf-8")
    return out_path


def parse_log_ts(line: str) -> Optional[datetime]:
    m = re.match(r"^\[([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})\]", line)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def export_and_clean_current_run(logs_dir: Path, start_dt: datetime, end_dt: datetime, out_dir: Path) -> Tuple[Path, Path]:
    """
    Finds the most recent log file in logs_dir, extracts request/response blocks within [start_dt,end_dt],
    writes a raw log, then writes a cleaned version.
    """
    import time as _time
    _time.sleep(2)

    if not logs_dir.exists():
        raise FileNotFoundError(f"Logs directory does not exist: {logs_dir}")

    log_files = [p for p in logs_dir.iterdir() if p.is_file()]
    if not log_files:
        raise FileNotFoundError(f"No log files found in: {logs_dir}")

    src = max(log_files, key=lambda p: p.stat().st_mtime)

    content = src.read_text(encoding="utf-8", errors="replace")
    lines = content.split("\n")

    t0 = start_dt - timedelta(seconds=2)
    t1 = end_dt + timedelta(seconds=2)

    picked: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        is_req = "Received request: POST to /v1/chat/completions with body" in line
        is_resp = "Generated prediction:" in line

        if not (is_req or is_resp):
            i += 1
            continue

        ts = parse_log_ts(line)

        brace_pos = line.find("{")
        offset = 1
        if brace_pos != -1:
            first_line = line[brace_pos:]
            temp_lines = [first_line] + lines[i + 1:]
            _, offset = extract_json_from_position(temp_lines, 0)
            if offset < 1:
                offset = 1

        if ts is not None and (t0 <= ts <= t1):
            picked.extend(lines[i:i + offset])

        i += offset

    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / f"{src.stem}_run_raw{src.suffix or '.log'}"
    raw_path.write_text("\n".join(picked), encoding="utf-8")

    clean_path = clean_log_file(raw_path)
    return raw_path, clean_path


def month_str(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


def lmstudio_log_candidates(user_home: Path) -> List[Path]:
    """
    LM Studio logs often live in a month folder. We check current month then previous month.
    """
    now = datetime.now()
    cur = month_str(now)
    prev = month_str(now.replace(day=1) - timedelta(days=1))

    bases = [
        user_home / ".cache" / "lm-studio" / "server-logs",
        user_home / ".lmstudio" / "server-logs",
    ]

    out: List[Path] = []
    for m in (cur, prev):
        for b in bases:
            out.append(b / m)
    return out
