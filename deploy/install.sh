#!/usr/bin/env bash
# 在全新的 Ubuntu 24.04 服务器上安装或更新「前车之鉴」线上体验版。
# 用法：sudo bash install.sh            会问网址和密钥
#       更新时再运行一次即可，密钥、额度和访客数据都保留
set -Eeuo pipefail
trap 'echo; echo "✗ 第 $LINENO 行出错，安装没有完成。把上面最后几行发给我（不要发密钥）。" >&2' ERR

SRC=$(cd "$(dirname "$0")/.." && pwd)
HOME_DIR=/opt/qianche; CODE=$HOME_DIR/code; VENV=$HOME_DIR/venv
CONF=/etc/qianche.env; DATA=/var/lib/qianche
say() { printf '\n— %s\n' "$*"; }
die() { printf '\n✗ %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "请用 root 运行：sudo bash $0"
. /etc/os-release
[ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = 24.04 ] || die "这个脚本只适用于 Ubuntu 24.04，当前是 ${PRETTY_NAME:-未知系统}"
[ "$(uname -m)" = x86_64 ] || die "只支持 x86_64 的服务器，当前是 $(uname -m)"
[ -f "$SRC/data/library.jsonl" ] && [ -f "$SRC/app/server.py" ] || die "文件不全，请重新上传并解压 qianche.tar.gz"
[ "$SRC" != "$CODE" ] || die "请在解压出来的文件夹里运行，不要在 $CODE 里运行"

# ---------- 网址和密钥 ----------
old=""; [ ! -f "$CONF" ] || old=$(sed -n 's/^APP_HOSTS=//p' "$CONF")
read -rp "网址里的域名，没有域名就填服务器公网 IP${old:+（直接回车沿用 $old）}：" SITE </dev/tty
SITE=${SITE:-$old}; SITE=${SITE#http://}; SITE=${SITE#https://}; SITE=${SITE%%/*}; SITE=${SITE,,}
if [[ $SITE =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  IS_IP=1
  echo "会给这个 IP 申请 Let's Encrypt 的免费 https 证书；继续安装表示同意它的服务条款。这个 IP 会出现在公开的证书记录里。"
elif [[ $SITE =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$ ]]; then
  IS_IP=0
  ip=$(getent ahostsv4 "$SITE" | awk 'NR==1{print $1}' || true)
  [ -n "$ip" ] && echo "$SITE 现在指向 $ip，请确认这就是本服务器的公网 IP。" || echo "注意：$SITE 还没有解析到任何地址，https 证书会申请不下来。"
else
  die "“$SITE” 不像域名或 IP"
fi

if [ ! -f "$CONF" ]; then
  read -rsp "OpenCSG 密钥（输入时不显示，粘贴后回车）：" KEY </dev/tty; echo
  [[ $KEY =~ ^[A-Za-z0-9._-]{16,}$ ]] || die "密钥里有空格或其他字符，请重新复制"
  ( umask 077
    cat >"$CONF" <<EOF
OPENCSG_API_KEY=$KEY
APP_HOSTS=$SITE
# 每位访客每天几件、每个网络每天几件
LIMIT_VISITOR=5
LIMIT_IP=30
# 费用上限（元）：每天、累计。到了自动停止新审，示例仍可看
BUDGET_DAY=5
BUDGET_TOTAL=30
# 访客资料保留几小时
KEEP_HOURS=24
EOF
  ); unset KEY
else
  sed -i "s|^APP_HOSTS=.*|APP_HOSTS=$SITE|" "$CONF"
fi
chown root:root "$CONF"; chmod 600 "$CONF"

# ---------- 备用内存 ----------
if [ "$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)" -lt 3000 ] && [ -z "$(swapon --noheadings --show)" ]; then
  say "内存不大，划 2 GB 硬盘当备用内存"
  if [ "$(df --output=avail -m / | tail -1)" -gt 6000 ] && { [ -f /swapfile ] || { fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null; }; } && swapon /swapfile; then
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
  else
    echo "没有成功，先跳过，不影响安装。"
  fi
fi

# ---------- 软件 ----------
say "安装 Python 组件和 Caddy（自动申请 https 证书）"
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
apt-get -o DPkg::Lock::Timeout=300 update -qq
apt-get -o DPkg::Lock::Timeout=300 install -y -qq python3-venv caddy curl nano >/dev/null
id qianche >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin qianche
mkdir -p "$HOME_DIR"
[ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
pip_install() {  # 用法：pip_install 环境目录 包……  先用服务器自带的下载源（云厂商通常配好了内网镜像），不行再换
  local v=$1 src; shift
  for src in "" "-i https://mirrors.aliyun.com/pypi/simple/" "-i https://pypi.org/simple"; do
    [ -z "$src" ] || echo "换个下载源再试……"
    # shellcheck disable=SC2086
    timeout 240 "$v/bin/pip" install -q --disable-pip-version-check --no-cache-dir --only-binary=:all: --timeout 20 --retries 2 $src "$@" </dev/null && return 0
  done
  return 1
}
pip_install "$VENV" -r "$SRC/deploy/requirements.txt"

# ---------- 程序 ----------
say "放好程序"
rm -rf "$CODE.new"; mkdir "$CODE.new"
cp -r "$SRC/app" "$SRC/scripts" "$SRC/data" "$SRC/deploy" "$CODE.new/"
chown -R root:root "$CODE.new"; chmod -R u=rwX,go=rX "$CODE.new"
rm -rf "$CODE.old"; [ ! -d "$CODE" ] || mv "$CODE" "$CODE.old"
mv "$CODE.new" "$CODE"
install -m 755 "$CODE/deploy/qianche" /usr/local/bin/qianche
install -m 644 "$CODE/deploy/qianche.service" /etc/systemd/system/qianche.service

install -m 644 "$CODE/deploy/qianche-cert.service" "$CODE/deploy/qianche-cert.timer" /etc/systemd/system/

if [ -f /etc/caddy/Caddyfile ] && ! grep -q '由前车之鉴安装脚本生成' /etc/caddy/Caddyfile; then cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak-$(date +%s)"; fi
write_caddy() {  # domain：域名，证书由 Caddy 自动管；ip-http：先不加密，用来申请证书；ip-https：IP 证书
  local app='	encode gzip
	handle /demo.mp4 {
		root * /var/www/qianche
		header Cache-Control "public, max-age=3600"
		file_server
	}
	request_body {
		max_size 25MB
	}
	reverse_proxy 127.0.0.1:8080
	header -Server'
  local acme='	handle /.well-known/acme-challenge/* {
		root * /var/www/acme
		file_server
	}'
  {
    echo "# 由前车之鉴安装脚本生成"
    case $1 in
      domain) printf 'https://%s {\n%s\n}\n' "$SITE" "$app" ;;
      ip-http) printf 'http://%s {\n%s\n\thandle {\n%s\n\t}\n}\n' "$SITE" "$acme" "$app" ;;
      ip-https)  # 用 IP 访问时浏览器不会报网站名，要指定默认用哪张证书
        printf '{\n\tdefault_sni %s\n}\nhttp://%s {\n%s\n\thandle {\n\t\tredir https://%s{uri} 308\n\t}\n}\n' "$SITE" "$SITE" "$acme" "$SITE"
        printf 'https://%s {\n\ttls /etc/caddy/ipcert/fullchain.pem /etc/caddy/ipcert/privkey.pem\n%s\n}\n' "$SITE" "$app" ;;
    esac
  } >/etc/caddy/Caddyfile
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || die "网址配置有误，请检查填写的域名或 IP"
  systemctl reload-or-restart caddy
}
mkdir -p /var/www/qianche  # 演示视频放这里：demo.mp4，更新程序时不会动它
systemctl daemon-reload
systemctl enable -q qianche caddy
if [ "$IS_IP" = 0 ]; then
  systemctl disable -q --now qianche-cert.timer 2>/dev/null || true
  write_caddy domain
else
  say "给 IP 申请 https 证书（Let's Encrypt，免费）"
  mkdir -p /var/www/acme
  [ -x "$HOME_DIR/certbot/bin/python" ] || python3 -m venv "$HOME_DIR/certbot"
  [ -f /etc/caddy/ipcert/fullchain.pem ] && grep -q "^https://$SITE " /etc/caddy/Caddyfile || write_caddy ip-http
  if pip_install "$HOME_DIR/certbot" certbot==5.12.1 &&
     timeout 180 "$HOME_DIR/certbot/bin/certbot" certonly -n -q --cert-name qianche-ip --webroot -w /var/www/acme --ip-address "$SITE" \
       --required-profile shortlived --agree-tos --register-unsafely-without-email --keep-until-expiring --deploy-hook "/usr/local/bin/qianche cert-install"; then
    qianche cert-install
    write_caddy ip-https
    systemctl enable -q --now qianche-cert.timer
  else
    echo "证书没有申请下来（多半是 80 端口没放行），先用不加密的 http。放行后再运行一次本脚本。"
    write_caddy ip-http
  fi
fi

say "启动"
systemctl restart qianche
if qianche check; then echo "安装完成。"; else echo "程序已装好，但还有上面标 ✗ 的问题。"; fi
