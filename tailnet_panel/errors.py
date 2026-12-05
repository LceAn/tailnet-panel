"""Exceptions shared by the backend modules.

Every error that reaches the HTTP layer carries a machine readable ``code`` and
``hint`` so the UI can explain what to do instead of dumping a stack trace.
"""

from __future__ import annotations

from typing import Optional


class PanelError(Exception):
    """Base class for errors that are safe to show to the user."""

    code = "error"
    status = 500
    hint = ""

    def __init__(self, message: str, *, code: Optional[str] = None,
                 status: Optional[int] = None, hint: Optional[str] = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status is not None:
            self.status = status
        if hint is not None:
            self.hint = hint

    def to_dict(self) -> dict:
        out = {"error": self.message, "code": self.code}
        if self.hint:
            out["hint"] = self.hint
        return out


class TailscaleError(PanelError):
    """The local ``tailscale`` binary is missing, not running, or failed."""

    code = "tailscale_error"


class ControlPlaneError(PanelError):
    """A call to api.tailscale.com failed."""

    code = "api_error"


class ReadOnlyError(PanelError):
    """A write was attempted while the panel runs with ``--readonly``."""

    code = "readonly"
    status = 403
    hint = "重启面板时去掉 --readonly 参数即可修改设置。"
