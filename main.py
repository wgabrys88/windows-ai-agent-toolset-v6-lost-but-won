# FILE: main.py

from __future__ import annotations

import os
import signal
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import scenarios
import utils
import winapi
from agent import run_agent


_execution_state = {
    "logs_dir": None,     # type: Optional[Path]
    "start_dt": None,     # type: Optional[datetime]
    "end_dt": None,       # type: Optional[datetime]
}


def _handle_cleanup(interrupted: bool = False) -> None:
    logs_dir = _execution_state["logs_dir"]
    start_dt = _execution_state["start_dt"]
    end_dt = _execution_state["end_dt"] or datetime.now()
    if logs_dir is None or start_dt is None:
        return

    try:
        print("\n" + "=" * 80)
        print("INTERRUPTED - Exporting logs before exit..." if interrupted else "Exporting logs...")
        print("=" * 80)

        out_dir = Path(__file__).resolve().parent
        raw_path, clean_path = utils.export_and_clean_current_run(logs_dir, start_dt, end_dt, out_dir)

        print(f"LM Studio raw log written to: {raw_path}")
        print(f"LM Studio cleaned log written to: {clean_path}")

    except Exception as e:
        print(f"Error during log export: {e}", file=sys.stderr)


def _signal_handler(signum, frame) -> None:
    print("\nReceived interrupt signal...")
    _handle_cleanup(interrupted=True)
    sys.exit(1)


def main() -> None:
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    if len(sys.argv) < 2:
        sys.exit("Usage: python main.py <scenario_num>")

    scenario_num = int(sys.argv[1])

    winapi.init_dpi()

    if scenario_num < 1 or scenario_num > len(scenarios.SCENARIOS):
        sys.exit("Invalid scenario")

    sc = scenarios.SCENARIOS[scenario_num - 1]
    task_prompt = str(sc.get("task_prompt", "")).strip()
    if not task_prompt:
        sys.exit("Invalid scenario prompt")

    cfg = {
        "endpoint": utils.get_env_str("LMSTUDIO_ENDPOINT", "http://localhost:1234/v1/chat/completions"),
        "model_id": utils.get_env_str("LMSTUDIO_MODEL", "qwen3-vl-4b-instruct"),
        "timeout": utils.get_env_int("LMSTUDIO_TIMEOUT", 240),
        "temperature": utils.get_env_float("LMSTUDIO_TEMPERATURE", 0.4),
        "max_tokens": utils.get_env_int("LMSTUDIO_MAX_TOKENS", 2048),
        "target_w": utils.get_env_int("AGENT_IMAGE_W", 1536),
        "target_h": utils.get_env_int("AGENT_IMAGE_H", 864),
        "dump_dir": utils.get_env_str("AGENT_DUMP_DIR", "dumps"),
        "dump_prefix": utils.get_env_str("AGENT_DUMP_PREFIX", "screen_"),
        "dump_start": utils.get_env_int("AGENT_DUMP_START", 1),
        "keep_last_screenshots": utils.get_env_int("AGENT_KEEP_LAST_SCREENSHOTS", 2),
        "keep_last_thinks": utils.get_env_int("AGENT_KEEP_LAST_THINKS", 2),
        "max_steps": utils.get_env_int("AGENT_MAX_STEPS", 200),
        "step_delay": utils.get_env_float("AGENT_STEP_DELAY", 0.4),
    }

    os.makedirs(cfg["dump_dir"], exist_ok=True)

    user_home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    candidates = utils.lmstudio_log_candidates(user_home)

    logs_dir: Optional[Path] = None
    for p in candidates:
        if p.exists():
            logs_dir = p
            break
    if logs_dir is None:
        logs_dir = candidates[0]  # keep for visibility even if missing

    _execution_state["logs_dir"] = logs_dir
    _execution_state["start_dt"] = datetime.now()

    try:
        out = run_agent(scenarios.SYSTEM_PROMPT, task_prompt, scenarios.TOOLS_SCHEMA, cfg)
        _execution_state["end_dt"] = datetime.now()
        if out:
            print(out)
        _handle_cleanup(interrupted=False)

    except Exception as e:
        _execution_state["end_dt"] = datetime.now()
        print(f"\nException occurred: {e}", file=sys.stderr)
        _handle_cleanup(interrupted=True)
        raise


if __name__ == "__main__":
    main()
