"""使用者本機設定（不進專案檔、不進 Git）：目前使用者名稱等。

位置：環境變數 GALTL_CONFIG_DIR；否則 Windows 為 %APPDATA%/galtl，其他為 ~/.config/galtl。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    if os.environ.get("GALTL_CONFIG_DIR"):
        return Path(os.environ["GALTL_CONFIG_DIR"])
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "galtl"
    return Path.home() / ".config" / "galtl"


def load() -> dict[str, Any]:
    p = config_dir() / "settings.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):  # 檔案不存在或被改壞：當成沒設定，不要讓編輯譯文跟著失敗
        return {}


def save(settings: dict[str, Any]) -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "settings.json.tmp"
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(d / "settings.json")


def user_name() -> str:
    """目前使用者名稱；空字串表示尚未設定，GUI 應請使用者輸入。"""
    return load().get("user_name", "")


def set_user_name(name: str) -> None:
    s = load()
    s["user_name"] = name.strip()
    save(s)
