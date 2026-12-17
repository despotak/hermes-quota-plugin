# Providers

| Provider | Source | Notes |
| --- | --- | --- |
| `anthropic` | Anthropic OAuth usage API | One bounded read maps session/weekly windows, model-scoped weekly limits such as **Fable week**, and extra usage. The plan badge (`Max 5x`, `Max 20x`, `Max`, `Pro`, `Team`, `Enterprise`; an inactive subscription appends its status, e.g. `Max 5x (past_due)`) comes from `GET /api/oauth/profile`, read at most once per token per 24 h, never during a 429 cooldown, and a failure just leaves the plan blank. Additional Claude logins can be shown side by side — see [Claude accounts](claude-accounts.md) |
| `openai-codex` | local OAuth | Also parses `additional_rate_limits` to surface **per-model Spark limits** (`5.3 Codex Spark · 5h`, `· Weekly`) that stay hidden elsewhere, and the `credits.balance` decimal string as a `Credits:` line — see [Codex credits](#codex-credits) |
| `copilot` | local OAuth | Plan badge + windows |
| `nous` | Nous Portal | Works on free accounts |
| `gemini` | local CLI / OAuth | Detects the tier via `loadCodeAssist` |
| `antigravity` | Reads `gemini:antigravity` from Windows Credential Manager; the `gemini` / `antigravity` item from macOS Keychain; or `~/.gemini/antigravity-cli/antigravity-oauth-token` on Linux | **Opt-in, disabled by default.** Google AI Pro pools — Gemini and Claude/GPT each with a 5-hour and a weekly window; plan from `loadCodeAssist` (`paidTier` wins over `currentTier`). When enabled, refreshes with Antigravity's installed-app OAuth client identity and impersonates its `User-Agent: antigravity/2.8.0 windows/amd64`. Credential stores are read-only. |
| `kimi` | Hermes `kimi-coding` auth (dotenv/pool) or `~/kimi_session.json` | Session (5h), Monthly, and rate windows from `api.kimi.com/coding/v1/usages`. A Moonshot platform key (prepaid balance only) is labelled `Pay-as-you-go` once the balance read succeeds |
| `openrouter` | Hermes native API key + saved credential pool | Per-key caps/usage and one explicitly scoped account wallet; plan `Free tier` / `Pay-as-you-go` from the native key's `is_free_tier` (absent: no plan); see below |
| `deepseek` | Native DeepSeek API key | Account balances in USD/CNY and API-call availability, no fabricated percentage; plan `Pay-as-you-go` (prepaid-only vendor) once the balance read succeeds |
| `deepinfra` | Native DeepInfra API key | Prepaid credit balance in USD and month-to-date spend, no fabricated percentage; plan `Pay-as-you-go` (prepaid-only vendor) once the balance read succeeds |
| `groq` | Hermes `groq` credential if the core knows it, else `GROQ_API_KEY` | `Daily requests` window (used %, reset) (opt-in `groqProbeEnabled`) from the `x-ratelimit-*-requests` headers of one 1-token chat call; limits are per model; tokens-per-minute is a detail line; plan not shown (no header names the tier); no balances |
| `mistral` | Hermes `mistral-ai` credential if the core knows it, else `MISTRAL_API_KEY` | Vibe budget and API budget windows (used %, reset) from `GET /v1/billing/budget`, plan from `/v1/billing/subscription` (`FREE` is shown as `Free`); no balances |
| `venice` | Hermes `venice` credential if the core knows it, else `VENICE_API_KEY` | USD balance from `GET /api/v1/api_keys/rate_limits`; DIEM, bundled credits and next epoch as detail lines; plan from `apiTier.id`; `accessPermitted: false` marks API calls unavailable. **Not verified against a live account.** |
| `novita` | Hermes `novita` credential if the core knows it, else `NOVITA_API_KEY` | Account balance in USD from `GET /openapi/v1/billing/balance/detail` (`availableBalance`, wire units 1/10000 USD), no fabricated percentage; plan `Pay-as-you-go`. **Not verified against a live account** |
| `chutes` | Hermes `chutes` credential if the core knows it, else `CHUTES_API_KEY` | 4-hour (fixed UTC bucket) and Monthly windows (used %, reset) from `GET /users/me/subscription_usage`; plan from `subscription.plan_name` when active, `Free` when inactive. Field names from third-party fixtures; not verified against a live account |
| `elevenlabs` | `ELEVENLABS_API_KEY` environment variable (not a Hermes core provider) | Monthly character allowance from `GET /v1/user/subscription` (`xi-api-key` header): used % of `character_limit`, reset from `next_character_count_reset_unix`, plan from `tier` (`free` is shown as `Free`), and an `N / M characters` detail line. Missing key shows `no-credentials`. |
| `nano-gpt` | `NANOGPT_API_KEY` via Hermes profile-aware credential lookup | Weekly/daily token and daily image quotas when configured, provider reset times, and separate prepaid USD balance |
| `opencode-go` | API key | See the OpenCode note below |
| `zai` | Z.ai API key | GLM Coding Plan Session, Weekly and web-tools windows |
| `commandcode` | Command Code CLI `~/.commandcode/auth.json`, then Hermes `commandcode` API-key auth | 5h, Weekly, and a known-plan Cycle window |
| `cursor` | `cursor-agent` login (macOS keychain or `auth.json`) | Read-only credential use; Included and API billing-cycle percents; personal on-demand cap as a window, personal/team pools as details. If the session expires, run `cursor-agent login`; the plugin never exchanges refresh tokens or writes to Cursor's credential store. |
| `minimax` | Subscription Key **or** OAuth (`minimax-oauth`) | Token Plan 5h + Weekly windows per model; pay-as-you-go keys show `no-subscription`. Subscription Keys from both MiniMax platforms work: the CN hosts (`minimaxi.com`) are tried after the international ones when a host rejects the key as "invalid api key". The `video` model bucket is **opt-in** (default off — low tiers don't include video, so the entry reports a meaningless 100%). Enable with `hermes config set plugins.entries.quota.settings.minimaxVideoEnabled true` or `HERMES_QUOTA_MINIMAX_VIDEO_ENABLED=1`. |
| `ollama` | `OLLAMA_API_KEY` (`sk-…`, from ollama.com/settings) | Ollama Cloud, from `GET /api/balance` (included allowance + balance, the reset period, purchased credit) and `GET /api/usage?range=30d` (spend, requests, tokens); `POST /api/me` supplies the plan label. The **Included credits** bar is the share drawn from the plan allowance, and the reset is the provider's own `period.until`. **Account balance** is the purchased wallet, which is separate money. See below. |
| `grok` | Hermes `xai-oauth` bearer, then browser cookies | **Opt-in**, disabled by default. Reuses the Hermes xAI OAuth access token for the billing endpoint when present, then falls back to `grok_session.json`, Firefox, and Chromium-family cookies. Windows DPAPI/AES-GCM cookie decryption is supported; an inference key exposes no plan or account name (only a management key would, deliberately out of scope), so the card shows neither. |
| `alibaba-token-plan` | Bailian CLI (`bl usage token-plan --output json`) | Alibaba Cloud Model Studio Token Plan. The CLI owns the credential — the plugin never reads its token store. Window set is plan-dependent and discovered from the payload's field prefixes (`per1Month` → Monthly, `per5Hour` → Session, `per1Week` → Weekly). See below. |
| `kiro` | Hermes credential pool `kiro` (`hermes auth add kiro`), read through Hermes' own reader (read-only, profile-aware, in `priority` order). The plugin opens no credential file and never runs `kiro-cli` | Monthly credit window and plan from `getUsageLimits` (`codewhisperer.us-east-1.amazonaws.com`, or `q.<api_region>.amazonaws.com` for other regions). The request must carry `User-Agent` and `x-amz-user-agent` = `aws-sdk-python/1.0 KiroIDE-<version>-hermes`; without them (or with an outdated version) the endpoint answers 403 "bearer token invalid". `<version>` comes from `KIRO_IDE_VERSION`, else the public Kiro release metadata (cached 24 h), else a pinned default. Only Google/GitHub sign-in is verified live; IAM Identity Center and Builder ID follow `kiro-provider`'s behaviour but are untested. See [Kiro](#kiro). |
| `xiaomi` | Xiaomi MiMo platform console session cookie (`api-platform_serviceToken` + `userId`), from `XIAOMI_MIMO_COOKIE` (e.g. in `$HERMES_HOME/.env`) or `~/mimo_session.json` | **Opt-in**, disabled by default. Enable with `hermes config set plugins.entries.quota.settings.mimoEnabled true` or `HERMES_QUOTA_MIMO_ENABLED=1`. Token Plan: monthly-token window (used/limit percent), plan name and period-end reset from `tokenPlan/detail`, balance from `api/v1/balance`. The `tp-` inference key cannot read quota — `token-plan-*.xiaomimimo.com` serves only `/v1/*` inference paths (quota paths 404) and the console endpoints answer 401 to any Bearer key. |

Each fetcher is **fail-open**: a broken provider shows `unavailable (<reason>)`
and never blocks the rest.

### Codex credits

`GET /wham/usage` reports a workspace credits balance next to the plan windows,
and Codex Pro/Pro 200 accounts draw on it once the weekly window is spent. The
field is a **decimal string**, not a JSON number and not dollars:

```json
"credits": {
  "has_credits": true, "unlimited": false, "overage_limit_reached": false,
  "balance": "62148.5742430000",
  "approx_local_messages": [15537, 80793],
  "approx_cloud_messages": [2486, 15537]
}
```

Codex's own status surface renders this as a `Credits` row with whole credits
(`codex-rs/tui/src/status/rate_limits.rs`). The plugin uses a detail line with
the following explicit contract:

- `Credits: 62,149` — the balance rounded to whole credits, with halves rounded
  up. Decimal strings and integers retain their precision; the displayed amount
  is bounded to `0..9223372036854775807` without a binary-float conversion.
  Values outside the previous finite-number range remain unreadable.
- `Credits: 0` for a known zero or negative balance: an intentional plugin
  convention, not exact parity with Codex's status row (which uses `Available`
  for those inputs when `has_credits` is true).
- `Credits: unlimited` when the account reports unlimited credits.
- `Credits: available` when credits exist but the balance is missing or not a
  plain decimal (a malformed field never invents a number), and
  `Credits overage limit reached` when the provider reports the overage limit
  reached, even if `has_credits` is false. This is a warning, not a balance.

The line appears in `/quota`, the status-bar tooltip, the chip popover card and
the pane card — in the pane it stays visible in **clean** mode too, because a
balance is live state rather than history (other detail lines still wait for
dense mode, and the popover card has no mode at all). Credit-only accounts and
overage warnings remain visible in the popover even without quota windows.
`approx_local_messages` / `approx_cloud_messages` are estimates (and an
`[min, max]` range), so they are not shown.

Banked-reset counts accept numbers and plain decimal strings such as `"2"`;
this is tolerant parsing, not evidence that the API currently emits strings.
Booleans, non-finite and malformed values do not invent available resets.

### Codex plans

`plan_type` is a code, not a promise: `free`, `go`, `plus`, `prolite` (the $100
Pro tier), `pro` (the $200 Pro tier), `business`, `enterprise` are mapped by
name, and any numeric Pro code is rendered from the code itself — `pro500`,
`pro_500` and `Pro 500` all become `Pro 500`. Anything unrecognised keeps its
upstream spelling (apart from trimming surrounding whitespace), including
capitalization, instead of being forced into a known tier. `pro_lite` is not
treated as an alias for `prolite`: the inspected upstream
[plan parser](https://github.com/openai/codex/blob/3016671bb077c43448b8fa88f3edfa9772e17058/codex-rs/protocol/src/auth.rs)
recognizes `prolite`, not `pro_lite`; unrecognized names remain readable
without inventing a subscription tier.
### Alibaba Token Plan

Quota comes from the official Bailian CLI (`bl`, npm `bailian-cli`), which the
user authenticates once:

```bash
npm i -g bailian-cli
bl auth login --oauth
bl usage token-plan --output json

{ "per1MonthPercentage": 0.12676311648907113,
  "per1MonthResetTime": 1798560000000,
  "hasQuotaData": true }

There is no documented public REST endpoint for Token Plan usage, so the CLI is
the data source — and it keeps the credential: the plugin runs one read-only
command and parses stdout. It never opens, parses or logs the CLI's token store.

**The percentages are fractions of 1, not percents.** The CLI's own text mode
renders `0.12676` as `12.7% used`, so the value is multiplied by 100. A unit
test pins that observed pair, which protects the `*100` conversion from a local
regression. It does **not** detect the vendor changing the field's scale: a
re-scaled live value would still satisfy a static offline fixture. If a card
ever disagrees with the console, compare `bl usage token-plan` against
`bl usage token-plan --output json` again.

**Which windows appear depends on the plan.** Windows are discovered from the
payload's field prefixes rather than a hardcoded list, so a window added later
shows up with no code change:

| Field prefix | Card |
| --- | --- |
| `per5Hour` | `Session` |
| `per1Week` | `Weekly` |
| `per1Month` | `Monthly` |
| `per<n><Unit>` | `<n> <Units>`, e.g. `3 Days` |

Reset times are epoch milliseconds, used verbatim as the provider published
them. The payload carries no plan tier, so the card shows no plan label.

If `bl` is installed somewhere off the daemon's `PATH` (an nvm or volta shim is
often missing from a service environment), point the plugin at it with
`HERMES_QUOTA_BL_PATH=/full/path/to/bl`. Reason codes: `missing-cli` (not
installed), `not-authenticated` (run `bl auth login --oauth`), `no-data`
(`hasQuotaData:false` or no window in the payload), `cli-error`, `bad-json`,
`timeout`.

### Ollama

Ollama Cloud quota is read from three endpoints, all documented since
[ollama/ollama#18829](https://github.com/ollama/ollama/pull/18829) merged:

- `GET /api/balance` — the plan allowance (`included.allowance_usd`), what is
  left of it (`included.balance_usd`), the reset (`included.period.until`) and
  purchased credit (`purchased.balance_usd`).
- `GET /api/usage?range=30d` — spend, request count and token counts across a
  `24h` / `7d` / `30d` window (`totals` plus daily or hourly `buckets`).
- `POST /api/me` — the plan label. `GET` is a 405, so this stays a POST.

Set `OLLAMA_API_KEY` to the `sk-…` key from
[ollama.com/settings](https://ollama.com/settings).

**Two pools, and they are separate money.** `ollama.com/settings` shows
"Free usage credits" as a percentage of a small monthly allowance, and "Usage
credits / Current balance" for purchased credit underneath it. `/api/balance`
reports both, so the card does too:

- **Included credits** — the window, the percentage
  (`(allowance − balance) / allowance`) and the reset, all from one response.
  Both sides of the division are real dollars, so the percent is arithmetic
  rather than inference.
- **Account balance** — the purchased wallet, which is the figure the dashboard
  calls "Current balance". It does not refill at the reset.

**Total spend is neither of those.** `totals.usage_usd` covers both pools, so
it is not the percentage's base — on the account this was captured from it read
`$0.06348` against `$0.06107` drawn from the allowance, the difference being the
two paid-model requests billed to purchased credit. The card labels the line
"Total spend" for that reason; the two figures are expected to differ, and
**Total spend is not the percentage's denominator.**

**Money is rounded to cents for display.** The endpoint's own precision
(`balance_usd: 2.43893`) is per-token rounding, not resolution; a nonzero
sub-cent balance keeps extra digits so it cannot read as `$0.00`.

**Legacy pre-credits plans** return `included.session` / `included.weekly` with
Ollama's own `remaining_percent` and `resets_at` instead of dollar fields. Valid
0–100 remaining percentages are converted to used percentages. Invalid
percentages and resets are omitted independently; a window with neither is
not data. A missing profile plan remains unknown, never inferred from the pool.

Both endpoints allow 10 requests per minute per user, shared across API keys and
devices, and answer a breach with `429` and a `Retry-After` header — reported as
`http-429`. The card makes three calls per refresh, well inside that.

Related upstream discussions:

- [ollama/ollama#12532 — Cloud usage stats](https://github.com/ollama/ollama/issues/12532)
- [ollama/ollama#18653 — Cloud API: expose credit balance & true spend](https://github.com/ollama/ollama/issues/18653)



### Antigravity

Antigravity quota collection is disabled unless you opt in:

```sh
hermes config set plugins.entries.quota.settings.antigravityEnabled true
```

Alternatively, set `HERMES_QUOTA_ANTIGRAVITY_ENABLED=1`. If enabled, the plugin
reads Antigravity's token from Windows Credential Manager (`gemini:antigravity`),
macOS Keychain (service `gemini`, account `antigravity`; `agy`'s `go-keyring-base64:`
wrapper is unwrapped before parse), or Linux's
`~/.gemini/antigravity-cli/antigravity-oauth-token` file. It refreshes the token
with Antigravity's installed-app OAuth client identity, then calls Google's
quota service using the spoofed `User-Agent: antigravity/2.8.0 windows/amd64`.
Credential stores are read-only; refreshed tokens stay in memory.

### NanoGPT

Set `NANOGPT_API_KEY` through Hermes. The fetcher uses Hermes' profile-aware
lookup; a separate NanoGPT model-provider plugin is not required. It reads
[`GET /api/v1/subscription/usage`](https://docs.nano-gpt.com/api-reference/endpoint/subscription-usage)
and [`POST /api/check-balance`](https://docs.nano-gpt.com/api-reference/endpoint/check-balance)
at `https://api.nano-gpt.com`. No inference calls are made.

The card shows configured daily/weekly input-token, daily image and trial quotas with
their returned reset times. The reported `percentUsed` is a fraction and may
exceed one. If that fraction is unavailable, the fetcher calculates usage from
the reported count and allowance, or from `used + remaining` when that sum is
positive. Negative `remaining` values do not turn exhausted quota into a full
allowance. The cache preserves usage above 100%; the display shows zero remaining.
Degraded counters display as unknown. A null quota or limit is not applicable.
No plan name is inferred.

The USD balance is separate from subscription quota. A zero balance does not
mean included tokens are exhausted, and a paid-only account can show its balance
without subscription windows. A failed balance request keeps valid quota windows.
The plugin does not predict billing from `allowOverage` or infer PAYG spending
from subscription usage above 100%. Credentials, subscription IDs and deposit
addresses never enter display data.

NanoGPT recommends a [usage-only management token](https://docs.nano-gpt.com/api-reference/management-api)
for quota-only monitoring. This integration uses the inference API key because
it also reads the cash balance; it does not support management-token credentials.
### Kiro
Kiro credit quota is read from the Hermes credential pool for provider `kiro`
(what the `kiro-provider` plugin writes with `hermes auth add kiro`), through
`hermes_cli.auth.read_credential_pool`: read-only and profile-aware. The plugin
opens no credential file itself and never executes `kiro-cli`. If Hermes is not
importable or the pool has no rows, the card shows `no-credentials`.
- Rows are used in `priority` order. Rows Hermes marked `last_status: dead`
  (refresh token rejected) are skipped and never refreshed; when every row is
  dead the card shows `auth-failed` with a hint to run `hermes auth add kiro`.
- The pool token lasts about an hour. When it is expired or within 300 s of
  expiry the plugin asks Hermes to renew it
  (`load_pool("kiro").try_refresh_matching`, serialized by Hermes). It never
  calls a Kiro refresh endpoint and never copies the refresh token. If Hermes
  cannot renew it the card shows `token-expired`.
- Region: the row's region is mapped to an API region the way `kiro-provider`
  does: `eu-central-1` and the listed `eu-*` regions map to `eu-central-1`; the
  listed `us-*` and `ap-*` regions map to `us-east-1`. `us-east-1` uses
  `codewhisperer.us-east-1.amazonaws.com`, `eu-central-1` uses
  `q.eu-central-1.amazonaws.com`. A missing or unlisted region means
  `us-east-1`.
- Google/GitHub rows send their `profile_arn`. Builder ID rows send none. IAM
  Identity Center rows may have none in the pool (`kiro-provider` discovers it
  at runtime and keeps it in memory), so the request goes out without
  `profileArn`; the plugin makes no discovery call.
- The request identifies as the Kiro IDE (`User-Agent: aws-sdk-python/1.0
  KiroIDE-<version>-hermes`), which the endpoint requires.
**Verification status:** only Google/GitHub sign-in is verified against the live
service. IAM Identity Center and Builder ID follow `kiro-provider`'s behaviour
but are untested.

### Novita AI

Reads the documented [`GET /openapi/v1/billing/balance/detail`](https://docs.novita.ai/api-reference/basic-get-user-balance)
endpoint at `https://api.novita.ai` with a Bearer key. Credentials: Hermes core's
`novita` provider if it knows one, else the `NOVITA_API_KEY` environment variable.

Novita returns string amounts in units of 1/10000 USD (`10000` = $1.00). The
headline is `availableBalance`, converted with `Decimal` and kept to cents; detail
lines show cash balance, pending charges, and credit limit / outstanding invoices
only when non-zero. A missing or non-numeric `availableBalance` is `parse-pending`,
never zero, and no percentage is invented. Plan is `Pay-as-you-go` after a
successful read.

**Not verified against a live account:** the shape follows Novita's published
documentation and mocked tests only.

### DeepSeek

Reads the documented [`GET /user/balance`](https://api-docs.deepseek.com/api/get-user-balance)
endpoint at `https://api.deepseek.com`. Credentials come from Hermes' native
`resolve_api_key_provider_credentials("deepseek")` helper, including its dotenv
and `key_env` precedence. Configure `DEEPSEEK_API_KEY` through Hermes as usual.
The plugin does not enumerate, rotate, or write credential pools.

This is the direct DeepSeek account balance, not usage of DeepSeek models through
OpenRouter. Each returned USD/CNY balance stays separate, with total, granted and
topped-up amounts preserved as decimal strings in the cache. No account balances
are added together, no per-key spending limit is inferred, and no quota
percentage is invented. The card's plan is `Pay-as-you-go`, a product fact
(DeepSeek sells only prepaid API access), shown only after a successful balance read. Zero balances and `is_available: false` are valid data.

The pane shows a balance headline and API-call availability in both clean and
dense modes. Dense mode and `/quota deepseek` also show the detailed breakdown.
The status-bar chip displays money instead of an empty percentage; worst-only
mode uses balance chips only when no percentage windows are available.
Missing credentials and failed requests remain explicit unavailable states.
Requests have a timeout, bounded response size, and no redirects; error details
and credentials are never written into the display cache.
### DeepInfra

Reads `GET /payment/checklist` and `GET /payment/usage?from=YYYY.MM` at
`https://api.deepinfra.com`. Credentials come from Hermes' native
`resolve_api_key_provider_credentials("deepinfra")` helper; configure
`DEEPINFRA_API_KEY` through Hermes as usual.

The balance is `-(stripe_balance + recent)` in USD, the same figure DeepInfra's
Billing page labels "Prepaid Credits" (`stripe_balance` is the signed ledger,
`recent` is usage accrued since the last invoice). A negative result means money
owed and is shown unclamped. Month-to-date spend is the current month's
`total_cost` (reported in cents) and appears as a detail line; if only the usage
call fails, the balance is still shown. Model-scoped credits are not included,
and no percentage is invented.

### Groq (opt-in)

Groq has no balance endpoint. Its limits are stated only in `x-ratelimit-*`
headers on **inference** responses: `GET /openai/v1/models` carries none
(checked against the live API, despite third-party claims). Reading them costs
one request, so the provider is opt-in: set `groqProbeEnabled: true` (or
`HERMES_QUOTA_GROQ_PROBE_ENABLED=1`). Each refresh then sends one
`max_tokens: 1` chat completion to `llama-3.1-8b-instant` (override with
`groqProbeModel`). A 429 still carries the headers and is read, not treated as
a failure. The credential is Hermes' `groq` provider when the core knows it,
else the `GROQ_API_KEY` environment variable.

**Groq's limits are per model.** The window shows the probe model's limits,
not those of whichever model you run; point `groqProbeModel` at your working
model to watch that one instead (each refresh then spends one of its requests).

`x-ratelimit-limit/remaining/reset-requests` (per day) become the
`Daily requests` window; `reset_at` is now plus the Go-style reset duration
(`2m59.56s`, `1h2m3s`, `250ms`). The per-minute token bucket is almost always
near 100 % and refills in seconds, so it is shown as a detail line, not a
window. The plan is left unset because no header names the tier.

### Mistral

Reads `GET /v1/billing/budget` and `GET /v1/billing/subscription` at
`https://api.mistral.ai`; a plain inference key is enough. The credential is
Hermes' `mistral-ai` provider when the installed core knows it (older cores do
not), otherwise the `MISTRAL_API_KEY` environment variable.

The budget endpoint reports two independent pools: `vibe_budget` (chat plan) and
`api_budget` (API). Each becomes its own window using the provider's
`usage_percentage` (already percentage points) and `reset_at`; the allowance and
currency appear as detail lines. A pool with a zero `initial_budget` is dropped
because it has no denominator. The unnamed top-level block mirrors `api_budget`
and is ignored. The pools are never merged, and no balance is shown (the
allowance is a cap, not remaining funds). The plan comes from `plan_name`; if
only the subscription call fails the windows are still shown.

Not implemented: a per-minute rate-limit probe (needs a metered request) and a
chip headline override; the status-bar chip uses the worst window.

### Venice AI

Reads `GET https://api.venice.ai/api/v1/api_keys/rate_limits`
([docs](https://docs.venice.ai/api-reference/endpoint/api_keys/rate_limits.md))
with a plain inference key; the admin-only `/billing/balance` is not used. The
credential is Hermes' `venice` provider when the installed core knows it,
otherwise the `VENICE_API_KEY` environment variable. Closes #116.

`data.balances.USD` is the only money value and becomes the account balance.
`DIEM` (a staked credit token, not a currency) and `BUNDLED_CREDITS` are detail
lines and never mixed with USD, as is `Next epoch` from `nextEpochBegins`. The
plan is `apiTier.id`; `accessPermitted: false` reports API calls as unavailable.
`rateLimits[]` is ignored and no percentage is invented. Missing or malformed
fields give `parse-pending`, never zero.

**Not verified against a live account:** this was written from the published
spec and mocked responses only. No status page is attached (the Statuspage JSON
at `status.venice.ai` could not be fetched).

### Chutes

Reads `GET https://api.chutes.ai/users/me/subscription_usage` with
`Authorization: Bearer <key>`. The credential is Hermes' `chutes` provider when
the installed core knows it, otherwise the `CHUTES_API_KEY` environment variable.

The OpenAPI schema types the response as a bare string, so the field names are
taken from CodexBar's `docs/chutes.md` and `Tests/ChutesProviderTests.swift`:
`subscription.{active, plan_name, current_period_end}`,
`monthly.{used, limit, resets_at, unit}` and
`rolling_window.{requests, limit, window_minutes, reset_at}`. **These are field
names from third-party fixtures; not verified against a live account.** Window
semantics follow the server source (`api/invocation/util.py`): a monthly cap and
a fixed-UTC 4-hour cap that resets at multiples of 4 h UTC. They become a
`4-hour` window (the short ring) and a `Monthly` window (the long ring), so the
status chip shows concentric rings. Percentages are `used / limit` only when
`limit` is positive. If the reset of the 4-hour window is missing, the next UTC
4-hour boundary is used. The body may be a JSON string holding JSON; any shape
without a usable window is reported as `parse-pending`.

### OpenRouter

Reads `GET https://openrouter.ai/api/v1/key` separately for each distinct locally
configured credential, using Hermes' native OpenRouter resolution plus its saved
credential pool. Duplicate secrets are queried once even if their saved labels
differ. Native resolution is pinned to the canonical OpenRouter endpoint to
avoid selecting, rotating or seeding the runtime pool. Environment-backed saved
rows are resolved through Hermes' profile-aware credential lookup. This is not
an inventory of all keys on an OpenRouter account: the management `/keys`
endpoint is never queried, and no management key is required.

Each key has a generated label such as `Key 1 (native)` or `Key 2 (saved)`.
Saved/vendor labels, key suffixes, hashes, account IDs and emails are never
included in display data. The ordinal follows discovery order, not a stable
account identity or the runtime pool's current selection.

- Key-specific spending cap, remaining allowance and this month's usage
  are shown when supplied by the API. Total, daily and weekly usage are not
  shown, and neither are the count of credentials or notes on what the card
  does not cover. A percentage requires a positive cap and
  remaining allowance within that cap. An uncapped key does not mean unlimited
  account credit; an exhausted key cap does not mean an empty account wallet.
- `/credits` is queried **once**, through the native credential (or the first
  resolved saved credential if native resolution is unavailable), and shown as
  `Account balance`. The balance belongs to that credential's account. Other
  keys' account membership is **unverified**: balances are never summed,
  duplicated or inferred from equal balances.
- Key and wallet requests run independently under one 10-second deadline. One
  failed or timed-out key does not hide successful keys or the wallet. If every
  request fails, the provider is unavailable rather than reporting false data.
- The Desktop pane retains these details in **both clean and dense modes**, so
  the balance and per-key failures remain visible. They are also
  present in `hermes quota status --json`.

### CommandCode

CommandCode prefers the API key from `~/.commandcode/auth.json`. When that
file has no usable key, it uses Hermes' `commandcode` API-key resolver (including
Hermes dotenv and credential-pool sources). It follows the billing calls used
by the official Command Code CLI 1.53.0. It first requests
`/alpha/whoami?limits=1`, then scopes billing and usage calls with the returned
organization ID; `currentPeriodStart` is passed as the usage-summary `since`
value when the subscription response provides it. These alpha routes are not a
public API, so the fetcher fails open on unknown response shapes and shows only
known plan labels/denominators. It accepts both observed locations for
`windowLimits` (`credits.windowLimits` and the older top-level form), shows
rolling **5h** and **Weekly** windows, and shows a **Cycle** percentage only for
a known plan. Unknown plans retain a balance-only detail instead of an invented
label or percentage. The provider's request group has its own 10-second
wall-clock deadline, below the cache sweep budget.

### OpenAI Codex saved accounts

The cache keeps saved accounts nested under `providers["openai-codex"].accounts`; the pane and CLI render each separately, and the status bar selects one representative account rather than summing percentages. This is display-only and does not change inference routing. Polling is read-only: it does not refresh tokens, rotate credentials, modify auth files or redeem resets. Expired tokens require normal Hermes sign-in. Unknown or stale account data is not treated as exhaustion. See the Codex sections in the upstream history for provider-specific handling; labels are local display text, so choose screenshot-safe names.

Account names: a saved alias is shown as-is. A generic login-method label such as `device_code` is replaced by the account email stored in the token's OpenAI profile claim. That email is decoded locally from the token already in your `auth.json`; it is not sent anywhere else, but it will appear on screen, so use an alias if you capture screenshots. A row with no label at all shows as `Account N`.

Plan names follow OpenAI's public tiers: the API value `prolite` is shown as **Pro 100** and `pro` as **Pro 200**. A **Pro 500** tier is not mapped yet because its raw API value has not been confirmed; unknown values are shown title-cased.

### OpenCode (Go)

Reads `GET https://opencode.ai/zen/go/v1/usage`. The key is resolved from
`OPENCODE_API_KEY`, then `OPENCODE_GO_API_KEY` (the name Hermes' own `opencode-go`
chat provider uses in `~/.hermes/.env`), then OpenCode's CLI auth file
`~/.local/share/opencode/auth.json`. That endpoint intermittently answers
`503 Go usage is unavailable` for a large share of calls regardless of credential
or User-Agent, so the fetcher retries before reporting the provider unavailable.

With one key, the windows are labelled plainly (`5-hour`, `Weekly`, `Monthly`). With several keys, each window carries its slot as `key N` so the rows stay distinguishable; environment variables are not treated as account identities.

### Grok (opt-in)

Grok is **disabled by default**. When enabled, the provider first reuses the
Hermes `xai-oauth` access token as a Bearer token against the Grok billing
endpoint. The token is read-only and is never written or refreshed by this
plugin. If Hermes xAI OAuth is unavailable, or the billing request rejects the
Bearer credential with an authentication error, the provider keeps the
existing cookie fallback chain:

```bash
hermes config set plugins.entries.quota.settings.grokEnabled true
hermes quota refresh
```

Credential sources, in order:

1. Hermes `xai-oauth` Bearer token
2. `~/grok_session.json` if you created one yourself
3. Firefox `grok.com` cookies
4. Chromium / Google Chrome / Brave `grok.com` cookies

Browser notes:

- Sign into <https://grok.com> in the browser at least once when using the
  cookie fallback.
- Windows reads Chromium's DPAPI-protected Local State AES key and decrypts
  `v10`/`v11` cookies with AES-256-GCM. App-Bound `v20` cookies are reported as
  unsupported (`chrome-app-bound`), never bypassed.
- macOS reads the `Chrome Safe Storage` Keychain item (prompted on first
  refresh) and derives the AES key with 1003 PBKDF2 rounds.
- Linux reads the login keyring with
  `secret-tool lookup application chromium` (or `chrome` / `brave`, matching the
  profile that owns the cookie DB) and derives with a single PBKDF2 round —
  profiles created with `--password-store=basic` fall back to the well-known
  `peanuts` password.
- If refresh returns `chrome-tcc-denied`, grant Full Disk Access to
  **Hermes.app** (Desktop) and/or the Terminal you use for `hermes quota refresh`,
  then retry.
- Chromium 127+ cookies prefix a SHA256(`host_key`) digest before the value; that
  prefix is stripped after decryption.
- Safari is not supported.

## Service status (public status pages)

Separate from quota: when a vendor's public status page reports a problem
(`minor` / `major` / `critical`), the widget puts a ⚠ on that provider's chip, adds
a line to its tooltip and a link card in the pane, and `hermes quota status`
prints a `⚠️ <vendor> service: …` line. No credentials; plain GETs of
`/api/v2/status.json` (and `/api/v2/summary.json` where only some components
matter) for Anthropic (Claude), OpenAI, Copilot (GitHub) and ElevenLabs — only for
providers you have an account with, at most every 5 minutes, 4 s timeout. The
result is stored under `service_status` in `quota_cache.json`; a failed check never
changes a quota row. Opt out with
`hermes config set plugins.entries.quota.settings.statusPagesEnabled false` or
`HERMES_QUOTA_STATUS_PAGES_ENABLED=0`.
