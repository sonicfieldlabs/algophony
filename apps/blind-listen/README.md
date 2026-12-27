# Algophony Blind Listen (`apps/blind-listen`)

Standalone, deploy-ready **Blind Human Listening Micro-App** for **Track 2 (`Algophony-Synth`)** of *The Algophony Test*.

Designed as a calm, distraction-free dark-room acoustic listening laboratory with strict server-side ground-truth isolation, zero visual waveform/spectrogram leaks, mandatory browser-synthesized headphone calibration, matched-pair separation, and pluggable persistence for local, Docker, Vercel, Cloudflare, or Hugging Face Docker Space deployments.

---

## 10-Second Local Quickstart

```bash
cd apps/blind-listen
npm install
npm run seed:demo
npm run dev
```

Open [http://127.0.0.1:3002](http://127.0.0.1:3002).

`npm run seed:demo` generates 8 deterministic 10.0-second, 32 kHz mono 16-bit PCM WAV fixtures (3 matched pairs + 2 attention/anchor controls), a public manifest, and a sealed server key inside gitignored `.demo-bundle/`.

---

## Scientific Protocol & Anti-Leakage Guarantees

1. **Zero Ground Truth in Client**:
   - The sealed key (`BLIND_LISTEN_KEY_PATH`) is imported exclusively under `src/lib/server/` (`import "server-only"`).
   - Client API responses and signed session tokens NEVER contain `source_class`, `generator_id`, `original_filename`, `matched_pair_id`, or `is_attention_check`.
2. **Zero Acoustic-Tell UI**:
   - No waveform canvas, no spectrogram, no amplitude bars, no download link, and no filename exposure.
   - Uses a calm radial SVG chronometer ring driven solely by elapsed playback time, with an 80% gate threshold marker.
3. **Opaque Audio Streaming (`GET /api/stream/[itemId]`)**:
   - Strictly validates `^[a-z0-9_-]{6,64}$` and verifies the clip belongs to the caller's signed session queue.
   - Serves `Content-Type: audio/wav`, `Cache-Control: private, no-store`, clean RFC 7233 HTTP `Range` support, and strips `Content-Disposition`, `ETag`, and upstream storage headers when proxying from Cloudflare R2 / Hugging Face Hub (`BLIND_LISTEN_AUDIO_BASE_URL`).
4. **Balanced Session Sampler (`POST /api/session/start`)**:
   - Issues an `HMAC-SHA256` signed `httpOnly` session cookie (and optional Bearer token) with a shuffled queue targeting 20 clips (or max available pair-separated slots on smaller bundles).
   - Randomly jitters Real:Synthetic ratio within **`[40%, 60%]`** per session.
   - Enforces **strict matched-pair separation**: never serves both a real clip and its synthetic twin in the same single-stimulus session.
   - Silently embeds up to **2 attention/anchor clips** (1 high-consensus real + 1 procedural control) inside 1-indexed positions 4–18.
   - Prioritizes least-rated items across sessions for balanced rater coverage ($R \ge 5$).
5. **Mandatory WebAudio Calibration + ≥80% Playback Gating**:
   - Pure WebAudio stereo reference pulse + Woods et al. (2017) 3AFC 200 Hz antiphase headphone check synthesized directly in the browser (no external files). Logs `headphone_check_passed` cleanly without blocking honest speaker users.
   - Discrete-bin listening tracker prevents scrubbing past audio without playing; both client UI and `POST /api/session/respond` enforce `playback_ratio >= 0.80` and `play_count >= 1`.
   - Zero per-clip feedback mid-session; `/complete` reveals aggregate accuracy **only** when `BLIND_LISTEN_MODE=practice` (never reveals per-item answers in any mode).
6. **Optional Matched-Pair 2AFC Mode (`/pairwise`)**:
   - Presents ecologically matched A vs. B clips in randomized order for criterion-free Bradley–Terry / Elo generator scoring, enforcing `>= 80%` listening on both clips before voting.

---

## API Routes

| Route | Method | Description |
| --- | --- | --- |
| `/api/health` | `GET` | Readiness status (mode, corpus count, storage health — zero ground truth). |
| `/api/session/start` | `POST` | Validates consent/cohort/device/calibration; samples balanced queue; sets `httpOnly` signed cookie. |
| `/api/session/current` | `GET` | Restores current opaque clip queue and completion progress. |
| `/api/session/respond` | `POST` | Validates verdict (`1–6`), world-fidelity (`1–5`), cues, layers, note, and `>= 80%` playback gate; attaches `is_attention_check` server-side. |
| `/api/session/summary` | `GET` | Returns anonymous receipt code and completion telemetry (`practice_summary` strictly null in `eval` mode). |
| `/api/pairwise/start` | `POST` | Starts an optional matched-pair 2AFC session with randomized A/B positions. |
| `/api/pairwise/current` | `GET` | Restores active 2AFC session state. |
| `/api/pairwise/vote` | `POST` | Persists 2AFC choice after enforcing `>= 80%` playback on both Clip A and Clip B. |
| `/api/stream/[itemId]` | `GET` | Streams blind WAV audio with HTTP `Range` support and stripped headers. |
| `/api/admin/export` | `GET` | Fail-closed Bearer-authenticated export (`?format=jsonl|json&type=responses|pairwise|sessions`) strictly conforming to `algophony-test-human-response.schema.json`. |

---

## Exporting Anonymized Judgments

Set a strong `BLIND_LISTEN_ADMIN_TOKEN` (>= 16 characters) in your environment. If unset, `/api/admin/export` fails closed (`503`).

```bash
curl -sS \
  -H "Authorization: Bearer ${BLIND_LISTEN_ADMIN_TOKEN}" \
  "http://127.0.0.1:3002/api/admin/export?format=jsonl" \
  > human_responses.jsonl
```

Every line conforms to `algophony-test-human-response.schema.json` and feeds directly into `algophony-bench score-human`.

---

## Storage Backends (`BLIND_LISTEN_STORAGE_MODE`)

- **`local`** (default): Atomic lockfile-guarded append-only NDJSON files in `BLIND_LISTEN_DATA_DIR` (`sessions.jsonl`, `responses.jsonl`, `pairwise_votes.jsonl`).
- **`supabase`**: PostgREST HTTP adapter using `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`. Initialize tables via [`sql/schema.sql`](./sql/schema.sql).
- **`d1`**: Cloudflare D1 HTTP API adapter using `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_D1_DATABASE_ID`, and `CLOUDFLARE_API_TOKEN`. Initialize tables via [`sql/schema.sql`](./sql/schema.sql).

---

## Deployment

### Docker / Hugging Face Docker Space

```bash
docker build -t algophony-blind-listen .
docker run --rm -p 3000:3000 \
  -e BLIND_LISTEN_MODE=eval \
  -e BLIND_LISTEN_SESSION_SECRET="$(openssl rand -hex 32)" \
  -e BLIND_LISTEN_RATER_SALT="$(openssl rand -hex 16)" \
  -e BLIND_LISTEN_ADMIN_TOKEN="$(openssl rand -hex 24)" \
  -e BLIND_LISTEN_KEY_PATH=/app/bundle/sealed_key.jsonl \
  -e BLIND_LISTEN_AUDIO_DIR=/app/bundle/audio \
  -e BLIND_LISTEN_DATA_DIR=/app/.data \
  -v /path/to/sealed-bundle:/app/bundle:ro \
  -v /path/to/persistent-data:/app/.data \
  algophony-blind-listen
```

For Hugging Face Docker Spaces, set `PORT=7860` and configure secrets in Space Settings (use `BLIND_LISTEN_AUDIO_BASE_URL` for R2/HF Hub audio and `BLIND_LISTEN_STORAGE_MODE=supabase` or `d1` for durable storage across Space restarts).

### Vercel

Set the root directory to `apps/blind-listen`, configure `.env.example` variables in Project Environment Variables (with `BLIND_LISTEN_AUDIO_BASE_URL` pointing to R2/HF Hub and `BLIND_LISTEN_STORAGE_MODE=supabase` or `d1`), and deploy directly.

---

## Verification

```bash
npm run lint
npm run typecheck
npm test
npm run build
```
