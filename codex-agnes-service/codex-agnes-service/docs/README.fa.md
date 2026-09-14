# راهنمای استقرار سرویس اشتراکی Codex + Agnes

این مخزن یک خط مبنای قابل‌استقرار برای Ubuntu 24.04 است: هر تیم یک حساب لینوکسی مستقل، home با مجوز `0700`، کلید SSH اختصاصی، سهمیهٔ CPU/RAM/process و کلید مجازی قابل‌لغو برای Gateway دریافت می‌کند. فقط مدل `agnes-2.5-flash` در Gateway مجاز است.

## نکتهٔ تعیین‌کننده دربارهٔ پروتکل

طبق کاتالوگ رسمی Agnes در تاریخ ۳۰ ژوئیهٔ ۲۰۲۶، مدل `agnes-2.5-flash` روی `POST /v1/chat/completions` عرضه می‌شود؛ پشتیبانی مستقیم `POST /v1/responses` مستند نشده است. در مقابل، نسخه‌های جدید Codex به Responses API متکی‌اند. بنابراین اتصال مستقیم زیر قابل اتکا نیست:

```toml
base_url = "https://apihub.agnes-ai.com/v1"
wire_api = "responses"
```

Codex در این حالت `/v1/responses` را صدا می‌زند، اما Agnes فقط `/v1/chat/completions` را اعلام کرده است. این پروژه از LiteLLM به‌عنوان Adapter استفاده می‌کند و `use_chat_completions_api: true` را صریحاً فعال کرده است. مسیر نهایی چنین است:

```text
Codex CLI -> HTTPS /v1/responses -> Caddy -> LiteLLM bridge
          -> HTTPS /v1/chat/completions -> Agnes agnes-2.5-flash
```

## مدل امنیتی کلیدها

`AGNES_UPSTREAM_API_KEY` فقط در `/etc/codex-service/secrets.env` با مالک `root:root` و مجوز `0600` نگه‌داری و فقط به کانتینر LiteLLM تزریق می‌شود. این کلید هرگز وارد محیط کاربر یا فایل `~/.codex/config.toml` نمی‌شود.

هر کاربر یک **کلید مجازی LiteLLM** با نام محیطی `AGNES_API_KEY` دریافت می‌کند. این کلید فقط به `agnes-2.5-flash` دسترسی دارد، نرخ و هم‌زمانی آن محدود است و هنگام پایان اشتراک حذف می‌شود. تفکیک این دو مهم است: فرآیند Codex برای ارسال Authorization ناچار است credential خودش را بخواند؛ بنابراین هیچ کلیدی که مستقیماً به Codex داده شود را نمی‌توان از مالک همان فرآیند پنهان کرد. ادعای «کلیدی در env کاربر باشد ولی کاربر نتواند آن را ببیند» در لینوکس از نظر امنیتی ممکن نیست. راه‌حل درست، پنهان‌کردن کلید بالادستی و دادن credential محدود، قابل‌لغو و کم‌اختیار به tenant است.

## پیش‌نیازها

- سرور Ubuntu 24.04 با حداقل 4 vCPU، 8 GB RAM و 80 GB SSD
- دسترسی root و دو رکورد DNS از نوع A/AAAA: دامنهٔ API و دامنه/آدرس SSH
- پورت‌های 22، 80 و 443 باز؛ Docker socket فقط برای root
- کلید API معتبر Agnes با دسترسی به `agnes-2.5-flash`
- بکاپ رمزگذاری‌شده برای volume پایگاه داده و فایل state

## نصب

```bash
git clone <YOUR-REPOSITORY> /root/codex-agnes
cd /root/codex-agnes
sudo CODEX_VERSION=0.154.0 bash ./scripts/install-host.sh
sudo bash ./scripts/bootstrap-secrets.sh codex-api.example.com ops@example.com
sudo systemctl start codex-gateway.service
sudo systemctl start codex-subscription-sweeper.timer
sudo systemctl status codex-gateway.service
```

رکورد DNS باید قبل از شروع Caddy به IP سرور اشاره کند تا گواهی TLS خودکار صادر شود. نسخهٔ Codex و imageهای Gateway را در staging ارتقا دهید؛ استفاده از tag شناور `latest` در production توصیه نمی‌شود. فایل فعلی Codex `0.154.0`، LiteLLM `v1.100.1`، Caddy `2.11.4` و PostgreSQL `16.15` را pin کرده است.

## ساخت و مدیریت اشتراک

کلید عمومی مشتری را ابتدا در یک فایل root-only بگذارید:

```bash
install -m 0600 /tmp/customer.pub /root/customer.pub
sudo tenantctl create codex_team1 \
  --ssh-key-file /root/customer.pub \
  --api-url https://codex-api.example.com \
  --plan team \
  --days 30
```

مشتری با `ssh codex_team1@ssh.example.com` وارد می‌شود، در `~/workspace` قرار می‌گیرد و `codex` را اجرا می‌کند. کانفیگ تولیدشده دقیقاً provider درخواستی را دارد:

```toml
model = "agnes-2.5-flash"
model_provider = "agnes-provider"

[model_providers.agnes-provider]
name = "Agnes Provider"
base_url = "https://codex-api.example.com/v1"
env_key = "AGNES_API_KEY"
wire_api = "responses"
```

دستورات چرخهٔ عمر:

```bash
sudo tenantctl status
sudo tenantctl suspend codex_team1 --reason payment_failed
sudo tenantctl renew codex_team1 --plan team --days 30
sudo tenantctl sweep
```

Timer هر ساعت اشتراک‌های منقضی را پیدا می‌کند، کلید مجازی را از Gateway حذف می‌کند و حساب SSH را قفل می‌کند. حذف home عمداً خودکار نیست تا دادهٔ مشتری با یک خطای billing نابود نشود؛ فرایند retention و حذف باید جدا و با بکاپ باشد.

## پلن‌های پیش‌فرض

| پلن | RPM | TPM | درخواست هم‌زمان | CPU | RAM | Tasks |
|---|---:|---:|---:|---:|---:|---:|
| starter | 20 | 500,000 | 2 | 2 core | 4 GB | 512 |
| team | 60 | 1,500,000 | 5 | 4 core | 8 GB | 1,024 |
| pro | 120 | 3,000,000 | 10 | 8 core | 16 GB | 2,048 |

این اعداد سقف داخلی محصول‌اند و باید پایین‌تر از محدودیت واقعی حساب Agnes تنظیم شوند. چون قیمت رسمی و قابل اتکای token برای این مدل در کاتالوگ عمومی تضمین نشده، این نسخه بودجه را با RPM/TPM/concurrency کنترل می‌کند، نه با مبلغ دلاری محاسبه‌شده. قیمت‌گذاری نهایی را به صورتحساب واقعی upstream متصل کنید.

## تست پذیرش

پس از ساخت tenant، کلید مجازی را فقط برای تست admin از فایل credential همان tenant بخوانید و smoke test را اجرا کنید:

```bash
sudo -u codex_team1 bash -lc '/opt/codex-service/scripts/smoke-test.sh https://codex-api.example.com "$AGNES_API_KEY"'
sudo -u codex_team1 bash -lc 'cd ~/workspace && codex exec "Reply with exactly AGNES_OK"'
```

## محدودیت ایزوله‌سازی

این نسخه tenantها را با UID جدا، مجوزهای Unix، SSH سخت‌گیری‌شده، systemd slices و sandbox خود Codex جدا می‌کند. این سطح برای MVP تیم‌های مورد اعتماد مناسب است، اما مرز kernel مستقل نیست. برای مشتریان ناشناس یا اجرای کد خصمانه، هر tenant را داخل microVM جداگانه (Firecracker/Kata) یا VM مستقل ببرید. کانتینر معمولی هم kernel مشترک دارد و جایگزین کامل VM نیست.

قبل از فروش عمومی این موارد را اضافه کنید:

1. quota دیسک روی XFS project quota یا volume مستقل برای هر tenant؛
2. egress firewall و allow-list برای جلوگیری از abuse؛
3. auditd، ارسال log به مخزن append-only و هشدار برای auth failure/429/5xx؛
4. بکاپ و آزمون restore؛
5. webhook امضاشدهٔ درگاه پرداخت که فقط `tenantctl renew/suspend` را از یک صف داخلی فراخوانی کند؛
6. حذف اطلاعات prompt/response از telemetry؛ در config فعلی message logging خاموش است؛
7. patch management و اسکن CVE برای host و imageها؛
8. شرایط استفاده، سیاست retention و رضایت مشتری برای پردازش کد توسط upstream.

## Runbook کوتاه رخداد

- `401`: ابتدا اعتبار کلید مجازی و وضعیت اشتراک را بررسی کنید؛ upstream key را چاپ نکنید.
- `404 /v1/responses`: معمولاً Caddy route یا bridge غیرفعال است؛ مستقیم‌کردن Codex به Agnes راه‌حل نیست.
- `429`: RPM/TPM tenant و سپس quota حساب Agnes را بررسی کنید.
- `5xx/timeout`: `docker compose logs --since 15m litellm` را با حذف headerها بررسی کنید؛ retry محدود از قبل فعال است.
- نشت کلید upstream: کلید Agnes را فوراً rotate، فایل secrets را جایگزین و Gateway را recreate کنید؛ کلیدهای مجازی tenant لازم نیست عوض شوند.
- compromise یک tenant: حساب را suspend، processهای UID را terminate، home را snapshot و سپس forensic کنید.

اگر Gateway هنگام suspend در دسترس نباشد، `tenantctl` ابتدا حساب SSH را به‌صورت fail-closed منقضی می‌کند و وضعیت `suspended_pending_revoke` را ثبت می‌کند. Timer در اجراهای بعدی حذف کلید مجازی را دوباره امتحان می‌کند.

## تصمیم go/no-go

بدون یک تست واقعی tool-calling و streaming با کلید Agnes، فروش سرویس نباید آغاز شود. Adapter ساختار API را تبدیل می‌کند، اما کیفیت پیروی مدل از schema ابزارها، مدیریت چندمرحله‌ای tool result و محدودیت‌های دقیق upstream باید با سناریوی واقعی Codex تأیید شود. معیار پذیرش پیشنهادی: 100 اجرای متوالی شامل ویرایش فایل، اجرای تست، tool call چندمرحله‌ای و stream بدون خطای schema یا قطع SSE.

## منابع اصلی

- [کاتالوگ رسمی مدل‌های Agnes](https://github.com/AgnesAI-Labs/AgnesAI-Models/blob/main/MODEL_CATALOG.md)
- [مرجع تنظیمات Codex](https://developers.openai.com/codex/config-reference/)
- [مستند bridge در Responses API مربوط به LiteLLM](https://docs.litellm.ai/docs/response_api)
- [نسخه‌های رسمی LiteLLM](https://github.com/BerriAI/litellm/releases)
