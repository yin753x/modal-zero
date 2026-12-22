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

        seen = set()
        opt_idx = 0

        for ip_list_url in ip_list_urls:
            try:
                req = urllib.request.Request(ip_list_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    lines = resp.read().decode("utf-8", errors="ignore").splitlines()

                for line in lines:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue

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
                continue

        sub_urls = [
            f"vless://{uuid}@{addr}:{port}?encryption=none&security=tls&sni={domain}&fp=chrome&insecure=0&allowInsecure=0&type=ws&host={domain}&path=%2F%3Fed%3D2560#{urllib.parse.quote(name)}"
            for addr, port, name in nodes
        ]
        return base64.b64encode("\n".join(sub_urls).encode("utf-8")).decode("utf-8")

    return web_app
