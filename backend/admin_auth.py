"""管理パスワード（SETTINGS_SECRET）による書き込み操作の認可（51番で 1 つに統一）。

- ``SETTINGS_SECRET_ENABLED`` が ``true``（大文字小文字・前後の空白は問わない）のときだけ有効。
  **フラグが無い・それ以外の値なら必ず無効**（SETTINGS_SECRET に値があっても無効）。
- 無効: 書き込み操作はすべて管理パスワードなしで通る。
- 有効: すべての書き込み操作（機能の切り替えを含む）に ``X-Settings-Key`` が要る。
  SETTINGS_SECRET が空（空白だけを含む）なら、書き込み操作をすべて 403 で拒否する（fail-closed）。

以前の 2 つの仕組み（資格情報の fail-open な ``_check_settings_key`` と pcap の fail-closed な
``_require_settings_key``）は、この ``require_admin`` に置き換えた。

値はテストで差し替えられるようにモジュール変数で持つ（起動時に環境変数から読む）。
"""
from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException

_TRUE_VALUES = frozenset({"true"})


def parse_enabled(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUE_VALUES


#: 管理パスワードの機能そのものが有効か（SETTINGS_SECRET_ENABLED）
_enabled: bool = parse_enabled(os.getenv("SETTINGS_SECRET_ENABLED"))
#: 管理パスワードの値（SETTINGS_SECRET）。比較は前後の空白を除いて行う
_settings_secret: str = os.getenv("SETTINGS_SECRET", "")

SETTINGS_SECRET_REQUIRED = (
    "管理パスワードが有効（SETTINGS_SECRET_ENABLED=true）ですが、SETTINGS_SECRET が設定されていないため、"
    "書き込み操作はすべて拒否されます。.env に SETTINGS_SECRET を設定してバックエンドを再起動し、"
    "画面のサイドバーの「管理パスワード」に同じ値を入力してください"
)
SETTINGS_KEY_INVALID = "Invalid or missing X-Settings-Key header"

#: 認可の対象外のメソッド（読み取り）
READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def is_enabled() -> bool:
    return bool(_enabled)


def secret() -> str:
    return (_settings_secret or "").strip()


def is_configured() -> bool:
    return bool(secret())


def status() -> dict:
    """画面に出す状態（値そのものは返さない）。"""
    return {"enabled": is_enabled(), "configured": is_configured()}


def check(key: str | None) -> tuple[int, str] | None:
    """書き込み操作を許可するか。許可なら None、拒否なら (HTTP ステータス, 理由)。"""
    if not is_enabled():
        return None
    s = secret()
    if not s:
        return 403, SETTINGS_SECRET_REQUIRED
    if not hmac.compare_digest((key or "").strip().encode(), s.encode()):
        return 401, SETTINGS_KEY_INVALID
    return None


def require_admin(x_settings_key: str = Header(default="")) -> None:
    """FastAPI の依存として使う書き込み操作の認可。"""
    denied = check(x_settings_key)
    if denied is not None:
        raise HTTPException(status_code=denied[0], detail=denied[1])
