import os
import re
import sys
import json
import time
import urllib.parse
import subprocess
import urllib.request
import tarfile
from seleniumbase import SB

# ================= 配置区域 =================
HY2_URI = os.environ.get("HY2_URI", "").strip().strip('"').strip("'")
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "").strip().strip('"').strip("'")
TARGET_HOME = "https://codnex.xyz/"
OVERVIEW_URL = "https://codnex.xyz/dashboard/free-hosting/247a2b85-354e-4f9a-8290-94decd8fe187"
RENEWAL_URL = f"{OVERVIEW_URL}/renewal"
LOCAL_PROXY_PORT = 10808
# ===========================================


def setup_and_start_singbox(hy2_uri: str):
    """解析 Hysteria2 链接并下载启动 sing-box"""
    parsed = urllib.parse.urlparse(hy2_uri)
    password = parsed.username
    server = parsed.hostname
    port = parsed.port
    qs = urllib.parse.parse_qs(parsed.query)

    sni = qs.get("sni", [server])[0]
    alpn = qs.get("alpn", ["h3"])
    insecure = qs.get("insecure", ["0"])[0] in ("1", "true", "True")

    if not os.path.exists("./sing-box"):
        print("[*] 正在下载 sing-box...")
        sb_version = "1.11.4"
        url = f"https://github.com/SagerNet/sing-box/releases/download/v{sb_version}/sing-box-{sb_version}-linux-amd64.tar.gz"
        urllib.request.urlretrieve(url, "sb.tar.gz")
        with tarfile.open("sb.tar.gz", "r:gz") as tar:
            for member in tar.getmembers():
                if member.name.endswith("/sing-box"):
                    member.name = "sing-box"
                    tar.extract(member, ".")
        os.chmod("./sing-box", 0o755)
        os.remove("sb.tar.gz")

    config = {
        "log": {"level": "warn"},
        "inbounds": [
            {
                "type": "mixed",
                "tag": "mixed-in",
                "listen": "127.0.0.1",
                "listen_port": LOCAL_PROXY_PORT
            }
        ],
        "outbounds": [
            {
                "type": "hysteria2",
                "tag": "hy2-out",
                "server": server,
                "server_port": port,
                "password": password,
                "tls": {
                    "enabled": True,
                    "server_name": sni,
                    "insecure": insecure,
                    "alpn": alpn
                }
            }
        ]
    }

    with open("sb_config.json", "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    print(f"[*] 启动 sing-box 代理 (127.0.0.1:{LOCAL_PROXY_PORT})...")
    proc = subprocess.Popen(
        ["./sing-box", "run", "-c", "sb_config.json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    time.sleep(3)
    if proc.poll() is not None:
        raise RuntimeError("sing-box 启动失败，请检查 HY2_URI 格式是否正确")
    return proc


def verify_proxy(port: int):
    """验证 sing-box 本地代理连通性（不输出 IP）"""
    print("[*] 正在测试 sing-box 代理连通性...")
    proxy_url = f"http://127.0.0.1:{port}"
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
    )
    try:
        req = urllib.request.Request(
            "https://ipinfo.io/json",
            headers={"User-Agent": "curl/8.0"}
        )
        with opener.open(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            country = data.get("country", "Unknown")
            print(f"[+] sing-box 代理可用！出口地区: {country}")
    except Exception as e:
        raise RuntimeError(f"sing-box 代理测试失败，无法访问外网: {e}")


def get_clean_text(sb) -> str:
    """获取页面纯可见文本（排除 noscript HTML 源码）"""
    try:
        return sb.execute_script("(() => (document.body ? document.body.innerText : ''))()") or ""
    except Exception:
        return ""


def scroll_all_containers(sb):
    """滚动页面及所有内部滚动容器到底部"""
    js = """
    (() => {
        window.scrollTo(0, document.body.scrollHeight);
        const all = document.querySelectorAll('*');
        for (const el of all) {
            if (el.scrollHeight > el.clientHeight + 5) {
                el.scrollTop = el.scrollHeight;
            }
        }
        return true;
    })()
    """
    try:
        sb.execute_script(js)
    except Exception:
        pass


def get_cf_turnstile_token_len(sb) -> int:
    """检查 Cloudflare Turnstile 是否已生成有效验证 Token"""
    js = """
    (() => {
        const els = document.querySelectorAll(
            'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]'
        );
        for (const el of els) {
            if (el.value && el.value.trim().length > 20) {
                return el.value.trim().length;
            }
        }
        return 0;
    })()
    """
    try:
        return int(sb.execute_script(js) or 0)
    except Exception:
        return 0


def click_by_text(sb, texts: list, timeout: int = 15, require_enabled: bool = False, auto_scroll: bool = False) -> bool:
    """使用 IIFE JS 按文本查找可见按钮/链接并点击"""
    end_time = time.time() + timeout
    targets_json = json.dumps(texts, ensure_ascii=False)
    req_enabled_js = "true" if require_enabled else "false"
    js = f"""
    (() => {{
        const targets = {targets_json};
        const requireEnabled = {req_enabled_js};
        const els = Array.from(document.querySelectorAll('a, button, [role="button"]'));
        for (const target of targets) {{
            for (const el of els) {{
                const text = (el.innerText || el.textContent || '').trim();
                if (text.toLowerCase().includes(target.toLowerCase())) {{
                    const rect = el.getBoundingClientRect();
                    const style = window.getComputedStyle(el);
                    const opacity = parseFloat(style.opacity || '1');
                    const isDisabled = Boolean(el.disabled)
                        || el.getAttribute('aria-disabled') === 'true'
                        || style.pointerEvents === 'none'
                        || style.cursor === 'not-allowed'
                        || opacity < 0.7;
                    if (rect.width > 0 && rect.height > 0 && (!requireEnabled || !isDisabled)) {{
                        el.scrollIntoView({{block: 'center'}});
                        el.click();
                        return text;
                    }}
                }}
            }}
        }}
        return "";
    }})()
    """
    while time.time() < end_time:
        if auto_scroll:
            scroll_all_containers(sb)
        try:
            clicked = sb.execute_script(js)
            if clicked:
                print(f"[+] 成功点击元素: {clicked}")
                return True
        except Exception as e:
            print(f"[!] 元素定位重试中: {e}")
        sb.sleep(1)
    return False


def inject_discord_token(sb, token: str):
    """在 Discord 域下注入 Token 并验证是否进入 @me"""
    print("[*] 正在打开 Discord 登录页...")
    sb.open("https://discord.com/login")
    sb.sleep(4)

    js_code = f"""
    const token = "{token}";
    setInterval(() => {{
        const iframe = document.createElement('iframe');
        document.body.appendChild(iframe);
        iframe.contentWindow.localStorage.token = `"${{token}}"`;
    }}, 50);
    setTimeout(() => {{
        window.location.href = "https://discord.com/channels/@me";
    }}, 1500);
    """
    sb.execute_script(js_code)
    sb.sleep(8)

    curr = sb.get_current_url()
    print(f"[*] Discord 注入后 URL: {curr}")
    if "/login" in curr:
        raise RuntimeError("Discord Token 登录失败（可能 Token 已过期、格式有误或触发了账号验证）")
    print("[+] Discord 账号登录成功！")


def handle_discord_oauth(sb):
    """处理 Discord OAuth2 授权页面并等待跳回 codnex.xyz"""
    print("[*] 检测到 Discord 授权页面，等待界面加载并滚动权限列表...")
    sb.sleep(5)

    auth_texts = ["Authorize", "授权", "批准", "Allow", "允许", "Continue", "继续"]
    clicked = click_by_text(sb, auth_texts, timeout=20, require_enabled=True, auto_scroll=True)
    if not clicked:
        raise RuntimeError("卡在 Discord OAuth2 授权页面，未能找到可点击的授权按钮")

    print("[*] 已点击授权按钮，等待回调跳转回 codnex.xyz...")
    for _ in range(20):
        sb.sleep(1)
        curr = sb.get_current_url()
        if "codnex.xyz" in curr and "/api/auth/" not in curr:
            print(f"[+] 成功跳转回站点: {curr}")
            return True

    curr = sb.get_current_url()
    if "discord.com" in curr:
        raise RuntimeError(f"点击授权后未能跳回 codnex.xyz，当前停留在: {curr}")
    return True


def wait_for_cf_turnstile(sb) -> bool:
    """真正等待 Cloudflare Turnstile 生成 Token，期间按需触发点击"""
    print("[*] 等待 Cloudflare Security Check 生成验证 Token...")
    sb.sleep(5)

    for attempt in range(1, 13):
        token_len = get_cf_turnstile_token_len(sb)
        if token_len > 20:
            print(f"[+] Cloudflare Turnstile 验证已通过！(Token 长度: {token_len})")
            return True

        print(f"[*] 第 {attempt}/12 次检查 CF Turnstile (Token 长度: {token_len})，尝试触发点击...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"[!] uc_gui_click_captcha 提示: {e}")

        sb.sleep(5)
        token_len = get_cf_turnstile_token_len(sb)
        if token_len > 20:
            print(f"[+] Cloudflare Turnstile 验证已通过！(Token 长度: {token_len})")
            return True

    return False


def is_renewal_locked(text: str) -> bool:
    """判断是否已处于续期锁定（续期成功或未到续期时间）"""
    lower = text.lower()
    return (
        "renewal locked" in lower
        or "renewal opens in" in lower
        or "next window opens" in lower
    )


def wait_active_verification(sb, max_wait: int = 65) -> bool:
    """
    静默等待 Active Renewal Verification 30 秒进度条走完（不刷新、不误点），
    直到页面变为 Renewal Locked / Renewal opens in。
    """
    print(f"[*] 正在等待 Active Renewal Verification 进度条完成（最长 {max_wait} 秒，期间保持页面不刷新）...")
    start_ts = time.time()
    last_log = ""

    while time.time() - start_ts < max_wait:
        sb.sleep(3)
        elapsed = int(time.time() - start_ts)
        text = get_clean_text(sb)
        lower = text.lower()

        if is_renewal_locked(text):
            print(f"[+] ({elapsed}s) 续期完成！页面已切换为 Renewal Locked！")
            return True

        # 如果弹出倒计时未结束提示，说明需要返回重试
        if "timer hasn't finished" in lower or "wait for the countdown" in lower:
            print(f"[!] ({elapsed}s) 检测到倒计时未归零提示，等待倒计时结束后重试...")
            return False

        # 提取进度百分比并打印
        pct_match = re.search(r"(\d{1,3}%)", text)
        if "active renewal verification" in lower or "finalizing renewal" in lower or pct_match:
            pct = pct_match.group(1) if pct_match else "进行中"
            msg = f"Active Renewal Verification ({pct})"
            if msg != last_log:
                print(f"[*] ({elapsed}s) {msg}")
                last_log = msg
        elif elapsed >= 10 and "start renewal" in lower:
            # 超过 10 秒仍在初始页且未进入进度条
            print(f"[!] ({elapsed}s) 页面仍停留在 Start Renewal，未进入验证进度条")
            return False

    return is_renewal_locked(get_clean_text(sb))


def execute_renewal_flow(sb) -> bool:
    """执行续期流程（含倒计时拦截自动等待重试与 30 秒进度条监控）"""
    for round_idx in range(1, 4):
        body = get_clean_text(sb)
        if is_renewal_locked(body):
            print("[+] 当前服务器已处于 Renewal Locked（无需续期或已续期成功）！")
            return True

        print(f"[*] ===== 第 {round_idx}/3 轮续期尝试 =====")
        cf_ok = wait_for_cf_turnstile(sb)
        if not cf_ok:
            raise RuntimeError("Cloudflare Turnstile 验证未能生成有效 Token")

        # 留出 2 秒缓冲再点击 Start Renewal
        sb.sleep(2)
        if not click_by_text(sb, ["Start Renewal"], timeout=15, require_enabled=True):
            raise RuntimeError("CF Token 已通过，但未能点击 Start Renewal 按钮")

        # 监控 30 秒进度条
        if wait_active_verification(sb, max_wait=65):
            return True

        # 如果本轮因倒计时拦截失败，等待 32 秒后刷新页面再试
        if round_idx < 3:
            print("[*] 等待 32 秒让服务器倒计时完全归零后重新尝试...")
            sb.sleep(32)
            sb.refresh()
            sb.sleep(5)

    return is_renewal_locked(get_clean_text(sb))


def print_status_summary(title: str, text: str):
    """提取并打印续期关键信息"""
    print(f"================ {title} ================")
    keywords = [
        "renewal locked", "renewal opens in", "next window opens", "safe file deadline",
        "unlocks", "streak", "week", "renewal window", "next renewal", "days elapsed"
    ]
    printed = set()
    for line in text.splitlines():
        line = line.strip()
        if line and line not in printed and any(k in line.lower() for k in keywords):
            print(f"  > {line}")
            printed.add(line)
    print("================================================")


def main():
    if not DISCORD_TOKEN:
        print("[-] 错误: 未检测到 DISCORD_TOKEN 环境变量！")
        sys.exit(1)
    if not HY2_URI:
        print("[-] 错误: 未检测到 HY2_URI 环境变量！")
        sys.exit(1)

    sb_proc = None
    try:
        # 1. 启动并验证 sing-box 代理
        sb_proc = setup_and_start_singbox(HY2_URI)
        verify_proxy(LOCAL_PROXY_PORT)
        proxy_str = f"127.0.0.1:{LOCAL_PROXY_PORT}"

        with SB(uc=True, xvfb=True, proxy=proxy_str, locale_code="en-US") as sb:
            try:
                # 2. 登录 Discord
                inject_discord_token(sb, DISCORD_TOKEN)

                # 3. 访问 Code Nexus 首页并点击 Login with Discord
                print(f"[*] 访问 {TARGET_HOME}")
                sb.open(TARGET_HOME)
                sb.sleep(4)

                if click_by_text(sb, ["Login with Discord", "Get Started with Discord"], timeout=10):
                    print("[*] 已触发 Discord 登录，等待跳转...")
                    for _ in range(12):
                        sb.sleep(1)
                        if "discord.com" in sb.get_current_url():
                            break

                    if "discord.com" in sb.get_current_url():
                        handle_discord_oauth(sb)
                else:
                    print("[*] 首页未发现 Login with Discord 按钮，可能已处于登录状态")

                print(f"[*] 授权流程后当前页面: {sb.get_current_url()}")
                sb.sleep(3)

                # 4. 进入续期页面
                print(f"[*] 正在进入续期页面: {RENEWAL_URL}")
                sb.uc_open_with_reconnect(RENEWAL_URL, reconnect_time=5)
                sb.sleep(5)

                actual_url = sb.get_current_url()
                print(f"[*] 实际加载页面 URL: {actual_url}")
                body_check = get_clean_text(sb)
                if "/renewal" not in actual_url or "HTTP 401" in body_check or "Hosting Service Not Found" in body_check:
                    raise RuntimeError(f"站点未登录成功或服务异常: {actual_url}")

                # 5. 检查续期状态或执行续期
                if is_renewal_locked(body_check):
                    print("[+] 当前已处于续期锁定状态（已续期/未到续期窗口）")
                    print_status_summary("续期页状态", body_check)
                elif "Start Renewal" in body_check:
                    ok = execute_renewal_flow(sb)
                    print_status_summary("续期后页面状态", get_clean_text(sb))
                    if not ok:
                        raise RuntimeError("3 轮尝试后仍未进入 Renewal Locked 状态，请查看截图排查")
                else:
                    print("[!] 未检测到 Start Renewal 或 Renewal Locked，打印页面摘要：")
                    print_status_summary("当前页面状态", body_check)

                # 6. 前往总览页核验最终 Streak 与 Next Renewal 剩余时间
                print(f"[*] 正在前往总览页核验剩余时间: {OVERVIEW_URL}")
                sb.open(OVERVIEW_URL)
                sb.sleep(6)
                print_status_summary("总览页续期状态", get_clean_text(sb))

            finally:
                try:
                    sb.save_screenshot("renewal_result.png")
                    print("[*] 已保存当前屏幕截图: renewal_result.png")
                except Exception as se:
                    print(f"[!] 保存截图失败: {se}")

    except Exception as e:
        print(f"[-] 运行过程中发生错误: {e}")
        sys.exit(1)
    finally:
        if sb_proc:
            sb_proc.terminate()
            print("[*] 已关闭 sing-box 进程")
        if os.path.exists("sb_config.json"):
            os.remove("sb_config.json")


if __name__ == "__main__":
    main()
