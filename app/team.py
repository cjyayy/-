# -*- coding: utf-8 -*-
"""轻量团队账号：密码哈希、角色和权限判断。

这是团队版 MVP，不引入第三方认证服务；适合本机/局域网私有部署。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Dict, Optional

ROLES: Dict[str, Dict[str, str]] = {
    "owner": {"label": "拥有者", "desc": "工作区最高权限；管理管理员和成员"},
    "admin": {"label": "管理员", "desc": "成员、项目、模型、队列和设置"},
    "pm": {"label": "项目负责人", "desc": "建项目、分配任务、推进流程和交付"},
    "translator": {"label": "翻译", "desc": "编辑译文、使用术语表和 AI 辅助"},
    "proofreader": {"label": "校对", "desc": "修改原文/译文、术语和语言质量"},
    "reviewer": {"label": "审片", "desc": "看片、评论、通过或退回"},
    "viewer": {"label": "查看者", "desc": "只读查看项目和字幕"},
    "user": {"label": "用户", "desc": "创建和管理自己的项目，可邀请成员"},
}
ROLE_KEYS = tuple(ROLES)


def hash_password(password: str) -> str:
    """PBKDF2-SHA256，格式 pbkdf2$iterations$salt$hash。"""
    pwd = str(password or "")
    salt = secrets.token_bytes(16)
    it = 240_000
    digest = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt, it)
    return f"pbkdf2${it}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, it_s, salt_s, digest_s = str(stored or "").split("$", 3)
        if kind != "pbkdf2":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", str(password or "").encode("utf-8"),
            bytes.fromhex(salt_s), int(it_s))
        return hmac.compare_digest(digest.hex(), digest_s)
    except Exception:
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def role_of(user: Optional[Dict[str, object]]) -> str:
    return str((user or {}).get("role") or "viewer")


def is_admin(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin")


def can_manage_team(user: Optional[Dict[str, object]]) -> bool:
    return is_admin(user)


def can_manage_settings(user: Optional[Dict[str, object]]) -> bool:
    return is_admin(user)


def can_create_project(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "user")


def can_edit_content(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "translator", "proofreader", "user")


def can_edit_timing(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "proofreader", "user")


def can_run_jobs(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "translator", "proofreader", "user")


def can_render(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "user")


def can_approve(user: Optional[Dict[str, object]]) -> bool:
    return role_of(user) in ("owner", "admin", "pm", "reviewer", "user")


def public_user(user: Optional[Dict[str, object]]) -> Dict[str, object]:
    u = user or {}
    role = role_of(u)
    return {
        "id": u.get("id") or "",
        "username": u.get("username") or "",
        "name": u.get("name") or "",
        "email": u.get("email") or "",
        "avatar": u.get("avatar") or "",
        "role": role,
        "role_label": (ROLES.get(role) or {}).get("label", role),
        "is_admin": is_admin(u),
    }
