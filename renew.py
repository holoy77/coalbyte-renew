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
HY2_URI = os.environ.get(
    "HY2_URI",
    "hysteria2://801248a8-9b48-4434-bb1d-4c7c0519255c@207.174.28.241:58993/?sni=www.bing.com&alpn=h3&insecure=1#US-Baxet_Group_Inc."
)
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN", "").strip()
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

    # 下载 sing-box (Linux amd64)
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

    print(f"[*] 启动 sing-box 代理 (127.0.0.1:{LOCAL_PROXY_PORT}) -> {server}:{port}")
    proc = subprocess.Popen(
        ["./sing-box", "run", "-c", "sb_config.json"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    time.sleep(3)
    if proc.poll() is not None:
        err = proc.stderr.read().decode()
        raise RuntimeError(f"sing-box 启动失败: {err}")
    return proc


def inject_discord_token(sb, token: str):
    """在 Discord 域下注入 Token 实现免密登录"""
    print("[*] 正在打开 Discord 并注入 Token...")
    sb.open("https://discord.com/login")
    sb.sleep(3)
    js_code = f"""
    function login(token) {{
        setInterval(() => {{
            document.body.appendChild(document.createElement('iframe')).contentWindow.localStorage.token = `"${{token}}"`;
        }}, 50);
        setTimeout(() => {{
            location.reload();
        }}, 1500);
    }}
    login("{token}");
    """
    sb.execute_script(js_code)
    sb.sleep(6)
    print(f"[*] Discord 当前 URL: {sb.get_current_url()}")


def handle_cf_turnstile(sb):
    """等待并尝试点击 Cloudflare Turnstile 验证框"""
    print("[*] 等待 Cloudflare Security Check 加载...")
    sb.sleep(5)
    for attempt in range(1, 7):
        page_text = sb.get_text("body")
        if "成功" in page_text or "Success" in page_text:
            print("[+] Cloudflare 验证已自动通过！")
            return True

        print(f"[*] 第 {attempt} 次尝试触发 CF Turnstile 点击...")
        try:
            # SeleniumBase 内置的 UC 验证码点击方法
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"[!] uc_gui_click_captcha 提示: {e}")

        sb.sleep(5)

    # 最后检查按钮状态是否可点击
    return True


def main():
    if not DISCORD_TOKEN:
        print("[-] 错误: 未检测到 DISCORD_TOKEN 环境变量！")
        sys.exit(1)

    sb_proc = None
    try:
        sb_proc = setup_and_start_singbox(HY2_URI)
        proxy_str = f"127.0.0.1:{LOCAL_PROXY_PORT}"

        # GitHub Actions Linux 环境下使用 uc=True + xvfb=True 模拟有头浏览器以通过 CF 验证
        with SB(uc=True, xvfb=True, proxy=proxy_str, locale_code="zh-CN") as sb:
            # 1. 先预登录 Discord
            inject_discord_token(sb, DISCORD_TOKEN)

            # 2. 打开 Code Nexus 首页并点击 Login with Discord
            print(f"[*] 访问 {TARGET_HOME}")
            sb.uc_open_with_reconnect(TARGET_HOME, reconnect_time=4)
            sb.sleep(3)

            # 如果未登录，点击右上角 Login with Discord
            if "Login with Discord" in sb.get_page_source():
                print("[*] 点击 Login with Discord...")
                sb.click('//*[contains(text(), "Login with Discord")]')
                sb.sleep(5)

                # 处理 Discord OAuth2 授权确认页
                if "discord.com/oauth2" in sb.get_current_url():
                    print("[*] 检测到 Discord OAuth2 授权页面，点击授权按钮...")
                    try:
                        # 匹配常见的授权按钮（Authorize / 授权）
                        sb.click('button[type="submit"]')
                        sb.sleep(6)
                    except Exception as e:
                        print(f"[!] 点击授权按钮异常（可能已自动跳转）: {e}")

            print(f"[*] 登录后当前页面: {sb.get_current_url()}")

            # 3. 跳转到指定续期页面
            print(f"[*] 正在进入续期页面: {RENEWAL_URL}")
            sb.uc_open_with_reconnect(RENEWAL_URL, reconnect_time=5)
            sb.sleep(4)

            # 4. 等待 CF 验证通过
            handle_cf_turnstile(sb)

            # 5. 点击 Start Renewal
            print("[*] 查找并点击 Start Renewal 按钮...")
            btn_xpath = '//button[contains(., "Start Renewal")]'
            sb.wait_for_element_visible(btn_xpath, timeout=20)
            sb.click(btn_xpath)
            print("[+] 已点击 Start Renewal！等待服务器响应...")
            sb.sleep(8)

            # 6. 刷新页面验证剩余时间
            print("[*] 刷新页面检查最新续期状态与剩余时间...")
            sb.refresh()
            sb.sleep(5)

            body_text = sb.get_text("body")
            sb.save_screenshot("renewal_result.png")

            print("================ 页面状态摘要 ================")
            for line in body_text.splitlines():
                line = line.strip()
                if any(k in line.lower() for k in ["renew", "streak", "day", "hour", "remaining", "expire", "ready", "next"]):
                    print(f"  > {line}")
            print("==============================================")

    except Exception as e:
        print(f"[-] 运行过程中发生错误: {e}")
        sys.exit(1)
    finally:
        if sb_proc:
            sb_proc.terminate()
            print("[*] 已关闭 sing-box 进程")


if __name__ == "__main__":
    main()
