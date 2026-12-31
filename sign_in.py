"""
皎月连自动签到/续期脚本。

直接调用签到页面自身使用的 HTTP 接口（登录 -> 预检 -> 签到），不再依赖浏览器和网易滑块，
因此不需要 Playwright、Xvfb 或 ffmpeg。所有失败都会返回非 0 退出码。
"""
import http.cookiejar
from datetime import datetime
import html
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://www.natpierce.cn"
LOGIN_URL = f"{BASE_URL}/pc/login/login.html"
SIGN_IN_URL = f"{BASE_URL}/pc/sign/index.html"
PRE_CHECK_PATH = "/pc/sign/qiandao_bf.html"
SIGN_IN_PATH = "/pc/sign/qiandao.html"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 预检未通过但属于正常幂等状态（例如还没到签到窗口、今天已签到）的关键词
BENIGN_PRECHECK_KEYWORDS = (
    "无需签到",
    "尚未到期",
    "未到期",
    "未到签到",
    "下次可签到",
    "已签到",
    "重复签到",
    "请勿重复",
)


class SignInError(RuntimeError):
    """可预期的登录或签到业务错误。"""


def log(message: str) -> None:
    """立即刷新输出，避免 GitHub Actions 中 stdout/stderr 顺序错乱。"""
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}", flush=True)


def load_dotenv_if_present() -> None:
    """简单读取本地 .env（不覆盖已有环境变量），不依赖 python-dotenv。"""
    env_file = Path(__file__).resolve().parent / ".env"
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


def is_ok(payload: dict) -> bool:
    return str(payload.get("code")) == "200"


def _brief_html_error(text: str) -> str:
    match = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S | re.I)
    if match:
        return html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()
    title = re.search(r"<title[^>]*>(.*?)</title>", text, re.S | re.I)
    if title:
        return html.unescape(title.group(1)).strip()
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()[:160]


class SignInClient:
    def __init__(
        self,
        username: str,
        password: str,
        timeout: int = 20,
        max_retries: int = 3,
        opener=None,
    ):
        self.username = username[3:] if username.startswith("+86") else username
        self.password = password
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.opener = opener or urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )

    def _request(
        self,
        url: str,
        data: dict | None = None,
        ajax: bool = False,
        referer: str | None = None,
        expect_json: bool = False,
    ) -> tuple[dict | None, str, str]:
        """发送请求并返回 (解析后的 JSON 或 None, 原始文本, 最终 URL)。"""
        body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/javascript, */*; q=0.01" if ajax else "text/html,*/*",
        }
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
        if referer:
            headers["Referer"] = referer

        last_error: Exception | None = None
        for attempt in range(self.max_retries):
            last_error = None
            req = urllib.request.Request(url, data=body, headers=headers)
            try:
                with self.opener.open(req, timeout=self.timeout) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
                    final_url = resp.geturl()
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                last_error = SignInError(f"HTTP {exc.code}：{_brief_html_error(raw)}")
                retryable = exc.code in (429, 500, 502, 503, 504)
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
                retryable = True

            if last_error is None:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    payload = None
                if expect_json and not isinstance(payload, dict):
                    raise SignInError(f"接口未返回 JSON（返回页面：{_brief_html_error(text)}）")
                return (payload if isinstance(payload, dict) else None), text, final_url

            if not retryable or attempt >= self.max_retries - 1:
                break
            time.sleep(1 + attempt)

        raise SignInError(f"请求失败（{url}）：{last_error}")

    def login(self) -> None:
        # 先访问登录页建立 Cookie 会话
        self._request(LOGIN_URL)
        log("[登录] 正在登录…")
        payload, _, _ = self._request(
            LOGIN_URL,
            data={"username": self.username, "password": self.password},
            ajax=True,
            referer=LOGIN_URL,
            expect_json=True,
        )
        if not is_ok(payload):
            raise SignInError(f"登录失败（code={payload.get('code')}）：{payload.get('message', payload)}")
        log(f"[登录] 登录成功：{payload.get('message', '')}")

    def get_sign_info(self) -> tuple[str | None, str | None]:
        """读取签到页的服务到期时间与下次可签到时间，同时确认会话未掉线。"""
        _, page_html, final_url = self._request(SIGN_IN_URL)
        if "/login" in final_url.lower():
            raise SignInError(f"登录状态已失效，访问签到页被重定向到 {final_url}")

        plain_text = html.unescape(re.sub(r"<[^>]+>", " ", page_html))
        plain_text = re.sub(r"\s+", " ", plain_text)
        date_pattern = r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})"
        expiry_match = re.search(r"服务到期时间[:：]\s*" + date_pattern, plain_text)
        next_match = re.search(r"下次可签到时间[:：]\s*" + date_pattern, plain_text)
        expiry = expiry_match.group(1) if expiry_match else None
        next_sign = next_match.group(1) if next_match else None
        if expiry:
            log(f"[签到页] 服务到期时间：{expiry}")
        if next_sign:
            log(f"[签到页] 下次可签到时间：{next_sign}")
        return expiry, next_sign

    def _post_sign_api(self, path: str) -> dict:
        payload, _, _ = self._request(
            f"{BASE_URL}{path}",
            data={},
            ajax=True,
            referer=SIGN_IN_URL,
            expect_json=True,
        )
        return payload

    def run(self) -> None:
        self.login()
        self.get_sign_info()

        log("[签到] 正在预检当前是否可签到…")
        pre = self._post_sign_api(PRE_CHECK_PATH)
        if not is_ok(pre):
            message = str(pre.get("message") or pre)
            if any(keyword in message for keyword in BENIGN_PRECHECK_KEYWORDS):
                log(f"[签到] 本次无需签到（正常状态）：{message}")
                return
            raise SignInError(f"签到预检未通过（code={pre.get('code')}）：{message}")

        log("[签到] 预检通过，正在执行签到…")
        result = self._post_sign_api(SIGN_IN_PATH)
        if not is_ok(result):
            raise SignInError(
                f"签到接口返回失败（code={result.get('code')}）：{result.get('message', result)}"
            )
        log(f"[签到] 签到成功：{result.get('message', '')}")

        # 复核签到后的到期时间（复核失败不影响已成功的签到结果）
        try:
            self.get_sign_info()
        except Exception as exc:
            log(f"[警告] 签到后复核页面信息失败：{exc}")


def main() -> int:
    load_dotenv_if_present()
    username = os.getenv("SIGN_IN_USERNAME", "").strip()
    password = os.getenv("SIGN_IN_PASSWORD", "")
    if not username or not password:
        log("[错误] 请设置 SIGN_IN_USERNAME 和 SIGN_IN_PASSWORD 环境变量（或 GitHub Secrets）")
        return 2

    log("=" * 50)
    log("皎月连签到脚本启动")
    log("=" * 50)
    try:
        SignInClient(username, password).run()
        return 0
    except SignInError as exc:
        log(f"[错误] 签到失败：{exc}")
        return 1
    except Exception as exc:
        log(f"[错误] 签到发生未预期异常：{type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
