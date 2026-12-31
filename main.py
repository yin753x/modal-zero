import modal
import subprocess
import os
import base64

# 与 XHTTP 版 xray-config.json 保持一致（若后续修改 install.sh / xray-config.json 或想升级 Xray，请递增此数值）
INSTALL_SCRIPT_VERSION = 3

# Optional deploy-time settings (read when `modal deploy` loads this file):
#   MODAL_APP_NAME          Modal App name (and matching Secret name). Defaults to "zero".
#   NODE_APP_NAME           Custom node name segment for `modal-{NODE_APP_NAME}-...`. Defaults to MODAL_APP_NAME.
#   MODAL_REGION            Comma-separated region ids (e.g. "us-east" or "ap-northeast-1,eu-west-1").
#                           Unset or empty = Modal default scheduling (no fixed region).
#                           See https://modal.com/docs/guide/region-selection
#   MODAL_NONPREEMPTIBLE    Set to the string "true" to enable nonpreemptible on the Function; omit or "false" otherwise.
#
# Optional runtime settings (read from Modal Secret):
#   IP_LIST_URLS            Comma/newline separated preferred IP list URLs.
#   MAX_OPT_NODES           Maximum number of preferred nodes to append (default: 10).
#   ECH_CONFIG              Custom ECH config string, or "off" to disable ECH query parameter.
def _modal_app_name():
    name = os.environ.get("MODAL_APP_NAME", "").strip()
    return name or "zero"

def _node_app_name(app_name: str):
    custom = os.environ.get("NODE_APP_NAME", "").strip()
    return custom or app_name

def _modal_function_options():
    """Build optional kwargs for @app.function from environment (CI / local deploy)."""
    opts = {}
    raw_region = os.environ.get("MODAL_REGION", "").strip()
    if raw_region:
        parts = [p.strip() for p in raw_region.split(",") if p.strip()]
        if parts:
            opts["region"] = parts
    if os.environ.get("MODAL_NONPREEMPTIBLE", "").strip() == "true":
        opts["nonpreemptible"] = True
    return opts

APP_NAME = _modal_app_name()
NODE_PREFIX = _node_app_name(APP_NAME)
app = modal.App(APP_NAME)
vevc_image = (
    modal.Image.debian_slim()
        .apt_install("curl", "unzip", "supervisor", "procps")
        .run_commands(
            f'curl -fsSL "https://raw.githubusercontent.com/yin753x/modal-zero/main/install.sh?v={INSTALL_SCRIPT_VERSION}" | bash'
        )
        .pip_install("fastapi[standard]")
)

_supervisor_started = False

def start_supervisor():
    global _supervisor_started
    if not _supervisor_started:
        os.environ["ENABLE_SC"] = "true" if "E" in os.environ else "false"
        subprocess.run(["supervisord"], env=os.environ.copy())
        _supervisor_started = True

@app.function(
    image=vevc_image,
    secrets=[
        modal.Secret.from_name(APP_NAME),
        modal.Secret.from_dict({"NODE_APP_NAME": NODE_PREFIX}),
    ],
    min_containers=1,
    max_containers=1,
    scaledown_window=1200,
    **_modal_function_options(),
)
@modal.asgi_app()
def main():
    from fastapi import FastAPI
    from fastapi.responses import PlainTextResponse

    start_supervisor()
    web_app = FastAPI()
    uuid = os.environ["U"]

    @web_app.get("/status", response_class=PlainTextResponse)
    async def status():
        start_supervisor()
        return "UP"

    @web_app.get(f"/{uuid}", response_class=PlainTextResponse)
    async def sub():
        import urllib.request
        import urllib.parse

        start_supervisor()
        domain = os.environ["D"]
        node_prefix = os.environ.get("NODE_APP_NAME", "").strip() or APP_NAME

        # ECH 配置：默认使用 Cloudflare ECH + 阿里 DoH；如需关闭可在 Modal Secret 中设 ECH_CONFIG=off
        ech_config = os.environ.get(
            "ECH_CONFIG",
            "cloudflare-ech.com+https://dns.alidns.com/dns-query",
        ).strip()
        ech_param = (
            ""
            if not ech_config or ech_config.lower() == "off"
            else f"&ech={urllib.parse.quote(ech_config, safe='')}"
        )

        # 保留原直连节点，防止外部列表拉取失败时订阅为空
        nodes = [(domain, "443", f"modal-{node_prefix}-argo")]

        raw_urls = os.environ.get("IP_LIST_URLS", "").strip()
        if raw_urls:
            ip_list_urls = [
                u.strip()
                for u in raw_urls.replace("\r", ",").replace("\n", ",").split(",")
                if u.strip()
            ]
        else:
            ip_list_urls = ["https://bestcf.tools12345.com/domain/qms/all.txt"]

        # 限制优选节点总数，避免订阅节点过多导致面板整组测速超时（默认 10 个，可在 Modal Secret 中设 MAX_OPT_NODES 自定义）
        raw_max = os.environ.get("MAX_OPT_NODES", "").strip()
        try:
            max_opt_nodes = int(raw_max) if raw_max else 10
        except ValueError:
            max_opt_nodes = 10
        if max_opt_nodes <= 0:
            max_opt_nodes = 10

        seen = set()
        opt_idx = 0

        for ip_list_url in ip_list_urls:
            if opt_idx >= max_opt_nodes:
                break
            try:
                req = urllib.request.Request(ip_list_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    lines = resp.read().decode("utf-8", errors="ignore").splitlines()

                for line in lines:
                    if opt_idx >= max_opt_nodes:
                        break
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue

                    # 兼容 IP、IP:端口、IP#备注、IP:端口#备注 四种格式（忽略备注，统一按 1, 2, 3... 排序）
                    addr_part = line.split("#", 1)[0].strip()
                    if not addr_part:
                        continue

                    if ":" in addr_part:
                        ip, port = addr_part.rsplit(":", 1)
                    else:
                        ip, port = addr_part, "443"

                    ip, port = ip.strip(), port.strip()
                    dedup_key = (ip, port)
                    if dedup_key in seen:
                        continue
                    seen.add(dedup_key)

                    opt_idx += 1
                    name = f"modal-{node_prefix}-优选{opt_idx}"
                    nodes.append((ip, port, name))
            except Exception:
                # 单个列表超时或失败时跳过，继续拉取下一个链接
                continue

        sub_urls = [
            f"vless://{uuid}@{addr}:{port}?encryption=none&security=tls&sni={domain}&fp=chrome&alpn=h2&type=xhttp&host={domain}&path=%2Fxhttp&mode=packet-up{ech_param}#{urllib.parse.quote(name)}"
            for addr, port, name in nodes
        ]
        return base64.b64encode("\n".join(sub_urls).encode("utf-8")).decode("utf-8")

    return web_app
