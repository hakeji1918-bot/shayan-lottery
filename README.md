# سامانهٔ ثبت‌نام قرعه‌کشی

برنامهٔ فارسی با دو مسیر جدا:

- صفحهٔ مشتری: `/`
- ورود و پنل مدیریت: `/admin` و `/admin/dashboard`

این برنامه به بک‌اند Python نیاز دارد و روی GitHub Pages قابل اجرا نیست. اطلاعات مشتری و تصاویر فیش در SQLite و پوشهٔ خصوصی سرور ذخیره می‌شوند. تصاویر فقط پس از ورود مدیر قابل دریافت هستند. نام مشتری تنها پس از رضایت صریح او کنار کدهای تأییدشده برای عموم نمایش داده می‌شود.

## راه‌اندازی روی VPS لینوکس

Python 3.10+، یک دامنهٔ متصل به VPS و Nginx با HTTPS لازم است. فایل‌های `.env`، پایگاه‌داده و فیش‌ها را در مخزن Git قرار ندهید.

```sh
sudo mkdir -p /opt/shayan-lottery
sudo chown "$USER":"$USER" /opt/shayan-lottery
git clone https://github.com/hakeji1918-bot/shayan-lottery.git /opt/shayan-lottery
cd /opt/shayan-lottery
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

مقادیر محرمانه را خارج از مخزن در `/etc/shayan-lottery.env` بگذارید و دسترسی فایل را محدود کنید:

```sh
sudo install -m 600 /dev/null /etc/shayan-lottery.env
sudo nano /etc/shayan-lottery.env
```

نمونهٔ متغیرها در `.env.example` است. برای ساخت `SECRET_KEY`:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

برای ساخت هش رمز مدیر، این دستور را در محیط مجازی اجرا کنید و رمز را در prompt وارد کنید؛ رمز خام را در فایل یا مخزن نگذارید:

```sh
.venv/bin/python -c 'from getpass import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass()))'
```

خروجی را در `ADMIN_PASSWORD_HASH` بگذارید. همچنین `CARD_NUMBER` و `CARD_HOLDER` را فقط در فایل محیطی سرور تنظیم کنید. مقدارها را در مخزن عمومی ننویسید.

برای اجرای آزمایشی:

```sh
set -a
. /etc/shayan-lottery.env
set +a
.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8000 app:app
```

نمونه‌های سرویس در `deploy/` هستند. پیش از نصب، `YOUR_DOMAIN` را در پیکربندی Nginx با دامنهٔ خود جایگزین کنید، کاربر سیستمی `lottery` بسازید، `/var/lib/shayan-lottery` را برای آن کاربر ایجاد کنید و در فایل محیطی مقدار `DATA_DIR=/var/lib/shayan-lottery` را بگذارید. سپس پیکربندی Nginx را فعال و TLS را با Certbot صادر کنید. `COOKIE_SECURE=true` را نگه دارید. مسیر داده باید خارج از پوشهٔ وب و دارای پشتیبان‌گیری امن باشد.

پس از راه‌اندازی، لینک‌ها خواهند بود:

- مشتری: `https://YOUR_DOMAIN/`
- مدیریت: `https://YOUR_DOMAIN/admin`

## نصب یک‌دستوری روی VPS Ubuntu/Debian

روی VPS وارد شوید و این فرمان را اجرا کنید؛ دامنه باید قبلاً با DNS به IP VPS اشاره کرده باشد:

```sh
bash -c "$(curl -fsSL https://raw.githubusercontent.com/hakeji1918-bot/shayan-lottery/main/deploy/install.sh)" -- lottery.example.ir
```

باید جای `lottery.example.ir` را با دامنهٔ واقعی خودتان بگذارید. اسکریپت دستورات را با `sudo` اجرا می‌کند، رمز مدیر را هنگام نصب به‌صورت مخفی می‌پرسد و شمارهٔ کارت و نام صاحب کارت را فقط در `/etc/shayan-lottery.env` ذخیره می‌کند. مواردی مانند رمزهای مخفی را در تاریخچهٔ Git قرار نمی‌دهد.

## ملاحظات

- GitHub Pages فقط فایل‌های ایستا ارائه می‌کند و پایگاه‌داده، ورود امن یا دریافت فیش را میزبانی نمی‌کند.
- رسیدهای ثبت‌شده و مشخصات مشتری دادهٔ حساس‌اند. HTTPS، محدودیت دسترسی سرور و پشتیبان‌گیری امن ضروری است.
- پنل تأیید را فقط برای فیش‌هایی به‌کار ببرید که خارج از برنامه بررسی شده‌اند. این برنامه پرداخت را پردازش یا تأیید بانکی نمی‌کند.
