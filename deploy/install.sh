#!/bin/bash
set -Eeuo pipefail

DOMAIN="${1:-}"
APP_DIR="/opt/shayan-lottery"
DATA_DIR="/var/lib/shayan-lottery"
ENV_FILE="/etc/shayan-lottery.env"
REPO="https://github.com/hakeji1918-bot/shayan-lottery.git"

if [[ $EUID -ne 0 ]]; then
  echo "این اسکریپت باید با sudo یا از حساب root اجرا شود." >&2
  exit 1
fi
if [[ -z "$DOMAIN" || "$DOMAIN" == "example.com" || "$DOMAIN" == "lottery.example.ir" || "$DOMAIN" != *.* ]]; then
  echo "دامنهٔ واقعی را به‌عنوان آرگومان وارد کنید: sudo bash install.sh lottery.yourdomain.ir" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y git python3 python3-venv python3-pip nginx certbot python3-certbot-nginx

if ! getent passwd lottery >/dev/null; then
  adduser --system --group --home /nonexistent --no-create-home lottery
fi

mkdir -p "$APP_DIR" "$DATA_DIR" /run/shayan-lottery
chown lottery:lottery "$DATA_DIR" /run/shayan-lottery
chmod 700 "$DATA_DIR"

if [[ -d "$APP_DIR/.git" ]]; then
  git -C "$APP_DIR" fetch --prune origin
  git -C "$APP_DIR" checkout main
  git -C "$APP_DIR" pull --ff-only origin main
else
  if [[ -n "$(find "$APP_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
    echo "پوشهٔ $APP_DIR غیرخالی است اما مخزن Git نیست؛ آن را بررسی کنید." >&2
    exit 1
  fi
  git clone "$REPO" "$APP_DIR"
fi

chown -R root:root "$APP_DIR"
chmod 755 "$APP_DIR"
cd "$APP_DIR"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt

read -r -s -p "رمز مدیر را وارد کنید: " ADMIN_PASSWORD
echo
if [[ ${#ADMIN_PASSWORD} -lt 12 ]]; then
  echo "رمز مدیر باید حداقل ۱۲ نویسه باشد." >&2
  exit 1
fi
ADMIN_PASSWORD_HASH="$(
  printf '%s' "$ADMIN_PASSWORD" |
  .venv/bin/python -c 'import sys; from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(sys.stdin.read()))'
)"
unset ADMIN_PASSWORD

read -r -p "شمارهٔ کارت (اختیاری): " CARD_NUMBER
read -r -p "نام صاحب کارت (اختیاری): " CARD_HOLDER
read -r -p "آدرس گروه روبیکا (اختیاری): " GROUP_URL
read -r -p "آدرس پشتیبانی (اختیاری): " SUPPORT_URL

SECRET_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
umask 077
escape_env() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '"%s"' "$value"
}
cat > "$ENV_FILE" <<EOF
SECRET_KEY=$(escape_env "$SECRET_KEY")
ADMIN_PASSWORD_HASH=$(escape_env "$ADMIN_PASSWORD_HASH")
COOKIE_SECURE=true
DATA_DIR=$DATA_DIR
PRICE=100000
CAPACITY=100
PRIZE=1000000
SCHEDULE=$(escape_env "هر شب ساعت ۹")
CARD_NUMBER=$(escape_env "$CARD_NUMBER")
CARD_HOLDER=$(escape_env "$CARD_HOLDER")
GROUP_URL=$(escape_env "$GROUP_URL")
SUPPORT_URL=$(escape_env "$SUPPORT_URL")
EOF
chown root:lottery "$ENV_FILE"
chmod 640 "$ENV_FILE"
unset SECRET_KEY ADMIN_PASSWORD_HASH CARD_NUMBER CARD_HOLDER

sed "s/YOUR_DOMAIN/$DOMAIN/g" "$APP_DIR/deploy/nginx.conf" >/etc/nginx/sites-available/shayan-lottery
ln -sfn /etc/nginx/sites-available/shayan-lottery /etc/nginx/sites-enabled/shayan-lottery
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx

install -m 644 "$APP_DIR/deploy/shayan-lottery.service" /etc/systemd/system/shayan-lottery.service
systemctl daemon-reload
systemctl enable --now shayan-lottery

certbot --nginx --non-interactive --agree-tos --redirect --register-unsafely-without-email -d "$DOMAIN"

systemctl restart nginx shayan-lottery
sleep 2
systemctl is-active --quiet shayan-lottery
curl -fsS -o /dev/null "http://127.0.0.1/" || true

echo
echo "نصب انجام شد."
echo "صفحهٔ مشتری: https://$DOMAIN/"
echo "پنل مدیریت: https://$DOMAIN/admin"
