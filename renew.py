import os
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
RENEWAL_URL = "https://codnex.xyz/dashboard/free-hosting/247a2b85-354e-4f9a-8290-94decd8fe187/renewal"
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


def scroll_all_containers(sb):
    """滚动页面及所有内部滚动容器到底部（用于解锁 Discord OAuth2 授权按钮）"""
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


def get_visible_buttons_info(sb) -> list:
    """获取当前页面所有可见按钮的文本与禁用状态，便于排查"""
    js = """
    (() => {
        const res = [];
        const els = Array.from(document.querySelectorAll('a, button, [role="button"]'));
        for (const el of els) {
            const rect = el.getBoundingClientRect();
            const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
            if (rect.width > 0 && rect.height > 0 && text) {
                const isDisabled = Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true';
                res.push(`${text} [disabled=${isDisabled}]`);
            }
        }
        return JSON.stringify(res);
    })()
    """
    try:
        raw = sb.execute_script(js)
        return json.loads(raw) if raw else []
    except Exception:
        return []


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
                    const isDisabled = Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true' || style.pointerEvents === 'none';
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


def is_button_enabled(sb, target_text: str) -> bool:
    """检查指定文本的按钮是否已解锁可点击"""
    target_json = json.dumps(target_text, ensure_ascii=False)
    js = f"""
    (() => {{
        const target = {target_json}.toLowerCase();
        const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
        for (const el of els) {{
            const text = (el.innerText || el.textContent || '').trim().toLowerCase();
            if (text.includes(target)) {{
                const rect = el.getBoundingClientRect();
                const isDisabled = Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true';
                if (rect.width > 0 && rect.height > 0 && !isDisabled) {{
                    return true;
                }}
            }}
        }}
        return false;
    }})()
    """
    try:
        return bool(sb.execute_script(js))
    except Exception:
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

    # 滚动权限框到底部，并尝试点击授权按钮
    auth_texts = ["Authorize", "授权", "批准", "Allow", "允许", "Continue", "继续"]
    clicked = click_by_text(sb, auth_texts, timeout=20, require_enabled=True, auto_scroll=True)

    if not clicked:
        btns = get_visible_buttons_info(sb)
        print(f"[!] 未能点击授权按钮，当前页面可见按钮: {btns}")
        raise RuntimeError("卡在 Discord OAuth2 授权页面，未能找到可点击的授权按钮（请查看截图）")

    print("[*] 已点击授权按钮，等待回调跳转回 codnex.xyz...")
    for _ in range(20):
        sb.sleep(1)
        curr = sb.get_current_url()
        if "codnex.xyz" in curr and "/api/auth/" not in curr:
            print(f"[+] 成功跳转回站点: {curr}")
            return True

    curr = sb.get_current_url()
    print(f"[!] 等待回调超时，当前页面仍停留在: {curr}")
    if "discord.com" in curr:
        raise RuntimeError("点击授权后未能跳回 codnex.xyz（可能触发了验证或授权未生效，请查看截图）")
    return True


def handle_cf_turnstile(sb):
    """等待并尝试触发 Cloudflare Turnstile 验证，直到 Start Renewal 按钮解锁"""
    print("[*] 等待 Cloudflare Security Check 验证完成...")
    sb.sleep(5)
    for attempt in range(1, 9):
        if is_button_enabled(sb, "Start Renewal"):
            print("[+] Cloudflare 验证已通过（Start Renewal 按钮已解锁）！")
            return True

        print(f"[*] 第 {attempt} 次尝试触发 CF Turnstile 验证...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"[!] uc_gui_click_captcha 提示: {e}")

        sb.sleep(5)
        if is_button_enabled(sb, "Start Renewal"):
            print("[+] Cloudflare 验证已通过（Start Renewal 按钮已解锁）！")
            return True
    return False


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

        with SB(uc=True, xvfb=True, proxy=proxy_str, locale_code="zh-CN") as sb:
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

                # 4. 跳转到指定续期页面
                print(f"[*] 正在进入续期页面: {RENEWAL_URL}")
                sb.uc_open_with_reconnect(RENEWAL_URL, reconnect_time=5)
                sb.sleep(5)

                actual_url = sb.get_current_url()
                print(f"[*] 实际加载页面 URL: {actual_url}")
                body_check = sb.get_text("body")
                if "/renewal" not in actual_url or "HTTP 401" in body_check or "Hosting Service Not Found" in body_check:
                    raise RuntimeError(f"站点未登录成功（当前页面返回未授权或重定向）: {actual_url}")

                # 5. 等待 CF 验证通过
                handle_cf_turnstile(sb)

                # 6. 点击 Start Renewal
                if click_by_text(sb, ["Start Renewal"], timeout=15, require_enabled=True):
                    print("[+] 已点击 Start Renewal！等待服务器响应...")
                    sb.sleep(10)
                else:
                    print("[!] 未发现可点击的 Start Renewal 按钮（可能未到续期窗口、已续期或 CF 未通过）")

                # 7. 刷新页面验证剩余时间
                print("[*] 刷新页面检查最新续期状态与剩余时间...")
                sb.refresh()
                sb.sleep(5)

                body_text = sb.get_text("body")
                print("================ 页面状态摘要 ================")
                for line in body_text.splitlines():
                    line = line.strip()
                    if any(k in line.lower() for k in ["renew", "streak", "day", "hour", "remaining", "expire", "ready", "next", "cooldown"]):
                        print(f"  > {line}")
                print("==============================================")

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
