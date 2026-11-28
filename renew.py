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


def click_xpath(sb, xpath: str, timeout: int = 15) -> bool:
    """使用原生 Selenium XPath 查找并点击可见元素，避免 CSS 选择器解析错误"""
    end_time = time.time() + timeout
    while time.time() < end_time:
        elements = sb.driver.find_elements("xpath", xpath)
        for el in elements:
            try:
                if el.is_displayed():
                    sb.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                    time.sleep(0.5)
                    try:
                        el.click()
                    except Exception:
                        sb.driver.execute_script("arguments[0].click();", el)
                    return True
            except Exception:
                continue
        time.sleep(1)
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


def handle_cf_turnstile(sb):
    """等待并尝试点击 Cloudflare Turnstile 验证框"""
    print("[*] 等待 Cloudflare Security Check 加载...")
    sb.sleep(5)
    for attempt in range(1, 7):
        page_text = sb.get_text("body")
        if "成功" in page_text or "Success" in page_text:
            print("[+] Cloudflare 验证已通过！")
            return True

        print(f"[*] 第 {attempt} 次尝试触发 CF Turnstile 点击...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"[!] uc_gui_click_captcha 提示: {e}")

        sb.sleep(5)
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
        sb_proc = setup_and_start_singbox(HY2_URI)
        proxy_str = f"127.0.0.1:{LOCAL_PROXY_PORT}"

        with SB(uc=True, xvfb=True, proxy=proxy_str, locale_code="zh-CN") as sb:
            try:
                # 1. 先登录 Discord 并确认成功
                inject_discord_token(sb, DISCORD_TOKEN)

                # 2. 访问 Code Nexus 首页并点击 Login with Discord
                print(f"[*] 访问 {TARGET_HOME}")
                sb.uc_open_with_reconnect(TARGET_HOME, reconnect_time=4)
                sb.sleep(4)

                login_xpath = '//a[contains(., "Login with Discord")] | //button[contains(., "Login with Discord")]'
                if click_xpath(sb, login_xpath, timeout=10):
                    print("[+] 已点击 Login with Discord，等待跳转...")
                    sb.sleep(6)

                    # 如果跳转到 Discord OAuth2 授权确认页
                    if "discord.com" in sb.get_current_url():
                        print("[*] 检测到 Discord 授权页面，等待并点击授权按钮...")
                        sb.sleep(3)
                        auth_xpath = '//button[@type="submit"] | //button[contains(., "Authorize")] | //button[contains(., "授权")]'
                        if click_xpath(sb, auth_xpath, timeout=10):
                            print("[+] 已点击 Discord 授权按钮，等待跳回...")
                            sb.sleep(6)
                else:
                    print("[*] 未发现 Login with Discord 按钮，可能已处于登录状态")

                print(f"[*] 授权流程后当前页面: {sb.get_current_url()}")

                # 3. 跳转到指定续期页面
                print(f"[*] 正在进入续期页面: {RENEWAL_URL}")
                sb.uc_open_with_reconnect(RENEWAL_URL, reconnect_time=5)
                sb.sleep(5)

                actual_url = sb.get_current_url()
                print(f"[*] 实际加载页面 URL: {actual_url}")
                if "/renewal" not in actual_url:
                    raise RuntimeError(f"未能进入续期页，被重定向到了: {actual_url}")

                # 4. 等待 CF 验证通过
                handle_cf_turnstile(sb)

                # 5. 检查并点击 Start Renewal
                btn_xpath = '//button[contains(., "Start Renewal")]'
                if click_xpath(sb, btn_xpath, timeout=15):
                    print("[+] 已点击 Start Renewal！等待服务器响应...")
                    sb.sleep(8)
                else:
                    print("[!] 未发现 Start Renewal 按钮（可能当前未到续期窗口或已续期），输出当前页面状态：")

                # 6. 刷新页面验证剩余时间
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
