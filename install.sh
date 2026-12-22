#!/usr/bin/env bash
set -e

TMP_DIR=$(mktemp -d)
cd "$TMP_DIR"

curl -fsSL -o Xray-linux-64.zip https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip
unzip -q Xray-linux-64.zip
mv xray /usr/local/bin/xy
cd /
rm -rf "$TMP_DIR"

# TODO: 将下方 URL 替换为你自己的 GitHub 仓库地址
curl -fsSL -o /etc/xy.json https://raw.githubusercontent.com/yin753x/modal-zero/main/xray-config.json

curl -fsSL -o /usr/local/bin/cf https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
chmod +x /usr/local/bin/cf

curl -fsSL -o /usr/local/bin/sc https://github.com/aptible/supercronic/releases/latest/download/supercronic-linux-amd64
chmod +x /usr/local/bin/sc

# xy startup
cat > /usr/local/bin/start_xy.sh <<'EOF'
#!/usr/bin/env bash

cd /etc
sed -i "s/YOUR_UUID/$U/g" xy.json
exec xy -c xy.json

EOF
chmod +x /usr/local/bin/start_xy.sh

cat > /etc/supervisor/conf.d/xy.conf <<EOF
[program:xy]
command=start_xy.sh
autostart=true
autorestart=true
stdout_logfile=/dev/null
stderr_logfile=/tmp/xy.err.log

EOF

# cf startup
cat > /etc/supervisor/conf.d/cf.conf <<EOF
[program:cf]
command=cf tunnel --no-autoupdate --edge-ip-version auto --protocol http2 run --token %(ENV_T)s
autostart=true
autorestart=true
stdout_logfile=/dev/null
stderr_logfile=/tmp/cf.err.log

EOF

# sc startup
cat > /usr/local/bin/keepalive.sh <<'EOF'
#!/usr/bin/env bash

# sleep random 0~299 seconds
sleep $((RANDOM % 300))

status=$(curl --max-time 10 -o /dev/null -s -w "%{http_code}" "$E/status")
echo "$(date '+%Y-%m-%d %H:%M:%S') - Request: $E/status, Response: $status" > /tmp/keepalive.log

EOF
chmod +x /usr/local/bin/keepalive.sh

cat > /etc/my-crontab <<EOF
*/5 * * * * /usr/local/bin/keepalive.sh

EOF

cat > /etc/supervisor/conf.d/sc.conf <<EOF
[program:sc]
directory=/etc
command=sc my-crontab
autostart=%(ENV_ENABLE_SC)s
autorestart=true
stdout_logfile=/dev/null
stderr_logfile=/tmp/sc.err.log

EOF
