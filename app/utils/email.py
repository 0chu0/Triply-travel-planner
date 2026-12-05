"""邮箱验证码发送与校验（注册用）。

- 生成 4 位「字母+数字」随机验证码（含大小写字母，去掉易混字符 0O1lI）。
- 通过 SMTP（SSL，QQ/163 用 465 端口）真实发送。
- 验证码带过期时间（默认 5 分钟），存进程内存；重启会失效（用户重发即可）。
- 发送失败不抛到用户，返回 (ok, message) 由接口决定提示。

安全：SMTP_AUTH_CODE 是邮箱「授权码」，从 .env 读取，绝不写死/回显。
"""
import random
import smtplib
import ssl
import time
from email.mime.text import MIMEText
from email.header import Header

from app.config import settings
from app.utils.logger import app_logger

# 内存存储：email -> (code, expire_ts)
_CODE_STORE: dict[str, tuple[str, float]] = {}
# 简单发送限流：email -> last_sent_ts
_LAST_SENT: dict[str, float] = {}
_RESEND_INTERVAL = 60  # 同号 60 秒内不重复发

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def generate_code(length: int = 4) -> str:
    """生成 length 位「字母+数字」随机码。"""
    return "".join(random.choice(_ALPHABET) for _ in range(length))


def _send_smtp(to_email: str, code: str) -> tuple[bool, str]:
    host = settings.smtp_host
    port = int(settings.smtp_port)
    user = settings.smtp_user
    auth = settings.smtp_auth_code
    sender = settings.smtp_from or user
    if not (user and auth):
        return False, "邮件服务未配置（缺 SMTP_USER / SMTP_AUTH_CODE）"

    body = (
        f"您的注册验证码是：{code}\n\n"
        f"5 分钟内有效，请勿泄露给他人。\n"
        f"若非本人操作，请忽略本邮件。"
    )
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header("注册验证码", "utf-8")
    msg["From"] = sender
    msg["To"] = to_email

    try:
        ctx = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as server:
            server.login(user, auth)
            server.sendmail(sender, [to_email], msg.as_string())
        return True, "验证码已发送"
    except Exception as e:  # noqa: BLE001
        app_logger.warning(f"⚠️ 验证码邮件发送失败: {e}")
        return False, "验证码发送失败，请稍后重试"


def send_verification_code(to_email: str) -> tuple[bool, str]:
    """生成并发送验证码。返回 (是否成功, 提示语)。"""
    now = time.time()
    last = _LAST_SENT.get(to_email, 0)
    if now - last < _RESEND_INTERVAL:
        return False, f"发送过于频繁，请 {int(_RESEND_INTERVAL - (now - last))} 秒后再试"

    code = generate_code(4)
    ok, msg = _send_smtp(to_email, code)
    if not ok:
        return False, msg

    _CODE_STORE[to_email] = (code, now + settings.email_code_ttl_seconds)
    _LAST_SENT[to_email] = now
    return True, "验证码已发送，请查收邮箱"


def verify_code(to_email: str, code: str) -> bool:
    """校验验证码（存在、匹配、未过期）。成功后清除，防重放。"""
    item = _CODE_STORE.get(to_email)
    if not item:
        return False
    stored, expire = item
    if time.time() > expire:
        _CODE_STORE.pop(to_email, None)
        return False
    if code.strip() == stored:
        _CODE_STORE.pop(to_email, None)
        return True
    return False